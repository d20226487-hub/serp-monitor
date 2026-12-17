"""Scheduled checks (user, 2026-12-13): groups of domains checked for blocks
on a timer. No request leaves: the sites and the Proxy Checker are stand-ins."""
import json
from datetime import datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import amphtml, main, scheduler, trash
from app import group_checks as gc
from app import proxy_checker as pc
from app.db import Base, get_db
from app.models import (
    AmpDomain, AmpEndpoint, CheckGroup, CheckGroupAnswer, CheckGroupRun, DomainProxyCheckLog, Project, ToolDelivery,
)

FIRST = datetime(2026, 12, 1, 9, 0)
ONE, TWO, OTHER = "site-one.example", "site-two.example", "not-the-projects.example"


class Ticks:
    timezone = "UTC"

    def __init__(self):
        self.jobs = {}

    def add_job(self, func, *, id, trigger=None, args=(), **_kw):
        self.jobs[id] = trigger

    def remove_job(self, id):
        del self.jobs[id]

    def get_job(self, _id):
        return None

    def get_jobs(self):
        return [type("J", (), {"id": i}) for i in self.jobs]


@pytest.fixture
def ticks(monkeypatch):
    t = Ticks()
    monkeypatch.setattr(scheduler, "get_scheduler", lambda: t)
    return t


@pytest.fixture
def db(monkeypatch, ticks):
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    for module in (gc, scheduler, trash, pc):
        monkeypatch.setattr(module, "SessionLocal", Session)
    monkeypatch.setattr(pc, "connection", lambda: {"url": "https://checker.example/", "token": "test-token"})
    monkeypatch.setattr(pc, "timeout_minutes", lambda: 1)
    monkeypatch.setattr(amphtml, "look_all", lambda ds: {d: {"source": "none", "hosts": []} for d in ds})
    monkeypatch.setattr(gc, "_wait", lambda _s: None)
    with Session() as session:
        yield session
    assert not gc._ASKED and not gc._CATCHING and not gc._QUEUED and gc._RETRYING == [False, False]


@pytest.fixture
def project(db):
    p = Project(name="P", domains=[ONE, TWO], geos=["KZ", "KG"])
    db.add(p)
    db.commit()
    return p


@pytest.fixture
def client(db):
    main.app.dependency_overrides[get_db] = lambda: db
    yield TestClient(main.app)
    main.app.dependency_overrides.clear()


def group(db, project, **kw):
    g = CheckGroup(**{"project_id": project.id, "name": "G", "geos": ["KZ"], "hours": 24, "since": FIRST,
                      "paused": False, "armed_at": FIRST - timedelta(days=1),
                      "domains": [{"domain": d, "money": False, "amp": None} for d in (ONE, OTHER)], **kw})
    db.add(g)
    db.commit()
    return g


class Checker:
    """A Proxy Checker: the domains in `failing` fail at operator B."""

    def __init__(self, failing=(), status=200):
        self.failing, self.status, self.asked = set(failing), status, []

    def __call__(self, request):
        body = json.loads(request.content)["DailyCheck"]
        self.asked.append((body["geo"], body["domains"]))
        if self.status != 200:
            return httpx.Response(self.status, text="Forbidden")
        return httpx.Response(200, json={
            d: {f"{body['geo']} - A": "PASS", f"{body['geo']} - B": "FAIL" if d in self.failing else "PASS"}
            for d in body["domains"]})

    @property
    def client(self):
        return httpx.Client(transport=httpx.MockTransport(self))


def only_run(db):
    db.expire_all()
    return db.query(CheckGroupRun).one()


class TestWhen:
    def test_each_moment_once(self, db, project):
        g, c = group(db, project), Checker()
        gc.run(g.id, FIRST - timedelta(hours=1), c.client)
        assert c.asked == []
        for at in (FIRST, FIRST + timedelta(minutes=5), FIRST + timedelta(hours=23)):
            gc.run(g.id, at, c.client)
        assert len(c.asked) == 1
        gc.run(g.id, FIRST + timedelta(days=1), c.client)
        assert len(c.asked) == 2

    def test_a_moment_from_before_it_was_saved_or_resumed_is_not_checked(self, db, project):
        g, c = group(db, project, armed_at=FIRST + timedelta(hours=2)), Checker()
        gc.run(g.id, FIRST + timedelta(hours=3), c.client)
        assert c.asked == []

    def test_paused_in_the_trash_or_made_up_nothing_is_sent(self, db, project):
        c = Checker()
        gc.run(group(db, project, paused=True).id, FIRST, c.client)
        g = group(db, project)
        db.add(AmpEndpoint(project_id=project.id, url="https://demo.invalid/api/"))
        db.commit()
        gc.run(g.id, FIRST, c.client)
        db.query(AmpEndpoint).delete()
        project.deleted_at = FIRST
        db.commit()
        gc.run(g.id, FIRST, c.client)
        assert c.asked == [] and db.query(CheckGroupRun).count() == 0
        project.deleted_at = None
        db.commit()
        gc.run(g.id, FIRST, c.client)
        assert len(c.asked) == 1

    def test_the_next_one(self, db, project):
        g = group(db, project, hours=168)
        assert gc.next_moment(g, FIRST - timedelta(days=1)) == FIRST
        assert gc.next_moment(g, FIRST) == FIRST + timedelta(days=7)
        g.paused = True
        assert gc.next_moment(g, FIRST) is None

    def test_one_missed_while_the_app_was_off_is_made_at_start_and_one_cut_short_is_said(self, db, project, ticks):
        now = gc.utcnow()
        missed = group(db, project, since=now - timedelta(hours=1), armed_at=now - timedelta(days=2))
        done = group(db, project, name="H", since=now - timedelta(hours=1), armed_at=now - timedelta(days=2),
                     last_moment=now - timedelta(hours=1))
        ticks.jobs["check-group-999"] = None
        db.add(CheckGroupRun(group_id=done.id, project_id=project.id, geos=[], domains=[]))
        db.commit()
        gc.resume()
        assert set(ticks.jobs) == {f"check-group-{missed.id}", f"check-group-{missed.id}-late",
                                   f"check-group-{done.id}"}
        assert only_run(db).stopped == "restart"


