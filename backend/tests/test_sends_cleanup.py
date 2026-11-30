"""A send keeps its request and raw answer for 30 days, and the rest of it for
good (user, 2026-11-30)."""
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import compact
from app import proxy_checker as pc
from app.db import Base
from app.models import AppSetting, DomainProxyCheckLog, Job, JobRun, Project, ToolDelivery
from app.routers import tools

NOW = datetime(2026, 11, 30, 9, 0)
LIMIT = NOW - timedelta(days=30)
REQUEST = {"method": "POST", "url": "https://checker.example/api", "headers": [["a", "b"]], "body": "{}"}


@pytest.fixture
def db():
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as session:
        session.add(Project(id=1, name="P", domains=["a.example"]))
        yield session


def send(db, at, **over):
    d = ToolDelivery(**{**dict(tool=pc.TOOL, project_id=1, run_id=7, trigger="daily", geo="KZ", domains=["a.example"],
                               ok=False, status_code=403, response="Forbidden", request=REQUEST,
                               response_raw="HTTP/1.1 403\n\nForbidden", duration_ms=420, sent_at=at), **over})
    db.add(d)
    db.flush()
    db.add(DomainProxyCheckLog(project_id=1, geo="KZ", domain="a.example", statuses={"KZ - A": "FAIL"},
                               checked_at=at, delivery_id=d.id))
    db.commit()
    return d.id


def row(db, send_id):
    db.expire_all()
    d = db.get(ToolDelivery, send_id)
    return {c.name: getattr(d, c.name) for c in ToolDelivery.__table__.columns}


def test_only_the_request_and_the_answer_go_and_only_from_old_sends(db):
    old, new = send(db, LIMIT - timedelta(seconds=1)), send(db, LIMIT)
    before = {i: row(db, i) for i in (old, new)}
    assert pc.drop_old_exchanges(db, NOW) == 1
    assert row(db, new) == before[new]
    assert row(db, old) == {**before[old], "request": None, "response_raw": None}
    # The statuses that came back are another log, and stay.
    assert db.query(DomainProxyCheckLog).count() == 2


def test_really_empty_not_the_text_null(db):
    old = send(db, LIMIT - timedelta(days=5))
    pc.drop_old_exchanges(db, NOW)
    assert db.execute(text(f"select request is null, response_raw is null from tool_deliveries where id={old}")).one() == (1, 1)
    assert pc.drop_old_exchanges(db, NOW) == 0               # nothing left to do


def test_one_that_never_had_an_answer_is_cleared_of_its_request(db):
    old = send(db, LIMIT - timedelta(days=5), response_raw=None, status_code=None)
    assert pc.drop_old_exchanges(db, NOW) == 1
    assert row(db, old)["request"] is None


def test_many_go_in_small_transactions(db):
    for n in range(23):
        send(db, LIMIT - timedelta(days=1, minutes=n))
    commits = []
    event.listen(db, "after_commit", lambda s: commits.append(1))
    assert pc.drop_old_exchanges(db, NOW, batch=10) == 23
    assert len(commits) == 3


def test_the_log_still_shows_it_without_them(db):
    send(db, LIMIT - timedelta(days=5))
    pc.drop_old_exchanges(db, NOW)
    (shown,) = tools._recent(db, 1)
    assert (shown["curl"], shown["response_raw"]) == (None, None)
    assert (shown["geo"], shown["domains"], shown["status_code"], shown["response"], shown["run_id"]) == (
        "KZ", ["a.example"], 403, "Forbidden", 7)


# --- and the space comes back ------------------------------------------------------

@pytest.fixture
def filled(tmp_path, monkeypatch):
    """A file with 400 old sends and 100 new ones, as the app's is (WAL)."""
    engine = create_engine(f"sqlite:///{tmp_path}/t.db", connect_args={"check_same_thread": False})
    event.listen(engine, "connect", lambda c, _: c.execute("PRAGMA journal_mode=WAL"))
    Base.metadata.create_all(engine)
    monkeypatch.setattr(compact, "MIN_BYTES", 100_000)
    with sessionmaker(bind=engine)() as s:
        s.add(Project(id=1, name="P", domains=[]))
        job = Job(name="j", keywords=[])
        s.add(job)
        s.flush()
        for n in range(500):
            s.add(ToolDelivery(tool=pc.TOOL, project_id=1, trigger="daily", geo="KZ", domains=["a"], ok=True,
                               request=REQUEST, response_raw="x" * 900, sent_at=LIMIT + timedelta(days=-9 if n < 400 else 9)))
        s.commit()
        s.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))
        yield s, engine, tmp_path / "t.db"


def test_clearing_alone_frees_nothing_and_compacting_does(filled):
    s, engine, path = filled
    before = path.stat().st_size
    assert pc.drop_old_exchanges(s, NOW) == 400
    s.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))
    s.commit()
    assert path.stat().st_size >= before - 4096              # why compact.py exists
    assert compact.compact_if_worth_it(s, engine) is True
    assert path.stat().st_size < before * 0.6
    assert s.query(ToolDelivery).count() == 500
    assert s.query(ToolDelivery).filter(ToolDelivery.response_raw.isnot(None)).count() == 100
    assert s.get(AppSetting, compact.KEY_FREED).value == "0"
    assert compact.compact_if_worth_it(s, engine) is False   # not again until there is something to gain


def test_it_waits_while_a_check_runs_and_while_the_disk_is_full(filled, monkeypatch):
    s, engine, path = filled
    pc.drop_old_exchanges(s, NOW)
    run = JobRun(job_id=1, status="running", started_at=NOW)
    s.add(run)
    s.commit()
    assert compact.compact_if_worth_it(s, engine) is False
    run.status = "done"
    s.commit()
    monkeypatch.setattr(compact.shutil, "disk_usage", lambda _: type("U", (), {"free": 2 * path.stat().st_size}))
    assert compact.compact_if_worth_it(s, engine) is False
    monkeypatch.undo()
    monkeypatch.setattr(compact, "MIN_BYTES", 100_000)
    assert compact.compact_if_worth_it(s, engine) is True


def test_a_little_is_not_worth_it(filled, monkeypatch):
    s, engine, _ = filled
    pc.drop_old_exchanges(s, NOW)
    monkeypatch.setattr(compact, "MIN_BYTES", 10_000_000)
    assert compact.compact_if_worth_it(s, engine) is False
    monkeypatch.setattr(compact, "MIN_BYTES", 1)
    monkeypatch.setattr(compact, "MIN_SHARE", 5)
    assert compact.compact_if_worth_it(s, engine) is False


def test_what_was_cleared_adds_up_over_the_days(db):
    for n in (1, 2):
        compact.cleared(db, 1000 * n)
        db.commit()
    assert db.get(AppSetting, compact.KEY_FREED).value == "3000"
    db.get(AppSetting, compact.KEY_FREED).value = "nonsense"
    compact.cleared(db, 5)
    assert db.get(AppSetting, compact.KEY_FREED).value == "5"
