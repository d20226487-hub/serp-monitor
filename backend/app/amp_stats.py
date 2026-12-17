"""The AMP statistics: how soon AMP domains are blocked, and how long the
replaced ones stay in the SERPs (user, 2026-12-13; the project's Stats tab).

Every AMP domain a rotator names after this is switched on is FOLLOWED, in
each of the GEOs chosen for its project, until it is blocked there. Once a
period (every 12 h, 24 h, week … at a set time) each one is checked by the
Proxy Checker. The user's rule for calling it blocked, three checks in a row:

1. "regular" — every period. BLOCKING or more operators say FAIL: it is
2. "recheck" — asked again at once. Passes: a false alarm, and it goes on being
   checked every period. Fails again: the next period's check is
3. "confirm". Fails: BLOCKED — and the time it took counts to the FIRST of the
   three. Passes: PAUSED, with a warning, for the user to decide: "continue"
   (one more "confirm" next period), mark it blocked, or dismiss it.

One that is not blocked in `periods` periods (10 by default) has SURVIVED and
is not checked any more. Blocked at its very first check, it was blocked some
time before anyone looked: counted apart, never in the average. Countries are
apart from each other: blocked in one, it is still followed in the others.

No answer is not a FAIL. What was not answered is asked again RETRY_MINUTES
later — 15, then 60 — and then given up until the next period, and the user is
told (the header, the Stats tab).

These checks are nobody else's: they are not in Blocks, and no other check
counts here. Their sends are in tool_deliveries (pc.STATS_TRIGGER), for the
Errors page and the clean-up.

The second half needs no checks: from the day a rotator last named an AMP
domain to the last UPLOADED Google SERP that still shows it (`kept`).
"""
from __future__ import annotations

import bisect
import json
import logging
import threading
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Iterable, NamedTuple
from urllib.parse import urlsplit

import httpx
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy import or_
from sqlalchemy.orm import Session

from . import proxy_checker as pc
from . import scheduler
from .amp_rotator import amp_periods, clean_host, utcnow
from .db import SessionLocal
from .live_projects import live_project
from .models import (
    AmpDomain, AmpDomainSeen, AmpEndpoint, AmpStatEvent, AmpStatTrack, AppSetting, Job, JobRun, Project, Result, ToolDelivery,
)
from .positions_csv import counted_host

log = logging.getLogger(__name__)

#: How many operators must say FAIL (user: "2 or more operators").
BLOCKING = 2
RETRY_MINUTES = (15, 60)
#: After this many requests in a row without an answer, the rest of that
#: project's country waits for the retry: the Proxy Checker is down.
GIVE_UP_AFTER = 3

REGULAR, RECHECK, CONFIRM = "regular", "recheck", "confirm"
CHECKING, PAUSED, BLOCKED, SURVIVED, DISMISSED = "checking", "paused", "blocked", "survived", "dismissed"
STATUSES = (CHECKING, PAUSED, BLOCKED, SURVIVED, DISMISSED)

# --------------------------------------------------------------------------
# The setting: one for all projects (Settings → Tools Connection)
# --------------------------------------------------------------------------

KEY_CONFIG, KEY_STATE = "amp_stats", "amp_stats_state"
DEFAULT_TIME, DEFAULT_HOURS, DEFAULT_PERIODS = "04:00", 24, 10
#: Under 3 hours, a period would be over before its last retry.
HOURS_MIN, HOURS_MAX = 3, 24 * 90
PERIODS_MIN, PERIODS_MAX = 1, 365


class Config(NamedTuple):
    enabled: bool = False
    #: HH:MM, UTC.
    time: str = DEFAULT_TIME
    hours: int = DEFAULT_HOURS
    periods: int = DEFAULT_PERIODS
    #: The checks fall at this moment plus whole intervals.
    anchor: datetime | None = None
    #: AMP domains named before this are not followed (but today's are).
    enabled_at: datetime | None = None
    #: Whose user agent the Proxy Checker opens them with (pc.UA_ENGINES).
    engine: str = pc.DEFAULT_ENGINE


def _read(db: Session, key: str) -> dict:
    row = db.get(AppSetting, key)
    try:
        value = json.loads(row.value) if row and row.value else {}
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _write(db: Session, key: str, value: dict) -> None:
    """Not committed here."""
    text = json.dumps(value)
    row = db.get(AppSetting, key)
    if row is None:
        db.add(AppSetting(key=key, value=text))
    else:
        row.value = text


