"""Deleting a project (user, 2026-11-30): into the trash — hidden, its schedules
paused, 30 days to restore it — with its name typed to confirm, and a full
cleanup when it goes for good."""
import re
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import amp_rotator, demo_seed, group_checks, main, scheduler, trash
from app import proxy_checker as pc
from app.db import Base, get_db
from app.live_projects import IN_TRASH
from app.models import AmpEndpoint, CheckGroup, DomainProxyCheckLog, Job, JobRun, Project, Result, ToolDelivery
from app.routers import project_positions as pp
from app.routers import projects, tools
from app.schemas import ProjectCreate
from app.visibility import DEFAULT_WEIGHTS

NOW = datetime(2026, 11, 29, 9, 0)
PERIOD = ("2026-11-01T00:00:00", "2026-12-01T00:00:00")


class Ticks:
    """The scheduler, as far as these need it: which ticks are set."""
    timezone = "UTC"

    def __init__(self):
        self.ids = set()

    def add_job(self, *_args, id, **_kw):
        self.ids.add(id)

    def remove_job(self, id):
        self.ids.remove(id)                     # as APScheduler: an unknown one raises

    def get_jobs(self):
        return [type("Tick", (), {"id": i}) for i in sorted(self.ids)]

    def get_job(self, _id):
        return None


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
    for module in (scheduler, trash, pc, amp_rotator, group_checks):
        monkeypatch.setattr(module, "SessionLocal", Session)
    monkeypatch.setattr(pp, "get_visibility_weights", lambda: DEFAULT_WEIGHTS)
    with Session() as session:
        yield session


@pytest.fixture
def client(db):
    main.app.dependency_overrides[get_db] = lambda: db
    yield TestClient(main.app)                  # no `with`: the app is not started
    main.app.dependency_overrides.clear()


@pytest.fixture
def full(db, ticks):
    """A project with something of everything (the demo's), every schedule it
    can have switched on, and another project beside it."""
    other = demo_seed.seed(db, NOW)
    other.name, other.domains = "Other", ["other.example"]
    db.commit()
    p = demo_seed.seed(db, NOW)
    p.proxy_checker_mode, p.proxy_checker_time = "daily", "05:00"
    job = db.query(Job).filter(Job.project_id == p.id).one()
    job.cron, job.schedule_enabled = "0 6 * * *", True
    db.commit()
    scheduler.upsert_schedule(job)
    scheduler.reload_tool_schedules(db)
    for group in db.query(CheckGroup):
        group_checks.schedule(group)
    return p


def own_ticks(db, p):
    job = db.query(Job).filter(Job.project_id == p.id).one()
    endpoint = db.query(AmpEndpoint).filter(AmpEndpoint.project_id == p.id).one()
    return {f"job-{job.id}", f"proxy-checker-{p.id}", f"amp-rotator-{endpoint.id}",
            *(f"check-group-{i}" for (i,) in db.query(CheckGroup.id).filter_by(project_id=p.id, paused=False))}


def without_late(ticks):
    """Without the one-off checks for a moment missed while the app was off:
    how many there are depends on today's date."""
    return {t for t in ticks.ids if not t.endswith("-late")}


def rows_filed_under(db, project_id):
    """Every table with a project_id, also the ones added after this was written."""
    out = {}
    for table in Base.metadata.tables.values():
        if "project_id" in table.c:
            out[table.name] = db.execute(
                select(func.count()).select_from(table).where(table.c.project_id == project_id)).scalar()
    return out


# --- the confirmation ----------------------------------------------------------

def test_nothing_is_deleted_without_the_projects_name(client, db, full):
    for body in (None, {}, {"confirm": ""}, {"confirm": "Other"}, {"confirm": full.name[:-1]}):
        kw = {} if body is None else {"json": body}
        assert client.request("DELETE", f"/projects/{full.id}", **kw).status_code in (400, 422)
    db.expire_all()
    assert full.deleted_at is None