class TestTheCheck:
    def test_what_is_blocked_and_nothing_of_it_in_blocks(self, db, project):
        db.add(AmpDomain(endpoint_id=1, project_id=project.id, domain=ONE, amp_domain="amp-one.example",
                         since=FIRST, fetched_at=gc.utcnow()))
        g = group(db, project, geos=["KZ", "KG"],
                  domains=[{"domain": ONE, "money": True, "amp": None}, {"domain": OTHER, "money": False, "amp": None}])
        c = Checker(failing=[OTHER, "amp-one.example"])
        gc.run(g.id, FIRST, c.client)
        assert c.asked == [("KZ", [ONE, OTHER, "amp-one.example"]), ("KG", [ONE, OTHER, "amp-one.example"])]
        found = gc.result(db, only_run(db))
        assert [(r["geo"], r["domain"], r["money"]) for r in found["rows"]] == [("KG", OTHER, False), ("KZ", OTHER, False)]
        assert [(r["geo"], r["domain"], r["main_domain"], r["money"]) for r in found["amp_rows"]] == [
            ("KG", "amp-one.example", ONE, True), ("KZ", "amp-one.example", ONE, True)]
        assert (found["checked"], found["asked"], found["amp_checked"], found["amp_asked"]) == (4, 4, 2, 2)
        # Of the four, the two about the money domain's AMP domain.
        assert (only_run(db).blocked, only_run(db).blocked_money) == (4, 2)
        assert found["domains"] == [{"domain": ONE, "amps": ["amp-one.example"]}, {"domain": OTHER, "amps": []}]
        assert found["geos"] == ["KZ", "KG"]
        assert found["verdicts"]["KZ"] == {ONE: True, OTHER: False, "amp-one.example": False}
        assert db.query(DomainProxyCheckLog).count() == 0
        assert {d.trigger for d in db.query(ToolDelivery)} == {"group_check"}
        assert pc.reread_answers(db) == 0

    def test_three_refusals_in_a_row_end_it(self, db, project):
        g = group(db, project, domains=[{"domain": f"d{i}.example"} for i in range(30)])
        c = Checker(status=403)
        gc.run(g.id, FIRST, c.client)
        r = only_run(db)
        assert len(c.asked) == 3
        assert (r.requests, r.done, r.failed, r.stopped, r.error) == (10, 3, 3, "refused", "HTTP 403: Forbidden")
        assert gc.result(db, r)["verdicts"] == {geo: {} for geo in r.geos}
        assert r.blocked is None and r.blocked_money is None     # nothing answered is not "all pass"
        assert r.finished_at is not None

    def test_not_connected_it_says_so(self, db, project, monkeypatch):
        monkeypatch.setattr(pc, "connection", lambda: {"url": "", "token": ""})
        gc.run(group(db, project).id, FIRST, Checker().client)
        assert only_run(db).stopped == "not_connected"

    @pytest.mark.parametrize("what", ["paused", "deleted"])
    def test_paused_or_deleted_while_it_runs_it_stops(self, db, project, client, what):
        g = group(db, project, domains=[{"domain": f"d{i}.example"} for i in range(30)])
        c = Checker()

        def answer(request):
            if len(c.asked) == 1:
                url = f"/projects/{project.id}/check-groups/{g.id}"
                client.post(f"{url}/pause", json={"paused": True}) if what == "paused" else client.delete(url)
            return c(request)

        gc.run(g.id, FIRST, httpx.Client(transport=httpx.MockTransport(answer)))
        assert len(c.asked) == 2
        db.expire_all()
        if what == "paused":
            assert only_run(db).stopped == "paused"
        else:
            assert db.query(CheckGroupRun).count() == db.query(CheckGroupAnswer).count() == 0

    def test_only_the_newest_checks_are_kept(self, db, project, monkeypatch):
        monkeypatch.setattr(gc, "KEEP_RUNS", 2)
        g = group(db, project)
        for n in range(4):
            gc.run(g.id, FIRST + timedelta(days=n), Checker().client)
        assert db.query(CheckGroupRun).count() == 2 and db.query(CheckGroupAnswer).count() == 4


def test_a_check_asked_for_by_hand_goes_first_in_the_queue(db, project, monkeypatch):
    seen, real = [], pc.send_one

    def send_one(*a, who=None, urgent=False, **kw):
        seen.append((who["kind"], who["group_id"], urgent))
        return real(*a, who=who, urgent=urgent, **kw)
    monkeypatch.setattr(pc, "send_one", send_one)
    g, c = group(db, project), Checker()
    gc.run(g.id, FIRST, c.client)                               # its moment
    gc.run(g.id, FIRST + timedelta(hours=1), c.client, by_hand=True)
    gc.ask(g.id, "rest")                                        # a retry
    gc.catch_up(g.id, c.client)
    db.query(CheckGroupAnswer).delete()
    db.commit()
    gc.ask(g.id, "rest", by_hand=True)                          # «Допроверить»
    gc.catch_up(g.id, c.client)
    assert [u for _, _, u in seen] == [False, True, True] and {(k, i) for k, i, _ in seen} == {("group", g.id)}
    assert not gc._BY_HAND