def _stamp(value) -> datetime | None:
    try:
        return datetime.fromisoformat(value) if value else None
    except (TypeError, ValueError):
        return None


def config(db: Session) -> Config:
    raw = _read(db, KEY_CONFIG)
    return Config(bool(raw.get("enabled")), raw.get("time") or DEFAULT_TIME, int(raw.get("hours") or DEFAULT_HOURS),
                  int(raw.get("periods") or DEFAULT_PERIODS), _stamp(raw.get("anchor")), _stamp(raw.get("enabled_at")),
                  pc.ua_engine(raw.get("engine")))


def first_moment(now: datetime, hhmm: str, hours: int) -> datetime:
    """The first check after `now`: at that time of day — or, for an interval
    under a day, the nearest of the moments that fall into step with it."""
    hour, minute = (int(x) for x in hhmm.split(":"))
    at = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if at <= now:
        at += timedelta(days=1)
    while at - timedelta(hours=hours) > now:
        at -= timedelta(hours=hours)
    return at


def moment_before(cfg: Config, now: datetime) -> datetime | None:
    """The latest moment a check was planned for; None before the first."""
    if cfg.anchor is None or now < cfg.anchor:
        return None
    step = timedelta(hours=cfg.hours)
    return cfg.anchor + (now - cfg.anchor) // step * step


def save_config(db: Session, *, enabled: bool, time: str, hours: int, periods: int,
                engine: str | None = None, now: datetime | None = None) -> Config:
    """ValueError on a value out of range. The moments move only when the
    time or the interval does, or on switching on."""
    if not pc.valid_time(time):
        raise ValueError("The time must be HH:MM")
    if not HOURS_MIN <= hours <= HOURS_MAX:
        raise ValueError(f"The interval must be {HOURS_MIN}–{HOURS_MAX} hours")
    if not PERIODS_MIN <= periods <= PERIODS_MAX:
        raise ValueError(f"The limit must be {PERIODS_MIN}–{PERIODS_MAX} checks")
    if engine is not None and engine not in pc.UA_ENGINES:
        raise ValueError(f"The user agent must be one of {', '.join(pc.UA_ENGINES)}")
    now = now or utcnow()
    old = config(db)
    anchor, since = old.anchor, old.enabled_at
    if enabled and (not old.enabled or (time, hours) != (old.time, old.hours) or anchor is None):
        anchor = first_moment(now, time, hours)
    if enabled and not old.enabled:
        since = now
    cfg = Config(enabled, time, hours, periods, anchor, since, engine or old.engine)
    _write(db, KEY_CONFIG, {**cfg._asdict(), "anchor": anchor and anchor.isoformat(),
                            "enabled_at": since and since.isoformat()})
    db.commit()
    return cfg


# --------------------------------------------------------------------------
# One AMP domain's steps
# --------------------------------------------------------------------------

def count(statuses: dict[str, str]) -> tuple[int, int]:
    """(operators that said FAIL, operators that said PASS or FAIL). Any other
    word is no verdict."""
    words = [str(s).strip().upper() for s in statuses.values()]
    return words.count("FAIL"), words.count("FAIL") + words.count("PASS")


def answered(track: AmpStatTrack, failed: int, total: int, at: datetime, limit: int) -> str:
    """Take an answer: the track moves one step. Returns what it led to, for
    the history. See the module docstring for the rule."""
    track.first_checked_at = track.first_checked_at or at
    track.last_checked_at, track.last_failed, track.last_total = at, failed, total
    track.missed_at = track.last_error = None
    blocked = failed >= BLOCKING
    if track.stage == RECHECK:
        if blocked:
            track.stage, track.due = CONFIRM, False
            return "failed"
        track.stage, track.series_start = REGULAR, None
        return "false_alarm" if _goes_on(track, at, limit) else SURVIVED
    track.periods += 1
    if track.stage == CONFIRM:
        track.due = False
        if not blocked:
            track.status = PAUSED
            return PAUSED
        _block(track, "checks", at)
        return BLOCKED
    if blocked:
        # Still due: the recheck follows at once, or as soon as one is answered.
        track.stage, track.series_start = RECHECK, at
        return "failed"
    return "ok" if _goes_on(track, at, limit) else SURVIVED


