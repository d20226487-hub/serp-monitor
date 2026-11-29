"""Upload a SERP export (CSV) to a project: it becomes a run of the project,
like any other. See ../serp_csv.py for the file and the rules.

The project's "CSV uploads" tab lists them and can remove one (user,
2026-10-14: "a short log of uploads", with "delete an upload"): a wrong file,
or the right file dated on the wrong day."""
from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy import func, insert
from sqlalchemy.orm import Session

from .. import serp_csv
from ..db import get_db
from ..models import Job, JobRun, Project, Result, ToolDelivery
from ..proxy_checker import after_run as proxy_checker_after_run
from ..proxy_checker import auto_after_run, effective_mode

router = APIRouter(tags=["projects"])

PROVIDER = "csv"
MAX_BYTES = 20 * 1024 * 1024
#: Rows written at a time: an upload goes into the database as it is read, so
#: memory holds a batch, not the file's rows (a 20 MB file is ~250k of them).
WRITE_BATCH = 5000


def _countries() -> tuple[dict[str, str], dict[str, str]]:
    """(name or code → ISO code, ISO code → the name to show). Google's list
    of countries when it is mirrored, and the time-zone database's — two
    spellings of the same countries are better than one."""
    pairs: list[tuple[str, str]] = []
    try:
        import pytz
        pairs += [(name, code) for code, name in pytz.country_names.items()]
    except Exception:  # noqa: BLE001 - names from one list are still names
        pass
    try:
        from ..provider_locations import MirrorSession, ProviderLocation
        with MirrorSession() as m:
            pairs += [(n, c) for n, c in m.query(ProviderLocation.name, ProviderLocation.country_code).filter(
                ProviderLocation.provider == "google", ProviderLocation.location_type == "Country").all()]
    except Exception:  # noqa: BLE001 - no mirror yet: the other list stands in
        pass
    names = {code.upper(): name for name, code in pairs if name and code}
    return serp_csv.countries_index(pairs), names


def _checked_at(checked_on: str | None, tz: int) -> datetime:
    """When the SERPs were read, as naive UTC. Today means now; an earlier day
    means noon of that day on the uploader's clock — an export says which day
    it is of, not which minute."""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    local_today = (now + timedelta(minutes=tz)).date()
    if not checked_on:
        return now
    try:
        day = date.fromisoformat(checked_on)
    except ValueError:
        raise HTTPException(400, "The date must be YYYY-MM-DD")
    if day > local_today:
        raise HTTPException(400, "The date of the check cannot be in the future.")
    if day == local_today:
        return now
    return datetime(day.year, day.month, day.day, 12, 0) - timedelta(minutes=tz)


def _job(db: Session, project: Project) -> Job:
    """The project's one job that uploads are filed under."""
    job = db.query(Job).filter(Job.project_id == project.id, Job.provider == PROVIDER).order_by(Job.id).first()
    if job is None:
        job = Job(name=f"CSV — {project.name}", project_id=project.id, provider=PROVIDER, mode="serp",
                  keywords=[], engines=[], devices=[], locations=[], languages=[], google_domains=[],
                  scrape_fields=["url"], top_n=10, schedule_enabled=False)
        db.add(job)
        db.flush()
    return job


def _union(have: list, more: list) -> list:
    return list(have or []) + [x for x in more if x not in (have or [])]