class TestMoneyOnly:
    """User, 2026-12-15: "a checkbox which allows the user to send only money
    domains to Proxy Checker"."""

    DOMAINS = [{"domain": ONE, "money": True, "amp": None}, {"domain": OTHER, "money": False, "amp": "amp-hand.example"},
               {"domain": TWO, "money": False, "amp": None}]

    def test_only_the_money_ones_and_their_amps_are_looked_up_and_sent(self, db, project, monkeypatch):
        read = []
        monkeypatch.setattr(amphtml, "look_all", lambda ds: read.extend(ds) or {
            d: {"source": "site", "hosts": [f"amp-{d}"]} for d in ds})
        g, c = group(db, project, domains=self.DOMAINS, money_only=True), Checker(failing={OTHER})
        gc.run(g.id, FIRST, c.client)
        assert read == [ONE] and c.asked == [("KZ", [ONE, f"amp-{ONE}"])]
        row = only_run(db)
        assert ([d["domain"] for d in row.domains], row.money_only, row.group_size) == ([ONE], True, 3)
        assert (row.requests, row.blocked, row.unanswered) == (1, 0, 0)
        assert set(gc.amps_of(db.get(CheckGroup, g.id))) == {ONE}        # the one entered by hand is not used
        got = gc.result(db, row)
        assert (got["asked"], got["amp_asked"], got["checked"]) == (1, 1, 1)

    def test_with_none_marked_or_switched_off_all_are(self, db, project):
        c = Checker()
        none_marked = [{**d, "money": False} for d in self.DOMAINS]
        for kw in ({"domains": none_marked, "money_only": True}, {"domains": self.DOMAINS, "money_only": False}):
            g = group(db, project, **kw)
            gc.run(g.id, FIRST, c.client)
            row = db.query(CheckGroupRun).filter_by(group_id=g.id).one()
            assert (len(row.domains), bool(row.money_only)) == (3, False)
        assert len(c.asked) == 2 * 2                                      # 3 domains + an AMP, in 3s

    def test_the_form(self, client, db, project):
        base = f"/projects/{project.id}/check-groups"
        body = {**TestTheGroups.BODY, "money_only": True}
        g = client.post(base, json=body).json()["groups"][0]
        assert g["money_only"] is True and [d["amp"] for d in g["domains"] if not d["money"]] == [None]
        g = client.put(f"{base}/{g['id']}", json={**body, "domains": [{"domain": ONE}, {"domain": OTHER}]}).json()
        assert g["groups"][0]["money_only"] is False                    # none is marked any more
        assert db.get(CheckGroup, g["groups"][0]["id"]).money_only is False


class TestTheAmp:
    def test_rotator_then_the_site_then_by_hand(self, db, project, monkeypatch):
        read = []
        answers = {"has.example": {"source": "site", "hosts": ["amp-has.example"]},
                   "shut.example": {"source": "failed", "hosts": [], "problem": {"kind": "http", "status": 403}},
                   "none.example": {"source": "none", "hosts": []}}
        monkeypatch.setattr(amphtml, "look_all", lambda ds: read.extend(ds) or {d: answers[d] for d in ds})
        other = Project(name="Other", domains=[ONE])
        db.add(other)
        db.flush()
        db.add_all([
            AmpDomain(endpoint_id=1, project_id=other.id, domain=ONE, amp_domain="amp-one.example",
                      since=FIRST, fetched_at=gc.utcnow()),
            AmpDomain(endpoint_id=1, project_id=other.id, domain="has.example", amp_domain="old.example",
                      since=FIRST, fetched_at=gc.utcnow() - timedelta(days=3)),      # not today's any more
        ])
        g = group(db, project, domains=[{"domain": ONE, "amp": "mine.example"}, {"domain": "has.example", "amp": "mine.example"},
                                        {"domain": "shut.example", "amp": "mine.example"}, {"domain": "none.example", "amp": None}])
        gc.find_amps(db, g)
        assert read == ["has.example", "shut.example", "none.example"]
        got = gc.amps_of(g)
        assert {d: (a["source"], a["hosts"]) for d, a in got.items()} == {
            ONE: ("rotator", ["amp-one.example"]), "has.example": ("site", ["amp-has.example"]),
            "shut.example": ("manual", ["mine.example"]), "none.example": ("none", [])}
        assert got["shut.example"]["problem"]["status"] == 403          # why, all the same

    def test_a_site_that_did_not_open_is_tried_once_more_before_the_check(self, db, project, monkeypatch):
        read, waited = [], []
        shut = {"source": "failed", "hosts": [], "problem": {"kind": "http", "status": 403}}

        def look_all(ds):
            read.append(list(ds))
            return {d: {"source": "site", "hosts": ["amp-one.example"]} if d == ONE and len(read) == 2
                    else {"source": "none", "hosts": []} if d == TWO else shut for d in ds}
        monkeypatch.setattr(amphtml, "look_all", look_all)
        monkeypatch.setattr(gc, "_wait", waited.append)
        g, c = group(db, project, geos=["KZ"], domains=[{"domain": ONE}, {"domain": TWO}, {"domain": OTHER}]), Checker()
        gc.run(g.id, FIRST, c.client)
        assert read == [[ONE, TWO, OTHER], [ONE, OTHER]] and waited == [gc.SECOND_TRY]
        assert c.asked == [("KZ", [ONE, TWO, OTHER]), ("KZ", ["amp-one.example"])]
        assert [u["domain"] for u in gc.result(db, only_run(db))["amp_unknown"]] == [OTHER]