def _goes_on(track: AmpStatTrack, at: datetime, limit: int) -> bool:
    track.due = False
    if track.periods < limit:
        return True
    track.status, track.ended_at = SURVIVED, at
    return False


def _block(track: AmpStatTrack, by: str, at: datetime) -> None:
    track.status, track.blocked_by, track.ended_at = BLOCKED, by, at
    track.blocked_at = track.series_start or at


class NotNow(Exception):
    """The action does not fit where the AMP domain is."""


def decide(db: Session, track: AmpStatTrack, action: str, now: datetime | None = None) -> None:
    apply(db, track, action, now or utcnow())
    db.commit()


def apply(db: Session, track: AmpStatTrack, action: str, now: datetime) -> None:
    """The user's word on one: "continue" / "block" a paused one, "dismiss"
    any, "restore" a dismissed one. Not committed."""
    if action in ("continue", "block") and track.status != PAUSED:
        raise NotNow("Only a paused AMP domain can be continued or marked as blocked.")
    if action == "continue":
        track.status = CHECKING                 # its stage is still "confirm"
    elif action == "block":
        _block(track, "user", now)
    elif action == "dismiss":
        if track.status == DISMISSED:
            raise NotNow("It is dismissed already.")
        track.dismissed_from, track.status, track.due = track.status, DISMISSED, False
    elif action == "restore":
        if track.status != DISMISSED:
            raise NotNow("Only a dismissed AMP domain can be restored.")
        track.status, track.dismissed_from = track.dismissed_from or CHECKING, None
    else:
        raise ValueError(action)
    db.add(AmpStatEvent(track_id=track.id, at=now, kind=action, outcome=track.status))


# --------------------------------------------------------------------------
# Which are followed
# --------------------------------------------------------------------------

def chosen_geos(db: Session, project: Project) -> dict[str, datetime]:
    """GEO → since when it is followed; only ones the project still has."""
    raw = project.amp_stats_geos or {}
    return {g: _stamp(raw[g]) or datetime.min for g in pc.project_geos(db, project) if g in raw}


def choose_geos(db: Session, project: Project, geos: Iterable[str], now: datetime | None = None) -> None:
    now = now or utcnow()
    old = project.amp_stats_geos or {}
    project.amp_stats_geos = {g: old.get(g) or now.isoformat() for g in pc.clean_geos(geos)}
    db.commit()


def enrol(db: Session, project: Project, cfg: Config) -> int:
    """Start following what the rotators named since the last time: today's AMP
    domains, and those already replaced between two checks. Not committed."""
    geos = chosen_geos(db, project)
    if not geos or cfg.enabled_at is None:
        return 0
    mine = {clean_host(d): d for d in project.domains or [] if clean_host(d)}
    # AMP domain → (its site, since when, whether it is today's).
    named: dict[str, tuple[str, datetime, bool]] = {}
    first: dict[tuple[str, str], datetime] = {}
    for s in db.query(AmpDomainSeen).filter(AmpDomainSeen.project_id == project.id, AmpDomainSeen.source == "rotator"):
        first[(s.domain, s.amp_domain)] = s.first_seen
        named.setdefault(s.amp_domain, (s.domain, s.first_seen, False))
    for a in db.query(AmpDomain).filter(AmpDomain.project_id == project.id):
        named[a.amp_domain] = (a.domain, min(a.since, first.get((a.domain, a.amp_domain), a.since)), True)
    have = {(g, a) for g, a in db.query(AmpStatTrack.geo, AmpStatTrack.amp_domain)
            .filter(AmpStatTrack.project_id == project.id)}
    new = 0
    for geo, chosen_at in geos.items():
        after = max(cfg.enabled_at, chosen_at)
        for amp, (site, since, today) in named.items():
            if site not in mine or amp in mine or (geo, amp) in have or not (today or since >= after):
                continue
            db.add(AmpStatTrack(project_id=project.id, geo=geo, amp_domain=amp, main_domain=mine[site],
                                amp_since=since))
            new += 1
    return new


# --------------------------------------------------------------------------
# Checking
# --------------------------------------------------------------------------

_RUN = threading.Lock()


def running() -> bool:
    return _RUN.locked()


