"""Scheduled checks: named groups of domains checked for blocks on a timer
(user, 2026-12-13; the Overview's «Запланированные проверки»).

A group belongs to a project and has a name, its domains, the project's GEOs to
check them in, and an interval counted from a first moment the user set. The
domains need NOT be the project's, and nothing here touches the project's:
the answers are kept apart (CheckGroupAnswer), never in Blocks or Daily Checks.
Some domains are marked as money ones — the ones with traffic, where a blocked
AMP must be replaced; the page shows them in bright red. A group can have only
those checked, and their AMP domains (`money_only`, user 2026-12-15: "send only
money domains to Proxy Checker"): the others stay in it, not looked up, not
sent, in none of its checks.

With each domain goes its AMP domain of the moment, found right before the
check: the AMP Rotators' latest answer if one names the site; else the site's
own home page (amphtml.py); else — the page did not open, or names none — what
the user entered by hand for it. Not found at all: the domain alone. A site
that did not open is tried once more, SECOND_TRY seconds later, before that.

An AMP domain learned only after its check was made need not wait for the next
one, which may be a week away (user, 2026-12-14: "I think it is also a blind
spot"): the user has it sent alone, and its answers join that check's
(`catch_up`). Those entered by hand are saved first and sent together, not one
request each ("not to flood it with dozens of requests"); the other button
reads the sites again and sends whatever that check had to do without.

A check that ended with domains unanswered is gone on with by itself, once for
each cause (user, 2026-12-14): RESTART_RETRY after the app starts again, if a
restart cut it short; REFUSED_RETRY later, if the Proxy Checker was down. Only
what has no answer is sent, and the answers join the check's. That a cause had
its retry is written down BEFORE anything is sent, so an app that keeps being
restarted, by an overload say, cannot go round in circles; and they are made
one after another, not all at once on a server just up. After that it is the
user's to press (`ask(…, "rest")`), or the next check's.

A check stops after GIVE_UP_AFTER refusals or silences in a row. A Proxy
Checker that refuses everything was asked 1,152 times a day before that.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta

import httpx
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy.orm import Session

from . import amphtml, blocks, scheduler
from . import proxy_checker as pc
from .amp_rotator import utcnow
from .amp_stats import made_up
from .db import SessionLocal
from .live_projects import live_project, trashed_ids
from .models import AmpDomain, CheckGroup, CheckGroupAnswer, CheckGroupRun, Project, ToolDelivery

log = logging.getLogger(__name__)

HOURS_MIN, HOURS_MAX = 1, 2160
MAX_DOMAINS = 2000
GIVE_UP_AFTER = pc.GIVE_UP_AFTER
#: How old a rotator's answer may be and still name the AMP domain of today.
ROTATOR_HOURS = 36
#: How long after a site did not open it is tried again, in seconds.
SECOND_TRY = 60
_wait = time.sleep
#: How long after a check was left incomplete the rest is sent, by the cause.
RESTART_RETRY = timedelta(minutes=1)
REFUSED_RETRY = timedelta(minutes=30)
#: How many checks of a group are kept.
KEEP_RUNS = 100


# --------------------------------------------------------------------------
# When
# --------------------------------------------------------------------------

def moment_before(group: CheckGroup, now: datetime) -> datetime | None:
    """The latest moment a check was planned for; None before the first."""
    if now < group.since:
        return None
    step = timedelta(hours=group.hours)
    return group.since + (now - group.since) // step * step


def next_moment(group: CheckGroup, now: datetime | None = None) -> datetime | None:
    if group.paused:
        return None
    now = now or utcnow()
    last = moment_before(group, now)
    return group.since if last is None else last + timedelta(hours=group.hours)


def is_due(group: CheckGroup, now: datetime) -> datetime | None:
    """The moment to check for now, or None. Each moment once — the timer and
    a start-up can both bring it — and none from before the group was last
    saved or resumed."""
    moment = moment_before(group, now + timedelta(seconds=5))     # a timer may be a little early
    if group.paused or moment is None or moment <= group.armed_at:
        return None
    return moment if group.last_moment is None or moment > group.last_moment else None


# --------------------------------------------------------------------------
# The AMP domains
# --------------------------------------------------------------------------

def from_rotators(db: Session, now: datetime | None = None) -> dict[str, list[str]]:
    """Domain → today's AMP domain(s), by every live project's rotators: a
    group's domain may well be another project's."""
    after = (now or utcnow()) - timedelta(hours=ROTATOR_HOURS)
    out: dict[str, list[str]] = {}
    for domain, host in (db.query(AmpDomain.domain, AmpDomain.amp_domain)
                         .filter(AmpDomain.fetched_at >= after, AmpDomain.project_id.notin_(trashed_ids(db)))
                         .order_by(AmpDomain.id)):
        hosts = out.setdefault(domain.lower(), [])
        if host not in hosts:
            hosts.append(host)
    return out


def _look_up(db: Session, names: list[str], second_try: bool = False) -> dict[str, dict]:
    """Each domain's AMP as the rotators or the site itself name it now."""
    known = from_rotators(db)
    db.commit()                                  # nothing is held open while the sites are read
    read = amphtml.look_all([n for n in names if n not in known])
    if second_try:
        shut = [n for n, a in read.items() if a["source"] == "failed"
                and (a.get("problem") or {}).get("kind") != "private"]
        if shut:
            _wait(SECOND_TRY)
            read.update(amphtml.look_all(shut))
    at = utcnow().replace(microsecond=0).isoformat()
    return {n: {"source": "rotator", "hosts": known[n], "at": at} if n in known else read[n] for n in names}