class TestLate:
    """AMP domains learned after the check was made."""

    SHUT = {"source": "failed", "hosts": [], "problem": {"kind": "http", "status": 403}}

    @pytest.fixture
    def sites(self, monkeypatch):
        """Domain → what its site says; the rest do not open."""
        says = {}
        monkeypatch.setattr(amphtml, "look_all", lambda ds: {d: says.get(d, self.SHUT) for d in ds})
        return says

    def checked(self, db, project, **kw):
        g = group(db, project, geos=["KZ", "KG"],
                  domains=[{"domain": ONE, "money": True, "amp": None}, {"domain": TWO, "money": False, "amp": None}], **kw)
        gc.run(g.id, FIRST, Checker().client)
        return g

    def by_hand(self, db, g, domain, amp):
        g.domains = [{**d, "amp": amp} if d["domain"] == domain else d for d in g.domains]
        db.commit()

    def test_one_entered_by_hand_is_sent_alone_and_joins_the_last_check(self, db, project, sites):
        g = self.checked(db, project)
        assert gc.unchecked(db, g, only_run(db)) == {}
        self.by_hand(db, g, ONE, "amp-one.example")
        assert gc.unchecked(db, g, only_run(db)) == {ONE: {"amp-one.example": ["KZ", "KG"]}}
        c = Checker(failing=["amp-one.example"])
        gc.ask(g.id, "entered")
        gc.catch_up(g.id, c.client)
        assert c.asked == [("KZ", ["amp-one.example"]), ("KG", ["amp-one.example"])]
        r = only_run(db)
        found = gc.result(db, r)
        assert [(a["geo"], a["main_domain"], a["money"]) for a in found["amp_rows"]] == [("KG", ONE, True), ("KZ", ONE, True)]
        assert (r.requests, r.done, r.blocked, r.blocked_money) == (4, 4, 2, 2)
        assert [u["domain"] for u in found["amp_unknown"]] == [TWO]
        # Once is enough.
        gc.ask(g.id, "entered")
        gc.catch_up(g.id, c.client)
        assert len(c.asked) == 2
        # Corrected, the new one is sent, and what was found of the first stays.
        self.by_hand(db, g, ONE, "amp-new.example")
        gc.ask(g.id, "entered")
        gc.catch_up(g.id, c.client)
        assert [d for _, d in c.asked[2:]] == [["amp-new.example"]] * 2
        assert gc.result(db, only_run(db))["domains"][0]["amps"] == ["amp-one.example", "amp-new.example"]

    def test_the_sites_that_failed_are_tried_again_and_what_they_name_is_sent(self, db, project, sites):
        g = self.checked(db, project, paused=False)
        g.paused = True                          # asked for by hand: no matter
        db.commit()
        sites[TWO] = {"source": "site", "hosts": ["amp-two.example"]}
        c = Checker()
        gc.ask(g.id, "look")
        assert gc.catching_up(g.id)
        gc.catch_up(g.id, c.client)
        assert c.asked == [("KZ", ["amp-two.example"]), ("KG", ["amp-two.example"])]
        db.expire_all()
        assert (g.amps[ONE]["source"], g.amps[TWO]["source"]) == ("failed", "site")

    def test_not_answered_it_can_be_sent_again(self, db, project, sites):
        g = self.checked(db, project)
        self.by_hand(db, g, ONE, "amp-one.example")
        gc.ask(g.id, "entered")
        gc.catch_up(g.id, Checker(status=403).client)
        assert gc.unchecked(db, g, only_run(db)) == {ONE: {"amp-one.example": ["KZ", "KG"]}}
        gc.ask(g.id, "entered")
        gc.catch_up(g.id, Checker().client)
        assert gc.unchecked(db, g, only_run(db)) == {}

    def test_one_the_site_changed_since_is_for_the_next_check(self, db, project, sites):
        sites[ONE] = {"source": "site", "hosts": ["amp-old.example"]}
        g = self.checked(db, project)
        sites[ONE] = {"source": "site", "hosts": ["amp-new.example"]}
        gc.find_amps(db, g)
        assert gc.unchecked(db, g, only_run(db)) == {}

    def test_before_the_first_check_nothing_is_sent(self, db, project, sites):
        g, c = group(db, project), Checker()
        self.by_hand(db, g, ONE, "amp-one.example")
        gc.ask(g.id, "look")
        gc.catch_up(g.id, c.client)
        assert c.asked == []

    def test_asked_for_during_a_check_it_is_done_after_it(self, db, project, sites):
        g, c = group(db, project, geos=["KZ"]), Checker()

        def answer(request):
            if not c.asked:
                self.by_hand(db, db.get(CheckGroup, g.id), ONE, "amp-one.example")
                gc.ask(g.id, "entered")
                gc.catch_up(g.id)                # gives way
                assert gc.catching_up(g.id)
            return c(request)
        gc.run(g.id, FIRST, httpx.Client(transport=httpx.MockTransport(answer)))
        assert [d for _, d in c.asked][-1] == ["amp-one.example"] and len(c.asked) == 2

    def test_entered_by_hand_they_go_together_and_alone(self, db, project, sites):
        """Saved one by one, ten of them were twenty requests."""
        names = [f"d{i}.example" for i in range(5)]
        g = group(db, project, geos=["KZ", "KG"], domains=[{"domain": d, "money": False, "amp": None} for d in names])
        gc.run(g.id, FIRST, Checker().client)
        for d in names[:4]:
            self.by_hand(db, g, d, f"amp-{d}")
        g.amps = {**g.amps, names[4]: {"source": "site", "hosts": ["amp-found.example"]}}
        db.commit()
        row, c = only_run(db), Checker()
        assert len(gc.unchecked(db, g, row)) == 5 and len(gc.unchecked(db, g, row, by_hand=True)) == 4
        gc.ask(g.id, "entered")
        gc.catch_up(g.id, c.client)
        assert [(geo, len(d)) for geo, d in c.asked] == [("KZ", 3), ("KZ", 1), ("KG", 3), ("KG", 1)]
        assert list(gc.unchecked(db, g, only_run(db))) == [names[4]]

    def test_saving_sends_nothing_and_the_page_says_what_waits(self, db, project, client, sites, monkeypatch):
        g = self.checked(db, project)
        one = f"/projects/{project.id}/check-groups/{g.id}"
        done = []
        monkeypatch.setattr(gc, "catch_up", lambda i: done.append((i, gc._ASKED.pop(i))))
        put = lambda amps: client.put(f"{one}/amps", json={"amps": amps})  # noqa: E731
        got = put({ONE: "https://amp-one.example/", TWO: "amp-two.example"}).json()["groups"][0]
        assert (got["waiting"], got["catching_up"]) == ({"domains": [ONE, TWO], "requests": 2}, False)
        assert [d["manual"] for d in got["domains"]] == ["amp-one.example", "amp-two.example"] and done == []
        # One wrong, none is saved.
        for wrong in ("nonsense", ONE):
            assert put({TWO: None, ONE: wrong}).status_code == 400
        assert put({TWO: None, "stranger.example": "amp.example"}).status_code == 404
        got = put({ONE: None}).json()["groups"][0]
        assert got["waiting"] == {"domains": [TWO], "requests": 2}
        for what in ("entered", "look", "rest"):
            got = client.post(f"{one}/catch-up", json={"what": what}).json()["groups"][0]
            assert (got["catching_up"], got["resending"]) == (what != "rest", what == "rest")
        assert done == [(g.id, {"entered"}), (g.id, {"look"}), (g.id, {"rest"})]
        assert client.post(f"{one}/catch-up", json={"what": "nonsense"}).status_code == 422


