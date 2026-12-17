import json
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from . import error_log
from .db import Base, SessionLocal, engine
from .models import SavedLocation
from .amp_rotator import catch_up as amp_rotator_catch_up
from .amp_rotator import remember_current as amp_rotator_remember_current
from .amp_stats import resume as amp_stats_resume
from .group_checks import resume as group_checks_resume
from .proxy_checker import resume as proxy_checker_resume
from .provider_locations import warm_up as warm_up_locations
from .routers import (
    amp_rotator as amp_rotator_router, amp_stats as amp_stats_router, errors, export, group_checks as group_checks_router, jobs, keyword_volumes, locations, project_positions,
    projects, runs, serp_upload, settings as settings_router, tools, trash as trash_router,
)
from .scheduler import (
    get_scheduler, prune_amp_rotator_schedules, prune_project_schedules, reload_all_schedules,
    reload_tool_schedules, schedule_error_prune, schedule_exchange_cleanup,
)
from .tasks import mark_orphaned_runs_failed
from .trash import schedule_purge


def _configure_logging() -> None:
    """Send this app's own log lines to the container output.

    Nothing configured logging before, and Python drops INFO records that reach
    a root logger with no handler — so every phase summary in tasks.py ("whois:
    run 74 — 169 via RDAP, 369 via DataForSEO, cost $0.55") was being written
    and thrown away, and `docker compose logs api` showed only uvicorn's access
    lines. A run in flight could not be inspected without querying the database.

    Scoped to the `app` package rather than set on the root logger, on purpose:
    httpx logs every request URL at INFO, and SerpAPI carries its api_key in the
    query string. Turning the root up would print credentials into the log.
    `propagate` is off so uvicorn's own handlers never print a line twice.

    Warnings and errors of everything else (the scheduler, asyncio) go to the
    same output. Python prints those by itself while the root has no handler;
    the error log puts one there, which would silence them.
    """
    level = os.environ.get("LOG_LEVEL", "INFO").upper()
    app_log = logging.getLogger("app")
    app_log.setLevel(level)
    app_log.propagate = False
    # Guarded: --reload re-imports this module, and a second handler would
    # print every line twice.
    if not app_log.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)-7s %(name)s: %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        ))
        app_log.addHandler(handler)
        others = logging.StreamHandler()
        others.setLevel(logging.WARNING)
        others.setFormatter(handler.formatter)
        logging.getLogger().addHandler(others)


_configure_logging()


def _seed_saved_locations(db) -> None:
    """First-boot only: load CIS/Eurasia defaults if the table is empty."""
    if db.query(SavedLocation).first():
        return
    seed_path = Path(__file__).resolve().parent / "data" / "seed_locations.json"
    if not seed_path.exists():
        return
    items = json.loads(seed_path.read_text(encoding="utf-8"))
    for item in items:
        db.add(SavedLocation(**item))
    db.commit()


def _backfill_yandex_lr_from_seed(db) -> None:
    """Populate `yandex_lr` from the seed file ONLY for rows where it's NULL.
    Existing non-NULL values are never touched — the UI is authoritative.

    Use case: a location was inserted before yandex_lr was tracked (NULL) →
    we set it from seed if known. If you want to *correct* a wrong value,
    edit it in the Settings UI; we won't fight you.
    """
    seed_path = Path(__file__).resolve().parent / "data" / "seed_locations.json"
    if not seed_path.exists():
        return
    items = json.loads(seed_path.read_text(encoding="utf-8"))
    seed_lr = {
        item["canonical_name"]: item["yandex_lr"]
        for item in items
        if item.get("yandex_lr") is not None
    }
    if not seed_lr:
        return
    rows = (
        db.query(SavedLocation)
        .filter(SavedLocation.yandex_lr.is_(None))
        .all()
    )
    updated = 0
    for r in rows:
        target = seed_lr.get(r.canonical_name)
        if target is not None:
            r.yandex_lr = target
            updated += 1
    if updated:
        db.commit()


