"""The demo is one story, written in one go (app/demo_seed.py) — user,
2026-11-29: "why is your demo so messy?". These hold it to that: its tables
agree with each other, it sends nothing, it touches nothing else, and the
Overview shows what the story says."""
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import demo_seed
from app.visibility import DEFAULT_WEIGHTS
from app.db import Base
from app.models import (
    AmpDomain, AmpDomainSeen, AmpEndpoint, DomainProxyCheckLog, Job, JobRun, Project, Result, ToolDelivery,
)
from app.routers import project_positions as pp
from app.routers import tools

NOW = datetime(2026, 11, 29, 9, 0)          # a Sunday, mid-morning UTC


@pytest.fixture
def db(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    monkeypatch.setattr(pp, "get_visibility_weights", lambda: DEFAULT_WEIGHTS)
    with sessionmaker(bind=engine)() as session:
        yield session


def counts(db):
    return {m.__name__: db.query(m).count()
            for m in (Project, Job, JobRun, Result, AmpEndpoint, AmpDomain, AmpDomainSeen, ToolDelivery,
                      DomainProxyCheckLog)}


def test_run_twice_it_is_the_same_demo_and_nothing_else_is_touched(db):
    other = Project(name="Someone's real project", domains=["real.example.com"])
    db.add(other)
    db.commit()
    first = demo_seed.seed(db, NOW)
    once = counts(db)
    again = demo_seed.seed(db, NOW)
    assert again.id == first.id and counts(db) == once
    assert db.get(Project, other.id).domains == ["real.example.com"]


def test_it_refuses_a_project_of_that_name_with_real_domains(db):
    db.add(Project(name=demo_seed.NAME, domains=["real.example.com"]))
    db.commit()
    with pytest.raises(SystemExit):
        demo_seed.seed(db, NOW)


def test_its_own_switches_stay_off(db):
    p = demo_seed.seed(db, NOW)
    assert (p.proxy_checker_mode, p.proxy_checker_geos, p.direct_check_enabled) == ("off", [], False)
    job = db.query(Job).filter(Job.project_id == p.id).one()
    assert (job.schedule_enabled, job.provider) == (False, "csv")
    assert db.query(AmpEndpoint).filter(AmpEndpoint.project_id == p.id).one().url.endswith(".invalid/api/")


def test_the_amp_card_and_the_amp_history_agree(db):
    # The mess that started this: "active since" one day, the history another.
    p = demo_seed.seed(db, NOW)
    history = {(s.domain, s.amp_domain): s for s in db.query(AmpDomainSeen).filter(AmpDomainSeen.project_id == p.id)}
    today = db.query(AmpDomain).filter(AmpDomain.project_id == p.id).all()
    assert len(today) == 3
    for a in today:
        assert a.since == history[(a.domain, a.amp_domain)].first_seen
        assert a.fetched_at == history[(a.domain, a.amp_domain)].last_seen
    # site-two was not switched today; the others were.
    names = {a.domain: a.amp_domain for a in today}
    assert names == {demo_seed.ONE: "amp-one-sun.example", demo_seed.TWO: "amp-two-sat.example",
                     demo_seed.THREE: "amp-three-sun.example"}


def test_every_answer_belongs_to_a_send_of_the_demo(db):
    p = demo_seed.seed(db, NOW)
    sends = {d.id: d for d in db.query(ToolDelivery).filter(ToolDelivery.project_id == p.id)}
    for log in db.query(DomainProxyCheckLog).filter(DomainProxyCheckLog.project_id == p.id):
        send = sends[log.delivery_id]
        assert log.domain in send.domains and log.geo == send.geo


def test_the_overview_today_tells_the_story(db):
    p = demo_seed.seed(db, NOW)
    got = tools.project_blocks_failing(
        p.id, (NOW - timedelta(hours=5)).isoformat(), (NOW + timedelta(hours=1)).isoformat(), db)
    main = {(r["geo"], r["domain"]): r for r in got["rows"]}
    assert {key: r["engines"] for key, r in main.items()} == {
        ("KZ", demo_seed.ONE): ["google", "yandex"],      # in both engines
        ("KG", demo_seed.TWO): ["google"],
        ("KZ", demo_seed.TWO): ["yandex"],                # Yandex only
        ("KG", demo_seed.THREE): [],                      # dropped out of Google KG today
        ("KZ", demo_seed.THREE): [],                      # checked without a SERP
    }
    assert main[("KG", demo_seed.THREE)]["direct"] is False
    assert main[("KZ", demo_seed.THREE)]["direct"] is True
    # Today's AMP domains only: yesterday's one of site-one failed too, and is not here.
    assert {(r["geo"], r["domain"]) for r in got["amp_rows"]} == {
        ("KZ", "amp-one-sun.example"), ("KG", "amp-two-sat.example")}


def test_google_still_shows_yesterdays_amp_domain_older_than_the_check(db):
    p = demo_seed.seed(db, NOW)
    data = pp.project_positions(p.id, None, None, db)
    kz = next(s for s in data["serps"] if (s["engine"], s["country_code"]) == ("google", "kz"))
    row = next(r for r in kz["rows"] if r["keyword"] == "brand casino")
    old = next(h for h in row["hits"] if h["domain"] == "amp-one-sat.example")
    assert old["position"] == 7 and old["amp_period"]["to"] is not None
    assert old["amp_period"]["to"] < row["checked_at"]
