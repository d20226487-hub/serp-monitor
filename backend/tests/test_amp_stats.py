"""The AMP statistics (user, 2026-12-13): AMP domains followed until 2 or more
operators fail in three checks, and how long replaced ones stay in the SERPs.
No request leaves: the Proxy Checker is a stand-in that answers what a test
tells it to."""
import json
from datetime import date, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import amp_stats as st
from app import main, scheduler, trash
from app import proxy_checker as pc
from app.db import Base, get_db
from app.models import (
    AmpDomain, AmpDomainSeen, AmpEndpoint, AmpStatEvent, AmpStatTrack, DomainProxyCheckLog, Job, JobRun, Project,
    Result, ToolDelivery,
)

SITE = "site-one.example"
ON = datetime(2026, 12, 1, 10, 0)               # switched on: the first check is on the 2nd, 04:00
DAY = timedelta(days=1)


def day(n: int) -> datetime:
    """The n-th check's moment."""
    return datetime(2026, 12, 1 + n, 4, 0)


class Ticks:
    """The scheduler, as far as this needs it."""
    timezone = "UTC"

    def __init__(self):
        self.jobs = {}

    def add_job(self, func, *, id, trigger=None, args=(), **_kw):
        self.jobs[id] = (trigger, list(args))

    def remove_job(self, id):
        del self.jobs[id]

    def get_job(self, _id):
        return None

    def get_jobs(self):
        return []

    @property
    def retry(self):
        """(which try, in how many minutes), or None."""
        if "amp-stats-retry" not in self.jobs:
            return None
        trigger, args = self.jobs["amp-stats-retry"]
        left = trigger.run_date.replace(tzinfo=None) - datetime.utcnow()
        return args[0], round(left.total_seconds() / 60)


class Checker:
    """The Proxy Checker: how many operators fail for each AMP domain, one
    number per request about it (the last one goes on). None: no answer."""

    def __init__(self):
        self.script: dict[str, list] = {}
        self.asked: list[tuple[str, list[str]]] = []
        self.client = httpx.Client(transport=httpx.MockTransport(self.answer))

    def answer(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)["DailyCheck"]
        self.asked.append((body["geo"], body["domains"]))
        out = {}
        for d in body["domains"]:
            steps = self.script.get(d, [0])
            step = steps.pop(0) if len(steps) > 1 else steps[0]
            if step == "down":
                return httpx.Response(524, text="timeout")
            if step is not None:
                out[d] = {f"P{i}": "FAIL" if i < step else "PASS" for i in range(3)}
        return httpx.Response(200, json=out)


@pytest.fixture
def ticks(monkeypatch):
    t = Ticks()
    monkeypatch.setattr(scheduler, "get_scheduler", lambda: t)
    return t


@pytest.fixture
def db(monkeypatch, ticks):
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False)
    for module in (st, scheduler, trash, pc):
        monkeypatch.setattr(module, "SessionLocal", Session)
    monkeypatch.setattr(pc, "connection", lambda: {"url": "https://checker.invalid/", "token": "test-token"})
    monkeypatch.setattr(pc, "connection_status", lambda: {"connected": True})
    monkeypatch.setattr(pc, "timeout_minutes", lambda: 1)
    with Session() as session:
        yield session


@pytest.fixture
def checker(monkeypatch, db):
    return Checker()


def project(db, geos=("KZ",), chosen=None, name="Example") -> Project:
    p = Project(name=name, domains=[SITE], geos=list(geos))
    db.add(p)
    db.flush()
    db.add(AmpEndpoint(project_id=p.id, url="https://rotator.example/api/"))
    db.commit()
    st.choose_geos(db, p, geos if chosen is None else chosen, now=ON)
    return p


def named(db, p, amp, first, last=None, *, current=False, source="rotator"):
    db.add(AmpDomainSeen(project_id=p.id, domain=SITE, amp_domain=amp, first_seen=first, last_seen=last or first,
                         source=source))
    if current:
        db.query(AmpDomain).filter(AmpDomain.project_id == p.id).delete()
        e = db.query(AmpEndpoint).filter(AmpEndpoint.project_id == p.id).first()
        db.add(AmpDomain(endpoint_id=e.id, project_id=p.id, domain=SITE, amp_domain=amp, since=first,
                         fetched_at=last or first))
    db.commit()


def switch_on(db, **kw):
    return st.save_config(db, **{"enabled": True, "time": "04:00", "hours": 24, "periods": 10, "now": ON, **kw})