def _migrate_sqlite_columns() -> None:
    """Idempotent additive migrations for SQLite. SQLAlchemy's create_all
    doesn't add columns to an existing table, so we ALTER TABLE manually
    for new optional columns. Safe to run on every boot."""
    from sqlalchemy import text
    additions = [
        # (table, column_name, ddl)
        ("saved_locations", "yandex_lr", "INTEGER"),
        ("saved_locations", "google_id", "INTEGER"),
        ("projects", "proxy_checker_mode", "VARCHAR(16) NOT NULL DEFAULT 'off'"),
        ("projects", "proxy_checker_time", "VARCHAR(5)"),
        # The scheduled check of today's AMP domains.
        ("projects", "amp_check_enabled", "BOOLEAN NOT NULL DEFAULT 0"),
        ("projects", "amp_check_time", "VARCHAR(5)"),
        # Whose user agent the Proxy Checker opens a domain with.
        ("projects", "amp_check_engine", "VARCHAR(16)"),
        ("projects", "direct_check_engine", "VARCHAR(16)"),
        ("domain_proxy_check_log", "engine", "VARCHAR(16)"),
        ("tool_deliveries", "engine", "VARCHAR(16)"),
        ("check_groups", "engine", "VARCHAR(16)"),
        ("check_group_runs", "engine", "VARCHAR(16)"),
        ("projects", "geos", "JSON"),
        ("projects", "proxy_checker_geos", "JSON"),
        # "Check now", and the timer it had (read by nothing now).
        ("projects", "direct_check_enabled", "BOOLEAN NOT NULL DEFAULT 0"),
        ("projects", "direct_check_hours", "INTEGER NOT NULL DEFAULT 24"),
        ("projects", "direct_check_domains", "JSON"),
        ("projects", "direct_check_geos", "JSON"),
        ("projects", "keyword_clusters", "JSON"),
        ("projects", "direct_check_since", "DATETIME"),
        # The request as sent and the answer as received. NULL on sends made
        # before they were kept; the log says so for those rows.
        ("tool_deliveries", "request", "JSON"),
        ("tool_deliveries", "response_raw", "TEXT"),
        ("tool_deliveries", "duration_ms", "INTEGER"),
        ("jobs", "provider", "VARCHAR(20) NOT NULL DEFAULT 'serpapi'"),
        # Per-run spend. NULL on runs that predate cost tracking — the UI shows
        # "—" for those rather than pretending they were free.
        ("job_runs", "cost", "FLOAT"),
        # When an uploaded run arrived (CSV uploads); NULL on every other run.
        ("job_runs", "uploaded_at", "DATETIME"),
        ("job_runs", "upload", "JSON"),
        # Where a past AMP domain is known from, and a rotator's last config.
        ("amp_domains_seen", "source", "VARCHAR(16) NOT NULL DEFAULT 'rotator'"),
        ("amp_endpoints", "config", "JSON"),
        ("job_runs", "cost_source", "VARCHAR(16)"),
        # Analyzer mode. Existing jobs default to "serp" so behaviour is
        # unchanged for everything created before this.
        ("jobs", "mode", "VARCHAR(20) NOT NULL DEFAULT 'serp'"),
        ("jobs", "ahrefs_metrics", "JSON"),
        ("jobs", "ahrefs_domain_metrics", "JSON"),
        # Ahrefs units actually billed for the run's batch-analysis phase.
        ("job_runs", "ahrefs_units", "INTEGER"),
        # WHOIS domain-age lookups. Existing jobs default to off so nothing
        # starts billing DataForSEO without being asked to.
        ("jobs", "whois_enabled", "BOOLEAN NOT NULL DEFAULT 0"),
        ("job_runs", "whois_cost", "FLOAT"),
        ("job_runs", "whois_domains", "INTEGER"),
        ("job_runs", "whois_fetched", "INTEGER"),
        # NULL = inherit the global opportunity formula.
        ("job_runs", "opportunity_formula", "JSON"),
        # Which lookup answered a cached WHOIS row.
        ("domain_whois", "source", "VARCHAR(20)"),
        # The phase a run most recently entered. Kept after the run ends, so a
        # failed run says where it stopped rather than only that it did.
        ("job_runs", "phase", "VARCHAR(20)"),
        # Which project folder a job sits in. NULL = ungrouped, which is where
        # every job created before projects existed stays.
        ("jobs", "project_id", "INTEGER"),
        # The host the engine displayed, when it differs from the link.
        ("results", "shown_host", "VARCHAR(255)"),
        # The provider that produced a run, so changing a job's provider
        # stops rewriting what its old runs were measured with.
        ("job_runs", "provider", "VARCHAR(20)"),
        # Report the displayed host as the one that ranked (AMP/CDN results).
        # Off for every existing job, so nothing starts reading differently.
        ("jobs", "prefer_shown_host", "BOOLEAN NOT NULL DEFAULT 0"),
        # What was sent to the AI and what came back, for debugging a verdict.
        ("job_runs", "ahrefs_cached", "INTEGER"),
        ("job_runs", "ahrefs_fetched", "INTEGER"),
        ("run_keyword_analysis", "temperature", "FLOAT"),
        ("run_keyword_analysis", "prompt", "TEXT"),
        ("run_keyword_analysis", "raw_response", "TEXT"),
        # Compare mode: the providers a job sends its queries to, the set a run
        # actually used, what each one cost, and which provider returned each
        # result row. All NULL/empty on everything that predates the mode.
        ("jobs", "providers", "JSON"),
        ("job_runs", "providers", "JSON"),
        ("job_runs", "provider_costs", "JSON"),
        ("results", "provider", "VARCHAR(20)"),
        # Tries a compare query took, counting automatic transient retries.
        ("run_queries", "attempts", "INTEGER"),
        # Domains the user wrote with www., for the AMP rotator request only.
        ("projects", "www_domains", "JSON"),
        # The GEOs its AMP domains are followed in (amp_stats.py).
        ("projects", "amp_stats_geos", "JSON"),
        # What a scheduled check found, in one number (group_checks.py).
        ("check_group_runs", "blocked", "INTEGER"),
        ("check_group_runs", "blocked_money", "INTEGER"),
        ("check_group_runs", "unanswered", "INTEGER"),
        ("check_group_runs", "retry_at", "DATETIME"),
        ("check_group_runs", "retries", "JSON"),
        ("check_groups", "money_only", "BOOLEAN"),
        ("check_group_runs", "money_only", "BOOLEAN"),
        ("check_group_runs", "group_size", "INTEGER"),
        # In the trash since; NULL = not in it.
        ("projects", "deleted_at", "DATETIME"),
    ]
    # Values to backfill into rows that predate a column. ALTER TABLE ADD COLUMN
    # without a DEFAULT leaves existing rows NULL, which then fails response
    # validation for any non-Optional field — that's exactly how `ahrefs_metrics`
    # took down GET /jobs. Idempotent: only touches rows still NULL.
    backfills = [
        ("jobs", "ahrefs_metrics", "'[]'"),
        ("jobs", "ahrefs_domain_metrics", "'[]'"),
        # Same trap as ahrefs_metrics: a list[str] field left NULL would 500
        # GET /jobs for every job created before compare mode.
        ("jobs", "providers", "'[]'"),
    ]
    with engine.begin() as conn:
        for table, column, ddl in additions:
            existing = {row[1] for row in conn.execute(text(f"PRAGMA table_info({table})"))}
            if column not in existing:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))
        # The timers of the checks without a SERP, which the scheduled checks
        # replaced: what they called is gone.
        if list(conn.execute(text("PRAGMA table_info(apscheduler_jobs)"))):
            conn.execute(text("DELETE FROM apscheduler_jobs WHERE id LIKE 'direct-check-%'"))
        # The failed sends alone, by when: the Errors page and the header's
        # count look for them all the time, and a send's row is wide.
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_tool_deliveries_failed ON tool_deliveries (sent_at) WHERE ok IS 0"))
        # Declared in models.py, but a column added to an old table gets no
        # index with it: an old database had neither of these.
        for table, column in (("results", "shown_host"), ("jobs", "project_id")):
            if any(row[1] == column for row in conn.execute(text(f"PRAGMA table_info({table})"))):
                conn.execute(text(f"CREATE INDEX IF NOT EXISTS ix_{table}_{column} ON {table} ({column})"))
        for table, column, value in backfills:
            existing = {row[1] for row in conn.execute(text(f"PRAGMA table_info({table})"))}
            if column in existing:
                conn.execute(
                    text(f"UPDATE {table} SET {column} = {value} WHERE {column} IS NULL")
                )