def test_the_name_is_matched_whatever_its_case_and_spacing():
    assert trash.same_name("  демо:  AMP И блокировки ", "ДЕМО: AMP и блокировки")
    assert not trash.same_name("ДЕМО", "ДЕМО: AMP и блокировки")
    assert not trash.same_name("   ", "   ")


def test_the_confirmation_lists_what_there_is(client, full):
    got = client.get(f"/projects/{full.id}/deletion").json()
    assert got["days"] == 30
    c = got["contents"]
    assert (c["jobs"], c["runs"], c["results"]) == (1, 18, 1080)
    assert c["scheduled_jobs"] == [demo_seed.JOB_NAME] and c["sends_on_schedule"] is True
    assert (c["domains"], c["geos"], c["clusters"], c["notes"]) == (3, 2, 2, True)
    assert (c["amp_endpoints"], c["amp_history"], c["answers"], c["sends"]) == (1, 53, 245, 58)


# --- in the trash: hidden ------------------------------------------------------

def test_it_is_gone_from_every_list_and_page_and_is_listed_in_the_trash(client, db, full):
    pid, endpoint = full.id, db.query(AmpEndpoint).filter(AmpEndpoint.project_id == full.id).one().id
    assert client.request("DELETE", f"/projects/{pid}", json={"confirm": full.name}).status_code == 200

    assert [p["name"] for p in client.get("/projects").json()] == ["Other"]
    assert pid not in [j["project_id"] for j in client.get("/jobs").json()["items"]]
    assert client.get(f"/jobs?project_id={pid}").json()["total"] == 0
    assert pid not in [p["id"] for p in client.get("/settings/tools/proxy-checker").json()["projects"]]
    assert pid not in [e["project_id"] for e in client.get("/settings/tools/amp-rotator").json()["endpoints"]]
    for path in ("", "/positions", "/positions/average", "/blocks", "/blocks/failing", "/amp-domains",
                 "/serp-csv", "/deletion"):
        r = client.get(f"/projects/{pid}{path}")
        assert (r.status_code, r.json()["detail"]) == (404, IN_TRASH), path
    assert client.post(f"/settings/tools/amp-rotator/endpoints/{endpoint}/fetch").status_code == 404

    bin_ = client.get("/projects/trash").json()
    assert [p["name"] for p in bin_["projects"]] == [demo_seed.NAME]
    entry = bin_["projects"][0]
    gap = datetime.fromisoformat(entry["expires_at"]) - datetime.fromisoformat(entry["deleted_at"])
    assert gap == timedelta(days=30)


def test_its_name_stays_taken_and_the_message_says_where(db, full):
    for name in (full.name, full.name.upper()):  # Cyrillic: SQLite's lower() does not fold it
        with pytest.raises(HTTPException) as e:
            projects.create_project(ProjectCreate(name=name, domains=["a.example"]), db)
        assert e.value.status_code == 409 and "already exists" in e.value.detail
    trash.move_to_trash(db, full)
    with pytest.raises(HTTPException) as e:
        projects.create_project(ProjectCreate(name=full.name.upper(), domains=["a.example"]), db)
    assert e.value.status_code == 409 and "trash" in e.value.detail


# --- in the trash: quiet ---------------------------------------------------------

def test_every_schedule_is_taken_off_and_put_back_on_restore(db, ticks, full):
    mine = own_ticks(db, full)
    before = set(ticks.ids)
    assert mine <= before
    trash.move_to_trash(db, full)
    assert ticks.ids == before - mine            # the other project's stay
    trash.restore(db, full)
    assert ticks.ids == before


# The two halves of a restart, each alone: either would hide a break in the other.

def test_a_restart_does_not_set_its_schedules_again(db, ticks, full):
    mine = own_ticks(db, full)
    trash.move_to_trash(db, full)
    others = set(ticks.ids)
    scheduler.reload_all_schedules(db)
    scheduler.reload_tool_schedules(db)
    group_checks.resume()
    assert without_late(ticks) == others and not ticks.ids & mine


