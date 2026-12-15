"""The Proxy Checker's queue (user, 2026-12-15: "build the queue"): one request
at a time by default, whoever sends it; senders take turns; what the user
pressed a button for goes first. No request leaves: nothing is sent here."""
import threading
import time

import pytest

from app import proxy_checker as pc


@pytest.fixture(autouse=True)
def one_at_a_time(monkeypatch):
    monkeypatch.setattr(pc, "_LIMIT", [1])
    yield
    assert not pc._ACTIVE and not pc._WAITING


def until(cond, seconds=3.0):
    end = time.monotonic() + seconds
    while not cond():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.005)


def holding(who, release, *, urgent=False, log=None):
    """A thread that takes its turn, says so, and holds it until `release`."""
    def work():
        with pc.turn(who, urgent=urgent):
            if log is not None:
                log.append(who["name"])
            release.wait(3)
    t = threading.Thread(target=work, daemon=True)
    t.start()
    return t


def test_one_at_a_time_and_how_many_are_ahead():
    first, second = threading.Event(), threading.Event()
    a = holding({"name": "a", "group_id": 1}, first)
    until(lambda: len(pc._ACTIVE) == 1)
    b = holding({"name": "b", "group_id": 2}, second)
    until(lambda: len(pc._WAITING) == 1)
    assert pc.ahead(lambda w: w.get("group_id") == 2) == 1 and pc.ahead(lambda w: w.get("group_id") == 1) is None
    state = pc.queue_state()
    assert ([t["group_id"] for t in state["active"]], [t["group_id"] for t in state["waiting"]]) == ([1], [2])
    first.set()
    until(lambda: [t["group_id"] for t in pc._ACTIVE.values()] == [2])
    second.set()
    a.join(3), b.join(3)


def test_a_button_goes_before_what_waited_longer():
    out, log = threading.Event(), []
    go = threading.Event()
    holding({"name": "first"}, out, log=log)
    until(lambda: len(pc._ACTIVE) == 1)
    t1 = holding({"name": "scheduled"}, go, log=log)
    until(lambda: len(pc._WAITING) == 1)
    t2 = holding({"name": "button"}, go, urgent=True, log=log)
    until(lambda: len(pc._WAITING) == 2)
    assert [t.get("urgent") for t in pc.queue_state()["waiting"]] == [True, False]
    go.set()
    out.set()
    t1.join(3), t2.join(3)
    assert log == ["first", "button", "scheduled"]


def test_senders_take_turns():
    """Each asks one request at a time and comes back to the end of the line."""
    log = []

    def sender(name):
        for n in range(3):
            with pc.turn({"name": name}):
                log.append(f"{name}{n}")
                # Answered once the other one is in line too (or done).
                until(lambda: pc._WAITING or len(log) >= 5)

    a = threading.Thread(target=sender, args=("a",), daemon=True)
    b = threading.Thread(target=sender, args=("b",), daemon=True)
    a.start()
    until(lambda: log)
    b.start()
    a.join(5), b.join(5)
    assert log == ["a0", "b0", "a1", "b1", "a2", "b2"]


def test_more_at_a_time_when_set(monkeypatch):
    monkeypatch.setattr(pc, "_LIMIT", [2])
    release = threading.Event()
    ts = [holding({"name": n}, release) for n in "abc"]
    until(lambda: len(pc._ACTIVE) == 2 and len(pc._WAITING) == 1)
    release.set()
    for t in ts:
        t.join(3)


def test_a_send_waits_its_turn_and_its_time_starts_then(monkeypatch):
    import httpx
    out = threading.Event()
    holding({"name": "other"}, out)
    until(lambda: len(pc._ACTIVE) == 1)
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"a.example": {}})))
    got = {}
    t = threading.Thread(target=lambda: got.setdefault("sent", pc.send_one(
        "https://checker.invalid/", "t" * 12, "KZ", ["a.example"], client, who={"kind": "stats"})), daemon=True)
    t.start()
    until(lambda: pc.ahead(lambda w: w.get("kind") == "stats") == 1)
    time.sleep(0.3)
    out.set()
    t.join(3)
    assert got["sent"].ok and got["sent"].seconds < 0.25
