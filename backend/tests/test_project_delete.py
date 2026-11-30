"""A deleted project leaves nothing behind for the next one (found 2026-11-29).

SQLite gives a deleted project's id to the next new project when it was the
newest. Its sends and answers stayed under the id, so the new project's Blocks
tab and Overview opened on the deleted project's answers.
"""
from datetime import datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import demo_seed
from app import proxy_checker as pc
from app.db import Base
from app.models import DomainProxyCheckLog, Job, JobRun, Project, ToolDelivery
from app.routers import project_positions as pp
from app.routers import projects, tools
from app.schemas import ProjectCreate
from app.visibility import DEFAULT_WEIGHTS

WHEN = datetime(2026, 11, 29, 9, 0)
PERIOD = ("2026-11-01T00:00:00", "2026-12-01T00:00:00")


@pytest.fixture
def db(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    monkeypatch.setattr(pp, "get_visibility_weights", lambda: DEFAULT_WEIGHTS)
    monkeypatch.setattr(projects, "remove_amp_rotator_schedule", lambda *_: None)
    monkeypatch.setattr(projects, "remove_project_schedules", lambda *_: None)
    with sessionmaker(bind=engine)() as session:
        yield session


def project(db, name, domain="site.example"):
    return projects.create_project(ProjectCreate(name=name, domains=[domain]), db).id


def answer(db, project_id, domain="site.example"):
    """A send of the project, and what came back."""
    send = ToolDelivery(tool=pc.TOOL, project_id=project_id, trigger="manual", geo="KZ", domains=[domain],
                        ok=True, sent_at=WHEN)
    db.add(send)
    db.flush()
    db.add(DomainProxyCheckLog(project_id=project_id, geo="KZ", domain=domain, statuses={"KZ - A": "FAIL"},
                               checked_at=WHEN, delivery_id=send.id))
    db.commit()


def filed_under(db, project_id):
    return tuple(db.query(m).filter(m.project_id == project_id).count() for m in (ToolDelivery, DomainProxyCheckLog))


def listed(db, project_id):
    return [r["domain"] for r in tools.project_blocks_failing(project_id, *PERIOD, db)["rows"]]


def test_the_next_project_to_get_the_id_starts_empty(db):
    old = project(db, "Old")
    answer(db, old)
    assert listed(db, old) == ["site.example"]
    projects.delete_project(old, db)
    new = project(db, "New")
    assert new == old                            # the id really is handed out again
    assert filed_under(db, new) == (0, 0)
    assert listed(db, new) == []


def test_the_history_is_kept_under_no_project(db):
    old = project(db, "Old")
    answer(db, old)
    projects.delete_project(old, db)
    assert filed_under(db, None) == (1, 1)
    # Still in the log of every send in Settings, with no project named.
    assert [(d["project_id"], d["project_name"]) for d in tools._recent(db)] == [(None, None)]


def test_another_projects_answers_are_not_touched(db):
    keep, gone = project(db, "Keep", "keep.example"), project(db, "Gone", "gone.example")
    answer(db, keep, "keep.example")
    answer(db, gone, "gone.example")
    projects.delete_project(gone, db)
    project(db, "New", "new.example")
    assert filed_under(db, keep) == (1, 1)
    assert listed(db, keep) == ["keep.example"]


def test_rows_an_earlier_version_left_behind_do_not_come_along(db):
    # Also what a send leaves that was still running when its project went.
    answer(db, 1)                                # nobody's: no project has the id
    assert project(db, "New") == 1
    assert filed_under(db, 1) == (0, 0) and filed_under(db, None) == (1, 1)


def test_the_demo_does_not_clear_what_a_deleted_project_left(db):
    answer(db, 1, "someones-real.example")
    demo = demo_seed.seed(db, WHEN)
    assert demo.id == 1
    assert filed_under(db, None) == (1, 1)       # kept, and not the demo's


def test_the_jobs_and_their_runs_still_survive(db):
    old = project(db, "Old")
    job = Job(name="job", project_id=old, keywords=["query"])
    db.add(job)
    db.flush()
    db.add(JobRun(job_id=job.id, status="done", started_at=WHEN, provider="csv"))
    db.commit()
    assert projects.delete_project(old, db)["jobs_ungrouped"] == 1
    db.expire_all()
    assert (db.query(Project).count(), db.get(Job, job.id).project_id, db.query(JobRun).count()) == (0, None, 1)
