"""The user agent the Proxy Checker opens the domains with, per search engine
(user, 2026-12-17, once its API took one: "let us specify user agents per
search engines … The Google by default will use what we have now, but Yandex
will have this value by default: YandexBot", and "send the same domain
separately for Yandex and Google"). Nothing is sent: send_one is stubbed or
the transport is a mock."""
import json
from datetime import datetime

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import amp_stats
from app import proxy_checker as pc
from app.db import Base
from app.models import DomainProxyCheckLog, Project, ProxyCheckerSend, ToolDelivery
from app.routers import tools


@pytest.fixture
def Session(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'serp.db'}")
    Base.metadata.create_all(engine)
    maker = sessionmaker(bind=engine)
    monkeypatch.setattr(pc, "SessionLocal", maker)
    monkeypatch.setattr(pc, "connection", lambda: {"url": "https://checker.invalid/api", "token": "t" * 12})
    monkeypatch.setattr(pc, "timeout_minutes", lambda: 5)
    monkeypatch.setattr(pc, "per_request", lambda: 3)
    return maker


@pytest.fixture
def sent(monkeypatch):
    """What went out: (geo, domains, user agent); every domain passes."""
    out = []

    def send_one(url, token, geo, domains, client=None, *, who=None, urgent=False, user_agent=None, **kw):
        out.append((geo, list(domains), user_agent))
        return pc.Sent(True, 200, "", {"method": "POST", "url": url}, "",
                       {d: {f"{geo} - Provider A": "PASS"} for d in domains})
    monkeypatch.setattr(pc, "send_one", send_one)
    return out


def project(Session, **kw) -> int:
    with Session() as db:
        p = Project(name=f"Example {db.query(Project).count() + 1}", domains=["site-one.example"],
                    geos=["KZ"], **kw)
        db.add(p)
        db.commit()
        return p.id


def test_the_field_goes_between_geo_and_domains_and_only_when_set():
    assert pc.request_body("KZ", ["site-one.example"], "YandexBot") == (
        '{"DailyCheck":{"geo":"KZ","user_agent":"YandexBot","domains":["site-one.example"]}}')
    # None or empty: as before the choice — the Proxy Checker's own.
    for none in (None, ""):
        assert pc.build_payload("KZ", ["site-one.example"], none) == {
            "DailyCheck": {"geo": "KZ", "domains": ["site-one.example"]}}


def test_defaults_then_what_the_user_set(Session):
    assert pc.user_agents() == {"google": "", "yandex": "YandexBot"}
    pc.set_user_agents({"google": "  Mozilla/5.0   (Test)  ", "yandex": ""})
    # Spaces tidied; emptied stays empty — not back to the default.
    assert pc.user_agents() == {"google": "Mozilla/5.0 (Test)", "yandex": ""}
    assert (pc.agent_for("google"), pc.agent_for("yandex"), pc.agent_for("bing")) == ("Mozilla/5.0 (Test)", None,
                                                                                       "Mozilla/5.0 (Test)")
    pc.set_user_agents({"yandex": None})
    assert pc.user_agents()["yandex"] == "YandexBot"


def test_each_engine_with_its_own_and_each_answer_kept_apart(Session, sent):
    pid = project(Session)
    with Session() as db:
        pc.deliver_engines(db, db.get(Project, pid), {"google": {"KZ": ["site-one.example"]},
                                                     "yandex": {"KZ": ["site-one.example"]}}, trigger="daily")
    assert sent == [("KZ", ["site-one.example"], None), ("KZ", ["site-one.example"], "YandexBot")]
    with Session() as db:
        assert [d.engine for d in db.query(ToolDelivery).order_by(ToolDelivery.id)] == ["google", "yandex"]
        assert sorted(c.engine for c in db.query(DomainProxyCheckLog)) == ["google", "yandex"]
        (plan,) = db.query(ProxyCheckerSend).all()
        assert [p[2] for p in plan.plan] == ["google", "yandex"]