class Killed(BaseException):
    """The app goes down in the middle of a request."""


class TestIncomplete:
    """A check that ended without an answer about everything."""

    @pytest.fixture
    def g(self, db, project):
        return group(db, project, domains=[{"domain": f"d{i}.example", "money": i == 0} for i in range(12)],
                     since=gc.utcnow() - timedelta(hours=1), armed_at=gc.utcnow() - timedelta(days=1))

    @staticmethod
    def after(upto, then):
        """A Proxy Checker that answers `upto` requests and then does `then`."""
        c = Checker()

        def answer(request):
            if len(c.asked) >= upto:
                if then is Killed:
                    raise Killed
                return httpx.Response(then, text="down")
            return c(request)
        return httpx.Client(transport=httpx.MockTransport(answer))

    def killed(self, db, g, monkeypatch, upto=1):
        with monkeypatch.context() as m:         # nothing after it is done
            m.setattr(gc, "catch_up", lambda *_a: None)
            with pytest.raises(Killed):
                gc.run(g.id, None, self.after(upto, Killed))
        assert only_run(db).finished_at is None

    def soon(self, db):
        """As if the planned time had come."""
        db.query(CheckGroupRun).filter(CheckGroupRun.retry_at.isnot(None)).update(
            {CheckGroupRun.retry_at: gc.utcnow()}, synchronize_session=False)
        db.commit()

    def test_the_proxy_checker_was_down_the_rest_is_sent_once_half_an_hour_later(self, db, g, ticks):
        gc.run(g.id, None, self.after(1, 503))
        r = only_run(db)
        assert (r.requests, r.done, r.failed, r.stopped, r.unanswered, r.retries) == (4, 4, 3, None, 9, ["refused"])
        assert r.blocked == 0                    # and yet not "all pass"
        assert timedelta(minutes=29) < r.retry_at - gc.utcnow() <= gc.REFUSED_RETRY
        assert f"check-retry-{r.id}" in ticks.jobs
        c = Checker(status=503)
        gc.retry_due(client=c.client)
        assert c.asked == []                     # not yet
        self.soon(db)
        gc.retry_due(client=c.client)
        r = only_run(db)
        assert len(c.asked) == 3 and (r.unanswered, r.retry_at, r.retries) == (9, None, ["refused"])
        c = Checker()
        gc.retry_due(now=gc.utcnow() + timedelta(days=1), client=c.client)
        assert c.asked == []                     # once was it
        # By hand it goes on, and only with what has no answer.
        gc.ask(g.id, "rest")
        gc.catch_up(g.id, c.client)
        r = only_run(db)
        assert [d for _, part in c.asked for d in part] == [f"d{i}.example" for i in range(3, 12)]
        assert (r.requests, r.done, r.failed, r.stopped, r.error, r.unanswered, r.blocked) == (4, 4, 0, None, None, 0, 0)

    def test_cut_short_by_a_restart_it_is_gone_on_with_once(self, db, g, monkeypatch):
        self.killed(db, g, monkeypatch)
        gc.resume()
        r = only_run(db)
        assert (r.stopped, r.unanswered, r.blocked, r.retries) == ("restart", 9, 0, ["restart"])
        assert timedelta(0) < r.retry_at - gc.utcnow() <= gc.RESTART_RETRY
        gc.resume()                              # restarted before it began: still to be done
        assert only_run(db).retry_at is not None
        self.soon(db)
        with pytest.raises(Killed):
            gc.retry_due(client=self.after(1, Killed))
        gc._RETRYING[:] = [False, False]
        gc.resume()                              # restarted while it was done: that was its one time
        r = only_run(db)
        assert (r.retry_at, r.retries) == (None, ["restart"])
        c = Checker()
        gc.retry_due(now=gc.utcnow() + timedelta(days=1), client=c.client)
        assert c.asked == []
        gc.ask(g.id, "rest")
        gc.catch_up(g.id, c.client)
        assert len(c.asked) == 2 and (only_run(db).unanswered, only_run(db).stopped) == (0, None)

    def test_after_a_restart_the_proxy_checker_may_be_down_too(self, db, g, monkeypatch):
        self.killed(db, g, monkeypatch)
        gc.resume()
        self.soon(db)
        gc.retry_due(client=Checker(status=403).client)
        r = only_run(db)
        assert (r.retries, r.retry_at is None, r.unanswered) == (["restart", "refused"], False, 9)

    def test_cut_short_before_the_amps_were_known_they_are_looked_up(self, db, g, monkeypatch):
        def die(_names):
            raise Killed
        with monkeypatch.context() as m:
            m.setattr(amphtml, "look_all", die)
            with pytest.raises(Killed):
                gc.run(g.id)
        gc.resume()
        self.soon(db)
        monkeypatch.setattr(amphtml, "look_all", lambda ds: {d: {"source": "site", "hosts": [f"amp-{d}"]} for d in ds})
        c = Checker()
        gc.retry_due(client=c.client)
        r = only_run(db)
        assert (len(c.asked), r.requests, r.done, r.unanswered, r.stopped) == (8, 8, 8, 0, None)
        assert gc.result(db, r)["amp_checked"] == 12

    def test_several_are_made_one_after_another(self, db, project, g, monkeypatch):
        other = group(db, project, name="H", since=g.since, armed_at=g.armed_at)
        for one in (g, other):
            gc.run(one.id, None, Checker(status=503).client)
        self.soon(db)
        going, most, real = [], [], gc.catch_up

        def catch_up(group_id, client):
            going.append(group_id)
            gc.retry_due(client=client)          # the other's timer, meanwhile: gives way
            most.append(len(going))
            real(group_id, client)
            going.remove(group_id)
        monkeypatch.setattr(gc, "catch_up", catch_up)
        gc.retry_due(client=Checker().client)
        assert most == [1, 1]
        db.expire_all()
        assert [r.unanswered for r in db.query(CheckGroupRun)] == [0, 0]

    @pytest.mark.parametrize("why", ["paused", "a newer check", "deleted", "the trash"])
    def test_not_wanted_any_more(self, db, project, g, why):
        gc.run(g.id, None, Checker(status=503).client)
        assert only_run(db).retry_at
        if why == "paused":
            g.paused = True
        elif why == "a newer check":
            gc.run(g.id, client=Checker().client, by_hand=True)
        elif why == "the trash":
            project.deleted_at = gc.utcnow()
        else:
            db.delete(g)
        db.commit()
        self.soon(db)
        c = Checker()
        gc.retry_due(client=c.client)
        assert c.asked == [] and db.query(CheckGroupRun).filter(CheckGroupRun.retry_at.isnot(None)).count() == 0

    def test_a_pause_calls_it_off(self, db, project, g, client):
        gc.run(g.id, None, Checker(status=503).client)
        got = client.post(f"/projects/{project.id}/check-groups/{g.id}/pause", json={"paused": True}).json()
        assert (got["groups"][0]["runs"][0]["retry_at"], got["groups"][0]["runs"][0]["retried"]) == (None, True)

    def test_not_planned_when_the_next_check_is_sooner(self, db, g):
        g.hours, g.since = 1, gc.utcnow() - timedelta(minutes=50)
        db.commit()
        gc.run(g.id, None, Checker(status=503).client)
        assert (only_run(db).unanswered, only_run(db).retry_at) == (12, None)

    def test_by_hand_now_the_timer_stays(self, db, project, g, client, monkeypatch):
        before, base = gc.next_moment(g), f"/projects/{project.id}/check-groups"
        g.paused = True
        db.commit()
        c, run = Checker(), gc.run
        monkeypatch.setattr(gc, "run", lambda i, by_hand: run(i, client=c.client, by_hand=by_hand))
        assert client.post(f"{base}/{g.id}/check").json()["groups"][0]["starting"] is True
        got = client.get(base).json()["groups"][0]
        assert len(c.asked) == 4 and got["starting"] is False
        r = got["runs"][0]
        assert (r["unanswered"], r["stopped"], r["retry_at"], r["retried"]) == (0, None, None, False)
        db.expire_all()
        g.paused = False
        db.commit()
        assert gc.next_moment(g) == before
        run(g.id, None, c.client)                # the moment it was made in is done with
        assert len(c.asked) == 4
        assert client.get(f"{base}/runs/{r['id']}").json()["rest_requests"] == 0

    def test_how_many_requests_the_rest_takes(self, db, project, g, client):
        gc.run(g.id, None, self.after(2, 503))
        got = client.get(f"/projects/{project.id}/check-groups/runs/{only_run(db).id}").json()
        assert (got["unanswered"], got["rest_requests"]) == (6, 2)


