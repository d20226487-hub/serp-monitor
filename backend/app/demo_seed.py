"""The demo project: one made-up story, dated back from now, written in one go.

    docker compose exec api python -m app.demo_seed

Why it exists (user, 2026-11-29, of a demo patched feature by feature: "why
is your demo so messy?"): one AMP domain had two different start dates, half
the data was from October and half from today. Every table the demo shows is
now written here, from ONE timeline, and what each Proxy Checker send carried
is decided by the app's own rules (proxy_checker.group_found / add_amp), so
the tables cannot disagree with each other.

The story — all of it made up (.example domains, "Demo" proxies):

- Four daily SERP checks, the last one two hours ago: Google KZ, Google KG
  and Yandex KZ, two queries each, ten results a page.
- The AMP Rotator answers an hour before each check and moves every site to a
  new AMP domain each day — except today, when it left site-two on
  yesterday's (the AMP card's "not switched" warning). Google KZ still lists
  site-one's AMP domain of yesterday today (an orange date on Positions).
- After each check the domains it found went to the Proxy Checker. This
  morning, before the check, someone pressed "Send now" (it carried
  yesterday's finds); after it, "Check now" on the Blocks tab for site-three
  in KZ, where no SERP shows it.
- site-three ranked in Google KG until yesterday and is gone today: the
  Overview lists it as dropped out of the SERPs.

It replaces only the demo project's own rows and never touches another
project. The project's own sending switches stay OFF: the sends in its log
are part of the story, none was made. Dates are relative to the moment it
runs, so run it again whenever "today" should be today — in the daytime, as
today's events span the three hours before it runs.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from . import proxy_checker as pc
from .models import (
    AmpDomain, AmpDomainSeen, AmpEndpoint, DomainProxyCheckLog, Job, JobRun, Project, Result,
    RunDomainMetric, RunKeywordAnalysis, RunQuery, RunUrlMetric, ToolDelivery,
)

NAME = "ДЕМО: AMP и блокировки (выдуманные данные)"
JOB_NAME = "ДЕМО (выдуманные данные)"
NOTES = (
    "Демо: выдуманные домены, выдачи, AMP-домены и ответы прокси. История отправок в Proxy Checker — "
    "тоже часть выдуманной истории: автоматическая отправка у проекта выключена. "
    "Пересоздать на сегодня: docker compose exec api python -m app.demo_seed"
)
ONE, TWO, THREE = "site-one.example", "site-two.example", "site-three.example"
SITES = [ONE, TWO, THREE]
SHORT = {ONE: "one", TWO: "two", THREE: "three"}
GEOS = ["KZ", "KG"]
KEYWORDS = ["brand casino", "brand bonus"]
CLUSTERS = {"brand casino": "Бренд", "brand bonus": "Бонусы"}
#: .invalid never resolves (RFC 6761): the rotator's scheduled request fails
#: at the DNS lookup, and nothing leaves the machine.
ROTATOR_URL = "https://demo-rotator.invalid/api/"
PROXIES = {"KZ": ["KZ - Demo A", "KZ - Demo B", "KZ - Demo C"], "KG": ["KG - Demo A", "KG - Demo B"]}
DAYS = (3, 2, 1, 0)                     # days back; 0 = today
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def amp_name(site: str, day: datetime) -> str:
    return f"amp-{SHORT[site]}-{WEEKDAYS[day.weekday()]}.example"


def answers(run_at: dict[int, datetime]) -> dict[int, dict[str, str]]:
    """What the rotator named each day, site → AMP domain: a new one every day,
    except today for site-two."""
    out = {k: {s: amp_name(s, run_at[k]) for s in SITES} for k in DAYS}
    out[0][TWO] = out[1][TWO]
    return out


def pages(k: int, amp: dict[int, dict[str, str]]) -> dict[tuple[str, str, str], dict[int, tuple[str, str]]]:
    """Day k's SERPs: (engine, country, keyword) → {position: (host, path)} for
    the project's results; every other slot is a competitor."""
    at = {3: 0, 2: 1, 1: 2, 0: 3}[k]            # 0 = the oldest day
    p: dict[tuple[str, str, str], dict[int, tuple[str, str]]] = {
        ("google", "kz", "brand casino"): {2: (amp[k][ONE], "/"), (6, 5, 5, 4)[at]: (ONE, "/")},
        ("google", "kz", "brand bonus"): {(7, 7, 6, 6)[at]: (ONE, "/bonus/")},
        ("google", "kg", "brand casino"): {1: (ONE, "/"), 2: (ONE, "/bonus/"), 3: (amp[k][ONE], "/")},
        ("google", "kg", "brand bonus"): {3: (amp[k][TWO], "/"), (6, 6, 5, 5)[at]: (TWO, "/")},
        ("yandex", "kz", "brand casino"): {(4, 4, 3, 3)[at]: (ONE, "/"), (6, 5, 5, 5)[at]: (TWO, "/")},
        ("yandex", "kz", "brand bonus"): {(2, 1, 1, 1)[at]: (TWO, "/")},
    }
    # site-three: in Google KG until yesterday, gone today.
    if k > 0:
        p[("google", "kg", "brand bonus")][(9, 8, 8)[at]] = (THREE, "/")
    # Google KZ still lists yesterday's AMP domain of site-one today.
    if k == 0:
        p[("google", "kz", "brand casino")][7] = (amp[1][ONE], "/")
    return p