def checked(group: CheckGroup) -> list[dict]:
    """The domains its checks are made of: the money ones, if only those are
    to be and there are any; else all."""
    money = [d for d in group.domains if d.get("money")]
    return money if group.money_only and money else list(group.domains)


def find_amps(db: Session, group: CheckGroup, second_try: bool = False) -> dict[str, dict]:
    """Every checked domain's, without what was entered by hand. Saved on the
    group."""
    found = _look_up(db, [d["domain"] for d in checked(group)], second_try)
    db.refresh(group)
    group.amps, group.amps_at = found, utcnow()
    db.commit()
    return found


def with_manual(found: dict | None, manual: str | None) -> dict | None:
    """What is checked with the domain: what was found, or — nothing was —
    what the user entered. Why nothing was found stays with it."""
    if manual and not (found or {}).get("hosts"):
        return {**(found or {}), "source": "manual", "hosts": [manual]}
    return found


def amps_of(group: CheckGroup) -> dict[str, dict]:
    raw = group.amps or {}
    merged = {d["domain"]: with_manual(raw.get(d["domain"]), d.get("amp")) for d in checked(group)}
    return {domain: found for domain, found in merged.items() if found}


_LOOKING: set[int] = set()
_LOCK = threading.Lock()


def looking(group_id: int) -> bool:
    return group_id in _LOOKING


def look_again(group_id: int) -> None:
    """Find the AMP domains now, so that a site that does not open is known
    before the first check. Only reads the sites; asks the Proxy Checker
    nothing."""
    with _LOCK:
        if group_id in _LOOKING:
            return
        _LOOKING.add(group_id)
    db = SessionLocal()
    try:
        group = db.get(CheckGroup, group_id)
        project = live_project(db, group.project_id) if group else None
        if project is not None and not made_up(db, project):
            find_amps(db, group)
    except Exception:  # noqa: BLE001
        db.rollback()
        log.exception("scheduled checks: finding the AMP domains of group %s failed", group_id)
    finally:
        db.close()
        with _LOCK:
            _LOOKING.discard(group_id)


# --------------------------------------------------------------------------
# The check
# --------------------------------------------------------------------------

_CHECKING: set[int] = set()


def tick(group_id: int) -> None:
    """The timer's callable (top-level, so the job store can pickle it)."""
    run(group_id)


#: Groups whose check the user asked for and that has no row yet.
_QUEUED: set[int] = set()


def queue(group_id: int) -> None:
    with _LOCK:
        _QUEUED.add(group_id)


def starting(group_id: int) -> bool:
    return group_id in _QUEUED


