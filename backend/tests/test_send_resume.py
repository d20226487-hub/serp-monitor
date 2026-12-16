"""A project's send to the Proxy Checker that a restart cut short goes on
from its first request without an answer (user, 2026-12-15: "make project
sends continue after a restart"). Nothing is sent here: send_one is stubbed."""
from datetime import timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import proxy_checker as pc
from app.db import Base
from app.models import Project, ProxyCheckerSend, ToolDelivery

ANSWER = {"site-one.example": {"KG - Provider A": "PASS"}}
BY_GEO = {"KG": ["site-one.example"], "KZ": ["site-one.example"], "UZ": ["site-one.example"]}


@pytest.fixture
def Session(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'serp.db'}")
    Base.metadata.create_all(engine)
    maker = sessionmaker(bind=engine)
    monkeypatch.setattr(pc, "SessionLocal", maker)
    monkeypatch.setattr(pc, "connection", lambda: {"url": "https://checker.invalid/api", "token": "t" * 12})
    monkeypatch.setattr(pc, "timeout_minutes", lambda: 5)
    return maker


@pytest.fixture
def sent(monkeypatch):
    """What went out, as (geo, urgent); every request answered."""
    out = []

    def send_one(url, token, geo, domains, client=None, *, who=None, urgent=False, **kw):
        out.append((geo, urgent))
        return pc.Sent(True, 200, "", {"method": "POST", "url": url}, "", ANSWER)
    monkeypatch.setattr(pc, "send_one", send_one)
    return out


def project_id(Session) -> int:
    with Session() as db:
        p = Project(name=f"Example {db.query(Project).count() + 1}", domains=["site-one.example"], geos=["KG", "KZ", "UZ"])
        db.add(p)
        db.commit()
        return p.id


def cut_short(Session, monkeypatch, trigger="after_run", at="KZ") -> int:
    """A send the app stopped under while it waited for `at`'s answer."""
    pid = project_id(Session)

    def stops(url, token, geo, domains, client=None, **kw):
        if geo == at:
            raise SystemExit("the app is stopping")
        return pc.Sent(True, 200, "", {"method": "POST", "url": url}, "", ANSWER)
    real = pc.send_one
    monkeypatch.setattr(pc, "send_one", stops)
    with Session() as db, pytest.raises(SystemExit):
        pc.deliver(db, db.get(Project, pid), BY_GEO, trigger=trigger, run_id=7)
    monkeypatch.setattr(pc, "send_one", real)
    with Session() as db:
        plan = db.query(ProxyCheckerSend).filter(ProxyCheckerSend.project_id == pid).one()
        assert plan.finished_at is None and plan.done == 1
        return plan.id


def deliveries(Session):
    with Session() as db:
        return [(d.geo, d.trigger, d.run_id) for d in db.query(ToolDelivery).order_by(ToolDelivery.id)]


def test_a_finished_send_is_not_gone_on_with(Session, sent):
    pid = project_id(Session)
    with Session() as db:
        pc.deliver(db, db.get(Project, pid), BY_GEO, trigger="daily")
    with Session() as db:
        (plan,) = db.query(ProxyCheckerSend).all()
        assert (plan.done, len(plan.plan), plan.stopped) == (3, 3, None) and plan.finished_at is not None


def test_the_rest_goes_after_a_restart_and_only_the_rest(Session, sent, monkeypatch):
    send_id = cut_short(Session, monkeypatch)
    pc.continue_send(send_id)
    assert sent == [("KZ", False), ("UZ", False)]
    assert deliveries(Session) == [("KG", "after_run", 7), ("KZ", "after_run", 7), ("UZ", "after_run", 7)]
    with Session() as db:
        plan = db.get(ProxyCheckerSend, send_id)
        assert (plan.done, plan.resumed, plan.stopped) == (3, 1, None) and plan.finished_at is not None
    pc.continue_send(send_id)                      # once only
    assert len(sent) == 2


def test_shown_as_running_from_where_it_was(Session, monkeypatch):
    send_id = cut_short(Session, monkeypatch, trigger="manual")
    seen = []

    def send_one(url, token, geo, domains, client=None, *, who=None, urgent=False, **kw):
        (e,) = pc.in_progress(who["project_id"])
        seen.append((e["done"], e["requests"], e["resumed"], urgent))
        return pc.Sent(True, 200, "", {"method": "POST", "url": url}, "", ANSWER)
    monkeypatch.setattr(pc, "send_one", send_one)
    pc.continue_send(send_id)
    # A send by hand still goes first in the queue.
    assert seen == [(1, 3, True, True), (2, 3, True, True)]