def _followed(db: Session) -> list[tuple[Project, list[str]]]:
    projects = db.query(Project).filter(Project.deleted_at.is_(None)).order_by(Project.id).all()
    return [(p, list(geos)) for p in projects if (geos := chosen_geos(db, p))]


def made_up(db: Session, project: Project) -> bool:
    """The demo (demo_seed): its rotator is a .invalid one, which cannot exist,
    so its AMP domains are invented. Shown like any other, never checked."""
    urls = [u for (u,) in db.query(AmpEndpoint.url).filter(AmpEndpoint.project_id == project.id)]
    return bool(urls) and all((urlsplit(u).hostname or "").endswith(".invalid") for u in urls)


def _due(db: Session):
    return db.query(AmpStatTrack).filter(AmpStatTrack.due.is_(True), AmpStatTrack.status == CHECKING)


def check_due(db: Session, client: httpx.Client | None = None) -> int:
    """Ask about every AMP domain that is owed a check. Returns how many still
    are. Committed after each request, so a restart loses nothing."""
    groups: dict[tuple[int, str], list[int]] = defaultdict(list)
    for t in _due(db).order_by(AmpStatTrack.project_id, AmpStatTrack.geo, AmpStatTrack.id):
        groups[(t.project_id, t.geo)].append(t.id)
    conn = pc.connection()
    if not (conn["url"] and conn["token"]):
        _due(db).update({AmpStatTrack.last_error: "the Proxy Checker is not connected"}, synchronize_session=False)
        db.commit()
        return _due(db).count()
    wait = pc.timeout_minutes()
    for (project_id, geo), ids in groups.items():
        silent = 0
        for part in pc.batches(ids):
            again, ok = _ask(db, conn, project_id, geo, part, wait, client)
            if again:
                # The recheck after a failed check, at once. One that is not
                # answered stays due, for the retry.
                _ask(db, conn, project_id, geo, again, wait, client)
            silent = 0 if ok else silent + 1
            if silent >= GIVE_UP_AFTER:
                break
    return _due(db).count()


def _ask(db: Session, conn: dict, project_id: int, geo: str, ids: list[int], wait: int,
         client: httpx.Client | None) -> tuple[list[int], bool]:
    """One request. Returns (the ones to recheck now, whether it was
    answered)."""
    # Read again each time: minutes pass between requests, and the user may
    # have dismissed one, or put the project in the trash.
    db.expire_all()
    if not config(db).enabled or live_project(db, project_id) is None:
        return [], True
    tracks = {t.amp_domain: t.id for t in _due(db).filter(AmpStatTrack.id.in_(ids)).order_by(AmpStatTrack.id)}
    if not tracks:
        return [], True
    domains = list(tracks)
    db.commit()                                 # nothing is held open while it is out
    engine = config(db).engine
    sent = pc.send_one(conn["url"], conn["token"], geo, domains, client, wait_minutes=wait,
                       who={"kind": "stats", "project_id": project_id}, user_agent=pc.agent_for(engine))
    now = utcnow()
    db.add(ToolDelivery(tool=pc.TOOL, project_id=project_id, trigger=pc.STATS_TRIGGER, geo=geo, engine=engine,
                        domains=domains,
                        ok=sent.ok, status_code=sent.status_code, response=sent.excerpt, request=sent.request,
                        response_raw=sent.raw, duration_ms=None if sent.seconds is None else round(sent.seconds * 1000)))
    if not sent.ok:
        log.warning("amp stats: the proxy checker refused %s for project %s: %s %s", geo, project_id,
                    sent.status_code, (sent.excerpt or "")[:120], extra={"skip_error_log": True})
    answers = pc.read_answer(sent.data, domains) if sent.ok else {}
    again = []
    limit = config(db).periods
    for domain, track_id in tracks.items():
        track = db.get(AmpStatTrack, track_id, populate_existing=True)
        if track is None or track.status != CHECKING:
            continue                            # decided about while the request was out
        statuses = answers.get(domain, {})
        failed, total = count(statuses)
        if not total:
            track.last_error = ("no operator said PASS or FAIL" if statuses
                                else "nothing about this domain in the answer" if sent.ok
                                else f"{sent.status_code or ''} {sent.excerpt or 'no answer'}".strip())[:400]
            continue
        kind = track.stage
        outcome = answered(track, failed, total, now, limit)
        db.add(AmpStatEvent(track_id=track.id, at=now, kind=kind, outcome=outcome, statuses=statuses,
                            failed=failed, total=total))
        if kind == REGULAR and track.stage == RECHECK:
            again.append(track.id)
    db.commit()
    return again, bool(answers)