def run(group_id: int, now: datetime | None = None, client: httpx.Client | None = None, by_hand: bool = False) -> None:
    """Make the check that is due, if one is — or, `by_hand`, one now."""
    with _LOCK:
        if group_id in _CHECKING:
            _QUEUED.discard(group_id)
            return
        _CHECKING.add(group_id)
    db = SessionLocal()
    row = run_id = None
    try:
        now = now or utcnow()
        group = db.get(CheckGroup, group_id)
        project = live_project(db, group.project_id) if group else None
        moment = is_due(group, now) if project is not None else None
        # The demo's rotator cannot exist, and its domains are invented.
        if project is None or not (moment or by_hand) or made_up(db, project):
            return
        if moment:
            group.last_moment = moment
        was_paused = group.paused                # checked by hand all the same
        sent = checked(group)
        row = CheckGroupRun(group_id=group.id, project_id=project.id, started_at=utcnow(), geos=list(group.geos),
                            domains=[{"domain": d["domain"], "money": bool(d.get("money"))} for d in sent],
                            money_only=len(sent) < len(group.domains), group_size=len(group.domains),
                            engine=pc.ua_engine(group.engine))
        db.add(row)
        db.commit()
        run_id = row.id
        _QUEUED.discard(group_id)                # its row says it from here on
        _finish(db, run_id, _check(db, project, group, row, client, even_paused=was_paused, urgent=by_hand))
        _plan_retry(db, run_id, "refused", utcnow() + REFUSED_RETRY)
        prune(db, group_id)
        # One whose moment came while the user's was being made is made with it.
        group = db.get(CheckGroup, group_id) if by_hand else None
        passed = moment_before(group, utcnow()) if group else None
        if passed and (group.last_moment is None or passed > group.last_moment):
            group.last_moment = passed
            db.commit()
    except Exception:  # noqa: BLE001 - never take the scheduler down
        db.rollback()
        log.exception("scheduled checks: the check of group %s failed", group_id)
        _finish(db, run_id, "error")
    finally:
        db.close()
        with _LOCK:
            _CHECKING.discard(group_id)
            _QUEUED.discard(group_id)
    catch_up(group_id, client)                   # asked for while this was going on


def count_blocked(db: Session, run_id: int, domains: list[dict]) -> dict[str, int | None]:
    """How many of a check's answers some operator did not pass, and how many
    of those are about a money domain or its AMP domain, as the check's row
    keeps them; None when nothing was answered. `domains`: the check's."""
    money = {d["domain"] for d in domains if d.get("money")}
    answers = db.query(CheckGroupAnswer.statuses, CheckGroupAnswer.main_domain, CheckGroupAnswer.domain).filter(
        CheckGroupAnswer.run_id == run_id).all()
    failing = [main or domain for statuses, main, domain in answers if blocks.kind_of(statuses) == blocks.NOT_PASS]
    return {"blocked": len(failing) if answers else None,
            "blocked_money": sum(d in money for d in failing) if answers else None}


def missing(db: Session, row: CheckGroupRun) -> dict[str, list[str]]:
    """GEO → the domains, AMP ones too, the check has no answer about. Of one
    that got to no request, the AMP domains are not known yet."""
    answered = {(a.geo, a.domain) for a in db.query(
        CheckGroupAnswer.geo, CheckGroupAnswer.domain, CheckGroupAnswer.statuses).filter(
        CheckGroupAnswer.run_id == row.id) if blocks.kind_of(a.statuses) != blocks.UNCHECKED}
    asked = to_send([d["domain"] for d in row.domains], row.geos, row.amps or {})
    out = {geo: [d for d in domains if (geo, d) not in answered] for geo, domains in asked.items()}
    return {geo: domains for geo, domains in out.items() if domains}


def in_requests(by_geo: dict[str, list[str]]) -> list[tuple[str, list[str]]]:
    return [(geo, part) for geo, domains in by_geo.items() for part in pc.batches(domains)]


def outcome(db: Session, row: CheckGroupRun) -> dict[str, int | None]:
    """The numbers a check's row keeps of what it found."""
    return {**count_blocked(db, row.id, row.domains),
            "unanswered": len({d for domains in missing(db, row).values() for d in domains})}