def test_a_fault_is_not_a_restart(Session, monkeypatch):
    pid = project_id(Session)

    def fails(*a, **kw):
        raise RuntimeError("a bug")
    monkeypatch.setattr(pc, "send_one", fails)
    with Session() as db, pytest.raises(RuntimeError):
        pc.deliver(db, db.get(Project, pid), BY_GEO, trigger="daily")
    with Session() as db:
        (plan,) = db.query(ProxyCheckerSend).all()
        assert plan.stopped == "error" and plan.finished_at is not None


@pytest.mark.parametrize("newer, goes_on", [("daily", False), ("manual", False), ("after_run", True)])
def test_a_newer_send_of_everything_found_has_it_already(Session, sent, monkeypatch, newer, goes_on):
    send_id = cut_short(Session, monkeypatch)
    with Session() as db:
        db.add(ProxyCheckerSend(project_id=db.get(ProxyCheckerSend, send_id).project_id, trigger=newer, plan=[],
                                finished_at=pc._now()))
        db.commit()
    pc.continue_send(send_id)
    assert bool(sent) is goes_on
    with Session() as db:
        assert db.get(ProxyCheckerSend, send_id).stopped == (None if goes_on else "newer")


@pytest.mark.parametrize("trigger, urgent", [("direct_manual", True), (pc.AMP_TRIGGER, False)])
def test_a_check_without_a_serp_always_goes_on(Session, sent, monkeypatch, trigger, urgent):
    send_id = cut_short(Session, monkeypatch, trigger=trigger)
    with Session() as db:
        db.add(ProxyCheckerSend(project_id=db.get(ProxyCheckerSend, send_id).project_id, trigger="daily", plan=[]))
        db.commit()
    pc.continue_send(send_id)
    assert sent == [("KZ", urgent), ("UZ", urgent)]


def test_not_when_old_gone_or_not_connected(Session, sent, monkeypatch):
    old = cut_short(Session, monkeypatch)
    with Session() as db:
        db.get(ProxyCheckerSend, old).started_at -= pc.RESUME_WITHIN + timedelta(minutes=1)
        db.commit()
    pc.continue_send(old)
    gone = cut_short(Session, monkeypatch)
    with Session() as db:
        db.get(Project, db.get(ProxyCheckerSend, gone).project_id).deleted_at = pc._now()     # in the trash
        db.commit()
    pc.continue_send(gone)
    unset = cut_short(Session, monkeypatch)
    monkeypatch.setattr(pc, "connection", lambda: {"url": "", "token": ""})
    pc.continue_send(unset)
    assert sent == []
    with Session() as db:
        assert [db.get(ProxyCheckerSend, i).stopped for i in (old, gone, unset)] == ["old", "gone", "no_connection"]


def test_resume_plans_only_the_unfinished(Session, monkeypatch):
    send_id = cut_short(Session, monkeypatch)
    with Session() as db:
        db.add(ProxyCheckerSend(project_id=1, trigger="daily", plan=[], finished_at=pc._now()))
        db.commit()
    jobs = []

    class Sched:
        def add_job(self, fn, **kw):
            jobs.append((fn, kw["args"], kw["id"]))
    monkeypatch.setattr("app.scheduler.get_scheduler", lambda: Sched())
    pc.resume()
    assert jobs == [(pc.continue_send, [send_id], f"proxy-checker-resume-{send_id}")]


def test_a_new_project_does_not_take_over_a_predecessors_send(Session, monkeypatch):
    send_id = cut_short(Session, monkeypatch)
    with Session() as db:
        pc.detach_project(db, db.get(ProxyCheckerSend, send_id).project_id)
        db.commit()
        assert db.get(ProxyCheckerSend, send_id) is None


def test_old_plans_are_dropped(Session):
    with Session() as db:
        now = pc._now()
        db.add_all([ProxyCheckerSend(project_id=1, trigger="daily", plan=[], finished_at=now - timedelta(days=31)),
                    ProxyCheckerSend(project_id=1, trigger="daily", plan=[], finished_at=now - timedelta(days=1)),
                    ProxyCheckerSend(project_id=1, trigger="daily", plan=[], started_at=now - timedelta(days=40))])
        db.commit()
        assert pc.drop_old_sends(db) == 1 and db.query(ProxyCheckerSend).count() == 2