def check(checker, monkeypatch, n, attempt=1):
    """The n-th day's check, with the clock standing at it."""
    monkeypatch.setattr(st, "utcnow", lambda: day(n))
    st.run(attempt, now=day(n), client=checker.client)


@pytest.fixture
def one(db, checker, monkeypatch):
    """One AMP domain, named an hour before the first check; `go(n, …)` runs
    day n's and gives the track back."""
    p = project(db)
    switch_on(db)
    named(db, p, "amp-a.example", day(1) - timedelta(hours=1), current=True)

    def go(n, attempt=1):
        check(checker, monkeypatch, n, attempt)
        db.expire_all()
        return db.query(AmpStatTrack).filter(AmpStatTrack.amp_domain == "amp-a.example").one()
    go.project, go.script = p, lambda *steps: checker.script.update({"amp-a.example": list(steps)})
    return go


def kinds(db):
    return [(e.kind, e.outcome) for e in db.query(AmpStatEvent).order_by(AmpStatEvent.id)]


# --------------------------------------------------------------------------
# The three checks
# --------------------------------------------------------------------------

class TestTheSteps:
    def test_three_failed_checks_is_blocked_since_the_first_of_them(self, db, one, checker):
        one.script(0, 2, 2, 3)
        assert one(1).stage == "regular"
        t = one(2)                                # fails, is asked again at once, fails
        assert (t.status, t.stage, t.due, len(checker.asked)) == ("checking", "confirm", False, 3)
        t = one(3)
        assert (t.status, t.blocked_at, t.blocked_by, t.ended_at) == ("blocked", day(2), "checks", day(3))
        assert st.hours_to_block(t) == 25 and not st.at_first(t)
        assert kinds(db) == [("regular", "ok"), ("regular", "failed"), ("recheck", "failed"), ("confirm", "blocked")]
        one(4)
        assert len(checker.asked) == 4            # not asked about any more

    def test_one_operator_failing_is_not_a_fail(self, one):
        one.script(1)
        assert one(1).stage == "regular"

    def test_the_recheck_passing_is_a_false_alarm(self, db, one):
        one.script(2, 0)
        t = one(1)
        assert (t.status, t.stage, t.series_start, t.due) == ("checking", "regular", None, False)
        assert kinds(db) == [("regular", "failed"), ("recheck", "false_alarm")]

    def test_the_third_passing_pauses_it_until_the_user_decides(self, one, checker, db):
        one.script(2, 2, 0)
        one(1)
        assert one(2).status == "paused"
        asked = len(checker.asked)
        one(3)
        assert len(checker.asked) == asked
        assert st.alerts(db) == [{"id": one.project.id, "name": "Example", "paused": 1, "missed": 0}]

    def test_continue_is_one_more_third_check(self, db, one):
        """User: "Only check 3 is repeated, at the next period. If it fails,
        the AMP is blocked. If it passes, it's paused again"."""
        one.script(2, 2, 0, 0, 2)
        one(1)
        st.decide(db, one(2), "continue")
        t = one(3)
        assert t.status == "paused"
        st.decide(db, t, "continue")
        t = one(4)
        assert (t.status, t.blocked_at) == ("blocked", day(1))

    def test_marked_by_the_user_it_counts_from_the_first_failed_check(self, db, one):
        one.script(0, 2, 2, 0)
        one(1), one(2)
        t = one(3)
        st.decide(db, t, "block")
        assert (t.status, t.blocked_at, t.blocked_by) == ("blocked", day(2), "user")

    def test_dismissed_it_counts_nowhere_and_can_come_back(self, db, one, checker):
        one.script(2, 2, 0)
        one(1)
        t = one(2)
        st.decide(db, t, "dismiss")
        assert st.ban_speed([t])["by_domain"] == [] and st.alerts(db) == []
        st.decide(db, t, "restore")
        assert t.status == "paused"

    @pytest.mark.parametrize("action", ["continue", "block", "restore"])
    def test_an_action_that_does_not_fit_is_refused(self, db, one, action):
        with pytest.raises(st.NotNow):
            st.decide(db, one(1), action)

    def test_not_blocked_within_the_limit_it_is_not_checked_any_more(self, db, one, checker):
        switch_on(db, periods=2)
        one(1)
        t = one(2)
        assert (t.status, t.ended_at) == ("survived", day(2))
        one(3)
        assert len(checker.asked) == 2

    def test_failing_on_the_last_one_it_is_still_confirmed(self, db, one):
        switch_on(db, periods=2)
        one.script(0, 2, 2, 2)
        one(1)
        assert one(2).stage == "confirm"
        assert one(3).status == "blocked"

    def test_countries_are_apart(self, db, checker, monkeypatch):
        p = project(db, geos=("KZ", "KG"))
        switch_on(db)
        named(db, p, "amp-a.example", day(1), current=True)
        checker.answer_for = {"KZ": 3, "KG": 0}
        checker.client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={
            d: {f"P{i}": "FAIL" if i < checker.answer_for[json.loads(r.content)["DailyCheck"]["geo"]] else "PASS"
                for i in range(3)} for d in json.loads(r.content)["DailyCheck"]["domains"]})))
        check(checker, monkeypatch, 1)
        check(checker, monkeypatch, 2)
        db.expire_all()
        assert {t.geo: t.status for t in db.query(AmpStatTrack)} == {"KZ": "blocked", "KG": "checking"}


