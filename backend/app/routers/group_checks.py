"""Scheduled checks: the groups on a project's Overview and what their checks
found. The rules are in ../group_checks.py."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session, defer

from .. import group_checks as gc
from .. import proxy_checker as pc
from ..amp_rotator import utcnow
from ..amp_stats import made_up
from ..amphtml import USER_AGENT
from ..db import get_db
from ..live_projects import project_or_404
from ..models import CheckGroup, CheckGroupRun, Project
from ..providers.domain_paste import normalize_domain

router = APIRouter(tags=["check-groups"])

NAME_MAX = 120


def _run(r: CheckGroupRun) -> dict:
    return {"id": r.id, "started_at": r.started_at, "finished_at": r.finished_at, "requests": r.requests,
            "done": r.done, "failed": r.failed, "stopped": r.stopped, "error": r.error, "blocked": r.blocked,
            "blocked_money": r.blocked_money, "unanswered": r.unanswered, "retry_at": r.retry_at,
            "money_only": bool(r.money_only), "group_size": r.group_size, "engine": pc.ua_engine(r.engine),
            # It was gone on with by itself, or a pause called that off: it will not be.
            "retried": bool(r.retries) and r.retry_at is None}


def _group(db: Session, g: CheckGroup) -> dict:
    amps = gc.amps_of(g)
    # Without each check's copy of the domains and their AMP domains: a hundred
    # checks' worth was read for every look at the page. The latest's are read
    # below, on their own.
    runs = (db.query(CheckGroupRun).options(defer(CheckGroupRun.domains), defer(CheckGroupRun.amps))
            .filter(CheckGroupRun.group_id == g.id).order_by(CheckGroupRun.id.desc()).limit(gc.KEEP_RUNS).all())
    last = next((r for r in runs if r.finished_at is not None), None)
    late = gc.unchecked(db, g, last, by_hand=True) if last else {}
    doing = gc.catching_up(g.id)
    return {
        "id": g.id, "name": g.name, "geos": g.geos, "hours": g.hours, "since": g.since, "paused": g.paused,
        # Only the money domains are checked (they are what `checked` says).
        "money_only": len(gc.checked(g)) < len(g.domains),
        # Whose user agent the Proxy Checker opens its domains with.
        "engine": pc.ua_engine(g.engine),
        "next_run": gc.next_moment(g), "amps_at": g.amps_at, "looking": gc.looking(g.id),
        # AMP domains entered by hand that the latest check was made without, by
        # their domain, and what asking about them takes; and whether AMP
        # domains are being looked up or asked about now, out of turn.
        "waiting": {"domains": list(late), "requests": len(gc.late_requests(late, last.geos)) if late else 0},
        "catching_up": bool(doing - {"rest"}),
        # A check the user asked for is about to start; the latest is being
        # gone on with.
        "starting": gc.starting(g.id), "resending": "rest" in doing,
        # Waiting in the Proxy Checker's queue, behind that many requests; None = not.
        "queued": pc.ahead(lambda w: w.get("group_id") == g.id),
        # `manual`: the AMP domain entered by hand, used when none is found.
        "domains": [{"domain": d["domain"], "money": bool(d.get("money")), "manual": d.get("amp"),
                     "amp": amps.get(d["domain"])} for d in g.domains],
        "runs": [_run(r) for r in runs],
    }


def _state(db: Session, project: Project) -> dict:
    return {
        "groups": [_group(db, g) for g in db.query(CheckGroup).filter(CheckGroup.project_id == project.id)
                   .order_by(CheckGroup.id)],
        "project_geos": pc.project_geos(db, project), "connected": pc.connection_status()["connected"],
        "hours_range": [gc.HOURS_MIN, gc.HOURS_MAX], "per_request": pc.per_request(),
        "max_domains": gc.MAX_DOMAINS,
        # The demo: its groups can be tried, and nothing is ever sent.
        "made_up": made_up(db, project),
        # For the report to a site's developer: how the page was asked for.
        "user_agent": USER_AGENT,
    }


def _one(db: Session, project: Project, group_id: int) -> CheckGroup:
    group = db.get(CheckGroup, group_id)
    if group is None or group.project_id != project.id:
        raise HTTPException(404)
    return group


class DomainIn(BaseModel):
    domain: str
    money: bool = False


class GroupIn(BaseModel):
    name: str
    domains: list[DomainIn]
    geos: list[str]
    hours: int
    #: The first check; the others follow every `hours`.
    since: datetime
    #: Check only the money domains (and their AMP domains).
    money_only: bool = False
    #: Whose user agent the Proxy Checker opens them with (pc.UA_ENGINES).
    engine: str = "google"


def _take(db: Session, project: Project, group: CheckGroup, payload: GroupIn) -> None:
    name = " ".join(payload.name.split())
    if not 0 < len(name) <= NAME_MAX:
        raise HTTPException(400, f"The name must be 1–{NAME_MAX} characters")
    same = [n for i, n in db.query(CheckGroup.id, CheckGroup.name).filter(CheckGroup.project_id == project.id)
            if i != group.id and n.casefold() == name.casefold()]
    if same:
        raise HTTPException(409, f"There is a group called {same[0]!r} already")
    entered = {d["domain"]: d.get("amp") for d in group.domains or []}
    domains: dict[str, dict] = {}
    for d in payload.domains:
        host = normalize_domain(d.domain)
        if host is None:
            raise HTTPException(400, f"Not a domain: {d.domain[:80]}")
        domains.setdefault(host, {"domain": host, "money": d.money, "amp": entered.get(host)})
    if not 0 < len(domains) <= gc.MAX_DOMAINS:
        raise HTTPException(400, f"A group has 1–{gc.MAX_DOMAINS} domains")
    geos = pc.clean_geos(payload.geos)
    # One of its GEOs may have left the project since it was made.
    unknown = [g for g in geos if g not in {*pc.project_geos(db, project), *(group.geos or [])}]
    if unknown or not geos:
        raise HTTPException(400, f"Not a GEO of this project: {', '.join(unknown)}" if unknown else "Choose a GEO")
    if not gc.HOURS_MIN <= payload.hours <= gc.HOURS_MAX:
        raise HTTPException(400, f"The interval must be {gc.HOURS_MIN}–{gc.HOURS_MAX} hours")
    since = payload.since
    if since.tzinfo is not None:
        since = since.astimezone(timezone.utc).replace(tzinfo=None)
    since = since.replace(second=0, microsecond=0)
    if (since, payload.hours) != (group.since, group.hours):
        group.armed_at = utcnow()                # a moment already past is not checked for
        group.last_moment = None
    group.name, group.domains, group.geos = name, list(domains.values()), geos
    group.hours, group.since = payload.hours, since
    group.money_only = payload.money_only and any(d["money"] for d in domains.values())
    if payload.engine not in pc.UA_ENGINES:
        raise HTTPException(400, f"The user agent must be one of {', '.join(pc.UA_ENGINES)}")
    group.engine = payload.engine
    group.amps = {d: a for d, a in (group.amps or {}).items() if d in domains}


@router.get("/projects/{project_id}/check-groups")
def list_groups(project_id: int, db: Session = Depends(get_db)):
    return _state(db, project_or_404(db, project_id))


@router.post("/projects/{project_id}/check-groups")
def create_group(project_id: int, payload: GroupIn, later: BackgroundTasks, db: Session = Depends(get_db)):
    project = project_or_404(db, project_id)
    group = CheckGroup(project_id=project.id, paused=False)
    _take(db, project, group, payload)
    db.add(group)
    db.commit()
    gc.schedule(group)
    later.add_task(gc.look_again, group.id)
    return _state(db, project)


@router.put("/projects/{project_id}/check-groups/{group_id}")
def edit_group(project_id: int, group_id: int, payload: GroupIn, later: BackgroundTasks,
               db: Session = Depends(get_db)):
    project = project_or_404(db, project_id)
    group = _one(db, project, group_id)
    _take(db, project, group, payload)
    db.commit()
    gc.schedule(group)
    if any(d["domain"] not in (group.amps or {}) for d in gc.checked(group)):
        later.add_task(gc.look_again, group.id)
    return _state(db, project)


class PauseIn(BaseModel):
    paused: bool


@router.post("/projects/{project_id}/check-groups/{group_id}/pause")
def pause_group(project_id: int, group_id: int, payload: PauseIn, db: Session = Depends(get_db)):
    """Paused, it is not checked; a check being made stops. Resumed, it goes on
    from its next moment."""
    project = project_or_404(db, project_id)
    group = _one(db, project, group_id)
    if group.paused and not payload.paused:
        group.armed_at = utcnow()
    group.paused = payload.paused
    if group.paused:
        db.query(CheckGroupRun).filter(CheckGroupRun.group_id == group.id).update(
            {CheckGroupRun.retry_at: None}, synchronize_session=False)
    db.commit()
    gc.schedule(group)
    return _state(db, project)


@router.delete("/projects/{project_id}/check-groups/{group_id}")
def delete_group(project_id: int, group_id: int, db: Session = Depends(get_db)):
    project = project_or_404(db, project_id)
    group = _one(db, project, group_id)
    gc.unschedule(group.id)
    db.delete(group)
    db.commit()
    gc.prune(db, group_id)                       # with everything its checks found
    return _state(db, project)


class AmpsIn(BaseModel):
    #: Domain → its AMP domain; null takes the one entered before away.
    amps: dict[str, str | None]


@router.put("/projects/{project_id}/check-groups/{group_id}/amps")
def enter_amps(project_id: int, group_id: int, payload: AmpsIn, db: Session = Depends(get_db)):
    """The AMP domains of sites that could not be read, by hand: all of them or,
    if one is wrong, none. Only saved; `catch_up` sends them."""
    project = project_or_404(db, project_id)
    group = _one(db, project, group_id)
    entered: dict[str, str | None] = {}
    for domain, text in payload.amps.items():
        if domain not in {d["domain"] for d in group.domains}:
            raise HTTPException(404, f"Not a domain of this group: {domain[:80]}")
        amp = normalize_domain(text) if text and text.strip() else None
        if text and text.strip() and amp is None:
            raise HTTPException(400, f"Not a domain: {text[:80]}")
        if amp == domain:
            raise HTTPException(400, f"That is the domain itself: {domain}")
        entered[domain] = amp
    group.domains = [{**d, "amp": entered[d["domain"]]} if d["domain"] in entered else d for d in group.domains]
    db.commit()
    return _state(db, project)


class CatchUpIn(BaseModel):
    #: See `_ASKED` in ../group_checks.py.
    what: Literal["entered", "look", "rest"]


@router.post("/projects/{project_id}/check-groups/{group_id}/catch-up")
def catch_up(project_id: int, group_id: int, payload: CatchUpIn, later: BackgroundTasks,
             db: Session = Depends(get_db)):
    """Send what the latest check was made without, or got no answer about."""
    project = project_or_404(db, project_id)
    group = _one(db, project, group_id)
    gc.ask(group.id, payload.what, by_hand=True)
    later.add_task(gc.catch_up, group.id)
    return _state(db, project)


@router.post("/projects/{project_id}/check-groups/{group_id}/check")
def check_now(project_id: int, group_id: int, later: BackgroundTasks, db: Session = Depends(get_db)):
    """Check the whole group now; its timer goes on as it was."""
    project = project_or_404(db, project_id)
    group = _one(db, project, group_id)
    gc.queue(group.id)
    later.add_task(gc.run, group.id, by_hand=True)
    return _state(db, project)


@router.get("/projects/{project_id}/check-groups/runs/{run_id}")
def run_result(project_id: int, run_id: int, db: Session = Depends(get_db)):
    project = project_or_404(db, project_id)
    row = db.get(CheckGroupRun, run_id)
    if row is None or row.project_id != project.id:
        raise HTTPException(404)
    return {**_run(row), **gc.result(db, row)}