PUBLIC = lambda host: ["93.184.216.34"]  # noqa: E731
PAGE = '<html><head><link rel="canonical" href="/"><link rel="amphtml" href="{}"></head><body></body></html>'


def look(answer, resolve=PUBLIC, domain="site.example"):
    return amphtml.look(domain, httpx.Client(transport=httpx.MockTransport(answer)), resolve)


def html(text, **kw):
    return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, text=text, **kw)


class TestAmphtml:
    def test_the_host_it_names(self):
        got = look(lambda r: html(PAGE.format("https://www.amp-site.example/x?y")))
        assert (got["source"], got["hosts"], got["link"]) == ("site", ["amp-site.example"], "https://www.amp-site.example/x?y")

    def test_on_the_same_domain_there_is_nothing_more_to_check(self):
        assert look(lambda r: html(PAGE.format("/amp/")))["source"] == "same"

    def test_none(self):
        got = look(lambda r: html("<html><head></head></html>"))
        assert (got["source"], got["hosts"], got["url"]) == ("none", [], "https://site.example/")

    def test_a_refusal_says_what_to_tell_the_developer(self):
        got = look(lambda r: httpx.Response(403, headers={"server": "cloudflare", "cf-ray": "abc-WAW"}))
        p = got["problem"]
        assert (got["source"], p["kind"], p["status"], p["reason"], p["server"], p["ray"], p["bytes"], p["url"]) == (
            "failed", "http", 403, "Forbidden", "cloudflare", "abc-WAW", 0, "https://site.example/")
        assert look(lambda r: httpx.Response(403, headers={"cf-mitigated": "challenge"}))["problem"]["kind"] == "challenge"
        assert look(lambda r: httpx.Response(500))["problem"]["status"] == 500

    def test_redirects_are_followed_and_not_for_ever(self):
        def moved(r):
            return httpx.Response(301, headers={"location": "https://new.example/"}) if r.url.host == "site.example" \
                else html(PAGE.format("https://amp.example/"))
        got = look(moved)
        assert (got["hosts"], got["url"]) == (["amp.example"], "https://new.example/")
        assert look(lambda r: httpx.Response(302, headers={"location": "/"}))["problem"]["kind"] == "redirects"

    def test_no_connection_www_is_tried_and_the_first_reason_given(self):
        def only_www(r):
            if r.url.host == "site.example":
                raise httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED]")
            return html(PAGE.format("https://amp.example/"))
        assert look(only_www)["hosts"] == ["amp.example"]

        def down(r):
            raise httpx.ConnectError("[SSL] x" if r.url.host == "site.example" else "refused")
        assert look(down)["problem"]["kind"] == "ssl"

        def slow(r):
            raise httpx.ReadTimeout("slow")
        assert look(slow)["problem"]["kind"] == "timeout"

    def test_no_such_domain_and_private_addresses(self):
        def missing(host):
            raise OSError("Name or service not known")
        assert look(lambda r: html(""), missing)["problem"]["kind"] == "dns"
        asked = []
        for address in ("127.0.0.1", "10.0.0.5", "169.254.169.254", "::1"):
            assert look(asked.append, lambda h: [address])["problem"]["kind"] == "private"
        # Nor by a redirect.
        got = look(lambda r: httpx.Response(302, headers={"location": "http://inside.example/"}),
                   lambda h: ["10.0.0.5"] if h == "inside.example" else PUBLIC(h))
        assert got["problem"]["kind"] == "private" and asked == []

    def test_not_a_page(self):
        got = look(lambda r: httpx.Response(200, headers={"content-type": "application/json"}, text="{}"))
        assert got["problem"]["kind"] == "not_html"