@router.post("/projects/{project_id}/serp-csv")
def upload_serp_csv(
    project_id: int,
    background: BackgroundTasks,
    file: UploadFile = File(...),
    engine: Literal["google", "yandex"] = Form("google"),
    device: Literal["mobile", "desktop"] = Form("mobile"),
    checked_on: str | None = Form(None, description="The day the SERPs were read, YYYY-MM-DD on the uploader's clock"),
    tz: int = Form(0, ge=-840, le=840, description="The uploader's offset from UTC, minutes east"),
    db: Session = Depends(get_db),
):
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(404)
    # A plain `def`, so this runs off the event loop: reading, parsing and a
    # few thousand inserts must not stall every other request meanwhile.
    raw = file.file.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise HTTPException(413, "The file is larger than 20 MB.")
    countries, names = _countries()
    text = serp_csv.decode(raw)
    del raw
    when = _checked_at(checked_on, tz)
    job = _job(db, project)
    # The run first, its counts after: the rows go in as they are read, a
    # batch at a time, so a large file never sits in memory as rows — the
    # whole upload is still one transaction, and none of it is kept when it
    # turns out to have nothing to keep.
    run = JobRun(job_id=job.id, status="done", triggered_by="manual", phase="scrape", provider=PROVIDER,
                 started_at=when, finished_at=when,
                 # The day above is the day the SERPs were read; this is now.
                 uploaded_at=datetime.now(timezone.utc).replace(tzinfo=None),
                 queries_total=0, queries_done=0, queries_failed=0)
    db.add(run)
    db.flush()
    report = serp_csv.Report()
    keywords: set[str] = set()
    queries: set[tuple[str, str]] = set()
    per_geo: Counter[str] = Counter()
    deepest = 0
    batch: list[dict] = []
    try:
        for r in serp_csv.rows(text, countries, report):
            batch.append(dict(
                run_id=run.id, keyword=r.keyword, engine=engine, device=device,
                # Country-level: the export names a country and nothing finer.
                location=names.get(r.geo, r.geo), country_code=r.geo.lower(), language=None, google_domain=None,
                position=r.position, url=r.url, title=None, description=None, domain=r.domain, shown_host=None,
                provider=PROVIDER))
            keywords.add(r.keyword)
            queries.add((r.keyword, r.geo))
            per_geo[r.geo] += 1
            deepest = max(deepest, r.position)
            if len(batch) >= WRITE_BATCH:
                db.execute(insert(Result), batch)
                batch.clear()
    except serp_csv.MissingColumns as e:
        db.rollback()
        found = ", ".join(e.found) or "none"
        raise HTTPException(400, f"The file has no column for: {', '.join(e.missing)}. Columns found: {found}.")
    if batch:
        db.execute(insert(Result), batch)
    del text, batch
    report_out = {
        "empty": report.empty,
        "unknown_geos": dict(report.unknown),
        "bad": [{"line": line, "why": why} for line, why in report.bad],
        "bad_total": report.bad_total,
    }
    rows_total = sum(per_geo.values())
    if not rows_total:
        db.rollback()
        raise HTTPException(400, {"message": "No rows could be read from the file.", **report_out})

    geos = sorted(per_geo)
    geo_rows = {g: per_geo[g] for g in geos}
    # The upload's countries become GEOs of the project, as its keywords become
    # the project's keywords. Which GEOs are SENT to the Proxy Checker is a
    # separate choice and is not touched: with "all" chosen a new GEO is sent
    # too, with a narrower choice it is added switched off.
    saved_geos, geos_added = serp_csv.with_geos(project.geos, geos)
    if geos_added:
        project.geos = saved_geos
    # The job describes everything it has ever been given, so the project's
    # keywords, locations and engines include the uploaded ones.
    job.keywords = _union(job.keywords, sorted(keywords))
    job.engines = _union(job.engines, [engine])
    job.devices = _union(job.devices, [device])
    have = {(loc or {}).get("country_code") for loc in job.locations or []}
    job.locations = list(job.locations or []) + [
        {"canonical_name": names.get(g, g), "name": names.get(g, g), "country_code": g.lower(), "target_type": "Country"}
        for g in geos if g.lower() not in have
    ]
    job.top_n = max(job.top_n or 10, deepest)
    run.queries_total = run.queries_done = len(queries)
    # For the uploads log: the file and what became of it.
    run.upload = {
        "file_name": (file.filename or "")[:255] or None,
        "engine": engine, "device": device,
        "rows": rows_total, "queries": len(queries),
        "geos": geo_rows,
        "empty": report.empty, "unknown_geos": dict(report.unknown),
        "bad_total": report.bad_total, "geos_added": geos_added,
    }
    db.commit()
    # An upload is a run (the user: "the CSV upload will equal прогон"): the
    # Proxy Checker hears about it as it does about any other, after the
    # answer to this request — its check can take minutes.
    background.add_task(proxy_checker_after_run, run.id)
    return {
        "run_id": run.id, "job_id": job.id, "checked_at": when,
        "rows": rows_total, "queries": len(queries),
        "keywords": len(keywords),
        "geos": geo_rows,
        "engine": engine, "device": device,
        # Whether this project sends to the Proxy Checker after a run — set
        # so, or following the global switch while it is on.
        "proxy_checker_after": effective_mode(project.proxy_checker_mode, auto_after_run()) == "after_run",
        # Countries of this file that were not GEOs of the project and are now.
        "geos_added": geos_added,
        **report_out,
    }


# --- the uploads log ---------------------------------------------------------

def _upload_runs(db: Session, project: Project) -> list[JobRun]:
    """The project's uploads: the runs of its upload job(s)."""
    job_ids = [j for (j,) in db.query(Job.id).filter(Job.project_id == project.id, Job.provider == PROVIDER).all()]
    return db.query(JobRun).filter(JobRun.job_id.in_(job_ids or [-1])).all()


