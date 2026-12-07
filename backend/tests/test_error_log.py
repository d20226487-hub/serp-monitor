"""The Errors page (user, 2026-11-30: "build an error log page … so I can see the
errors without needing to view server logs"): what is captured, that capturing
is never in the way, that nothing secret is kept, and how it is listed."""
import asyncio
import json
import logging
import threading
import time
from datetime import datetime, timedelta

import pytest
from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import error_log, main
from app import proxy_checker as pc
from app.db import Base, get_db
from app.models import (
    AmpEndpoint, AppSetting, ErrorDismissal, ErrorGroup, Job, JobRun, Project, ToolDelivery,
)
from app.routers import errors

NOW = datetime(2026, 11, 30, 9, 0)
log = logging.getLogger("app.tests_of_the_error_log")
other = logging.getLogger("somebody.elses")


@pytest.fixture
def Session(monkeypatch, tmp_path):
    # A file, not memory: the writer is another thread with its own connection.
    engine = create_engine(f"sqlite:///{tmp_path}/t.db", connect_args={"check_same_thread": False, "timeout": 30})
    event.listen(engine, "connect", lambda c, _: c.execute("PRAGMA synchronous=OFF"))   # only faster
    Base.metadata.create_all(engine)
    made = sessionmaker(bind=engine)
    monkeypatch.setattr(error_log, "SessionLocal", made)
    monkeypatch.setattr(error_log, "_secrets", (0.0, []))
    return made


@pytest.fixture
def running(Session):
    error_log.start()
    yield Session
    error_log.stop()