def test_only_pass_and_fail_are_verdicts():
    assert st.count({"A": "FAIL", "B": " fail ", "C": "PASS", "D": "TIMEOUT"}) == (2, 3)


# --------------------------------------------------------------------------
# No answer
# --------------------------------------------------------------------------

class TestNoAnswer:
    def test_asked_again_in_15_then_60_minutes_then_given_up_and_said(self, db, one, ticks):
        one.script("down")
        t = one(1)
        assert (t.due, t.periods, t.missed_at, ticks.retry) == (True, 0, None, (2, 15))
        one(1, attempt=2)
        assert ticks.retry == (3, 60)
        ticks.jobs.clear()
        t = one(1, attempt=3)
        assert (t.due, t.missed_at, ticks.retry) == (False, day(1), None) and "524" in t.last_error
        assert kinds(db) == [("missed", None)]
        assert st.alerts(db)[0]["missed"] == 1

    def test_the_next_periods_answer_clears_it(self, db, one):
        one.script("down", "down", "down", 0)
        one(1), one(1, 2), one(1, 3)
        t = one(2)
        assert (t.missed_at, t.last_error, t.periods) == (None, None, 1) and st.alerts(db) == []

    def test_only_what_was_not_answered_is_asked_again(self, db, checker, monkeypatch, one):
        named(db, one.project, "amp-b.example", day(1) - timedelta(minutes=5))
        checker.script["amp-b.example"] = [None, 0]
        one(1)
        checker.asked.clear()
        one(1, attempt=2)
        assert checker.asked == [("KZ", ["amp-b.example"])]

    def test_a_recheck_not_answered_is_made_by_the_retry(self, db, one, ticks):
        one.script(2, "down", 2)
        t = one(1)
        assert (t.stage, t.due, t.last_checked_at, ticks.retry) == ("recheck", True, day(1), (2, 15))
        t = one(1, attempt=2)
        assert (t.stage, t.due) == ("confirm", False)

    def test_a_proxy_checker_that_is_down_is_not_asked_about_everything(self, db, checker, monkeypatch, one):
        for i in range(30):
            named(db, one.project, f"amp-{i}.example", day(1) - timedelta(minutes=5))
            checker.script[f"amp-{i}.example"] = ["down"]
        one.script("down")
        one(1)
        assert len(checker.asked) == st.GIVE_UP_AFTER

    def test_not_connected_is_tried_again_and_said(self, db, one, monkeypatch, ticks, checker):
        monkeypatch.setattr(pc, "connection", lambda: {"url": "", "token": ""})
        t = one(1)
        assert t.due and "not connected" in t.last_error and ticks.retry == (2, 15) and not checker.asked


# --------------------------------------------------------------------------
# When, and which
# --------------------------------------------------------------------------