def test_a_restart_takes_off_the_ones_left_in_the_job_store(db, ticks, full):
    trash.move_to_trash(db, full)
    others = set(ticks.ids)
    ticks.ids |= own_ticks(db, full)
    scheduler.reload_all_schedules(db)           # the job's own: upsert_schedule takes it off
    scheduler.prune_amp_rotator_schedules(db)
    scheduler.prune_project_schedules(db)
    group_checks.resume()
    job = db.query(Job).filter(Job.project_id == full.id).one()
    assert without_late(ticks) - {f"job-{job.id}"} == others and f"job-{job.id}" not in ticks.ids


def test_a_tick_already_on_its_way_starts_no_scan_and_sends_nothing(db, full, monkeypatch):
    sent, asked, ran = [], [], []
    monkeypatch.setattr(pc, "deliver_engines", lambda *a, **k: sent.append(a) or [])
    monkeypatch.setattr(amp_rotator, "fetch", lambda url, user, password, domains, client=None: (
        asked.append(list(domains)), amp_rotator.Fetched(False, None, {}, "not asked"))[1])
    monkeypatch.setattr(amp_rotator, "credentials", lambda: ("login", "password"))
    monkeypatch.setattr(scheduler, "run_job_sync", ran.append)
    job = db.query(Job).filter(Job.project_id == full.id).one()
    endpoint = db.query(AmpEndpoint).filter(AmpEndpoint.project_id == full.id).one()
    run = db.query(JobRun).filter(JobRun.job_id == job.id).first()
    full.proxy_checker_mode = "after_run"
    db.commit()
    runs = db.query(JobRun).count()

    pc.after_run(run.id)
    assert len(sent) == 1                        # it would, were it not in the trash
    sent.clear()
    trash.move_to_trash(db, full)
    scheduler._scheduled_callable(job.id)
    pc.after_run(run.id)
    pc.daily_send(full.id)
    pc.direct_check(full.id)
    amp_rotator.daily_refresh(endpoint.id)
    amp_rotator.refresh_due()
    assert (sent, ran, db.query(JobRun).count()) == ([], [], runs)
    assert asked in ([], [["other.example"]])    # the live project's rotator, if it is due


def test_a_job_of_it_cannot_be_run_or_filed_into_it(client, db, full):
    job = db.query(Job).filter(Job.project_id == full.id).one()
    trash.move_to_trash(db, full)
    r = client.post(f"/jobs/{job.id}/run")
    assert (r.status_code, r.json()["detail"]) == (409, IN_TRASH)
    r = client.post("/jobs", json={"name": "new", "project_id": full.id, "keywords": ["q"]})
    assert (r.status_code, r.json()["detail"]) == (400, IN_TRASH)


# --- back out of it --------------------------------------------------------------

def test_restored_it_is_exactly_what_it_was(client, db, full):
    def everything():
        db.expire_all()
        project = {c.name: getattr(full, c.name) for c in Project.__table__.columns if c.name != "updated_at"}
        return project, rows_filed_under(db, full.id), db.query(JobRun).count(), db.query(Result).count()

    before = everything()
    client.request("DELETE", f"/projects/{full.id}", json={"confirm": full.name})
    assert client.post(f"/projects/{full.id}/restore").json() == {"ok": True}
    assert everything() == before
    assert client.post(f"/projects/{full.id}/restore").status_code == 404     # no longer there


def test_running_the_demo_script_brings_the_demo_back(db, full):
    trash.move_to_trash(db, full)
    assert demo_seed.seed(db, NOW).deleted_at is None


# --- for good ----------------------------------------------------------------------