def _finish(db: Session, run_id: int | None, stopped: str | None = None) -> None:
    """Close a check's row — by query: the group may have been deleted while
    it was being checked, and its rows with it. Then what was still written
    for it goes too."""
    if run_id is None:
        return
    db.expire_all()
    row = db.get(CheckGroupRun, run_id)
    values = {"finished_at": utcnow()}
    if row is not None:
        values |= outcome(db, row)
        # A restart right after the last answer cut nothing short.
        if stopped and not (stopped == "restart" and row.requests and not values["unanswered"]):
            values["stopped"] = stopped
    if not db.query(CheckGroupRun).filter(CheckGroupRun.id == run_id).update(values, synchronize_session=False):
        db.query(CheckGroupAnswer).filter(CheckGroupAnswer.run_id == run_id).delete(synchronize_session=False)
    db.commit()


def to_send(domains: list[str], geos: list[str], amps: dict[str, dict]) -> dict[str, list[str]]:
    """Each GEO gets every domain, followed by their AMP domains."""
    return pc.add_amp({g: list(domains) for g in geos}, {d: a["hosts"] for d, a in amps.items()}) if domains else {}


def _check(db: Session, project: Project, group: CheckGroup, row: CheckGroupRun,
           client: httpx.Client | None, *, even_paused: bool = False, urgent: bool = False) -> str | None:
    """Make the check. Returns why it stopped before the end, if it did."""
    conn = pc.connection()
    if not (conn["url"] and conn["token"]):
        return "not_connected"
    find_amps(db, group, second_try=True)
    row.amps = amps_of(group)
    names = [d["domain"] for d in row.domains]
    requests = in_requests(to_send(names, row.geos, row.amps))
    row.requests = len(requests)
    db.commit()
    return _send(db, conn, project.id, group.id, row.id, requests, parents_of(row), client, even_paused=even_paused,
                 urgent=urgent)


def parents_of(row: CheckGroupRun) -> dict[str, str]:
    """AMP domain → the check's domain it belongs to."""
    names = [d["domain"] for d in row.domains]
    return {host: d for d in reversed(names) for host in (row.amps or {}).get(d, {}).get("hosts", []) if host not in names}


def _send(db: Session, conn: dict, project_id: int, group_id: int, run_id: int, requests: list[tuple[str, list[str]]],
          parents: dict[str, str], client: httpx.Client | None, *, even_paused: bool = False,
          urgent: bool = False) -> str | None:
    """Make a check's requests, one after another, each saved as soon as it is
    answered. Returns why it stopped before the last, if it did. `urgent`: the
    user pressed a button for it, so it goes first in the queue."""
    wait, silent = pc.timeout_minutes(), 0
    geos = list(dict.fromkeys(geo for geo, _ in requests))
    # The user agent the group's check was made with, kept on the check: a
    # check gone on with later goes on as it began.
    started = db.get(CheckGroupRun, run_id)
    engine = pc.ua_engine(started.engine if started else None)
    user_agent = pc.agent_for(engine)
    with pc._sending(project_id, pc.GROUP_TRIGGER, geos, requests=len(requests), exclusive=False) as progress:
        for n, (geo, domains) in enumerate(requests, 1):
            # Read again each time: a check can take long, and the user may
            # have paused or deleted the group, or the project, since.
            db.expire_all()
            group = db.get(CheckGroup, group_id)
            if group is None or (group.paused and not even_paused) or live_project(db, project_id) is None:
                return "paused"
            db.commit()
            sent = pc.send_one(conn["url"], conn["token"], geo, domains, client, wait_minutes=wait, urgent=urgent,
                               user_agent=user_agent,
                               who={"kind": "group", "project_id": project_id, "group_id": group_id,
                                    "send": progress["number"]})
            now = utcnow()
            db.add(ToolDelivery(
                tool=pc.TOOL, project_id=project_id, trigger=pc.GROUP_TRIGGER, geo=geo, engine=engine, domains=domains,
                ok=sent.ok,
                status_code=sent.status_code, response=sent.excerpt, request=sent.request, response_raw=sent.raw,
                duration_ms=None if sent.seconds is None else round(sent.seconds * 1000)))
            for domain, statuses in (pc.read_answer(sent.data, domains) if sent.ok else {}).items():
                db.add(CheckGroupAnswer(run_id=run_id, project_id=project_id, geo=geo, domain=domain,
                                        main_domain=parents.get(domain), statuses=statuses, checked_at=now))
            row = db.get(CheckGroupRun, run_id)
            if row is None:                      # deleted while this request was out
                db.commit()
                return "paused"
            if sent.ok:
                silent = 0
            else:
                silent += 1
                row.failed += 1
                row.error = f"{'HTTP ' + str(sent.status_code) + ': ' if sent.status_code else ''}{sent.excerpt}"[:300]
                log.warning("scheduled checks: the proxy checker refused %s for project %s: %s %s", geo, project_id,
                            sent.status_code, sent.excerpt[:120], extra={"skip_error_log": True})
            row.done += 1
            progress["done"] += 1
            enough = silent >= GIVE_UP_AFTER and n < len(requests)
            db.commit()
            if enough:
                return "refused"
    return None


