"""The demo project: one made-up story, dated back from now, written in one go.

    docker compose exec api python -m app.demo_seed

Why it exists (user, 2026-11-29, of a demo patched feature by feature: "why
is your demo so messy?"): one AMP domain had two different start dates, half
the data was from October and half from today. Every table the demo shows is
now written here, from ONE timeline, and what each Proxy Checker send carried
is decided by the app's own rules (proxy_checker.group_found / add_amp), so
the tables cannot disagree with each other.

The story — all of it made up (.example domains, "Demo" proxies):

- Eighteen daily SERP checks, the last one two hours ago: Google KZ, Google KG
  and Yandex KZ, two queries each, ten results a page.
- The AMP Rotator answers an hour before each check and moves every site to a
  new AMP domain each day — except today, when it left site-two on
  yesterday's (the AMP card's "not switched" warning). Google KZ still lists
  site-one's AMP domain of yesterday today (an orange date on Positions), and some older ones stayed
  listed for days after they were replaced (LINGERS).
- After each check the domains it found went to the Proxy Checker. This
  morning, before the check, someone pressed "Send now" (it carried
  yesterday's finds); after it, "Check now" on the Blocks tab for site-three
  in KZ, where no SERP shows it.
- Each AMP domain was also followed for the Stats tab, checked half an hour
  after each SERP check: some blocked, some already blocked when first
  looked at, some never, two paused for a decision, one whose last check got no
  answer, and a few the user decided about. It is never really checked: its
  rotator is a .invalid one (amp_stats.made_up).
- Three groups are checked on a timer (the Overview's scheduled checks), two of
  them with domains that are not the project's: a site whose page answers 403,
  one that answers 500 and has an AMP domain entered by hand, one with no AMP.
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

from . import amp_stats, group_checks
from . import proxy_checker as pc
from .models import (
    AmpDomain, AmpDomainSeen, AmpEndpoint, AmpStatEvent, AmpStatTrack, CheckGroup, CheckGroupAnswer, CheckGroupRun,
    DomainProxyCheckLog, Job, JobRun, Project, Result,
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
DAYS = tuple(range(17, -1, -1))         # days back; 0 = today
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")

#: Replaced AMP domains Google still lists: (the day it was named, country,
#: site) → for how many days more. 8 days from day 8 is today: still there.
LINGERS = {
    (17, "KZ", ONE): 3, (16, "KZ", ONE): 4, (14, "KZ", ONE): 2, (12, "KZ", ONE): 6, (10, "KZ", ONE): 1,
    (8, "KZ", ONE): 8,
    (16, "KG", TWO): 2, (15, "KG", ONE): 9, (13, "KG", TWO): 5, (11, "KG", ONE): 2, (9, "KG", ONE): 3,
    (5, "KG", TWO): 5,
}

#: What its user did, among the steps of STORY below.
DECISIONS = ("continue", "block", "dismiss")
#: How the checks of an AMP domain went for the Stats tab: (the day it was
#: named, site, country) → how many operators failed at each daily check since,
#: the recheck included; "missed" = no answer; a DECISION comes an hour after
#: the check before it. After the last one listed, all pass.
STORY: dict[tuple[int, str, str], list] = {
    (13, ONE, "KG"): [1, 2, 1],                       # a false alarm, and never blocked
    (12, TWO, "KZ"): [0, 2, 2, 1, "dismiss"],
    (11, THREE, "KZ"): [0, "missed", 2, 3, 3],
    (10, THREE, "KZ"): [0, 2, 3, 0, "block"],         # paused, and the user called it blocked
    (9, TWO, "KZ"): [0, 0, 2, 2, 0, "continue", 3],   # paused, continued, blocked
    (7, THREE, "KG"): [0, "dismiss"],
    (6, TWO, "KG"): [0, 2, 2, 0, "continue", 1],      # paused a second time
    (3, ONE, "KZ"): [0, 2, 3, 2],                     # blocked within a day
    (3, TWO, "KZ"): [1, 0, 3, 3, 3],                  # within two
    (3, THREE, "KZ"): [3, 3, 3],                      # already blocked when first checked
    (2, ONE, "KZ"): [0, 2, 2, 3],
    (2, TWO, "KZ"): [2, 2, 0],                        # works again: paused
    (2, THREE, "KZ"): [3, 3, 2],
    (1, ONE, "KZ"): [0, 2, 2],                        # waiting for the third check
    (1, THREE, "KZ"): [2, 0, 1],                      # a false alarm
    (3, ONE, "KG"): [0, 0, 2, 2, 2],
    (3, TWO, "KG"): [], (3, THREE, "KG"): [], (2, ONE, "KG"): [], (2, TWO, "KG"): [],
    (2, THREE, "KG"): [0, 1, "missed"],
    (1, TWO, "KZ"): [], (1, ONE, "KG"): [], (1, TWO, "KG"): [], (1, THREE, "KG"): [],
}
#: The older ones not listed there: how many daily checks each passed before it
#: was blocked, in turn; None = never blocked.
USUAL: dict[tuple[str, str], tuple] = {
    (ONE, "KZ"): (1, 1, 2, 1, 3), (TWO, "KZ"): (3, 4, 2, 5), (THREE, "KZ"): (0, 1, 0, 2),
    (ONE, "KG"): (4, 3, 6), (TWO, "KG"): (None, 5, 7), (THREE, "KG"): (2, 3, None, 1),
}


def story(named_on: int, site: str, geo: str) -> list:
    steps = STORY.get((named_on, site, geo))
    if steps is not None:
        return list(steps)
    usual = USUAL[(site, geo)]
    passed = usual[named_on % len(usual)] if named_on else None
    return [] if passed is None else [0] * passed + [2, len(PROXIES[geo]), 2]


def amp_name(site: str, day: datetime, back: int = 0) -> str:
    """After its weekday; one older than a week, after its date."""
    when = WEEKDAYS[day.weekday()] if back < 7 else f"{day.day}{MONTHS[day.month - 1]}"
    return f"amp-{SHORT[site]}-{when}.example"


def answers(run_at: dict[int, datetime]) -> dict[int, dict[str, str]]:
    """What the rotator named each day, site → AMP domain: a new one every day,
    except today for site-two."""
    out = {k: {s: amp_name(s, run_at[k], k) for s in SITES} for k in DAYS}
    out[0][TWO] = out[1][TWO]
    return out


def pages(k: int, amp: dict[int, dict[str, str]]) -> dict[tuple[str, str, str], dict[int, tuple[str, str]]]:
    """Day k's SERPs: (engine, country, keyword) → {position: (host, path)} for
    the project's results; every other slot is a competitor."""
    at = 3 - min(k, 3)                          # the last four days move; 0 = any before them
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
    # Older ones it has not dropped yet, at the bottom of the page.
    for cc in ("kz", "kg"):
        left = [amp[named][site] for (named, geo, site), days in LINGERS.items()
                if geo == cc.upper() and named - days <= k < named]
        for i, host in enumerate(left):
            p[("google", cc, "brand casino")][10 - i] = (host, "/")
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
    # Both GEOs are chosen, as on a project in use; amp_stats.made_up keeps it
    # from being checked.
    project.amp_stats_geos = {geo: run_at[max(DAYS)].isoformat() for geo in GEOS}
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
    pc.forget_amp_stats(db, project.id)
    pc.forget_check_groups(db, project.id)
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
                     uploaded_at=run_at[k], queries_total=len(day_pages), queries_done=len(day_pages), queries_failed=0,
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

    # --- the AMP statistics: every AMP domain, followed in both countries ----
    blocked: dict[tuple[str, str], datetime] = {}       # (country, AMP domain) → when it was blocked
    for (site, host), times in seen.items():
        named_on = next(k for k in DAYS if amp[k][site] == host)
        for geo in GEOS:
            track = AmpStatTrack(project_id=project.id, geo=geo, amp_domain=host, main_domain=site,
                                 amp_since=min(times), status=amp_stats.CHECKING, stage=amp_stats.REGULAR,
                                 periods=0, due=False, created_at=run_at[named_on])
            db.add(track)
            db.flush()
            steps = story(named_on, site, geo)
            for k in (k for k in DAYS if k <= named_on):
                at = run_at[k] + timedelta(minutes=30)
                while track.status == amp_stats.CHECKING:
                    step, kind, total = (steps.pop(0) if steps else 0), track.stage, len(PROXIES[geo])
                    if step == "missed":
                        track.missed_at, track.last_error = at, "524 timeout"
                        db.add(AmpStatEvent(track_id=track.id, at=at, kind="missed", error=track.last_error))
                        break
                    outcome = amp_stats.answered(track, step, total, at, amp_stats.DEFAULT_PERIODS)
                    db.add(AmpStatEvent(
                        track_id=track.id, at=at, kind=kind, outcome=outcome, failed=step, total=total,
                        statuses={name: "FAIL" if i < step else "PASS" for i, name in enumerate(PROXIES[geo])}))
                    if track.stage != amp_stats.RECHECK:
                        break                     # until the next day
                if steps and steps[0] in DECISIONS:
                    amp_stats.apply(db, track, steps.pop(0), at + timedelta(hours=1))
            if track.blocked_at:
                blocked[(geo, host)] = track.blocked_at

    # --- what went to the Proxy Checker, and what came back ------------------
    def amp_known(k: int) -> dict[str, str]:
        """AMP host → site, for every AMP domain named up to day k."""
        return {host: site for d in DAYS if d >= k for site, host in amp[d].items()}

    def carried(rows: list[tuple], k: int) -> dict[str, dict[str, list[str]]]:
        """What a send after day k's answer carried, per user agent — the
        app's own rules (pc.to_send_engines)."""
        known = amp_known(k)
        in_google = pc.group_found(rows, SITES, known, engine="google")
        today = {site: [host] for site, host in amp[k].items()}
        out = {}
        for engine in pc.UA_ENGINES:
            mine = [r for r in rows if pc.ua_engine(r[4]) == engine]
            kept = pc.keep_geos(pc.group_found(mine, SITES, known), GEOS) if mine else {}
            if engine == "google":
                kept = pc.add_amp(kept, today, carriers=in_google)
            if kept:
                out[engine] = kept
        return out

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

    def record(tag: str, trigger: str, at: datetime, by_engine: dict[str, dict[str, list[str]]], k: int,
               run_id: int | None) -> None:
        parents = amp_known(k)
        sends = [(engine, geo, domains) for engine, by_geo in by_engine.items() for geo, domains in sorted(by_geo.items())]
        for i, (engine, geo, domains) in enumerate(sends):
            # What the Stats tab calls blocked by then fails here as well.
            answer = {d: _status(geo, failing.get((tag, geo, d))
                                 or ({"A", "B"} if (geo, d) in blocked and blocked[(geo, d)] <= at else set()))
                      for d in domains}
            took = 450 + 130 * len(domains)
            sent_at = at + timedelta(seconds=2 * i)
            delivery = ToolDelivery(tool=pc.TOOL, project_id=project.id, run_id=run_id, trigger=trigger, geo=geo,
                                    engine=engine,
                                    domains=list(domains), ok=True, status_code=200,
                                    response=json.dumps(answer, ensure_ascii=False)[:300], request=None,
                                    response_raw=None, duration_ms=took, sent_at=sent_at)
            db.add(delivery)
            db.flush()
            for d in domains:
                db.add(DomainProxyCheckLog(project_id=project.id, geo=geo, domain=d, main_domain=parents.get(d),
                                           statuses=answer[d], checked_at=sent_at + timedelta(milliseconds=took),
                                           delivery_id=delivery.id, engine=engine))

    for k in sorted(DAYS, reverse=True):
        if k == 0:
            # "Send now" this morning, before today's check: the last 24 hours'
            # finds — yesterday's check — with today's AMP domains.
            record("manual", "manual", run_at[0] - timedelta(minutes=30), carried(found_rows[1], 0), 0, None)
        record(f"after_run {k}", "after_run", run_at[k] + timedelta(minutes=10), carried(found_rows[k], k), k,
               runs[k].id)
    # "Check now" on the Blocks tab: site-three in KZ, where no SERP shows it.
    record("direct_manual", "direct_manual", run_at[0] + timedelta(hours=1),
           {"google": pc.direct_by_geo([THREE], ["KZ"], {site: [host] for site, host in amp[0].items()})}, 0, None)

    _scheduled_checks(db, project, now, run_at, amp)
    db.commit()
    return project


