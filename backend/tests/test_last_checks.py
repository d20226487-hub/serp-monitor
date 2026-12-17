"""A row of the Blocks tab with no answer in the period says when it last had one
(user, 2026-11-30: rows said "the answer says nothing about it" of domains that
may have been answered about on another day)."""
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import demo_seed
from app.db import Base
from app.models import DomainProxyCheckLog, Project
from app.routers import project_positions as pp
from app.routers import tools
from app.visibility import DEFAULT_WEIGHTS

NOW = datetime(2026, 11, 29, 9, 0)


@pytest.fixture
def db(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    monkeypatch.setattr(pp, "get_visibility_weights", lambda: DEFAULT_WEIGHTS)
    with sessionmaker(bind=engine)() as session:
        yield session


def blocks(db, p, start, end):
    got = tools.project_blocks(p.id, start.isoformat(), end.isoformat(), False, db)
    return {(r["geo"], r["domain"], r["ua"]): r for r in got["rows"] + got["amp_rows"]}


def test_a_row_without_an_answer_says_when_it_last_had_one(db):
    p = demo_seed.seed(db, NOW)
    later = NOW + timedelta(days=2)                          # nothing was checked on that day
    rows = blocks(db, p, later, later + timedelta(hours=12))
    assert rows and not any(r["proxies"] for r in rows.values())
    # Per user agent: a Yandex check is no answer to the Google row, nor the other way.
    for (geo, domain, ua), r in rows.items():
        latest = max((c.checked_at for c in db.query(DomainProxyCheckLog).filter_by(geo=geo, domain=domain)
                      if (c.engine or "google") == ua), default=None)
        assert r["last_check"] == latest
    assert rows[("KZ", demo_seed.ONE, "google")]["last_check"] is not None
    assert rows[("KZ", demo_seed.TWO, "yandex")]["last_check"] is not None


def test_a_row_with_an_answer_has_its_own_and_another_projects_do_not_count(db):
    p = demo_seed.seed(db, NOW)
    rows = blocks(db, p, NOW - timedelta(hours=5), NOW + timedelta(hours=1))
    assert all(r["last_check"] is None for r in rows.values() if r["proxies"])
    other = Project(name="Other", domains=[demo_seed.ONE])
    db.add(other)
    db.flush()
    db.add(DomainProxyCheckLog(project_id=other.id, geo="KZ", domain="nowhere.example", statuses={"a": "PASS"}, checked_at=NOW))
    db.commit()
    assert tools._last_checks(db, p, {"nowhere.example"}) == {}
    assert tools._last_checks(db, p, set()) == {}


def test_however_many_domains_there_are(db):
    p = demo_seed.seed(db, NOW)
    names = {f"d{n}.example" for n in range(901)}
    for n in names:
        db.add(DomainProxyCheckLog(project_id=p.id, geo="KZ", domain=n, statuses={"a": "PASS"}, checked_at=NOW))
    db.commit()
    assert len(tools._last_checks(db, p, names)) == 901