def _from_results(db: Session, run_ids: list[int]) -> dict[int, dict]:
    """For uploads made before their file was recorded: what the stored
    positions still say — how many, for how many queries, where, on which
    engine and device. The file's name and what it skipped are not known."""
    out: dict[int, dict] = {i: {"rows": 0, "queries": 0, "geos": {}, "engine": None, "device": None} for i in run_ids}
    if not run_ids:
        return out
    for run_id, country, rows, keywords in (
        db.query(Result.run_id, Result.country_code, func.count(Result.id), func.count(func.distinct(Result.keyword)))
        .filter(Result.run_id.in_(run_ids)).group_by(Result.run_id, Result.country_code).all()
    ):
        entry = out[run_id]
        entry["rows"] += rows
        entry["queries"] += keywords          # a query is a keyword in a country
        entry["geos"][(country or "").upper() or "—"] = rows
    for run_id, engine, device in (
        db.query(Result.run_id, Result.engine, Result.device).filter(Result.run_id.in_(run_ids)).distinct().all()
    ):
        out[run_id]["engine"] = out[run_id]["engine"] or engine
        out[run_id]["device"] = out[run_id]["device"] or device
    return out


def _uploads(db: Session, project: Project) -> list[dict]:
    runs = _upload_runs(db, project)
    older = _from_results(db, [r.id for r in runs if not r.upload])
    # What went to the Proxy Checker after each upload.
    sent: dict[int, dict] = {}
    if runs:
        for d in (db.query(ToolDelivery)
                  .filter(ToolDelivery.run_id.in_([r.id for r in runs]))
                  .order_by(ToolDelivery.sent_at, ToolDelivery.id).all()):
            s = sent.setdefault(d.run_id, {"requests": 0, "accepted": 0, "no_answer": 0, "refused": 0, "at": None})
            s["requests"] += 1
            s["accepted"] += bool(d.ok)
            s["no_answer"] += (not d.ok and d.status_code is None)
            s["refused"] += (not d.ok and d.status_code is not None)
            s["at"] = d.sent_at
    rows = []
    for run in runs:
        u = run.upload or {}
        known = bool(run.upload)
        base = u if known else older.get(run.id, {})
        rows.append({
            "run_id": run.id,
            "uploaded_at": run.uploaded_at,
            # The day the SERPs were read.
            "checked_at": run.started_at,
            "file_name": u.get("file_name"),
            "engine": base.get("engine"), "device": base.get("device"),
            "rows": base.get("rows", 0), "queries": base.get("queries", 0), "geos": base.get("geos") or {},
            # Unknown (null) for uploads made before the file was recorded.
            "empty": u.get("empty") if known else None,
            "not_loaded": (sum((u.get("unknown_geos") or {}).values()) + (u.get("bad_total") or 0)) if known else None,
            "unknown_geos": u.get("unknown_geos") if known else None,
            "bad_total": u.get("bad_total") if known else None,
            "geos_added": u.get("geos_added") if known else None,
            "proxy_checker": sent.get(run.id),
        })
    # Newest upload first; one made before the upload time was kept sorts by
    # the day it was of.
    rows.sort(key=lambda r: (r["uploaded_at"] or r["checked_at"], r["run_id"]), reverse=True)
    return rows


def _project(db: Session, project_id: int) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(404)
    return project


@router.get("/projects/{project_id}/serp-csv")
def list_serp_csv_uploads(project_id: int, db: Session = Depends(get_db)):
    """The project's CSV uploads, newest first."""
    return {"uploads": _uploads(db, _project(db, project_id))}


@router.delete("/projects/{project_id}/serp-csv/{run_id}")
def delete_serp_csv_upload(project_id: int, run_id: int, db: Session = Depends(get_db)):
    """Remove one upload: its run and every position it brought. What it added
    to the project — keywords, GEOs — stays: those may as well have come from
    another file. The Proxy Checker's answers stay too (they are about
    domains, not about the file); the sends it caused stay in the log, no
    longer tied to a run that is gone — SQLite gives a later run the same id."""
    project = _project(db, project_id)
    run = db.get(JobRun, run_id)
    job = db.get(Job, run.job_id) if run else None
    if run is None or job is None or job.project_id != project.id or job.provider != PROVIDER:
        raise HTTPException(404, "There is no such upload in this project.")
    db.query(Result).filter(Result.run_id == run.id).delete(synchronize_session=False)
    db.query(ToolDelivery).filter(ToolDelivery.run_id == run.id).update(
        {ToolDelivery.run_id: None}, synchronize_session=False)
    db.delete(run)
    db.commit()
    return {"uploads": _uploads(db, project)}