def _drop_location_mirror_from_main_db() -> None:
    """The first build of the location mirror (2026-10-05) put its 270k rows in
    the MAIN database, where writing them locked every other request out. The
    mirror now has its own file (provider_locations.py); what was left here is
    removed, and the space given back, once."""
    from sqlalchemy import text
    if engine.url.get_backend_name() != "sqlite":
        return
    with engine.begin() as conn:
        had = bool(list(conn.execute(text("PRAGMA table_info(provider_locations)"))))
        if had:
            conn.execute(text("DROP TABLE provider_locations"))
            conn.execute(text("DELETE FROM app_settings WHERE key = 'provider_locations_synced__dataforseo'"))
    if had:
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.execute(text("VACUUM"))


@asynccontextmanager
async def lifespan(_: FastAPI):
    _drop_location_mirror_from_main_db()
    Base.metadata.create_all(bind=engine)
    _migrate_sqlite_columns()
    # From here on, what goes wrong is on the Errors page too.
    error_log.start()
    db = SessionLocal()
    try:
        mark_orphaned_runs_failed(db)
        _seed_saved_locations(db)
        _backfill_yandex_lr_from_seed(db)
        reload_all_schedules(db)
        reload_tool_schedules(db)
        # AMP hosts fetched before their history was kept: in it from now on.
        amp_rotator_remember_current(db)
    finally:
        db.close()
    sched = get_scheduler()
    sched.start()
    db = SessionLocal()
    try:
        prune_amp_rotator_schedules(db)
        prune_project_schedules(db)
    finally:
        db.close()
    # Projects whose days in the trash are over, now and once a day.
    schedule_purge()
    schedule_error_prune()
    schedule_exchange_cleanup()
    # DataForSEO's location list and the saved locations' Google IDs, fetched
    # in the background so the job form never waits for them.
    warm_up_locations()
    # An AMP Rotator endpoint whose daily fetch came due while the app was not
    # running: the scheduler cannot fire a tick it was not there for.
    amp_rotator_catch_up()
    # The same for the AMP statistics: a check it was not there for, or one a
    # restart cut short.
    amp_stats_resume()
    # And for the scheduled checks, with their timers.
    group_checks_resume()
    # And for the project sends to the Proxy Checker: the rest of one a restart
    # cut short.
    proxy_checker_resume()
    try:
        yield
    finally:
        sched.shutdown(wait=False)
        error_log.stop()


app = FastAPI(title="SERP Monitor", lifespan=lifespan)

# An uncaught exception of a request goes to the Errors page, and on.
app.add_middleware(error_log.ErrorCaptureMiddleware)

# Same-origin via Caddy reverse proxy in prod; CORS open in dev for convenience.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(jobs.router)
app.include_router(trash_router.router)
app.include_router(projects.router)
app.include_router(project_positions.router)
app.include_router(tools.router)
app.include_router(errors.router)
app.include_router(amp_rotator_router.router)
app.include_router(amp_stats_router.router)
app.include_router(group_checks_router.router)
app.include_router(serp_upload.router)
app.include_router(runs.router)
app.include_router(export.router)
app.include_router(locations.router)
app.include_router(keyword_volumes.router)
app.include_router(settings_router.router)


@app.get("/health")
def health():
    return {"ok": True}