def give_up(db: Session, now: datetime | None = None) -> int:
    """What no try got an answer about: left until the next period, and said."""
    now = now or utcnow()
    tracks = _due(db).all()
    for t in tracks:
        t.due, t.missed_at = False, now
        db.add(AmpStatEvent(track_id=t.id, at=now, kind="missed", error=t.last_error))
    db.commit()
    return len(tracks)


def run(attempt: int = 1, now: datetime | None = None, client: httpx.Client | None = None) -> None:
    """One try at a period's check: the first at its moment, the others for
    what was not answered. One at a time; a later one waits."""
    with _RUN:
        db = SessionLocal()
        try:
            cfg = config(db)
            if not cfg.enabled:
                _due(db).update({AmpStatTrack.due: False}, synchronize_session=False)
                db.commit()
                return
            if attempt == 1:
                # Seconds early still is that moment's. Never twice for one:
                # a start-up and the timer can both bring it.
                moment = moment_before(cfg, (now or utcnow()) + timedelta(seconds=5))
                if moment is None or _read(db, KEY_STATE).get("moment") == moment.isoformat():
                    return
                _cancel(_RETRY_TICK)
                give_up(db)                     # the last period's, still waiting for a retry
                for project, geos in _followed(db):
                    if made_up(db, project):
                        continue
                    enrol(db, project, cfg)
                    db.flush()
                    db.query(AmpStatTrack).filter(
                        AmpStatTrack.project_id == project.id, AmpStatTrack.geo.in_(geos),
                        AmpStatTrack.status == CHECKING,
                    ).update({AmpStatTrack.due: True}, synchronize_session=False)
                _write(db, KEY_STATE, {"moment": moment.isoformat(), "attempt": 1})
            else:
                _write(db, KEY_STATE, {**_read(db, KEY_STATE), "attempt": attempt})
            db.commit()
            left = check_due(db, client)
            if not left:
                return
            if attempt <= len(RETRY_MINUTES):
                _retry(attempt + 1, RETRY_MINUTES[attempt - 1])
                return
            give_up(db)
            log.warning("amp stats: %d AMP domain(s) not checked this period, after %d tries", left, attempt)
        except Exception:  # noqa: BLE001 - never take the scheduler down
            db.rollback()
            log.exception("amp stats: the check failed (try %s)", attempt)
            if attempt <= len(RETRY_MINUTES):
                _retry(attempt + 1, RETRY_MINUTES[attempt - 1])
        finally:
            db.close()


# --- the timer ---------------------------------------------------------------

_TICK, _RETRY_TICK = "amp-stats", "amp-stats-retry"


def _cancel(ap_id: str) -> None:
    try:
        scheduler.get_scheduler().remove_job(ap_id)
    except Exception:  # noqa: BLE001 - there is none
        pass


def _retry(attempt: int, minutes: float) -> None:
    scheduler.get_scheduler().add_job(
        run, trigger=DateTrigger(datetime.now(timezone.utc) + timedelta(minutes=minutes)), id=_RETRY_TICK,
        name=_RETRY_TICK, args=[attempt], replace_existing=True, misfire_grace_time=None)


def upsert_schedule(cfg: Config) -> None:
    if not cfg.enabled or cfg.anchor is None:
        _cancel(_TICK)
        _cancel(_RETRY_TICK)
        return
    scheduler.get_scheduler().add_job(
        run, id=_TICK, name=_TICK, replace_existing=True, misfire_grace_time=None, coalesce=True, max_instances=1,
        trigger=IntervalTrigger(hours=cfg.hours, start_date=cfg.anchor.replace(tzinfo=timezone.utc), timezone="UTC"))


def _next(ap_id: str) -> str | None:
    job = scheduler.get_scheduler().get_job(ap_id)
    return job.next_run_time.isoformat() if job and job.next_run_time else None


def next_run() -> str | None:
    return _next(_TICK)


def next_retry() -> str | None:
    return _next(_RETRY_TICK)