class TestTheGroups:
    BODY = {"name": " Money  sites ", "domains": [{"domain": "https://www.Site-One.example/x", "money": True},
                                                 {"domain": OTHER}, {"domain": ONE}],
            "geos": ["KZ"], "hours": 12, "since": "2030-01-01T09:00:30+05:00"}

    def test_made_edited_paused_and_deleted(self, client, db, project, ticks):
        base = f"/projects/{project.id}/check-groups"
        g = client.post(base, json=self.BODY).json()["groups"][0]
        assert (g["name"], g["geos"], g["hours"], g["since"], g["paused"]) == ("Money sites", ["KZ"], 12, "2030-01-01T04:00:00", False)
        assert [(d["domain"], d["money"]) for d in g["domains"]] == [(ONE, True), (OTHER, False)]
        looked = client.get(base).json()["groups"][0]["domains"]                     # at once, behind the answer
        assert [d["amp"]["source"] for d in looked] == ["none", "none"]
        one = f"{base}/{g['id']}"
        assert f"check-group-{g['id']}" in ticks.jobs

        got = client.put(f"{one}/amps", json={"amps": {OTHER: "https://amp-other.example/"}}).json()["groups"][0]
        assert (got["domains"][1]["manual"], got["domains"][1]["amp"]["source"]) == ("amp-other.example", "manual")
        got = client.put(one, json={**self.BODY, "name": "Renamed", "domains": [{"domain": OTHER, "money": True}]})
        g = got.json()["groups"][0]
        assert (g["name"], [(d["domain"], d["money"], d["manual"]) for d in g["domains"]]) == (
            "Renamed", [(OTHER, True, "amp-other.example")])             # what was entered stays
        assert client.put(f"{one}/amps", json={"amps": {OTHER: None}}).json()["groups"][0]["domains"][0]["manual"] is None

        assert client.post(f"{one}/pause", json={"paused": True}).json()["groups"][0]["next_run"] is None
        assert f"check-group-{g['id']}" not in ticks.jobs
        assert client.post(f"{one}/pause", json={"paused": False}).json()["groups"][0]["next_run"] == "2030-01-01T04:00:00"
        assert client.delete(one).json()["groups"] == [] and ticks.jobs == {}

    @pytest.mark.parametrize("change", [
        {"name": " "}, {"domains": []}, {"domains": [{"domain": "nonsense"}]}, {"geos": []}, {"geos": ["UZ"]},
        {"hours": 0}, {"hours": 9999}])
    def test_what_is_refused(self, client, project, change):
        assert client.post(f"/projects/{project.id}/check-groups", json={**self.BODY, **change}).status_code == 400

    def test_one_name_one_group_and_only_the_projects_own(self, client, db, project):
        base = f"/projects/{project.id}/check-groups"
        gid = client.post(base, json=self.BODY).json()["groups"][0]["id"]
        assert client.post(base, json={**self.BODY, "name": "money SITES"}).status_code == 409
        other = Project(name="Q", domains=[])
        db.add(other)
        db.commit()
        assert client.delete(f"/projects/{other.id}/check-groups/{gid}").status_code == 404

    def test_the_trash_pauses_restores_and_deletes_them(self, db, project, ticks):
        g = group(db, project)
        gc.schedule(g)
        trash.move_to_trash(db, project)
        assert ticks.jobs == {}
        trash.restore(db, project)
        db.expire_all()
        assert f"check-group-{g.id}" in ticks.jobs and g.armed_at > FIRST
        gc.run(g.id, gc.utcnow() + timedelta(days=2), Checker().client)
        assert db.query(CheckGroupAnswer).count() == 2
        trash.move_to_trash(db, project)
        trash.purge(db, project)
        assert [db.query(m).count() for m in (CheckGroup, CheckGroupRun, CheckGroupAnswer)] == [0, 0, 0]