# --------------------------------------------------------------------------
# What a check was made without: late AMP domains, and what got no answer
# --------------------------------------------------------------------------

#: Group → what is wanted of `catch_up`:
#: - "entered": send the AMP domains entered by hand;
#: - "look": read the sites again, and send those and what they name;
#: - "rest": send what the latest check got no answer about.
_ASKED: dict[int, set[str]] = {}
_CATCHING: dict[int, set[str]] = {}


#: Groups whose `catch_up` the user asked for: first in the queue.
_BY_HAND: set[int] = set()


def ask(group_id: int, what: str, by_hand: bool = False) -> None:
    """Note that `catch_up` is wanted; whoever runs next does it."""
    with _LOCK:
        _ASKED.setdefault(group_id, set()).add(what)
        if by_hand:
            _BY_HAND.add(group_id)


def catching_up(group_id: int) -> set[str]:
    """What of it is asked for or being done."""
    with _LOCK:
        return _ASKED.get(group_id, set()) | _CATCHING.get(group_id, set())


def catch_up(group_id: int, client: httpx.Client | None = None) -> None:
    """Do what was asked, unless a check of the group or another of these is
    under way: that one does it when it ends."""
    while True:
        with _LOCK:
            if group_id not in _ASKED or group_id in _CHECKING or group_id in _CATCHING:
                return
            what = _CATCHING[group_id] = _ASKED.pop(group_id)
            urgent = group_id in _BY_HAND
            _BY_HAND.discard(group_id)
        db = SessionLocal()
        try:
            _catch_up(db, group_id, what, client, urgent)
        except Exception:  # noqa: BLE001
            db.rollback()
            log.exception("scheduled checks: going on with the check of group %s failed", group_id)
        finally:
            db.close()
            with _LOCK:
                _CATCHING.pop(group_id, None)


def last_check(db: Session, group_id: int) -> CheckGroupRun | None:
    return (db.query(CheckGroupRun).filter(CheckGroupRun.group_id == group_id, CheckGroupRun.finished_at.isnot(None))
            .order_by(CheckGroupRun.id.desc()).first())


def unchecked(db: Session, group: CheckGroup, row: CheckGroupRun,
              by_hand: bool = False) -> dict[str, dict[str, list[str]]]:
    """The AMP domains known now that the check had to do without, or was not
    told of: domain → its AMP domain → the GEOs with no answer about it. Not
    ones the site has changed since: the check was right when it was made.
    `by_hand`: only the ones the user entered."""
    names, then = {d["domain"] for d in row.domains}, row.amps or {}
    wanted: dict[str, list[str]] = {}
    for domain, now in amps_of(group).items():
        had = then.get(domain) or {}
        if domain not in names or (by_hand and now["source"] != "manual"):
            continue
        hosts = [h for h in now["hosts"] if h not in names]
        if had.get("hosts"):
            late = set(had["hosts"]) if had.get("late") else set()
            hosts = [h for h in hosts if h in late or (now["source"] == "manual" and h not in had["hosts"])]
        if hosts:
            wanted[domain] = hosts
    if not wanted:
        return {}
    answered = {(g, d) for g, d in db.query(CheckGroupAnswer.geo, CheckGroupAnswer.domain).filter(
        CheckGroupAnswer.run_id == row.id, CheckGroupAnswer.main_domain.isnot(None))}
    out = {domain: {h: geos for h in hosts if (geos := [g for g in row.geos if (g, h) not in answered])}
           for domain, hosts in wanted.items()}
    return {domain: hosts for domain, hosts in out.items() if hosts}


