"""Deleting a project: into the trash, back out of it, or for good (../trash.py).

Registered before the projects router, whose "/{project_id}" would otherwise
take "/trash" for an id.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import trash
from ..db import get_db
from ..live_projects import project_or_404
from ..models import Project

router = APIRouter(prefix="/projects", tags=["projects"])


class ConfirmIn(BaseModel):
    #: The project's name, typed. Asked for by the server and not only by the
    #: page: one request without it — an old tab, a mistyped id — deletes nothing.
    confirm: str


def _trashed(db: Session, project_id: int) -> Project:
    project = db.get(Project, project_id)
    if project is None or project.deleted_at is None:
        raise HTTPException(404, "This project is not in the trash.")
    return project


def _confirmed(payload: ConfirmIn, project: Project) -> None:
    if not trash.same_name(payload.confirm, project.name):
        raise HTTPException(400, "The name typed is not this project's name: nothing was deleted.")


@router.get("/trash")
def list_trash(db: Session = Depends(get_db)):
    """What is in the trash, what was put there last first."""
    rows = db.query(Project).filter(Project.deleted_at.isnot(None)).order_by(Project.deleted_at.desc()).all()
    return {
        "days": trash.RETENTION_DAYS,
        "projects": [
            {"id": p.id, "name": p.name, "deleted_at": p.deleted_at, "expires_at": trash.expires_at(p),
             "contents": trash.contents(db, p)}
            for p in rows
        ],
    }


@router.get("/{project_id}/deletion")
def deletion(project_id: int, db: Session = Depends(get_db)):
    """What deleting this project concerns — the confirmation's list."""
    return {"days": trash.RETENTION_DAYS, "contents": trash.contents(db, project_or_404(db, project_id))}


@router.delete("/{project_id}")
def delete_project(project_id: int, payload: ConfirmIn, db: Session = Depends(get_db)):
    """Move the project to the trash: hidden, its schedules paused."""
    project = project_or_404(db, project_id)
    _confirmed(payload, project)
    trash.move_to_trash(db, project)
    return {"ok": True, "expires_at": trash.expires_at(project)}


@router.post("/{project_id}/restore")
def restore_project(project_id: int, db: Session = Depends(get_db)):
    trash.restore(db, _trashed(db, project_id))
    return {"ok": True}


@router.delete("/{project_id}/forever")
def delete_project_forever(project_id: int, payload: ConfirmIn, db: Session = Depends(get_db)):
    """Delete a project that is in the trash now, without waiting."""
    project = _trashed(db, project_id)
    _confirmed(payload, project)
    return {"ok": True, **trash.purge(db, project)}
