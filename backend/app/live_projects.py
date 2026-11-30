"""Which projects are there: the ones not in the trash.

A project in the trash (Project.deleted_at set; see trash.py) is hidden and
does nothing — it is not listed, not opened, sends nothing, asks no rotator and
its jobs are not run by the schedule. Everything that looks a project up by id
to show it or act for it goes through here, so "in the trash" reads as "not
there" in one place. tests/test_trash.py fails on a new raw lookup.
"""
from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy.orm import Session

from .models import Job, Project

IN_TRASH = "This project is in the trash. Restore it on the Projects page first."


def live_project(db: Session, project_id: int | None) -> Project | None:
    """The project, unless there is none or it is in the trash."""
    project = db.get(Project, project_id) if project_id is not None else None
    return project if project is not None and project.deleted_at is None else None


def project_or_404(db: Session, project_id: int) -> Project:
    """The same for a request, saying which of the two it is."""
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(404)
    if project.deleted_at is not None:
        raise HTTPException(404, IN_TRASH)
    return project


def trashed_ids(db: Session) -> list[int]:
    return [p for (p,) in db.query(Project.id).filter(Project.deleted_at.isnot(None)).all()]


def job_in_trash(db: Session, job: Job | None) -> bool:
    """Whether the job is filed in a project that is in the trash."""
    if job is None or job.project_id is None:
        return False
    return db.query(Project.id).filter(
        Project.id == job.project_id, Project.deleted_at.isnot(None)).first() is not None