def late_requests(late: dict[str, dict[str, list[str]]], geos: list[str]) -> list[tuple[str, list[str]]]:
    """What asking about them takes: as many to a request as any check has."""
    missing = {h: where for hosts in late.values() for h, where in hosts.items()}
    return [(geo, part) for geo in geos for part in pc.batches([h for h, where in missing.items() if geo in where])]


def _catch_up(db: Session, group_id: int, what: set[str], client: httpx.Client | None, urgent: bool = False) -> None:
    group = db.get(CheckGroup, group_id)
    project = live_project(db, group.project_id) if group else None
    if project is None or made_up(db, project):
        return
    # Asked for by hand, so a paused group is no reason not to.
    project_id, was_paused = project.id, group.paused
    if "look" in what:
        find_amps(db, group)
    row, conn = last_check(db, group_id), pc.connection()
    if row is None or not (conn["url"] and conn["token"]):
        return                                   # the first check will take them along
    rest = "rest" in what
    if rest and not row.requests:                # it ended before they were known
        find_amps(db, group)
        row.amps = amps_of(group)
        late = {}
    else:
        late = unchecked(db, group, row, by_hand="look" not in what) if what - {"rest"} else {}
    if late:
        now, then = amps_of(group), dict(row.amps or {})
        for domain, hosts in late.items():
            had = (then.get(domain) or {}).get("hosts", [])
            then[domain] = {**now[domain], "hosts": [*had, *(h for h in hosts if h not in had)], "late": True}
        row.amps = then
    if rest:
        gaps = missing(db, row)                  # the late ones among them
        requests = in_requests(gaps)
        # The numbers are then of what went through and what is still to do.
        row.done -= row.failed
        row.requests, row.failed, row.error = row.done + len(requests), 0, None
        for geo, domains in gaps.items():        # an answer without a status is none
            db.query(CheckGroupAnswer).filter(
                CheckGroupAnswer.run_id == row.id, CheckGroupAnswer.geo == geo,
                CheckGroupAnswer.domain.in_(domains)).delete(synchronize_session=False)
    else:
        requests = late_requests(late, row.geos)
        row.requests += len(requests)
    run_id, parents = row.id, parents_of(row)
    db.commit()
    if not requests and not rest:
        return
    stopped = _send(db, conn, project_id, group_id, run_id, requests, parents, client, even_paused=was_paused,
                    urgent=urgent)
    db.expire_all()
    row = db.get(CheckGroupRun, run_id)
    if row is None:                              # deleted meanwhile
        db.query(CheckGroupAnswer).filter(CheckGroupAnswer.run_id == run_id).delete(synchronize_session=False)
    else:
        for key, n in outcome(db, row).items():
            setattr(row, key, n)
        if rest:
            row.stopped = stopped
        if not row.unanswered:
            row.retry_at = None
    db.commit()


# --------------------------------------------------------------------------
# Going on with an incomplete check by itself
# --------------------------------------------------------------------------

def _plan_retry(db: Session, run_id: int, cause: str, at: datetime) -> None:
    """Once for each cause, and not when the next check is sooner."""
    row = db.get(CheckGroupRun, run_id)
    group = db.get(CheckGroup, row.group_id) if row else None
    if group is None or group.paused or not row.unanswered or cause in (row.retries or []):
        return
    if cause == "refused" and row.stopped not in (None, "refused"):
        return                                   # paused, or never connected: not for a retry to mend
    following = next_moment(group)
    if following and following <= at:
        return
    row.retries, row.retry_at = [*(row.retries or []), cause], at
    db.commit()
    _schedule_retry(run_id, at)


def _schedule_retry(run_id: int, at: datetime) -> None:
    scheduler.get_scheduler().add_job(
        retry_due, trigger=DateTrigger(run_date=at, timezone="UTC"), id=f"check-retry-{run_id}",
        name=f"check-retry-{run_id}", replace_existing=True, misfire_grace_time=None)