class TestWhen:
    def test_the_first_check_is_at_the_time_after_now(self):
        assert st.first_moment(ON, "04:00", 24) == day(1)
        assert st.first_moment(ON, "11:30", 168) == datetime(2026, 12, 1, 11, 30)

    def test_under_a_day_the_nearest_moment_in_step(self):
        assert st.first_moment(ON, "04:00", 12) == datetime(2026, 12, 1, 16, 0)

    def test_once_for_each_moment(self, db, one, checker):
        one(1), one(1)
        assert len(checker.asked) == 1

    def test_the_moments_stay_when_only_the_limit_changes(self, db):
        a = switch_on(db)
        b = switch_on(db, periods=20, now=ON + 3 * DAY)
        assert (b.anchor, b.enabled_at) == (a.anchor, a.enabled_at)

    @pytest.mark.parametrize("kw", [{"time": "25:00"}, {"hours": 2}, {"hours": 24 * 91}, {"periods": 0}])
    def test_out_of_range_is_refused(self, db, kw):
        with pytest.raises(ValueError):
            switch_on(db, **kw)

    def test_switched_off_nothing_is_asked(self, db, one, checker, ticks):
        st.upsert_schedule(switch_on(db))
        assert "amp-stats" in ticks.jobs
        st.upsert_schedule(switch_on(db, enabled=False))
        one.script(0)
        check_before = len(checker.asked)
        st.run(1, now=day(1), client=checker.client)
        assert len(checker.asked) == check_before and "amp-stats" not in ticks.jobs

    def test_a_check_missed_while_the_app_was_off_is_made_at_start(self, db, one, ticks, monkeypatch):
        monkeypatch.setattr(st, "utcnow", lambda: day(1) + timedelta(hours=2))
        st.resume()
        assert ticks.retry == (1, 1)

    def test_one_cut_short_goes_on_at_start(self, db, one, ticks, monkeypatch):
        one.script("down")
        one(1)
        ticks.jobs.clear()
        st.resume()
        assert ticks.retry == (2, 1)


class TestWhich:
    def amps(self, db):
        db.expire_all()
        return sorted((t.geo, t.amp_domain) for t in db.query(AmpStatTrack))

    def test_todays_and_those_named_after_it_was_switched_on(self, db, checker, monkeypatch):
        p = project(db)
        switch_on(db)
        named(db, p, "amp-old.example", ON - 5 * DAY)
        named(db, p, "amp-config.example", ON + timedelta(hours=1), source="config")
        named(db, p, "amp-between.example", ON + timedelta(hours=1))
        named(db, p, "amp-today.example", ON - DAY, day(1), current=True)
        check(checker, monkeypatch, 1)
        assert self.amps(db) == [("KZ", "amp-between.example"), ("KZ", "amp-today.example")]
        assert db.query(AmpStatTrack).filter_by(amp_domain="amp-today.example").one().amp_since == ON - DAY

    def test_a_geo_chosen_later_starts_with_what_is_named_then(self, db, checker, monkeypatch):
        p = project(db, geos=("KZ", "KG"), chosen=("KZ",))
        switch_on(db)
        named(db, p, "amp-a.example", day(1), current=True)
        check(checker, monkeypatch, 1)
        named(db, p, "amp-b.example", day(2), current=True)
        st.choose_geos(db, p, ["KZ", "KG"], now=day(2))
        check(checker, monkeypatch, 2)
        assert self.amps(db) == [("KG", "amp-b.example"), ("KZ", "amp-a.example"), ("KZ", "amp-b.example")]

    def test_no_geo_chosen_is_not_checked(self, db, checker, monkeypatch):
        p = project(db, chosen=())
        switch_on(db)
        named(db, p, "amp-a.example", day(1), current=True)
        check(checker, monkeypatch, 1)
        assert self.amps(db) == [] and checker.asked == []

    def test_a_geo_taken_off_is_not_checked_any_more(self, db, one, checker):
        one(1)
        st.choose_geos(db, one.project, [])
        one(2)
        assert len(checker.asked) == 1

    def test_a_project_in_the_trash_is_not_checked(self, db, one, checker):
        one(1)
        trash.move_to_trash(db, db.get(Project, one.project.id))
        one(2)
        assert len(checker.asked) == 1


# --------------------------------------------------------------------------
# Its sends are its own
# --------------------------------------------------------------------------

def test_they_are_not_in_blocks_nor_in_the_logs_of_sends(db, one):
    from app.routers.tools import _recent
    one.script(2)
    one(1)
    assert {d.trigger for d in db.query(ToolDelivery)} == {pc.STATS_TRIGGER}
    # An answer with other text before it is what reread_answers looks for.
    for d in db.query(ToolDelivery):
        d.response_raw = 'HTTP/1.1 200 OK\n\nWarning: x\n{"amp-a.example": {"P0": "FAIL"}}'
    db.commit()
    pc.reread_answers(db)
    assert db.query(DomainProxyCheckLog).count() == 0
    assert _recent(db) == [] and _recent(db, one.project.id) == []


def test_deleted_for_good_its_statistics_go_too(db, one):
    one(1)
    p = db.get(Project, one.project.id)
    trash.move_to_trash(db, p)
    trash.purge(db, p)
    assert db.query(AmpStatTrack).count() == db.query(AmpStatEvent).count() == 0


