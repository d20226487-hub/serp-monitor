"""The AMP statistics: the setting (Settings → Tools Connection), a project's
Stats tab, one AMP domain's history, and the header's count. The rules are in
../amp_stats.py."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from .. import amp_stats as st
from .. import proxy_checker as pc
from ..amp_rotator import amp_periods, as_dates, endpoint_time
from ..db import get_db
from ..live_projects import project_or_404, trashed_ids
from ..models import AmpEndpoint, AmpStatEvent, AmpStatTrack, Project

router = APIRouter(tags=["amp-stats"])

#: The most rows of a finished kind the page gets, the latest first.
ROWS = 2000


def _setting(db: Session) -> dict:
    cfg = st.config(db)
    # .invalid never resolves: the demo's rotator, which is never asked.
    endpoints = db.query(AmpEndpoint).filter(AmpEndpoint.project_id.notin_(trashed_ids(db))).all()
    times = {endpoint_time(e) for e in endpoints if ".invalid/" not in e.url}
    with_rotator = {e.project_id for e in endpoints}
    return {
        "enabled": cfg.enabled, "time": cfg.time, "hours": cfg.hours, "periods": cfg.periods, "engine": cfg.engine,
        "hours_range": [st.HOURS_MIN, st.HOURS_MAX], "periods_range": [st.PERIODS_MIN, st.PERIODS_MAX],
        "next_run": st.next_run() if cfg.enabled else None, "connected": pc.connection_status()["connected"],
        # When the rotators are asked (HH:MM, UTC): a check before that sees
        # yesterday's AMP domains only.
        "rotator_times": sorted(times),
        # `geos`: where its AMP domains are followed; none = it is not.
        "projects": [{"id": p.id, "name": p.name, "geos": list(st.chosen_geos(db, p)),
                      "project_geos": pc.project_geos(db, p), "has_rotator": p.id in with_rotator}
                     for p in db.query(Project).filter(Project.deleted_at.is_(None)).order_by(Project.name)],
    }


class SettingIn(BaseModel):
    enabled: bool
    #: HH:MM, UTC.
    time: str
    hours: int
    periods: int
    #: Whose user agent the Proxy Checker opens them with. Omitted = unchanged.
    engine: str | None = None
    #: Project → the GEOs to follow it in, none to leave it out; the ones not
    #: named stay as they are.
    projects: dict[int, list[str]] = {}


def _in_geos(db: Session, project_id: int, geos: list[str]) -> Project:
    """The project, once it is sure to have these GEOs."""
    project = project_or_404(db, project_id)
    has = pc.project_geos(db, project)
    unknown = [g for g in geos if str(g or "").strip().upper() not in has]
    if unknown:
        raise HTTPException(400, f"Not a GEO of this project: {', '.join(map(str, unknown[:5]))}")
    return project


@router.get("/settings/tools/amp-stats")
def get_setting(db: Session = Depends(get_db)):
    return _setting(db)


@router.put("/settings/tools/amp-stats")
def put_setting(payload: SettingIn, db: Session = Depends(get_db)):
    # All of it or nothing: the projects are looked at first.
    chosen = [(_in_geos(db, i, geos), geos) for i, geos in payload.projects.items()]
    try:
        cfg = st.save_config(db, **payload.model_dump(exclude={"projects"}))
    except ValueError as e:
        raise HTTPException(400, str(e))
    for project, geos in chosen:
        st.choose_geos(db, project, geos)
    st.upsert_schedule(cfg)
    return _setting(db)


@router.get("/amp-stats/alerts")
def get_alerts(db: Session = Depends(get_db)):
    projects = st.alerts(db)
    return {"open": sum(p["paused"] + p["missed"] for p in projects), "projects": projects}


def _track(t: AmpStatTrack, periods: dict) -> dict:
    return {
        "id": t.id, "geo": t.geo, "amp_domain": t.amp_domain, "main_domain": t.main_domain,
        "amp_since": t.amp_since, "amp_period": as_dates(periods.get(t.amp_domain)),
        "status": t.status, "stage": t.stage, "periods": t.periods, "due": t.due,
        "first_checked_at": t.first_checked_at, "last_checked_at": t.last_checked_at,
        "last_failed": t.last_failed, "last_total": t.last_total, "series_start": t.series_start,
        "blocked_at": t.blocked_at, "blocked_by": t.blocked_by, "at_first": st.at_first(t),
        "hours": st.hours_to_block(t) if t.status == st.BLOCKED else None,
        "ended_at": t.ended_at, "missed_at": t.missed_at, "last_error": t.last_error,
    }


@router.get("/projects/{project_id}/amp-stats")
def project_stats(project_id: int, geo: str | None = Query(None), db: Session = Depends(get_db)):
    """The Stats tab, for every GEO or one. Switched off, it says only so."""
    project = project_or_404(db, project_id)
    cfg = st.config(db)
    chosen = list(st.chosen_geos(db, project))
    base = {
        "enabled": cfg.enabled, "hours": cfg.hours, "periods_limit": cfg.periods,
        "connected": pc.connection_status()["connected"], "project_geos": pc.project_geos(db, project),
        "geos": chosen,
        "has_rotator": db.query(AmpEndpoint.id).filter(AmpEndpoint.project_id == project.id).first() is not None,
        "next_run": st.next_run() if cfg.enabled else None, "running": st.running(),
        # Its next request waits in the Proxy Checker's queue behind that many.
        "queued": pc.ahead(lambda w: w.get("kind") == "stats"),
        "next_retry": st.next_retry() if cfg.enabled else None,
    }
    if not cfg.enabled:
        return base
    geo = geo.strip().upper() if geo else None
    tracks = db.query(AmpStatTrack).filter(AmpStatTrack.project_id == project.id).all()
    with_data = {t.geo for t in tracks}
    if geo:
        tracks = [t for t in tracks if t.geo == geo]
    by_status = {s: [t for t in tracks if t.status == s] for s in st.STATUSES}
    for s, ts in by_status.items():
        ts.sort(key=lambda t: t.amp_domain)
        ts.sort(key=lambda t: (t.ended_at or t.last_checked_at or t.created_at)
                if s in (st.BLOCKED, st.SURVIVED, st.DISMISSED) else t.amp_since, reverse=True)
    periods = amp_periods(db, project)
    return {
        **base, "data_geos": sorted(with_data | set(chosen)),
        "speed": st.ban_speed(tracks), "kept": st.kept_in_serps(db, project, geo),
        "counts": {s: len(ts) for s, ts in by_status.items()},
        # Owed a check now: being made, or waiting for the retry.
        "due": sum(t.due for t in tracks),
        "tracks": [_track(t, periods) for s, ts in by_status.items()
                   for t in (ts if s in (st.CHECKING, st.PAUSED) else ts[:ROWS])],
    }


class GeosIn(BaseModel):
    geos: list[str]


@router.put("/projects/{project_id}/amp-stats/geos")
def put_geos(project_id: int, payload: GeosIn, db: Session = Depends(get_db)):
    project = _in_geos(db, project_id, payload.geos)
    st.choose_geos(db, project, payload.geos)
    return project_stats(project_id, None, db)


@router.get("/projects/{project_id}/amp-stats/history")
def history(project_id: int, domain: str = Query(...), db: Session = Depends(get_db)):
    """One AMP domain: each country it is followed in, with everything that
    happened there, the latest first."""
    project = project_or_404(db, project_id)
    tracks = (db.query(AmpStatTrack).filter(AmpStatTrack.project_id == project.id,
                                            func.lower(AmpStatTrack.amp_domain) == domain.strip().lower())
              .order_by(AmpStatTrack.geo).all())
    if not tracks:
        raise HTTPException(404, "This AMP domain is not followed in this project.")
    events: dict[int, list[dict]] = {t.id: [] for t in tracks}
    for e in (db.query(AmpStatEvent).filter(AmpStatEvent.track_id.in_(list(events)))
              .order_by(AmpStatEvent.at.desc(), AmpStatEvent.id.desc())):
        events[e.track_id].append({
            "id": e.id, "at": e.at, "kind": e.kind, "outcome": e.outcome, "statuses": e.statuses or {},
            "failed": e.failed, "total": e.total, "error": e.error})
    cfg, periods = st.config(db), amp_periods(db, project)
    return {"project": {"id": project.id, "name": project.name}, "enabled": cfg.enabled,
            "periods_limit": cfg.periods, "hours": cfg.hours,
            "tracks": [{**_track(t, periods), "events": events[t.id]} for t in tracks]}


class DecisionIn(BaseModel):
    #: "continue" | "block" | "dismiss" | "restore"
    action: str


@router.post("/projects/{project_id}/amp-stats/{track_id}")
def decide(project_id: int, track_id: int, payload: DecisionIn, db: Session = Depends(get_db)):
    project = project_or_404(db, project_id)
    track = db.get(AmpStatTrack, track_id)
    if track is None or track.project_id != project.id:
        raise HTTPException(404)
    try:
        st.decide(db, track, payload.action)
    except st.NotNow as e:
        raise HTTPException(409, str(e))
    except ValueError:
        raise HTTPException(400, "Not an action")
    return {"ok": True}