def test_for_good_everything_of_its_own_goes_and_its_jobs_stay(client, db, ticks, full):
    pid, name = full.id, full.name
    other = db.query(Project).filter(Project.name == "Other").one().id
    beside, runs, results = rows_filed_under(db, other), db.query(JobRun).count(), db.query(Result).count()
    job_id = db.query(Job).filter(Job.project_id == pid).one().id
    client.request("DELETE", f"/projects/{pid}", json={"confirm": name})
    assert client.request("DELETE", f"/projects/{pid}/forever", json={"confirm": "Other"}).status_code == 400
    assert client.request("DELETE", f"/projects/{pid}/forever", json={"confirm": name}).json() == {
        "ok": True, "jobs_ungrouped": 1}

    db.expire_all()
    assert db.get(Project, pid) is None
    assert not any(rows_filed_under(db, pid).values()), rows_filed_under(db, pid)
    # The job, its runs and results are kept; it starts nothing by itself.
    job = db.get(Job, job_id)
    assert (job.project_id, job.schedule_enabled) == (None, False)
    assert (db.query(JobRun).count(), db.query(Result).count()) == (runs, results)
    assert not {t for t in ticks.ids if t in (f"job-{job_id}", f"proxy-checker-{pid}")}
    assert rows_filed_under(db, other) == beside


def test_the_next_project_to_get_its_id_starts_empty(db, full):
    newest = projects.create_project(ProjectCreate(name="Newest", domains=["site-one.example"]), db).id
    db.add(ToolDelivery(tool=pc.TOOL, project_id=newest, trigger="manual", geo="KZ", domains=["x"], sent_at=NOW))
    db.add(DomainProxyCheckLog(project_id=newest, geo="KZ", domain="site-one.example",
                               statuses={"KZ - A": "FAIL"}, checked_at=NOW))
    db.commit()
    project = db.get(Project, newest)
    trash.move_to_trash(db, project)
    trash.purge(db, project)
    again = projects.create_project(ProjectCreate(name="Brand new", domains=["site-one.example"]), db).id
    assert again == newest                       # the id really is handed out again
    assert not any(rows_filed_under(db, again).values())
    assert tools.project_blocks_failing(again, *PERIOD, db)["rows"] == []


def test_while_it_is_in_the_trash_its_id_is_not_handed_out(db, full):
    trash.move_to_trash(db, full)
    assert projects.create_project(ProjectCreate(name="New", domains=["a.example"]), db).id != full.id


def test_it_goes_by_itself_after_thirty_days_and_not_before(db, full):
    pid = full.id
    trash.move_to_trash(db, full, now=NOW)
    assert trash.purge_expired(db, NOW + timedelta(days=30) - timedelta(seconds=1)) == 0
    assert db.get(Project, pid) is not None
    assert trash.purge_expired(db, NOW + timedelta(days=30)) == 1
    assert db.get(Project, pid) is None and db.query(Project).count() == 1


def test_only_what_is_in_the_trash_can_be_deleted_for_good(client, db, full):
    with pytest.raises(ValueError):
        trash.purge(db, full)
    r = client.request("DELETE", f"/projects/{full.id}/forever", json={"confirm": full.name})
    assert r.status_code == 404
    assert trash.purge_expired(db, NOW + timedelta(days=9999)) == 0
    assert db.get(Project, full.id) is not None


# --- nothing new slips past it -------------------------------------------------------

def test_no_new_raw_lookup_of_a_project():
    """A lookup by id that does not go through live_projects would show, or act
    for, a project that is in the trash. Add one here only if it must see it."""
    allowed = {"live_projects.py": 2, "routers/trash.py": 1,
               # Both after a check of the same request: see amp router's
               # _get_endpoint, and project_positions().
               "amp_rotator.py": 1, "routers/project_positions.py": 1,
               # Reading old answers again: history, the trash's included.
               "proxy_checker.py": 1}
    root = Path(trash.__file__).parent
    found = {}
    for f in root.rglob("*.py"):
        n = len(re.findall(r"\.get\(\s*Project\s*,", f.read_text(encoding="utf-8")))
        if n:
            found[f.relative_to(root).as_posix()] = n
    assert found == allowed
