"""The demo is one story, written in one go (app/demo_seed.py) — user,
2026-11-29: "why is your demo so messy?". These hold it to that: its tables
agree with each other, it sends nothing, it touches nothing else, and the
Overview shows what the story says."""
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import amp_stats, demo_seed, group_checks
from app.visibility import DEFAULT_WEIGHTS
from app.db import Base
from app.models import (
    AmpDomain, AmpDomainSeen, AmpEndpoint, AmpStatEvent, AmpStatTrack, CheckGroup, CheckGroupRun, DomainProxyCheckLog, Job, JobRun,
    Project, Result, ToolDelivery,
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
    # A row per (country, domain, user agent): one both engines show was
    # checked once with each, and each answer is a row of its own.
    main = {(r["geo"], r["domain"], r["ua"]): r for r in got["rows"]}
    assert {key: r["engines"] for key, r in main.items()} == {
        ("KZ", demo_seed.ONE, "google"): ["google"],      # in both engines
        ("KZ", demo_seed.ONE, "yandex"): ["yandex"],
        ("KG", demo_seed.TWO, "google"): ["google"],
        ("KZ", demo_seed.TWO, "yandex"): ["yandex"],      # Yandex only
        ("KG", demo_seed.THREE, "google"): [],            # dropped out of Google KG today
        ("KZ", demo_seed.THREE, "google"): [],            # checked without a SERP
    }
    assert main[("KG", demo_seed.THREE, "google")]["direct"] is False
    assert main[("KZ", demo_seed.THREE, "google")]["direct"] is True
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


def test_its_stats_have_something_of_each_kind(db):
    p = demo_seed.seed(db, NOW)
    tracks = db.query(AmpStatTrack).filter(AmpStatTrack.project_id == p.id).all()
    assert {t.status for t in tracks} == set(amp_stats.STATUSES)
    assert {t.blocked_by for t in tracks} == {None, "checks", "user"}
    assert any(amp_stats.at_first(t) for t in tracks)
    assert sum(t.missed_at is not None for t in tracks) == 1
    assert sum(t.status == "paused" for t in tracks) == 2
    assert any(t.stage == "confirm" and t.status == "checking" for t in tracks)
    assert all(t.last_failed <= t.last_total for t in tracks)
    assert db.query(AmpStatEvent).filter(AmpStatEvent.at > NOW).count() == 0
    speed, kept = amp_stats.ban_speed(tracks), amp_stats.kept_in_serps(db, p)
    assert len(speed["by_domain"]) == 3 and all(r["avg_hours"] for r in speed["by_domain"])
    assert (kept["left"], kept["still"], kept["max_days"]) == (10, 3, 9) and kept["gone"] > 0


def test_its_amp_domains_are_never_sent(db, monkeypatch):
    """Both GEOs are chosen, so the Stats tab looks like one in use — and a
    period's check still asks nothing about it."""
    p = demo_seed.seed(db, NOW)
    assert list(amp_stats.chosen_geos(db, p)) == demo_seed.GEOS and amp_stats.made_up(db, p)
    amp_stats.save_config(db, enabled=True, time="10:00", hours=24, periods=10, now=NOW)
    monkeypatch.setattr(amp_stats, "SessionLocal", sessionmaker(bind=db.get_bind()))
    monkeypatch.setattr(amp_stats, "_ask", lambda *a, **k: pytest.fail("the demo was sent"))
    before, checks = db.query(AmpStatTrack).count(), db.query(CheckGroupRun).count()
    monkeypatch.setattr(group_checks, "SessionLocal", sessionmaker(bind=db.get_bind()))
    amp_stats.run(now=NOW + timedelta(hours=1))
    db.expire_all()
    assert amp_stats._read(db, amp_stats.KEY_STATE).get("moment")       # it did run
    for (group,) in db.query(CheckGroup.id).all():
        group_checks.run(group, NOW + timedelta(days=30))
    assert db.query(CheckGroupRun).count() == checks                    # nor the scheduled checks
    assert amp_stats._due(db).count() == 0 and db.query(AmpStatTrack).count() == before


def test_its_scheduled_checks_show_each_case(db):
    p = demo_seed.seed(db, NOW)
    daily, weekly, spare = db.query(CheckGroup).filter(CheckGroup.project_id == p.id).order_by(CheckGroup.id)
    sources = {d: (a["source"], a.get("problem", {}).get("status")) for d, a in group_checks.amps_of(daily).items()}
    assert list(sources.values()) == [("rotator", None), ("rotator", None), ("failed", 403), ("manual", 500), ("none", None)]
    last = {g.id: group_checks.result(db, db.query(CheckGroupRun).filter_by(group_id=g.id)
                                      .order_by(CheckGroupRun.id.desc()).first()) for g in (daily, weekly, spare)}
    found = last[daily.id]
    assert [(u["domain"], u["problem"]["status"]) for u in found["amp_unknown"]] == [("partner-one.example", 403)]
    assert found["rows"] and found["amp_rows"] and {r["money"] for r in found["rows"]} == {True, False}
    assert last[weekly.id]["rows"] == [] and last[weekly.id]["checked"] == 2
    assert spare.paused and last[spare.id]["checked"] == 0
    refused = db.query(CheckGroupRun).filter_by(group_id=spare.id, stopped="refused").one()
    assert (refused.done, refused.requests) == (3, 6)