# --------------------------------------------------------------------------
# The numbers
# --------------------------------------------------------------------------

def track(site, hours=None, status="blocked", first=False):
    t0 = datetime(2026, 12, 1)
    at = t0 + timedelta(hours=hours) if hours is not None else None
    return AmpStatTrack(geo="KZ", main_domain=site, amp_domain="x", amp_since=t0, status=status, blocked_at=at,
                        first_checked_at=at if first else t0)


def test_how_soon_by_main_domain_without_the_ones_blocked_before_the_first_check():
    s = st.ban_speed([track("a", 10), track("a", 30), track("a", 1, first=True), track("b", 5),
                      track("b", status="survived"), track("c", status="checking"), track("c", 2, "dismissed")])
    assert (s["blocked"], s["avg_hours"], s["at_first"], s["survived"], s["checking"]) == (3, 15, 1, 1, 1)
    assert [(r["domain"], r["blocked"], r["avg_hours"]) for r in s["by_domain"]] == [("b", 1, 5), ("a", 2, 20), ("c", 0, None)]


def test_how_long_replaced_ones_stay_in_the_serps():
    d = lambda n: date(2026, 12, n)  # noqa: E731
    daily = [d(n) for n in range(1, 9)]
    got = st.kept(
        {"left.example": (SITE, d(1), d(1)), "still.example": (SITE, d(2), d(2)), "gone.example": (SITE, d(2), d(2)),
         "early.example": (SITE, d(9), d(9))},
        {("KZ", "left.example"): [d(1), d(3), d(5)], ("KZ", "still.example"): [d(8)], ("KZ", "gone.example"): [d(2)],
         ("KZ", "early.example"): [d(8)], ("KZ", "todays.example"): [d(8)]},
        {"KZ": daily})
    assert [(r["amp_domain"], r["days"], r["days_max"], r["still"]) for r in got["rows"]] == [
        ("still.example", 6, None, True), ("left.example", 4, 4, False)]
    assert (got["avg_days"], got["avg_days_max"], got["left"], got["exact"], got["still"], got["gone"],
            got["gone_unsure"], got["unseen"]) == (4, 4, 1, 1, 1, 1, 0, 0)


def test_days_without_an_upload_make_a_range_not_a_guess():
    """Uploads Mon-Fri only (user: "We do not upload on weekends")."""
    d = lambda n: date(2026, 12, n)  # noqa: E731
    weekdays = [d(n) for n in (7, 8, 9, 10, 11, 14, 15, 16)]          # 12-13 is a weekend
    got = st.kept(
        {
            # Seen on Friday the 11th, not on Monday the 14th: left on the 12th, 13th or 14th.
            "fri.example": (SITE, d(8), d(9)),
            # Replaced over the weekend, not on Monday: maybe it never stayed, maybe two days.
            "wknd.example": (SITE, d(10), d(12)),
            # Replaced on Monday, gone from Tuesday's upload: gone at once, for sure.
            "mon.example": (SITE, d(11), d(14)),
            # AMP only on Saturday and Sunday: no upload ever had a chance to show it.
            "unseen.example": (SITE, d(12), d(13)),
            # Named before the first upload: not a gap, just before the history.
            "before.example": (SITE, d(1), d(2)),
        },
        {("KZ", "fri.example"): [d(9), d(10), d(11)], ("KZ", "wknd.example"): [d(11)], ("KZ", "mon.example"): [d(14)]},
        {"KZ": weekdays})
    (row,) = got["rows"]
    assert (row["amp_domain"], row["days"], row["days_max"], row["next_upload"]) == ("fri.example", 2, 4, d(14))
    assert (got["avg_days"], got["avg_days_max"], got["exact"], got["max_days"], got["max_days_max"]) == (2, 4, 0, 2, 4)
    assert (got["gone"], got["gone_unsure"], got["gone_max"]) == (2, 1, 1)
    assert got["unseen"] == 1


