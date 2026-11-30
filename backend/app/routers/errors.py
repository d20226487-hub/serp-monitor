"""The Errors page: everything that went wrong, in one list, grouped.

Four sources, read together. Only the first has a table of its own; the others
are read where they are kept, so the page has their history from the start:

- "server": what the app logged or a request died of (../error_log.py);
- "run": a SERP check that failed, or finished with failures (JobRun.error);
- "send": sends the Proxy Checker refused or did not answer (ToolDelivery);
- "amp": an AMP Rotator whose latest request failed (AmpEndpoint).

A row is one KIND of error — a job failing the same way every night, a thousand
refused sends — with how many there were, the first time and the last. Marked
as dealt with, a row is away until the error happens AGAIN: what is kept is
when it was marked, and a later occurrence brings it back.

What is in the trash (../trash.py) is not listed, nor what last happened longer
ago than errors are kept (error_log.retention): the list has an end too. Runs
and sends that old are only not listed here — they are not this page's to delete.
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..db import get_db
from ..error_log import (
    RETENTION_OPTIONS, clean, known_secrets, normalised, retention, set_retention,
)
from ..live_projects import trashed_ids
from ..models import AmpEndpoint, ErrorDismissal, ErrorGroup, Job, JobRun, Project, ToolDelivery

router = APIRouter(prefix="/errors", tags=["errors"])

#: The header's count looks this far back.
SUMMARY_DAYS = 7
#: No more rows than this are read from one source, newest first.
_CAP = 5000
_KEY = re.compile(r"^(server|run|send|amp):[0-9a-f]{1,40}$")


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _naive(at: datetime | None) -> datetime | None:
    return at.replace(tzinfo=None) if at is not None and at.tzinfo else at


def _key(source: str, *parts) -> str:
    return f"{source}:" + hashlib.sha1("\x1f".join(str(p) for p in parts).encode("utf-8", "replace")).hexdigest()


def _merge(groups: dict[str, dict], key: str, at: datetime, first: datetime, count: int, row: dict) -> None:
    """Into its group: the latest occurrence is the one shown."""
    g = groups.get(key)
    if g is None:
        groups[key] = {"key": key, "count": count, "first_at": first, "last_at": at, **row}
        return
    g["count"] += count
    g["first_at"] = min(g["first_at"], first)
    if at >= g["last_at"]:
        kept = {"count": g["count"], "first_at": g["first_at"]}
        g.update(row, **kept, last_at=at)


def _server(db: Session, since: datetime, out: dict[str, dict]) -> None:
    q = db.query(ErrorGroup).filter(ErrorGroup.last_at >= since)
    for g in q.order_by(ErrorGroup.last_at.desc()).limit(_CAP):
        _merge(out, f"server:{g.fingerprint}", g.last_at, g.first_at, g.count, {
            "source": "server", "level": g.level, "message": g.message, "logger": g.logger,
            "request": g.source == "request"})


def _runs(db: Session, since: datetime, hidden: list[int], names: dict, out: dict[str, dict]) -> None:
    at = func.coalesce(JobRun.finished_at, JobRun.started_at)
    q = (db.query(JobRun.id, JobRun.status, JobRun.error, at, Job.id, Job.name, Job.project_id, JobRun.provider)
         .join(Job, Job.id == JobRun.job_id)
         .filter(JobRun.error.isnot(None), JobRun.error != "", JobRun.status.notin_(["pending", "running"]),
                 at >= since))
    for run_id, status, error, when, job_id, job, project_id, provider in q.order_by(at.desc()).limit(_CAP):
        when = _naive(when)
        if project_id in hidden or when is None:
            continue
        _merge(out, _key("run", job_id, status, normalised(error)), when, when, 1, {
            "source": "run", "level": "error", "message": error, "status": status, "run_id": run_id,
            "job_id": job_id, "job": job, "project_id": project_id, "project": names.get(project_id),
            "provider": provider})


def _sends(db: Session, since: datetime, hidden: list[int], names: dict, out: dict[str, dict]) -> None:
    # Grouped by the database: one refused connection is a thousand rows.
    excerpt = func.substr(func.coalesce(ToolDelivery.response, ""), 1, 400)
    q = (db.query(ToolDelivery.project_id, ToolDelivery.status_code, excerpt, func.count(),
                  func.min(ToolDelivery.sent_at), func.max(ToolDelivery.sent_at),
                  func.group_concat(ToolDelivery.geo.distinct()))
         # Not by tool (there is one): SQLite would take that index, and read
         # every send there is, over the one of failed sends (main.py).
         .filter(ToolDelivery.ok.is_(False), ToolDelivery.sent_at >= since))
    q = q.group_by(ToolDelivery.project_id, ToolDelivery.status_code, excerpt)
    geos: dict[str, set[str]] = {}
    for project_id, code, text, n, first, last, where in q.order_by(func.max(ToolDelivery.sent_at).desc()).limit(_CAP):
        if project_id in hidden:
            continue
        key = _key("send", project_id, code, normalised(text))
        geos.setdefault(key, set()).update((where or "").split(","))
        _merge(out, key, _naive(last), _naive(first), n, {
            "source": "send", "level": "error", "message": text, "status_code": code,
            "project_id": project_id, "project": names.get(project_id)})
    for key, found in geos.items():
        out[key]["geos"] = sorted(g for g in found if g)


def _amp(db: Session, since: datetime, hidden: list[int], names: dict, out: dict[str, dict]) -> None:
    for e in db.query(AmpEndpoint).filter(AmpEndpoint.ok.is_(False)).all():
        at, host = _naive(e.fetched_at), urlsplit(e.url).hostname or ""
        if at is None or e.project_id in hidden or at < since:
            continue
        # A name that can never resolve (RFC 6761) is the demo's own rotator:
        # its failing is part of the demo.
        if host.endswith(".invalid"):
            continue
        _merge(out, f"amp:{e.id:x}", at, at, 1, {
            "source": "amp", "level": "error", "message": e.error or "", "status_code": e.status_code,
            "rotator": host or e.url, "project_id": e.project_id, "project": names.get(e.project_id)})


def gather(db: Session, days: int | None) -> list[dict]:
    """Every group with an occurrence in the last `days` (None: as far back as
    errors are kept, which is the most), the latest first, each saying when it
    was marked as dealt with — if it has not happened since."""
    kept = retention(db)
    since = _now() - timedelta(days=min(days or kept, kept))
    hidden, names = trashed_ids(db), dict(db.query(Project.id, Project.name).all())
    groups: dict[str, dict] = {}
    _server(db, since, groups)
    _runs(db, since, hidden, names, groups)
    _sends(db, since, hidden, names, groups)
    _amp(db, since, hidden, names, groups)
    marked = dict(db.query(ErrorDismissal.key, ErrorDismissal.dismissed_at).all())
    secrets = known_secrets(db)
    for g in groups.values():
        at = marked.get(g["key"])
        g["dismissed_at"] = at if at is not None and at >= g["last_at"] else None
        # The server's were cleaned when stored; the rest is, on its way out.
        g["message"] = clean(g["message"], secrets)
    return sorted(groups.values(), key=lambda g: g["last_at"], reverse=True)


@router.get("")
def list_errors(days: int = Query(7, ge=0, le=3650, description="0 = as far back as errors are kept"),
                db: Session = Depends(get_db)):
    return {"groups": gather(db, days or None), "retention_days": retention(db),
            "retention_options": RETENTION_OPTIONS}


class RetentionIn(BaseModel):
    days: int


@router.put("/retention")
def put_retention(payload: RetentionIn, db: Session = Depends(get_db)):
    """For how long errors are kept. Shortening it deletes the server's errors
    older than that now."""
    try:
        set_retention(db, payload.days)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"retention_days": retention(db)}


@router.get("/summary")
def summary(db: Session = Depends(get_db)):
    """The header's count: kinds of error of the last days not dealt with."""
    return {"days": SUMMARY_DAYS,
            "open": sum(1 for g in gather(db, SUMMARY_DAYS) if g["level"] == "error" and g["dismissed_at"] is None)}