def test_a_plan_saved_before_the_choice_goes_on_with_googles(Session, sent):
    pid = project(Session)
    with Session() as db:
        db.add(ProxyCheckerSend(project_id=pid, trigger="after_run", plan=[["KZ", ["site-one.example"]]],
                                started_at=pc._now()))
        db.commit()
        send_id = db.query(ProxyCheckerSend.id).scalar()
    pc.continue_send(send_id)
    assert sent == [("KZ", ["site-one.example"], None)]


def test_what_each_engines_serps_showed_goes_with_its_user_agent(Session, monkeypatch):
    pid = project(Session)
    rows = [("KZ", "site-one.example", None, False, "google"), ("KZ", "site-one.example", None, False, "yandex"),
            ("KZ", "site-two.example", None, False, "yandex"), ("KZ", "site-one.example", None, False, "bing")]
    monkeypatch.setattr(pc, "amp_hosts", lambda db, project: {})
    monkeypatch.setattr(pc, "amp_of", lambda db, pid: {"site-one.example": ["amp-one.example"],
                                                       "site-two.example": ["amp-two.example"]})

    class Q:
        def __getattr__(self, _name):
            return lambda *a, **k: self

        def all(self):
            return rows
    with Session() as db:
        p = db.get(Project, pid)
        p.domains = ["site-one.example", "site-two.example"]
        monkeypatch.setattr(db, "query", lambda *a: Q())
        got = pc.to_send_engines(db, p)
    # Both engines show site-one: once with each. The AMP domain of the day
    # rides only with what Google showed; an engine without a user agent of
    # its own is counted with Google's.
    assert got == {"google": {"KZ": ["site-one.example", "amp-one.example"]},
                   "yandex": {"KZ": ["site-one.example", "site-two.example"]}}


def test_check_now_and_the_amp_check_take_the_one_chosen(Session, sent, monkeypatch):
    monkeypatch.setattr(pc, "amp_of", lambda db, pid: {"site-one.example": ["amp-one.example"]})
    pid = project(Session, amp_check_enabled=True, amp_check_time="10:00", amp_check_engine="yandex")
    pc.amp_today_check(pid)
    pc.direct_check(pid, domains=None, geos=None)                    # Google's by default
    pc.direct_check(pid, domains=None, geos=None, engine="yandex")
    assert [ua for _, _, ua in sent] == ["YandexBot", None, "YandexBot"]


def test_the_settings_take_and_refuse(Session, monkeypatch):
    with Session() as db:
        monkeypatch.setattr(tools, "get_proxy_checker", lambda db: {"user_agents": pc.user_agents()})
        got = tools.update_proxy_checker(tools.ProxyCheckerConnectionIn(user_agents={"yandex": "Custom/1.0"}), db)
        assert got["user_agents"] == {"google": "", "yandex": "Custom/1.0"}
        for bad in ({"bing": "x"}, {"google": "x" * (pc.UA_MAX + 1)}):
            with pytest.raises(HTTPException):
                tools.update_proxy_checker(tools.ProxyCheckerConnectionIn(user_agents=bad), db)


def test_amp_statistics_keep_their_choice(Session):
    with Session() as db:
        now = datetime(2026, 12, 17, 9, 0)
        assert amp_stats.save_config(db, enabled=False, time="10:00", hours=24, periods=5, now=now).engine == "google"
        assert amp_stats.save_config(db, enabled=False, time="10:00", hours=24, periods=5, engine="yandex",
                                     now=now).engine == "yandex"
        # Omitted: unchanged.
        assert amp_stats.config(db).engine == "yandex"
        assert amp_stats.save_config(db, enabled=False, time="10:00", hours=24, periods=5, now=now).engine == "yandex"
        with pytest.raises(ValueError):
            amp_stats.save_config(db, enabled=False, time="10:00", hours=24, periods=5, engine="bing", now=now)