def resume() -> None:
    """At start-up, once the scheduler runs: the timer; and, a minute later —
    the rotators are caught up with first — a check whose moment passed while
    the app was off, or the rest of one that a restart cut short."""
    db = SessionLocal()
    try:
        cfg, state = config(db), _read(db, KEY_STATE)
        upsert_schedule(cfg)
        if not cfg.enabled:
            return
        moment = moment_before(cfg, utcnow())
        if moment is not None and state.get("moment") != moment.isoformat():
            _retry(1, 1)
        elif _due(db).first() is not None and next_retry() is None:
            _retry(int(state.get("attempt") or 1) + 1, 1)
    finally:
        db.close()


# --------------------------------------------------------------------------
# The numbers
# --------------------------------------------------------------------------

def hours_to_block(track: AmpStatTrack) -> float:
    return max(0.0, (track.blocked_at - track.amp_since).total_seconds() / 3600)


def at_first(track: AmpStatTrack) -> bool:
    """Blocked when it was first looked at: since when, nobody knows."""
    return track.status == BLOCKED and track.blocked_at == track.first_checked_at


def _line(tracks: list[AmpStatTrack]) -> dict:
    timed = [hours_to_block(t) for t in tracks if t.status == BLOCKED and not at_first(t)]
    return {
        "blocked": len(timed),
        "avg_hours": sum(timed) / len(timed) if timed else None,
        "min_hours": min(timed, default=None), "max_hours": max(timed, default=None),
        "at_first": sum(at_first(t) for t in tracks),
        "survived": sum(t.status == SURVIVED for t in tracks),
        "checking": sum(t.status in (CHECKING, PAUSED) for t in tracks),
    }


def ban_speed(tracks: list[AmpStatTrack]) -> dict:
    """How soon they are blocked: over all, and for each main domain, the
    quickest blocked first. Dismissed ones count nowhere."""
    tracks = [t for t in tracks if t.status != DISMISSED]
    by_site: dict[str, list[AmpStatTrack]] = defaultdict(list)
    for t in tracks:
        by_site[t.main_domain].append(t)
    rows = [{"domain": d, **_line(ts)} for d, ts in by_site.items()]
    rows.sort(key=lambda r: (r["avg_hours"] is None, r["avg_hours"] or 0, -r["at_first"], r["domain"]))
    return {**_line(tracks), "by_domain": rows}


def kept(sites: dict[str, tuple[str, date, date]], shown: dict[tuple[str, str], Iterable[date]],
         uploads: dict[str, Iterable[date]]) -> dict:
    """How long replaced AMP domains stay in the uploaded Google SERPs.

    `sites`: AMP domain -> (its site, the first and the last day it was named),
    replaced ones only; `shown`: (GEO, AMP domain) -> the days an upload showed
    it; `uploads`: GEO -> the days it has an upload.

    Days from the last day it was named to the last SERP showing it. The
    uploads are not daily (none at weekends, user 2026-12-15), so the day it
    left is known only to fall between the last upload that showed it and the
    next one, which did not: `days` is the least it can have stayed, `days_max`
    the most, equal when the uploads went day by day. In the latest upload
    still, the count goes on and is in no average. One the SERPs showed while
    it was current, and no upload after that did, is `gone`: not kept at all,
    for sure when the next upload was the day after (`gone_unsure` counts the
    others, `gone_max` the most any of those may have stayed). One whose whole
    time as AMP fell between two uploads is `unseen`: nothing is known of it.
    """
    days_of = {g: sorted(set(ds)) for g, ds in uploads.items()}
    newest = {g: ds[-1] for g, ds in days_of.items() if ds}

    def after(geo: str, day: date) -> date | None:
        ds = days_of[geo]
        i = bisect.bisect_right(ds, day)
        return ds[i] if i < len(ds) else None

    rows, gone, gone_unsure, gone_max = [], 0, 0, None
    for (geo, amp), seen in shown.items():
        if amp not in sites or geo not in newest:
            continue
        site, _, last_named = sites[amp]
        later = [d for d in seen if d > last_named]
        if not later:
            nxt = after(geo, last_named)
            if nxt is not None:
                gone += 1
                most = (nxt - last_named).days - 1
                if most > 0:
                    gone_unsure += 1
                    gone_max = max(gone_max or 0, most)
            continue
        last = max(later)
        nxt = after(geo, last)
        rows.append({"geo": geo, "amp_domain": amp, "domain": site, "replaced": last_named, "last_seen": last,
                     "next_upload": nxt, "days": (last - last_named).days,
                     "days_max": None if nxt is None else (nxt - last_named).days - 1, "still": nxt is None})
    unseen = 0
    for amp, (_, first_named, last_named) in sites.items():
        for geo, ds in days_of.items():
            if (geo, amp) in shown:
                continue
            i = bisect.bisect_left(ds, first_named)
            if 0 < i < len(ds) and ds[i] > last_named:
                unseen += 1     # an upload before it, one after, none while it was AMP
    rows.sort(key=lambda r: (not r["still"], -r["days"], r["geo"], r["amp_domain"]))
    over = [r for r in rows if not r["still"]]
    least, most = [r["days"] for r in over], [r["days_max"] for r in over]
    return {"rows": rows, "gone": gone, "gone_unsure": gone_unsure, "gone_max": gone_max, "unseen": unseen,
            "left": len(over), "exact": sum(a == b for a, b in zip(least, most)), "still": len(rows) - len(over),
            "avg_days": sum(least) / len(over) if over else None, "avg_days_max": sum(most) / len(over) if over else None,
            "max_days": max(least, default=None), "max_days_max": max(most, default=None)}