@router.get("/server/{fingerprint}")
def server_error(fingerprint: str, db: Session = Depends(get_db)):
    """One of the server's, in full: its traceback and latest occurrences."""
    g = db.query(ErrorGroup).filter(ErrorGroup.fingerprint == fingerprint).one_or_none()
    if g is None:
        raise HTTPException(404)
    return {"message": g.message, "traceback": g.traceback or "", "recent": list(reversed(g.recent or []))}


class KeysIn(BaseModel):
    keys: list[str] = Field(min_length=1, max_length=1000)


def _checked(payload: KeysIn) -> set[str]:
    keys = set(payload.keys)
    if not all(_KEY.match(k) for k in keys):
        raise HTTPException(400, "Not an error's key")
    return keys


@router.post("/dismiss")
def dismiss(payload: KeysIn, db: Session = Depends(get_db)):
    """Dealt with, as of now."""
    keys, now = _checked(payload), _now()
    have = {d.key: d for d in db.query(ErrorDismissal).filter(ErrorDismissal.key.in_(keys)).all()}
    for key in keys:
        if key in have:
            have[key].dismissed_at = now
        else:
            db.add(ErrorDismissal(key=key, dismissed_at=now))
    db.commit()
    return {"ok": True}


@router.post("/restore")
def restore(payload: KeysIn, db: Session = Depends(get_db)):
    db.query(ErrorDismissal).filter(ErrorDismissal.key.in_(_checked(payload))).delete(synchronize_session=False)
    db.commit()
    return {"ok": True}
