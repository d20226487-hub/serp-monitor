"""The scheduled check of today's AMP domains (user, 2026-12-16: "Can we
schedule Today's AMPs checks separately? … but the check with SERPs should
overwrite this scheduled check if it happens later"). Nothing is sent:
send_one is stubbed."""
from datetime import datetime

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import proxy_checker as pc
from app.db import Base
from app.models import DomainProxyCheckLog, Project, ToolDelivery
from app.routers import amp_rotator as router

AMP = {"site-one.example": ["amp-one.example"], "site-two.example": ["amp-two.example", "amp-one.example"]}


@pytest.fixture
def Session(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'serp.db'}")
    Base.metadata.create_all(engine)
    maker = sessionmaker(bind=engine)
    monkeypatch.setattr(pc, "SessionLocal", maker)
    monkeypatch.setattr(pc, "connection", lambda: {"url": "https://checker.invalid/api", "token": "t" * 12})
    monkeypatch.setattr(pc, "timeout_minutes", lambda: 5)
    monkeypatch.setattr(pc, "per_request", lambda: 3)
    monkeypatch.setattr(pc, "amp_of", lambda db, pid: AMP)
    return maker


@pytest.fixture
def sent(monkeypatch):
    out = []

    def send_one(url, token, geo, domains, client=None, *, who=None, urgent=False, **kw):
        out.append((geo, list(domains)))
        return pc.Sent(True, 200, "", {"method": "POST", "url": url}, "",
                       {d: {f"{geo} - Provider A": "PASS"} for d in domains})
    monkeypatch.setattr(pc, "send_one", send_one)
    return out


def project_id(Session, enabled=True) -> int:
    with Session() as db:
        p = Project(name="Example", domains=["site-one.example", "site-two.example"], geos=["KG", "KZ"],
                    amp_check_enabled=enabled, amp_check_time="12:00")
        db.add(p)
        db.commit()
        return p.id


def test_todays_amp_domains_once_each_in_every_send_geo(Session, sent):
    pc.amp_today_check(project_id(Session))
    assert sent == [("KG", ["amp-one.example", "amp-two.example"]), ("KZ", ["amp-one.example", "amp-two.example"])]
    with Session() as db:
        assert {d.trigger for d in db.query(ToolDelivery)} == {pc.AMP_TRIGGER}
        # Recorded as the project's answers: what the AMP card and Blocks read.
        assert db.query(DomainProxyCheckLog).count() == 4


def test_nothing_when_turned_off_or_no_amp_domains(Session, sent, monkeypatch):
    pc.amp_today_check(project_id(Session, enabled=False))
    monkeypatch.setattr(pc, "amp_of", lambda db, pid: {})
    with Session() as db:
        db.get(Project, 1).amp_check_enabled = True
        db.commit()
    pc.amp_today_check(1)
    assert sent == []


def test_the_newest_answer_is_shown_whichever_send_it_came_with(Session):
    pid = project_id(Session)
    with Session() as db:
        def answer(trigger, hour, status):
            d = ToolDelivery(tool=pc.TOOL, project_id=pid, trigger=trigger, geo="KG", domains=["amp-one.example"],
                             ok=True, sent_at=datetime(2026, 12, 16, hour))
            db.add(d)
            db.flush()
            db.add(DomainProxyCheckLog(project_id=pid, geo="KG", domain="amp-one.example", delivery_id=d.id,
                                       statuses={"KG - A": status}, checked_at=datetime(2026, 12, 16, hour),
                                       main_domain="site-one.example"))
        answer(pc.AMP_TRIGGER, 7, "PASS")
        answer("after_run", 9, "FAIL")           # a SERP check after it: takes its place
        answer("daily", 5, "PASS")               # one before it: does not
        db.commit()
        out = router.project_amp_checks(pid, "2026-12-15T19:00:00", "2026-12-16T19:00:00", db)
        one = out["checks"]["amp-one.example"]["KG"]["google"]
        assert (one["kind"], one["via"]) == ("not_pass", "after_run")
        early = router.project_amp_checks(pid, "2026-12-15T19:00:00", "2026-12-16T08:00:00", db)
        assert early["checks"]["amp-one.example"]["KG"]["google"]["via"] == pc.AMP_TRIGGER


def test_turning_it_on_needs_a_time_and_schedules_it(Session, monkeypatch):
    scheduled = []
    monkeypatch.setattr(router, "upsert_amp_check_schedule", lambda p: scheduled.append((p.amp_check_enabled, p.amp_check_time)))
    monkeypatch.setattr(router, "amp_check_next_run", lambda pid: None)
    monkeypatch.setattr(pc, "connection_status", lambda: {"connected": True})
    with Session() as db:
        p = Project(name="Other", domains=["site-one.example"], geos=["KG"])
        db.add(p)
        db.commit()
        with pytest.raises(HTTPException):
            router.update_amp_check_schedule(p.id, router.AmpCheckIn(enabled=True), db)
        with pytest.raises(HTTPException):
            router.update_amp_check_schedule(p.id, router.AmpCheckIn(enabled=True, time="25:00"), db)
        out = router.update_amp_check_schedule(p.id, router.AmpCheckIn(enabled=True, time="12:30"), db)
        assert (out["enabled"], out["time"], out["geos"], out["domains"]) == (True, "12:30", ["KG"], 2)
        # Off keeps the time, for turning it on again.
        out = router.update_amp_check_schedule(p.id, router.AmpCheckIn(enabled=False), db)
        assert (out["enabled"], out["time"]) == (False, "12:30")
    assert scheduled == [(True, "12:30"), (False, "12:30")]