def kept_in_serps(db: Session, project: Project, geo: str | None = None) -> dict:
    """`kept`, from the project's uploads."""
    sites = {host: (p.domain, p.first.date(), p.last.date()) for host, p in amp_periods(db, project).items()
             if p.source == "rotator" and not p.current}
    uploads = [JobRun.uploaded_at.isnot(None), Job.project_id == project.id, Result.engine == pc.AMP_ENGINE]
    upload_days: dict[str, set[date]] = defaultdict(set)
    for code, at in (db.query(Result.country_code, JobRun.started_at).join(JobRun, JobRun.id == Result.run_id)
                     .join(Job, Job.id == JobRun.job_id).filter(*uploads).distinct()):
        code = (code or "").upper()
        if code and at and geo in (None, code):
            upload_days[code].add(at.date())
    # The names are looked up in the results alone, with nothing else to go by:
    # joined to the uploads, SQLite went by the engine or the upload instead and
    # read the whole table again for each part of the names: 4.4 s at 300,000
    # results and a year of AMP domains, where this takes 0.2. It needs the
    # index on `shown_host` (main.py makes it in an old database).
    runs = {i: (at.date(), bool(prefers)) for i, at, prefers in
            db.query(JobRun.id, JobRun.started_at, Job.prefer_shown_host).join(Job, Job.id == JobRun.job_id)
            .filter(JobRun.uploaded_at.isnot(None), Job.project_id == project.id) if at}
    shown: dict[tuple[str, str], set[date]] = defaultdict(set)
    spelled = {s: host for host in sites for s in (host, f"www.{host}")}
    names = list(spelled)
    for i in range(0, len(names), 400):
        part = names[i:i + 400]
        for run_id, engine, code, linked, display in (
            db.query(Result.run_id, Result.engine, Result.country_code, Result.domain, Result.shown_host)
            .filter(or_(Result.domain.in_(part), Result.shown_host.in_(part))).distinct()
        ):
            if run_id not in runs or engine != pc.AMP_ENGINE:
                continue
            day, prefers = runs[run_id]
            host, code = spelled.get(counted_host(linked, display, prefers).lower()), (code or "").upper()
            if host and code in upload_days:
                shown[(code, host)].add(day)
    return {**kept(sites, shown, upload_days),
            "newest_upload": max((max(ds) for ds in upload_days.values()), default=None)}


def alerts(db: Session) -> list[dict]:
    """What the user should look at, by project: AMP domains paused for their
    decision, and ones whose last check never got an answer."""
    if not config(db).enabled:
        return []
    out = []
    for project, geos in _followed(db):
        tracks = db.query(AmpStatTrack).filter(AmpStatTrack.project_id == project.id, AmpStatTrack.geo.in_(geos))
        paused = tracks.filter(AmpStatTrack.status == PAUSED).count()
        missed = tracks.filter(AmpStatTrack.status == CHECKING, AmpStatTrack.missed_at.isnot(None)).count()
        if paused or missed:
            out.append({"id": project.id, "name": project.name, "paused": paused, "missed": missed})
    return out