def test_only_uploaded_google_serps_count(db):
    p = project(db)
    named(db, p, "amp-a.example", datetime(2026, 12, 1, 4))
    job = Job(name="csv", project_id=p.id, keywords=["q"])
    db.add(job)
    db.flush()

    def serp(day_, host, *, uploaded=True, engine="google"):
        at = datetime(2026, 12, day_)
        r = JobRun(job_id=job.id, status="done", started_at=at, uploaded_at=at if uploaded else None)
        db.add(r)
        db.flush()
        db.add(Result(run_id=r.id, keyword="q", engine=engine, device="mobile", country_code="kz", position=1,
                      url=f"https://{host}/", domain=host))
        db.commit()
    serp(3, "www.amp-a.example")
    serp(5, "other.example")
    serp(6, "amp-a.example", uploaded=False)
    serp(7, "amp-a.example", engine="yandex")
    got = st.kept_in_serps(db, p)
    # Uploads on the 3rd and the 5th: it left on the 4th or the 5th.
    assert [(r["geo"], r["amp_domain"], r["days"], r["days_max"], r["still"]) for r in got["rows"]] == [
        ("KZ", "amp-a.example", 2, 3, False)]
    assert got["newest_upload"] == date(2026, 12, 5) and st.kept_in_serps(db, p, "KG")["rows"] == []


# --------------------------------------------------------------------------
# The pages
# --------------------------------------------------------------------------

@pytest.fixture
def client(db):
    main.app.dependency_overrides[get_db] = lambda: db
    yield TestClient(main.app)                   # no `with`: the app is not started
    main.app.dependency_overrides.clear()


def test_off_the_tab_says_only_so(client, db):
    p = project(db)
    got = client.get(f"/projects/{p.id}/amp-stats").json()
    assert got["enabled"] is False and "tracks" not in got


def test_the_tab_the_history_and_a_decision(client, db, one):
    one.script(2, 2, 0)
    one(1)
    t = one(2)
    pid = one.project.id
    got = client.get(f"/projects/{pid}/amp-stats?geo=kz").json()
    assert got["counts"]["paused"] == 1 and got["tracks"][0]["amp_domain"] == "amp-a.example"
    assert client.get("/amp-stats/alerts").json()["open"] == 1
    h = client.get(f"/projects/{pid}/amp-stats/history", params={"domain": "AMP-a.example"}).json()
    assert [e["kind"] for e in h["tracks"][0]["events"]] == ["confirm", "recheck", "regular"]
    assert h["tracks"][0]["events"][0]["statuses"] == {"P0": "PASS", "P1": "PASS", "P2": "PASS"}
    assert client.get(f"/projects/{pid}/amp-stats/history", params={"domain": "no.example"}).status_code == 404
    assert client.post(f"/projects/{pid}/amp-stats/{t.id}", json={"action": "nope"}).status_code == 400
    assert client.post(f"/projects/{pid}/amp-stats/{t.id}", json={"action": "block"}).status_code == 200
    assert client.post(f"/projects/{pid}/amp-stats/{t.id}", json={"action": "block"}).status_code == 409
    assert client.post(f"/projects/{pid + 1}/amp-stats/{t.id}", json={"action": "dismiss"}).status_code == 404


def test_the_setting_and_the_geos(client, db, ticks):
    p = project(db, geos=("KZ", "KG"), chosen=())
    body = {"enabled": True, "time": "05:30", "hours": 12, "periods": 10}
    got = client.put("/settings/tools/amp-stats", json=body).json()
    assert got["enabled"] and got["hours"] == 12 and "amp-stats" in ticks.jobs
    assert client.put("/settings/tools/amp-stats", json={**body, "hours": 1}).status_code == 400
    assert client.put(f"/projects/{p.id}/amp-stats/geos", json={"geos": ["kg"]}).json()["geos"] == ["KG"]
    assert client.put(f"/projects/{p.id}/amp-stats/geos", json={"geos": ["US"]}).status_code == 400
    # Which projects, from the settings: the named ones only, all or nothing.
    p.name = "First"
    db.commit()
    other = project(db, geos=("KZ",), chosen=("KZ",))
    of = lambda got: {o["id"]: o["geos"] for o in got["projects"]}  # noqa: E731
    got = client.put("/settings/tools/amp-stats", json={**body, "projects": {p.id: ["KZ", "KG"]}}).json()
    assert of(got) == {p.id: ["KZ", "KG"], other.id: ["KZ"]}
    assert {o["id"]: o["project_geos"] for o in got["projects"]} == {p.id: ["KZ", "KG"], other.id: ["KZ"]}
    wrong = {**body, "hours": 24, "projects": {other.id: [], p.id: ["US"]}}
    assert client.put("/settings/tools/amp-stats", json=wrong).status_code == 400
    got = client.get("/settings/tools/amp-stats").json()
    assert got["hours"] == 12 and of(got)[other.id] == ["KZ"]
    assert of(client.put("/settings/tools/amp-stats", json={**body, "projects": {other.id: []}}).json())[other.id] == []