def _scheduled_checks(db: Session, project: Project, now: datetime, run_at: dict[int, datetime],
                      amp: dict[int, dict[str, str]]) -> None:
    partner, shop, blog = "partner-one.example", "partner-two.example", "partner-three.example"

    def site(source: str = "site", hosts: tuple[str, ...] = (), **more) -> dict:
        return {"source": source, "hosts": list(hosts), "at": now.replace(microsecond=0).isoformat(), **more}

    def closed(host: str, status: int, reason: str) -> dict:
        return site(source="failed", problem={
            "kind": "http", "url": f"https://{host}/", "status": status, "reason": reason, "server": "demo-server",
            "bytes": 0, "seconds": 0.8})

    def group(name: str, hours: int, first: datetime, geos: list[str], domains: list[tuple[str, bool, str | None]],
              found, checks: list[datetime], failing: dict[tuple[int, str, str], set[str]], paused: bool = False,
              refused: int | None = None) -> None:
        """`found(i)`: the AMP domains at the i-th check, the latest being 0;
        `failing`: (check, country, domain) → its operators that fail;
        `refused`: the check the Proxy Checker refused."""
        g = CheckGroup(project_id=project.id, name=name, hours=hours, since=first, geos=geos, paused=paused,
                       domains=[{"domain": d, "money": money, "amp": by_hand} for d, money, by_hand in domains],
                       amps=found(0), amps_at=checks[0], armed_at=first - timedelta(days=1), last_moment=checks[0])
        db.add(g)
        db.flush()
        names = [d for d, _, _ in domains]
        for i in reversed(range(len(checks))):
            g.amps = found(i)
            amps = group_checks.amps_of(g)
            by_geo = group_checks.to_send(names, geos, amps)
            total = sum(len(pc.batches(ds)) for ds in by_geo.values())
            run = CheckGroupRun(group_id=g.id, project_id=project.id, started_at=checks[i],
                                finished_at=checks[i] + timedelta(minutes=2), geos=geos, amps=amps, requests=total,
                                done=total, failed=0, domains=[{"domain": d, "money": m} for d, m, _ in domains])
            db.add(run)
            db.flush()
            if i == refused:
                run.done = run.failed = min(total, pc.GIVE_UP_AFTER)
                run.stopped, run.error = "refused", "HTTP 403: Forbidden"
                run.unanswered = group_checks.outcome(db, run)["unanswered"]
                continue
            parents = {h: d for d, a in amps.items() for h in a["hosts"]}
            for geo, ds in by_geo.items():
                for d in ds:
                    db.add(CheckGroupAnswer(
                        run_id=run.id, project_id=project.id, geo=geo, domain=d, main_domain=parents.get(d),
                        statuses=_status(geo, failing.get((i, geo, d), set())),
                        checked_at=checks[i] + timedelta(minutes=1)))
            db.flush()
            for key, n in group_checks.outcome(db, run).items():
                setattr(run, key, n)

    daily = [run_at[k] + timedelta(minutes=45) for k in range(len(DAYS))]
    group("Деньги: проверка каждый день", 24, daily[-1], GEOS,
          [(ONE, True, None), (TWO, False, None), (partner, True, None), (shop, True, "amp-partner-two.example"),
           (blog, False, None)],
          lambda i: {ONE: site(source="rotator", hosts=(amp[i][ONE],)),
                     TWO: site(source="rotator", hosts=(amp[i][TWO],)),
                     partner: closed(partner, 403, "Forbidden"), shop: closed(shop, 500, "Internal Server Error"),
                     blog: site(source="none", url=f"https://{blog}/")},
          daily,
          {(0, "KZ", ONE): {"B"}, (0, "KZ", amp[0][ONE]): {"A", "B"}, (0, "KZ", partner): {"A", "B", "C"},
           (0, "KZ", TWO): {"A"}, (0, "KG", "amp-partner-two.example"): {"B"}, (0, "KG", amp[0][TWO]): {"A"},
           (1, "KZ", partner): {"A"}, (2, "KZ", TWO): {"A", "B"}})
    weekly = [run_at[k] + timedelta(minutes=50) for k in (3, 10, 17)]
    group("Партнёры, раз в неделю", 168, weekly[-1], ["KG"], [(partner, False, None), (blog, False, None)],
          lambda i: {partner: closed(partner, 403, "Forbidden"), blog: site(source="none")},
          weekly, {(1, "KG", blog): {"A", "B"}})
    spare = [f"spare-{n}.example" for n in range(1, 8)]
    group("Запасные домены", 72, run_at[4], GEOS, [(d, False, None) for d in (THREE, *spare)],
          lambda i: {THREE: site(hosts=(amp[1 if i == 0 else 4][THREE],)), **{d: site(source="none") for d in spare}},
          [run_at[1], run_at[4]], {}, paused=True, refused=0)


def main() -> None:
    from .db import SessionLocal

    with SessionLocal() as db:
        project = seed(db)
        print(f"demo rebuilt: project {project.id} ({project.name})")


if __name__ == "__main__":
    main()
