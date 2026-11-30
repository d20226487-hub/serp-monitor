"""A new project starts empty, whatever id it gets (found 2026-11-29).

SQLite gives a deleted project's id to the next new project when it was the
newest. Rows left under the id — by a version that did not clean up, or by a
send still running when its project was deleted for good — became the new
project's: its Blocks tab and Overview opened on a stranger's answers. What
deleting one for good removes is tests/test_trash.py.
"""
from datetime import datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import demo_seed
from app import proxy_checker as pc
from app.db import Base
from app.models import DomainProxyCheckLog, ToolDelivery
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


def test_rows_left_under_its_id_do_not_come_along(db):
    answer(db, 1)                                # nobody's: no project has the id
    assert project(db, "New") == 1
    assert filed_under(db, 1) == (0, 0)
    assert tools.project_blocks_failing(1, *PERIOD, db)["rows"] == []
    # Kept, under no project: still in the log of every send in Settings.
    assert filed_under(db, None) == (1, 1)
    assert [(d["project_id"], d["project_name"]) for d in tools._recent(db)] == [(None, None)]


def test_another_projects_answers_are_not_touched(db):
    keep = project(db, "Keep", "keep.example")
    answer(db, keep, "keep.example")
    project(db, "New", "new.example")
    assert filed_under(db, keep) == (1, 1)
    assert [r["domain"] for r in tools.project_blocks_failing(keep, *PERIOD, db)["rows"]] == ["keep.example"]


def test_the_demo_does_not_clear_what_a_deleted_project_left(db):
    answer(db, 1, "someones-real.example")
    demo = demo_seed.seed(db, WHEN)
    assert demo.id == 1
    assert filed_under(db, None) == (1, 1)       # kept, and not the demo's
