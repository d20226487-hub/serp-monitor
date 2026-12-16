"""The projects' trash (user, 2026-11-30: "Trash instead of delete: the project
is hidden, its schedules pause, and you can restore it for 30 days" + "Full
cleanup on final deletion").

Into the trash: `deleted_at` is set and the project's ticks are taken off the
scheduler — its jobs' scans (they cost money), its Proxy Checker sends and
checks, its AMP Rotators' requests. Nothing else is touched, so restoring is
exact. A scan already running finishes; nothing is sent after it.

For good — RETENTION_DAYS later, or at once from the trash: the jobs are kept
with every run and result (deleting a folder must not delete what is filed in
it), ungrouped and with their schedules switched OFF, so none of them starts
spending by itself after a month. Everything that is the project's own goes:
the project, its AMP Rotators and AMP history, its scheduled checks, the
proxies' answers, its sends.
"""
from __future__ import annotations

import logging
import unicodedata
from datetime import datetime, timedelta, timezone

from apscheduler.triggers.cron import CronTrigger
from sqlalchemy.orm import Session

from . import group_checks, scheduler
from .amp_rotator import endpoint_time
from .amp_rotator import remove_project as remove_amp_endpoints
from .db import SessionLocal
from .proxy_checker import forget_amp_stats, forget_check_groups
from .models import (
    AmpDomainSeen, AmpEndpoint, AmpStatTrack, CheckGroup, DomainProxyCheckLog, Job, JobRun, Project, Result,
    ToolDelivery,
)

log = logging.getLogger(__name__)

RETENTION_DAYS = 30


def _now() -> datetime:
    """Naive UTC, as the database stores and returns times."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def same_name(typed: str | None, name: str) -> bool:
    """Whether what was typed is the project's name. Case and spacing do not
    count: the point is that the right project was read and named, not typing."""
    def plain(s: str) -> str:
        return " ".join(unicodedata.normalize("NFC", s).split()).casefold()
    return bool((typed or "").strip()) and plain(typed or "") == plain(name)


def expires_at(project: Project) -> datetime | None:
    """When it goes for good; None while it is not in the trash."""
    return project.deleted_at + timedelta(days=RETENTION_DAYS) if project.deleted_at else None


def contents(db: Session, project: Project) -> dict:
    """What deleting it concerns, counted — the confirmation's list."""
    jobs = db.query(Job).filter(Job.project_id == project.id).all()
    runs = db.query(JobRun.id).filter(JobRun.job_id.in_([j.id for j in jobs] or [-1]))

    def count(model) -> int:
        return db.query(model).filter(model.project_id == project.id).count()

    return {
        # Kept, ungrouped, when it goes for good.
        "jobs": len(jobs),
        "runs": runs.count(),
        "results": db.query(Result.id).filter(Result.run_id.in_(runs)).count(),
        # Paused while it is in the trash.
        "scheduled_jobs": sorted(j.name for j in jobs if j.cron and j.schedule_enabled),
        "sends_on_schedule": project.proxy_checker_mode == "daily",
        "check_groups": count(CheckGroup),
        "amp_endpoints": count(AmpEndpoint),
        # Lost when it goes for good.
        "domains": len(project.domains or []),
        "geos": len(project.geos or []),
        "clusters": len(project.keyword_clusters or {}),
        "notes": bool((project.notes or "").strip()),
        "amp_history": count(AmpDomainSeen),
        "amp_stats": count(AmpStatTrack),
        "answers": count(DomainProxyCheckLog),
        "sends": count(ToolDelivery),
    }


def _pause(db: Session, project: Project) -> None:
    for (job_id,) in db.query(Job.id).filter(Job.project_id == project.id).all():
        scheduler.remove_schedule(job_id)
    for (endpoint_id,) in db.query(AmpEndpoint.id).filter(AmpEndpoint.project_id == project.id).all():
        scheduler.remove_amp_rotator_schedule(endpoint_id)
    scheduler.remove_project_schedules(project.id)
    group_checks.unschedule_project(db, project.id)


def move_to_trash(db: Session, project: Project, now: datetime | None = None) -> None:
    project.deleted_at = now or _now()
    db.commit()
    # After the commit: a tick firing in between finds the project in the
    # trash and does nothing (see scheduler._scheduled_callable).
    _pause(db, project)


def restore(db: Session, project: Project) -> None:
    """Back as it was, its schedules included. A tick missed meanwhile is not
    made up for: each goes on from its next time."""
    project.deleted_at = None
    db.commit()
    for job in db.query(Job).filter(Job.project_id == project.id).all():
        scheduler.upsert_schedule(job)
    for endpoint in db.query(AmpEndpoint).filter(AmpEndpoint.project_id == project.id).all():
        scheduler.upsert_amp_rotator_schedule(endpoint.id, endpoint_time(endpoint))
    scheduler.upsert_proxy_checker_schedule(project)
    scheduler.upsert_amp_check_schedule(project)
    group_checks.restore_project(db, project.id)


def purge(db: Session, project: Project) -> dict:
    """Delete a project for good. Only one that is in the trash."""
    if project.deleted_at is None:
        raise ValueError("only a project in the trash is deleted for good")
    project_id, name = project.id, project.name
    _pause(db, project)
    # Explicit throughout: SQLite cascades only with the foreign-key pragma on,
    # and it is not. Whatever stays under the id would become the next
    # project's that gets it (see proxy_checker.detach_project).
    freed = (
        db.query(Job).filter(Job.project_id == project_id)
        .update({Job.project_id: None, Job.schedule_enabled: False}, synchronize_session=False)
    )
    remove_amp_endpoints(db, project_id)
    forget_amp_stats(db, project_id)
    forget_check_groups(db, project_id)
    for model in (DomainProxyCheckLog, ToolDelivery):
        db.query(model).filter(model.project_id == project_id).delete(synchronize_session=False)
    db.expire(project)
    db.delete(project)
    db.commit()
    log.info("project %s (%s) deleted for good; %s job(s) ungrouped", project_id, name, freed)
    return {"jobs_ungrouped": freed}


def purge_expired(db: Session, now: datetime | None = None) -> int:
    """Every project whose days in the trash are over."""
    cutoff = (now or _now()) - timedelta(days=RETENTION_DAYS)
    due = db.query(Project).filter(Project.deleted_at.isnot(None), Project.deleted_at <= cutoff).all()
    for project in due:
        purge(db, project)
    return len(due)


def purge_tick() -> None:
    """The scheduler's callable (top-level, so the job store can pickle it)."""
    db = SessionLocal()
    try:
        purge_expired(db)
    except Exception:  # noqa: BLE001 - never take the scheduler down
        db.rollback()
        log.exception("trash: deleting the expired projects failed")
    finally:
        db.close()


def schedule_purge() -> None:
    """Once a day, and once at start-up for what came due while the app was
    off. Call AFTER the scheduler has started."""
    scheduler.get_scheduler().add_job(
        purge_tick, trigger=CronTrigger(hour=3, minute=17, timezone="UTC"), id="projects-trash",
        name="projects-trash", replace_existing=True, misfire_grace_time=None, coalesce=True, max_instances=1,
    )
    purge_tick()