@pytest.fixture
def db(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    monkeypatch.setattr(error_log, "_secrets", (0.0, []))
    with sessionmaker(bind=engine)() as session:
        yield session


def groups(Session):
    """What was stored, once the writer is done with what it was given."""
    error_log.stop()
    with Session() as s:
        return s.query(ErrorGroup).order_by(ErrorGroup.id).all()


def logged_exception(message, *args, about="boom"):
    try:
        raise ValueError(about)
    except ValueError:
        log.exception(message, *args)


# --- what is captured --------------------------------------------------------------

def test_an_exception_is_kept_with_its_traceback(running):
    logged_exception("variant failed: %s", {"keyword": "q"})
    (g,) = groups(running)
    assert (g.source, g.level, g.logger, g.count) == ("log", "error", log.name, 1)
    assert "variant failed: {'keyword': 'q'}" in g.message
    assert "ValueError: boom" in g.traceback and "logged_exception" in g.traceback
    assert g.recent[0]["context"]["where"].startswith("test_error_log.logged_exception")


def test_one_kind_is_one_row_counting_and_shows_the_latest(running):
    for n in range(40):
        logged_exception("variant failed: %s", {"keyword": f"query {n}"}, about=f"timeout after {n}s")
    (g,) = groups(running)
    assert g.count == 40 and "query 39" in g.message
    assert len(g.recent) == error_log.RECENT and "query 39" in g.recent[-1]["message"]
    assert g.first_at <= g.last_at


def test_another_cause_is_another_row(running):
    logged_exception("variant failed: %s", "a", about="timeout")
    logged_exception("variant failed: %s", "a", about="refused")
    log.error("compare provider %s crashed", "x")
    assert len(groups(running)) == 3


def test_warnings_of_the_app_are_kept_and_of_others_only_errors(running):
    log.info("nothing to see")
    log.warning("a rotator did not answer")
    log.warning("read from its own table", extra={"skip_error_log": True})
    other.warning("not ours to worry about")
    other.error("the scheduler failed")
    assert [(g.level, g.message) for g in groups(running)] == [
        ("warning", "a rotator did not answer"), ("error", "the scheduler failed")]


def test_an_error_is_counted_once_even_where_the_app_logger_propagates(running, monkeypatch):
    monkeypatch.setattr(logging.getLogger("app"), "propagate", True)       # a script, a test: no main.py
    log.error("once")
    (g,) = groups(running)
    assert g.count == 1


def test_an_uncaught_exception_of_a_thread(running, monkeypatch):
    monkeypatch.setattr(threading, "excepthook", error_log._thread_hook)   # pytest has put its own there

    def work():
        raise RuntimeError("in a thread")
    t = threading.Thread(target=work, name="warm-up")
    t.start()
    t.join()
    (g,) = groups(running)
    assert g.logger == "app.thread" and "warm-up" in g.message and "RuntimeError: in a thread" in g.traceback


# --- requests -----------------------------------------------------------------------

@pytest.fixture
def client(running):
    app = FastAPI()
    app.add_middleware(error_log.ErrorCaptureMiddleware)

    @app.get("/things/{thing_id}")
    def broken(thing_id: int):
        raise RuntimeError(f"no thing {thing_id}")

    @app.get("/refused")
    def refused():
        raise HTTPException(404, "not here")

    @app.get("/later")
    def later(background: BackgroundTasks):
        def task():
            raise RuntimeError("after the answer")
        background.add_task(task)
        return {"ok": True}

    return TestClient(app, raise_server_exceptions=False)


def test_a_request_that_died_is_one_row_per_route_and_still_answers_500(client, running):
    assert [client.get(f"/things/{n}?page={n}").status_code for n in (1, 2, 3)] == [500, 500, 500]
    (g,) = groups(running)
    assert (g.source, g.count) == ("request", 3)
    assert g.message.startswith("GET /things/{thing_id}: RuntimeError: no thing 3")
    assert g.recent[-1]["context"] == {"request": "GET /things/3?page=3"}
    assert "in broken" in g.traceback


def test_the_exception_goes_on_to_whoever_answers_for_it(running):
    async def dies(scope, receive, send):
        raise RuntimeError("inside")
    with pytest.raises(RuntimeError, match="inside"):
        asyncio.run(error_log.ErrorCaptureMiddleware(dies)({"type": "http", "method": "GET", "path": "/x"}, None, None))
    (g,) = groups(running)
    assert g.message == "GET /x: RuntimeError: inside"


def test_a_refusal_is_not_an_error(client, running):
    assert client.get("/refused").status_code == 404
    assert groups(running) == []


def test_a_background_task_that_died_is_caught_too(client, running):
    client.get("/later")
    (g,) = groups(running)
    assert "after the answer" in g.message


def test_the_app_has_the_middleware():
    assert error_log.ErrorCaptureMiddleware in [m.cls for m in main.app.user_middleware]


# --- nothing secret --------------------------------------------------------------------

SAVED = {
    "serpapi_key": "sk-serp-0123456789", "proxy_checker_token": "tok/with+odd=chars",
    "oxylabs_password": "p@ss\"word\\9", "dataforseo_login": "someone@company.example",
    "ai_vertex_service_account_json": json.dumps({"private_key": "-----BEGIN\nMIIEsecret\n-----END", "type": "x"}),
    # Not credentials: these may be in an error's text.
    "prompt__serp_difficulty": "judge this page", "proxy_checker_url": "https://checker.example/api",
    "ai_max_output_tokens": "8192000", "oxylabs_x_key": "ab",
}


@pytest.fixture
def secrets_saved(Session):
    with Session() as s:
        for key, value in SAVED.items():
            s.add(AppSetting(key=key, value=value))
        s.commit()


def test_no_saved_credential_is_ever_stored_wherever_it_turns_up(secrets_saved, running):
    leaks = [SAVED["serpapi_key"], SAVED["proxy_checker_token"], SAVED["oxylabs_password"],
             SAVED["dataforseo_login"], "-----BEGIN\nMIIEsecret\n-----END"]
    for n, leak in enumerate(leaks):
        logged_exception(f"call {'abcde'[n]} failed: %s", leak, about=f"{'abcde'[n]} refused {leak} {json.dumps(leak)} {leak!r}")
    stored = groups(running)
    assert len(stored) == len(leaks)
    kept = " ".join(g.message + g.traceback + json.dumps(g.recent) for g in stored)
    for leak in leaks:
        for form in (leak, json.dumps(leak)[1:-1]):
            assert form not in kept, form
    assert kept.count("<REDACTED>") >= len(leaks)


def test_what_is_not_a_credential_stays_readable(secrets_saved, running):
    log.error("the checker at %s refused: judge this page, 8192000, ab", SAVED["proxy_checker_url"])
    (g,) = groups(running)
    assert g.message == "the checker at https://checker.example/api refused: judge this page, 8192000, ab"


@pytest.mark.parametrize("text,gone", [
    ("GET https://api.example/search?api_key=abc123def&q=x", "abc123def"),
    ("https://user:hunter2pass@proxy.example:8000", "hunter2pass"),
    ("headers: {'Authorization': 'Bearer eyJhbGciOi.J9'}", "eyJhbGciOi.J9"),
    ("Authorization: Basic dXNlcjpwYXNz", "dXNlcjpwYXNz"),
    ("{'X-Api-Key': 'zzz-999-yyy'}", "zzz-999-yyy"),
    ("OperationalError: locked\n[SQL: UPDATE app_settings SET value=?]\n"
     "[parameters: ('brand-new-token', 'brightdata_token')]\n(Background on this error at: …)", "brand-new-token"),
])
def test_credentials_are_taken_out_by_their_shape_too(text, gone):
    """Also one that is not saved (yet): the failing save of a new token."""
    cleaned = error_log.clean(text, [])
    assert gone not in cleaned and "<" in cleaned


# --- never in the way ---------------------------------------------------------------------

def test_logging_inside_an_open_transaction_does_not_wait_for_it(running):
    """SQLite has one writer. A handler writing where it was called would wait,
    on the event loop, for the very transaction its caller has open."""
    with running() as s:
        s.add(AppSetting(key="some_setting", value="x"))
        s.flush()                                # the write lock is held from here
        began = time.monotonic()
        logged_exception("failed half-way")
        assert time.monotonic() - began < 0.5
        s.commit()
    (g,) = groups(running)
    assert g.message == "failed half-way"


def test_more_than_fits_is_dropped_and_said(Session, monkeypatch):
    monkeypatch.setattr(error_log, "_queue", error_log.queue.Queue(maxsize=5))
    monkeypatch.setattr(error_log, "_dropped", 0)
    monkeypatch.setattr(error_log, "_writer", threading.current_thread())   # "running", writing nothing yet
    handler = error_log.LogCapture()
    for n in range(12):
        handler.emit(log.makeRecord(log.name, logging.ERROR, __file__, 1, f"error {'abcdefghijkl'[n]}", (), None))
    monkeypatch.setattr(error_log, "_writer", None)
    error_log.start()
    stored = groups(Session)
    assert len(stored) == 6
    assert any(g.message.startswith("7 more error(s) came faster") for g in stored)


def test_a_record_that_cannot_be_rendered_breaks_nothing(running):
    log.error("%d items", "not a number")        # logging itself swallows this; so must the capture
    log.error("the next one is kept")
    assert [g.message for g in groups(running)] == ["the next one is kept"]


def test_nothing_is_captured_while_it_is_not_running(Session):
    logged_exception("a script, a test")
    with Session() as s:
        assert s.query(ErrorGroup).count() == 0


def test_stopping_writes_what_is_waiting_and_takes_the_handlers_off(Session):
    before = [list(logging.getLogger(n).handlers) for n in ("app", "")]
    error_log.start()
    error_log.start()                            # twice is once
    assert threading.excepthook is error_log._thread_hook
    for n in range(30):
        log.error("error %s", "x")
    (g,) = groups(Session)
    assert g.count == 30
    assert [list(logging.getLogger(n).handlers) for n in ("app", "")] == before


def add_group(db, n, at):
    db.add(ErrorGroup(fingerprint=f"{n:040x}", source="log", level="error", logger="app", message=str(n),
                      count=1, first_at=at, last_at=at))


def test_a_month_old_leaves_and_so_does_what_is_beyond_the_limit(db, monkeypatch):
    def group(n, at):
        add_group(db, n, at)
    group(1, NOW - timedelta(days=30, seconds=1))
    group(7, NOW - timedelta(days=30) + timedelta(seconds=1))       # not a second early
    for n in range(2, 7):
        group(n, NOW - timedelta(hours=n))
    db.commit()
    assert error_log.prune(db, NOW) == 1
    assert db.query(ErrorGroup).filter(ErrorGroup.message == "7").delete() == 1
    db.commit()
    monkeypatch.setattr(error_log, "MAX_GROUPS", 3)
    assert error_log.prune(db, NOW) == 2
    assert [g.message for g in db.query(ErrorGroup).order_by(ErrorGroup.last_at.desc())] == ["2", "3", "4"]


def test_a_flood_of_kinds_is_bounded_while_it_is_written(Session, monkeypatch):
    """Not only by the daily prune."""
    monkeypatch.setattr(error_log, "MAX_GROUPS", 5)
    monkeypatch.setattr(error_log, "_SLACK", 2)
    with Session() as s:
        for n in range(40):
            error_log.write(s, [error_log.Captured(NOW + timedelta(minutes=n), "log", "error", "app", f"kind {n}", "", {}, f"{n:040x}")])
            assert s.query(ErrorGroup).count() <= 7
        assert s.query(ErrorGroup).order_by(ErrorGroup.last_at.desc()).first().message == "kind 39"


def test_how_long_it_is_kept_is_chosen_and_shortening_it_deletes_now(api, db, monkeypatch):
    monkeypatch.setattr(error_log, "_now", lambda: NOW)
    for n, days in enumerate((1, 10, 20, 29), start=1):
        add_group(db, n, NOW - timedelta(days=days))
    db.commit()
    got = api.get("/errors?days=0").json()
    assert (got["retention_days"], got["retention_options"], len(got["groups"])) == (30, [7, 15, 30, 90], 4)
    assert api.put("/errors/retention", json={"days": 15}).json() == {"retention_days": 15}
    assert [g.message for g in db.query(ErrorGroup).order_by(ErrorGroup.id)] == ["1", "2"]
    assert api.get("/errors").json()["retention_days"] == 15
    assert error_log.prune(db, NOW + timedelta(days=6)) == 1        # and from then on
    for bad in (0, 14, 3650, -1):
        assert api.put("/errors/retention", json={"days": bad}).status_code == 400
    db.get(AppSetting, error_log.KEY_RETENTION).value = "nonsense"
    db.commit()
    assert api.get("/errors").json()["retention_days"] == 30


def test_nothing_older_than_is_kept_is_listed_and_runs_and_sends_are_not_deleted(api, db, world, monkeypatch):
    monkeypatch.setattr(error_log, "_now", lambda: NOW)
    before = (db.query(JobRun).count(), db.query(ToolDelivery).count())
    db.query(JobRun).update({JobRun.finished_at: NOW - timedelta(days=8)}, synchronize_session=False)
    db.query(ToolDelivery).update({ToolDelivery.sent_at: NOW - timedelta(days=8)}, synchronize_session=False)
    db.commit()
    assert {"run", "send"} <= set(by_source(api, days=0))
    api.put("/errors/retention", json={"days": 7})
    for days in (0, 7, 3650):
        assert not {"run", "send"} & set(by_source(api, days=days))
    assert (db.query(JobRun).count(), db.query(ToolDelivery).count()) == before


def test_marks_leave_too_but_never_while_one_may_still_hide_something(db, monkeypatch):
    monkeypatch.setattr(error_log, "_now", lambda: NOW)          # set_retention prunes by the clock
    longest = max(error_log.RETENTION_OPTIONS)
    db.add(ErrorDismissal(key="run:aa", dismissed_at=NOW - timedelta(days=longest, seconds=1)))
    db.add(ErrorDismissal(key="run:bb", dismissed_at=NOW - timedelta(days=longest) + timedelta(seconds=1)))
    db.commit()
    error_log.set_retention(db, 7)               # however short it is now
    error_log.prune(db, NOW)
    assert [d.key for d in db.query(ErrorDismissal)] == ["run:bb"]


# --- the page ---------------------------------------------------------------------------------

@pytest.fixture
def api(db, monkeypatch):
    monkeypatch.setattr(errors, "_now", lambda: NOW)
    main.app.dependency_overrides[get_db] = lambda: db
    yield TestClient(main.app)
    main.app.dependency_overrides.clear()


@pytest.fixture
def world(db):
    """A project with a failing nightly job, a refused Proxy Checker and a
    rotator that does not answer."""
    p = Project(name="P", domains=["a.example"])
    db.add(p)
    db.flush()
    job = Job(name="nightly", project_id=p.id, keywords=["q"])
    db.add(job)
    db.flush()
    for days in range(5):
        at = NOW - timedelta(days=days, hours=1)
        db.add(JobRun(job_id=job.id, status="failed", started_at=at, finished_at=at, provider="serpapi",
                      error=f"{20 - days}/20 queries failed — [google] timeout after {30 + days}s"))
    db.add(JobRun(job_id=job.id, status="running", started_at=NOW, error="so far"))
    for n in range(1152):
        db.add(ToolDelivery(tool=pc.TOOL, project_id=p.id, trigger="daily", geo="KZ" if n % 2 else "KG", domains=[],
                            ok=False, status_code=403, response=f"<html>403 request {n:08x}</html>",
                            sent_at=NOW - timedelta(minutes=n)))
    db.add(ToolDelivery(tool=pc.TOOL, project_id=p.id, trigger="daily", geo="KZ", domains=[], ok=True,
                        status_code=200, response="{}", sent_at=NOW))
    db.add(AmpEndpoint(project_id=p.id, url="https://rotator.example/api", ok=False, error="ConnectError",
                       fetched_at=NOW - timedelta(hours=2)))
    db.add(AmpEndpoint(project_id=p.id, url="https://demo-rotator.invalid/api/", ok=False, error="ConnectError",
                       fetched_at=NOW))
    db.add(ErrorGroup(fingerprint="ab" * 20, source="log", level="warning", logger="app.tasks", message="retrying",
                      traceback="", count=3, first_at=NOW - timedelta(days=2), last_at=NOW - timedelta(hours=3), recent=[]))
    db.commit()
    return p


def by_source(api, days=7):
    out = {}
    for g in api.get(f"/errors?days={days}").json()["groups"]:
        out.setdefault(g["source"], []).append(g)
    return out


def test_every_source_is_listed_one_row_a_kind_with_how_many(api, world):
    got = by_source(api)
    (run,), (send,), (amp,), (server,) = got["run"], got["send"], got["amp"], got["server"]
    assert (run["count"], run["job"], run["project"]) == (5, "nightly", "P")
    assert run["message"].startswith("20/20") and run["run_id"]       # the latest of them
    assert (send["count"], send["status_code"], send["geos"]) == (1152, 403, ["KG", "KZ"])
    assert (amp["rotator"], amp["message"]) == ("rotator.example", "ConnectError")   # and not the demo's
    assert (server["level"], server["count"]) == ("warning", 3)
    assert [g["last_at"] for g in sorted(sum(got.values(), []), key=lambda g: g["last_at"], reverse=True)] == [
        g["last_at"] for g in api.get("/errors").json()["groups"]]


def test_the_period_is_when_it_last_happened_and_counts_what_is_in_it(api, world):
    (run,) = by_source(api, days=2)["run"]
    assert run["count"] == 2
    (run,) = by_source(api, days=0)["run"]
    assert run["count"] == 5


def test_marked_as_dealt_with_it_is_away_until_it_happens_again(api, db, world, monkeypatch):
    keys = {g["source"]: g["key"] for g in api.get("/errors").json()["groups"]}
    assert api.get("/errors/summary").json()["open"] == 3             # the warning does not count
    assert api.post("/errors/dismiss", json={"keys": list(keys.values())}).status_code == 200
    assert api.get("/errors/summary").json()["open"] == 0
    assert all(g["dismissed_at"] for g in api.get("/errors").json()["groups"])

    monkeypatch.setattr(errors, "_now", lambda: NOW + timedelta(hours=6))
    db.add(ToolDelivery(tool=pc.TOOL, project_id=world.id, trigger="daily", geo="UZ", domains=[], ok=False,
                        status_code=403, response="<html>403 request deadbeef</html>", sent_at=NOW + timedelta(hours=5)))
    db.commit()
    again = {g["source"]: g["dismissed_at"] for g in api.get("/errors").json()["groups"]}
    assert again["send"] is None and again["run"] and again["amp"]
    assert api.get("/errors/summary").json()["open"] == 1

    assert api.post("/errors/restore", json={"keys": [keys["run"]]}).status_code == 200
    assert api.get("/errors/summary").json()["open"] == 2


def test_marking_twice_is_once_and_a_stranger_key_is_refused(api, db, world):
    key = api.get("/errors").json()["groups"][0]["key"]
    api.post("/errors/dismiss", json={"keys": [key, key]})
    api.post("/errors/dismiss", json={"keys": [key]})
    assert db.query(ErrorDismissal).count() == 1
    for bad in ({"keys": []}, {"keys": ["x"]}, {"keys": ["run:zz"]}, {"keys": ["server:" + "a" * 41]}):
        assert api.post("/errors/dismiss", json=bad).status_code in (400, 422)


def test_what_is_in_the_trash_is_not_listed(api, db, world):
    world.deleted_at = NOW
    db.commit()
    assert set(by_source(api)) == {"server"}


def test_a_credential_in_an_older_run_or_send_is_taken_out_on_the_way(api, db, world):
    db.add(AppSetting(key="brightdata_token", value="old-secret-token"))
    db.query(JobRun).filter(JobRun.status == "failed").update(
        {JobRun.error: "refused old-secret-token"}, synchronize_session=False)
    db.commit()
    assert "old-secret-token" not in api.get("/errors?days=0").text


def test_one_of_the_servers_in_full(api, db):
    db.add(ErrorGroup(fingerprint="cd" * 20, source="log", level="error", logger="app", message="m", traceback="Traceback …",
                      count=2, first_at=NOW, last_at=NOW, recent=[{"at": "1"}, {"at": "2"}]))
    db.commit()
    got = api.get(f"/errors/server/{'cd' * 20}").json()
    assert got["traceback"] == "Traceback …" and [r["at"] for r in got["recent"]] == ["2", "1"]
    assert api.get("/errors/server/nothing").status_code == 404