def _take_retry(now: datetime) -> tuple[int, int, bool] | None:
    """The next one due: its group, its check, whether it is still wanted. It
    is not due any more from here on, whatever becomes of it."""
    db = SessionLocal()
    try:
        row = (db.query(CheckGroupRun).filter(CheckGroupRun.retry_at <= now + timedelta(seconds=5))
               .order_by(CheckGroupRun.retry_at, CheckGroupRun.id).first())
        if row is None:
            return None
        row.retry_at = None
        db.commit()
        group = db.get(CheckGroup, row.group_id)
        latest = db.query(CheckGroupRun.id).filter(CheckGroupRun.group_id == row.group_id).order_by(
            CheckGroupRun.id.desc()).limit(1).scalar()
        wanted = (group is not None and not group.paused and latest == row.id and bool(row.unanswered)
                  and live_project(db, group.project_id) is not None)
        return row.group_id, row.id, wanted
    finally:
        db.close()


#: [whether they are being made, whether another came due meanwhile]
_RETRYING = [False, False]


def retry_due(now: datetime | None = None, client: httpx.Client | None = None) -> None:
    """The retries that are due, one after another (top-level, so the job
    store can pickle it)."""
    with _LOCK:
        if _RETRYING[0]:
            _RETRYING[1] = True
            return
        _RETRYING[0] = True
    while True:
        try:
            while taken := _take_retry(now or utcnow()):
                group_id, run_id, wanted = taken
                if not wanted:
                    continue
                ask(group_id, "rest")
                catch_up(group_id, client)
                # Cut short by a restart, and then the Proxy Checker was down.
                db = SessionLocal()
                try:
                    _plan_retry(db, run_id, "refused", utcnow() + REFUSED_RETRY)
                finally:
                    db.close()
        except Exception:  # noqa: BLE001 - never take the scheduler down
            log.exception("scheduled checks: going on with the incomplete checks failed")
        with _LOCK:
            if not _RETRYING[1]:
                _RETRYING[0] = False
                return
            _RETRYING[1] = False


def prune(db: Session, group_id: int) -> None:
    """Only the newest KEEP_RUNS checks of a group are kept. Of one deleted
    while it was being checked, none."""
    keep = KEEP_RUNS if db.get(CheckGroup, group_id) is not None else 0
    old = [r for (r,) in db.query(CheckGroupRun.id).filter(CheckGroupRun.group_id == group_id)
           .order_by(CheckGroupRun.id.desc()).offset(keep)]
    if old:
        db.query(CheckGroupAnswer).filter(CheckGroupAnswer.run_id.in_(old)).delete(synchronize_session=False)
        db.query(CheckGroupRun).filter(CheckGroupRun.id.in_(old)).delete(synchronize_session=False)
        db.commit()


def result(db: Session, row: CheckGroupRun) -> dict:
    """What a check found: the main domains and the AMP domains some operator
    did not pass — the same rule as Daily Checks — and how many were answered
    about. A row is money when its main domain was marked so. `domains` and
    `verdicts` are for looking one domain up, passed or not: what was asked
    about, and GEO → domain → whether every operator passed it. One with no
    answer is in no verdict."""
    money = {d["domain"] for d in row.domains if d.get("money")}
    main, amp, checked, amp_checked = [], [], set(), set()
    verdicts: dict[str, dict[str, bool]] = {g: {} for g in row.geos}
    gaps = in_requests(missing(db, row)) if row.unanswered else []
    for a in (db.query(CheckGroupAnswer).filter(CheckGroupAnswer.run_id == row.id)
              .order_by(CheckGroupAnswer.geo, CheckGroupAnswer.domain)):
        (amp_checked if a.main_domain else checked).add((a.geo, a.domain))
        kind = blocks.kind_of(a.statuses)
        if kind != blocks.UNCHECKED:
            verdicts.setdefault(a.geo, {})[a.domain] = kind == blocks.PASS
        if kind != blocks.NOT_PASS:
            continue
        (amp if a.main_domain else main).append({
            "geo": a.geo, "domain": a.domain, "main_domain": a.main_domain,
            "money": (a.main_domain or a.domain) in money, "proxies": a.statuses, "checked_at": a.checked_at})
    for rows in (main, amp):
        rows.sort(key=lambda r: (r["geo"], not r["money"]))       # stable: by name within
    amp_hosts = {h for a in (row.amps or {}).values() for h in a["hosts"]} - {d["domain"] for d in row.domains}
    return {
        "geos": row.geos, "verdicts": verdicts,
        # What asking about the ones with no answer takes.
        "rest_requests": len(gaps),
        "domains": [{"domain": d["domain"], "amps": ((row.amps or {}).get(d["domain"]) or {}).get("hosts", [])}
                    for d in row.domains],
        "rows": main, "amp_rows": amp, "checked": len(checked), "amp_checked": len(amp_checked),
        "asked": len(row.domains) * len(row.geos), "amp_asked": len(amp_hosts) * len(row.geos),
        # Checked without an AMP domain because it could not be learned.
        "amp_unknown": [{"domain": d, "problem": a["problem"]} for d, a in sorted((row.amps or {}).items())
                        if a["source"] == "failed"],
    }