def _status(geo: str, failing: set[str]) -> dict[str, str]:
    return {name: ("FAIL" if name.rsplit(" ", 1)[-1] in failing else "PASS") for name in PROXIES[geo]}


def seed(db: Session, now: datetime | None = None) -> Project:
    """Write the demo, replacing what it had. `now`: naive UTC."""
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    today_run = now - timedelta(hours=2)
    run_at = {k: today_run - timedelta(days=k) for k in DAYS}
    amp = answers(run_at)

    # --- the project, its job and its rotator --------------------------------
    project = db.query(Project).filter(Project.name == NAME).one_or_none()
    if project is not None and not all(str(d).endswith(".example") for d in project.domains or []):
        raise SystemExit(f"{NAME!r} has domains that are not .example ones: not the demo, left alone")
    created = project is None
    if project is None:
        project = Project(name=NAME)
        db.add(project)
    project.deleted_at = None                    # asked for again: out of the trash
    project.domains, project.www_domains, project.geos = list(SITES), None, list(GEOS)
    project.keyword_clusters, project.notes = dict(CLUSTERS), NOTES
    # Nothing of the demo is ever sent: every switch of its own stays off.
    project.proxy_checker_mode, project.proxy_checker_geos, project.proxy_checker_time = "off", [], None
    project.direct_check_enabled, project.direct_check_domains, project.direct_check_geos = False, None, None
    db.flush()
    if created:
        # A new project may get a deleted one's id: what that one left is
        # detached, not cleared below as if it were the demo's.
        pc.detach_project(db, project.id)

    jobs = db.query(Job).filter(Job.project_id == project.id).all()
    job = next((j for j in jobs if j.name == JOB_NAME), None)
    if job is None:
        job = Job(name=JOB_NAME, project_id=project.id)
        db.add(job)
    job.keywords, job.provider, job.mode = list(KEYWORDS), "csv", "serp"
    job.locations = [{"canonical_name": "Kazakhstan", "country_code": "kz"},
                     {"canonical_name": "Kyrgyzstan", "country_code": "kg"}]
    job.top_n, job.cron, job.schedule_enabled, job.prefer_shown_host = 10, None, False, False
    db.flush()

    endpoints = db.query(AmpEndpoint).filter(AmpEndpoint.project_id == project.id).order_by(AmpEndpoint.id).all()
    endpoint = endpoints[0] if endpoints else AmpEndpoint(project_id=project.id, url=ROTATOR_URL)
    for extra in endpoints[1:]:
        db.delete(extra)
    if not endpoints:
        db.add(endpoint)
    endpoint.url, endpoint.config = ROTATOR_URL, None
    db.flush()

    # --- clear the demo's own rows -------------------------------------------
    job_ids = [j.id for j in db.query(Job.id).filter(Job.project_id == project.id)]
    run_ids = [r for (r,) in db.query(JobRun.id).filter(JobRun.job_id.in_(job_ids or [-1]))]
    for model in (Result, RunQuery, RunUrlMetric, RunDomainMetric, RunKeywordAnalysis):
        db.query(model).filter(model.run_id.in_(run_ids or [-1])).delete(synchronize_session=False)
    db.query(JobRun).filter(JobRun.id.in_(run_ids or [-1])).delete(synchronize_session=False)
    for model in (DomainProxyCheckLog, ToolDelivery, AmpDomain, AmpDomainSeen):
        db.query(model).filter(model.project_id == project.id).delete(synchronize_session=False)
    db.flush()

    # --- the rotator's answers: an hour before each check --------------------
    answered = {k: run_at[k] - timedelta(hours=1) for k in DAYS}
    seen: dict[tuple[str, str], list[datetime]] = {}
    for k in DAYS:
        for site, host in amp[k].items():
            seen.setdefault((site, host), []).append(answered[k])
    for (site, host), times in seen.items():
        db.add(AmpDomainSeen(project_id=project.id, domain=site, amp_domain=host,
                             first_seen=min(times), last_seen=max(times), source="rotator"))
    for site, host in amp[0].items():
        # "Active since": the first answer that named it — the same moment the
        # history above starts it at.
        db.add(AmpDomain(endpoint_id=endpoint.id, project_id=project.id, domain=site, amp_domain=host,
                         since=min(seen[(site, host)]), fetched_at=answered[0]))
    endpoint.fetched_at, endpoint.ok, endpoint.status_code = answered[0], True, 200
    endpoint.error, endpoint.sent = None, len(SITES)

    # --- the checks ----------------------------------------------------------
    runs: dict[int, JobRun] = {}
    found_rows: dict[int, list[tuple]] = {}
    for k in sorted(DAYS, reverse=True):
        day_pages = pages(k, amp)
        run = JobRun(job_id=job.id, status="done", started_at=run_at[k], finished_at=run_at[k] + timedelta(minutes=1),
                     queries_total=len(day_pages), queries_done=len(day_pages), queries_failed=0,
                     triggered_by="manual", provider="csv")
        db.add(run)
        db.flush()
        runs[k] = run
        found_rows[k] = []
        for (engine, cc, keyword), ours in day_pages.items():
            rival = 0
            for position in range(1, 11):
                if position in ours:
                    host, path = ours[position]
                else:
                    rival += 1
                    host, path = f"other-{rival}.example", "/"
                db.add(Result(run_id=run.id, keyword=keyword, engine=engine, device="mobile", location=None,
                              country_code=cc, language="ru",
                              google_domain=f"google.{cc}" if engine == "google" else None,
                              position=position, url=f"https://{host}{path}", title=f"{host} — demo",
                              description="Made-up result.", domain=host, shown_host=None))
                found_rows[k].append((cc, host, None, False, engine))

    # --- what went to the Proxy Checker, and what came back ------------------
    def amp_known(k: int) -> dict[str, str]:
        """AMP host → site, for every AMP domain named up to day k."""
        return {host: site for d in DAYS if d >= k for site, host in amp[d].items()}

    def carried(rows: list[tuple], k: int) -> dict[str, list[str]]:
        """What a send after day k's answer carried — the app's own rules."""
        known = amp_known(k)
        everything = pc.group_found(rows, SITES, known)
        in_google = pc.group_found(rows, SITES, known, engine="google")
        today = {site: [host] for site, host in amp[k].items()}
        return pc.add_amp(pc.keep_geos(everything, GEOS), today, carriers=in_google)

    # Which proxies did not pass, per send: (send, country, domain) → proxies.
    a0, a1, a2 = amp[0], amp[1], amp[2]
    failing: dict[tuple[str, str, str], set[str]] = {
        ("after_run 3", "KZ", TWO): {"B"},
        ("after_run 2", "KZ", ONE): {"C"},
        ("after_run 2", "KG", a2[TWO]): {"A"},
        ("after_run 1", "KG", THREE): {"A"},
        ("manual", "KG", THREE): {"A", "B"},
        ("after_run 0", "KZ", ONE): {"B"},
        ("after_run 0", "KZ", TWO): {"A", "B"},
        ("after_run 0", "KG", TWO): {"A"},
        ("after_run 0", "KZ", a0[ONE]): {"A"},
        ("after_run 0", "KG", a0[TWO]): {"B"},
        ("after_run 0", "KZ", a1[ONE]): {"A", "B", "C"},   # yesterday's AMP domain, still in Google KZ
        ("direct_manual", "KZ", THREE): {"C"},
    }

    def record(tag: str, trigger: str, at: datetime, by_geo: dict[str, list[str]], k: int,
               run_id: int | None) -> None:
        parents = amp_known(k)
        for i, (geo, domains) in enumerate(sorted(by_geo.items())):
            answer = {d: _status(geo, failing.get((tag, geo, d), set())) for d in domains}
            took = 450 + 130 * len(domains)
            sent_at = at + timedelta(seconds=2 * i)
            delivery = ToolDelivery(tool=pc.TOOL, project_id=project.id, run_id=run_id, trigger=trigger, geo=geo,
                                    domains=list(domains), ok=True, status_code=200,
                                    response=json.dumps(answer, ensure_ascii=False)[:300], request=None,
                                    response_raw=None, duration_ms=took, sent_at=sent_at)
            db.add(delivery)
            db.flush()
            for d in domains:
                db.add(DomainProxyCheckLog(project_id=project.id, geo=geo, domain=d, main_domain=parents.get(d),
                                           statuses=answer[d], checked_at=sent_at + timedelta(milliseconds=took),
                                           delivery_id=delivery.id))

    for k in sorted(DAYS, reverse=True):
        if k == 0:
            # "Send now" this morning, before today's check: the last 24 hours'
            # finds — yesterday's check — with today's AMP domains.
            record("manual", "manual", run_at[0] - timedelta(minutes=30), carried(found_rows[1], 0), 0, None)
        record(f"after_run {k}", "after_run", run_at[k] + timedelta(minutes=10), carried(found_rows[k], k), k,
               runs[k].id)
    # "Check now" on the Blocks tab: site-three in KZ, where no SERP shows it.
    record("direct_manual", "direct_manual", run_at[0] + timedelta(hours=1),
           pc.direct_by_geo([THREE], ["KZ"], {site: [host] for site, host in amp[0].items()}), 0, None)

    db.commit()
    return project


def main() -> None:
    from .db import SessionLocal

    with SessionLocal() as db:
        project = seed(db)
        print(f"demo rebuilt: project {project.id} ({project.name})")


if __name__ == "__main__":
    main()