def test_check_now_stops_after_three_refusals_too(db, project, monkeypatch):
    project.domains = [f"d{i}.example" for i in range(30)]
    db.commit()
    c = Checker(status=403)
    monkeypatch.setattr(pc.httpx, "Client", lambda **_kw: httpx._client.Client(transport=httpx.MockTransport(c)))
    assert len(pc.direct_check(project.id)) == 3


def test_the_page_does_not_read_each_checks_copy_of_the_domains(db, project, client):
    """A hundred checks' worth of them was read for every look at the page."""
    from sqlalchemy import event

    g = CheckGroup(project_id=project.id, name="G", domains=[{"domain": ONE, "money": False}], geos=["KZ"],
                   hours=24, since=FIRST)
    db.add(g)
    db.commit()
    db.add(CheckGroupRun(group_id=g.id, project_id=project.id, geos=["KZ"], domains=[{"domain": ONE}], amps={}))
    db.commit()
    project_id = project.id
    db.expunge_all()
    asked = []
    event.listen(db.get_bind(), "before_cursor_execute", lambda _c, _cur, sql, *_: asked.append(sql))
    state = client.get(f"/projects/{project_id}/check-groups").json()
    assert len(state["groups"][0]["runs"]) == 1
    runs = [sql for sql in asked if "FROM check_group_runs" in sql]
    assert len(runs) == 1 and "check_group_runs.domains" not in runs[0] and "check_group_runs.amps" not in runs[0]


def test_an_old_database_gets_the_indexes_of_its_added_columns(monkeypatch):
    """The AMP statistics look AMP domains up by `results.shown_host`."""
    from sqlalchemy import text

    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    with engine.begin() as c:
        c.execute(text("DROP INDEX ix_results_shown_host"))
        c.execute(text("DROP INDEX ix_jobs_project_id"))
    monkeypatch.setattr(main, "engine", engine)
    main._migrate_sqlite_columns()
    with engine.connect() as c:
        have = {n for (n,) in c.execute(text("SELECT name FROM sqlite_master WHERE type = 'index'"))}
    assert {"ix_results_shown_host", "ix_jobs_project_id"} <= have


def test_the_groups_user_agent_goes_with_every_request(db, project):
    """User, 2026-12-17: Google's user agent by default, "but let the user pick"."""
    agents = []

    def answer(request):
        body = json.loads(request.content)["DailyCheck"]
        agents.append(body.get("user_agent"))
        return httpx.Response(200, json={d: {f"{body['geo']} - A": "PASS"} for d in body["domains"]})
    client = httpx.Client(transport=httpx.MockTransport(answer))
    yandex = group(db, project, engine="yandex")
    gc.run(yandex.id, FIRST, client)
    assert agents and set(agents) == {"YandexBot"}
    google = group(db, project, name="G2")
    agents.clear()
    gc.run(google.id, FIRST, client)
    assert agents and set(agents) == {None}          # Google's: none set, the Proxy Checker's own
    db.expire_all()
    assert {r.group_id: r.engine for r in db.query(CheckGroupRun)} == {yandex.id: "yandex", google.id: "google"}
    assert {d.engine for d in db.query(ToolDelivery)} == {"yandex", "google"}