# --------------------------------------------------------------------------
# The timer
# --------------------------------------------------------------------------

_PREFIX = "check-group-"


def unschedule(group_id: int) -> None:
    for ap_id in (f"{_PREFIX}{group_id}", f"{_PREFIX}{group_id}-late"):
        try:
            scheduler.get_scheduler().remove_job(ap_id)
        except Exception:  # noqa: BLE001 - not there
            pass


def schedule(group: CheckGroup) -> None:
    if group.paused:
        unschedule(group.id)
        return
    scheduler.get_scheduler().add_job(
        tick, trigger=IntervalTrigger(hours=group.hours, start_date=group.since, timezone="UTC"),
        id=f"{_PREFIX}{group.id}", name=f"{_PREFIX}{group.id}", args=[group.id], replace_existing=True,
        # A check missed while the host slept is made when it wakes, once.
        misfire_grace_time=None, coalesce=True, max_instances=1)


def unschedule_project(db: Session, project_id: int) -> None:
    for (group_id,) in db.query(CheckGroup.id).filter(CheckGroup.project_id == project_id).all():
        unschedule(group_id)


def restore_project(db: Session, project_id: int) -> None:
    """Out of the trash: each goes on from its next moment."""
    groups = db.query(CheckGroup).filter(CheckGroup.project_id == project_id).all()
    for group in groups:
        group.armed_at = utcnow()
    db.commit()
    for group in groups:
        schedule(group)


def resume() -> None:
    """At start-up, once the scheduler runs: the timers; checks a restart cut
    short are said to be, and gone on with a minute later; one whose moment
    passed while the app was off is made then — the rotators are caught up
    with first."""
    db = SessionLocal()
    try:
        cut_short = {group_id: run_id for run_id, group_id in db.query(CheckGroupRun.id, CheckGroupRun.group_id)
                     .filter(CheckGroupRun.finished_at.is_(None)).order_by(CheckGroupRun.id).all()}
        for (run_id,) in db.query(CheckGroupRun.id).filter(CheckGroupRun.finished_at.is_(None)).all():
            _finish(db, run_id, "restart")
        groups = db.query(CheckGroup).filter(CheckGroup.project_id.notin_(trashed_ids(db))).all()
        ap, keep = scheduler.get_scheduler(), {f"{_PREFIX}{g.id}" for g in groups}
        for job in ap.get_jobs():
            if job.id.startswith(_PREFIX) and job.id not in keep:
                ap.remove_job(job.id)
        for group in groups:
            schedule(group)
            if is_due(group, utcnow()):
                ap.add_job(tick, trigger=DateTrigger(run_date=utcnow() + timedelta(minutes=1), timezone="UTC"),
                           id=f"{_PREFIX}{group.id}-late", args=[group.id], replace_existing=True,
                           misfire_grace_time=None)
                db.query(CheckGroupRun).filter(CheckGroupRun.group_id == group.id).update(
                    {CheckGroupRun.retry_at: None}, synchronize_session=False)
                db.commit()                      # that check is of everything
            elif group.id in cut_short:
                _plan_retry(db, cut_short[group.id], "restart", utcnow() + RESTART_RETRY)
        for run_id, at in db.query(CheckGroupRun.id, CheckGroupRun.retry_at).filter(
                CheckGroupRun.retry_at.isnot(None)).all():
            _schedule_retry(run_id, max(at, utcnow() + RESTART_RETRY))
    finally:
        db.close()
