"""The app's own errors, kept where they can be read without the server's logs
(user, 2026-11-30: "build an error log page compared to Dropsherlock, so I can
see the errors without needing to view server logs").

Three ways in:
- LogCapture, a logging handler: ERROR and above from anything in the process,
  and WARNING too from the app itself (a rotator that did not answer, a query
  being retried);
- ErrorCaptureMiddleware: an uncaught exception in a request, with the route;
- threading.excepthook: an uncaught exception in a thread.

What differs from Drop Sherlock's, and why:
- One row per KIND of error, counting (ErrorGroup), not one per occurrence. A
  connection refused once refused 1,152 sends in a run; a row each would have
  buried everything else.
- The database is written by a thread of its own, from a bounded queue. A
  handler that wrote where it was called would do so on the event loop, and
  inside whatever transaction the failing code has open — SQLite has one
  writer, so it would wait for itself until the timeout.
- Nothing secret is stored: see clean().

Capturing never raises and never blocks: when the queue is full the record is
counted and dropped, and the count is itself an entry.
"""
from __future__ import annotations

import hashlib
import json
import logging
import queue
import re
import sys
import threading
import time
import traceback as tb
from datetime import datetime, timedelta, timezone
from typing import NamedTuple

from sqlalchemy.exc import OperationalError

from ._redact import redact
from .config import settings
from .db import SessionLocal
from .models import AppSetting, ErrorDismissal, ErrorGroup

#: Nothing here accumulates (user, 2026-11-30: "we need some rotation of the
#: error log"): a kind goes this many days after it last happened — chosen on
#: the Errors page, and as far back as that page looks at all —
RETENTION_OPTIONS = (7, 15, 30, 90)
DEFAULT_RETENTION = 30
KEY_RETENTION = "error_log_retention_days"
#: — and however many kinds there are, only the newest this many are kept, at
#: some 50 KB each at the very most. Held while writing too, with some slack,
#: so that a flood between two daily prunes is bounded as well.
MAX_GROUPS = 500
_SLACK = 50
#: Of one kind, the latest this many occurrences are kept with their own text.
RECENT = 20
MESSAGE_LIMIT, TRACEBACK_LIMIT = 4000, 20_000
_QUEUE_LIMIT = 2000
_WRITER = "error-log-writer"


class Captured(NamedTuple):
    at: datetime
    source: str                  # "log" | "request"
    level: str                   # "error" | "warning"
    logger: str
    message: str
    traceback: str
    context: dict
    fingerprint: str


def _now() -> datetime:
    """Naive UTC, as the database stores and returns times."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


# --- nothing secret is stored ----------------------------------------------------

#: Settings whose VALUES are credentials, by the end of their key.
_SECRET_KEY = re.compile(r"(key|token|password|secret|login|username|service_account_json)$", re.IGNORECASE)
#: SQLAlchemy quotes a failed statement's values — a token being saved, say.
_SQL_PARAMETERS = re.compile(r"\[parameters: .*?\](?=\s*(?:\n|$|\(Background))", re.DOTALL)
#: "Bearer …"/"Basic …" wherever they stand, and X-Api-Key-like headers.
_HEADER_SECRET = re.compile(
    r"(\b(?:bearer|basic)\s+)[A-Za-z0-9._\-+/=]{8,}"
    r"|((?:x-)?(?:api[-_]?key|auth[-_]?token)['\"]?\s*[:=]\s*['\"]?)[^\s'\",}]+", re.IGNORECASE)
_secrets: tuple[float, list[str]] = (0.0, [])


def _load_secrets(db) -> list[str]:
    values = {settings.serpapi_key or ""}
    for key, value in db.query(AppSetting.key, AppSetting.value).all():
        if not value or not _SECRET_KEY.search(key or ""):
            continue
        values.add(value)
        if key.endswith("service_account_json"):
            try:
                doc = json.loads(value)
                values |= {str(v) for k, v in doc.items() if k in ("private_key", "private_key_id", "client_email")}
            except (ValueError, AttributeError):
                pass
    # Longest first, so that one that holds another is replaced whole. Too
    # short to be one, and it would blank out ordinary words.
    return sorted((v for v in values if len(v) >= 6), key=len, reverse=True)


def known_secrets(db) -> list[str]:
    """Every credential the app holds; read again at most once a minute."""
    global _secrets
    at, values = _secrets
    if not at or time.monotonic() - at > 60:
        values = _load_secrets(db)
        _secrets = (time.monotonic(), values)
    return values


def clean(text: str | None, secrets: list[str]) -> str:
    """The text without credentials: by shape (keys in URLs, auth headers, SQL
    values) and by value — every credential saved in Settings, wherever and
    however it turned up."""
    if not text:
        return ""
    text = _SQL_PARAMETERS.sub("[parameters: <hidden>]", text)
    text = redact(text) or ""
    text = _HEADER_SECRET.sub(lambda m: f"{m.group(1) or m.group(2)}<REDACTED>", text)
    for value in secrets:
        for form in {value, json.dumps(value)[1:-1], value.replace("\n", "\\n")}:
            if form in text:
                text = text.replace(form, "<REDACTED>")
    return text


# --- one kind of error ---------------------------------------------------------------

_VARIABLE = re.compile(r"0x[0-9a-f]+|\b[0-9a-f]{8,}\b|\d+", re.IGNORECASE)


def normalised(text: str, limit: int = 300) -> str:
    """The text with what changes from one occurrence to the next taken out."""
    return _VARIABLE.sub("#", " ".join((text or "").split()))[:limit].lower()


def _fingerprint(*parts: str) -> str:
    return hashlib.sha1("\x1f".join(parts).encode("utf-8", "replace")).hexdigest()


# --- capturing: quick, and never in the way ----------------------------------------------

_queue: queue.Queue = queue.Queue(maxsize=_QUEUE_LIMIT)
_dropped = 0
_writer: threading.Thread | None = None
_STOP = object()


def capture(item: Captured) -> None:
    global _dropped
    if _writer is None:
        return                                  # not started: a test, a script
    try:
        _queue.put_nowait(item)
    except queue.Full:
        _dropped += 1


class LogCapture(logging.Handler):
    """Hands log records to the writer. `extra={"skip_error_log": True}` on a
    call keeps it out: what it says is read from its own table already.
    `skip_app`: on the root, leave the app's own records to the handler on the
    "app" logger — they reach the root too wherever that logger propagates
    (a script, a test), and would be counted twice."""

    def __init__(self, skip_app: bool = False):
        super().__init__()
        self.skip_app = skip_app

    def emit(self, record: logging.LogRecord) -> None:
        try:
            if getattr(record, "skip_error_log", False) or threading.current_thread().name == _WRITER:
                return
            if self.skip_app and (record.name == "app" or record.name.startswith("app.")):
                return
            exc = record.exc_info[1] if record.exc_info and record.exc_info[1] else None
            capture(Captured(
                at=_now(), source="log", level="error" if record.levelno >= logging.ERROR else "warning",
                logger=record.name, message=record.getMessage(),
                traceback="".join(tb.format_exception(exc)) if exc else "",
                context={"where": f"{record.module}.{record.funcName}:{record.lineno}"},
                # The call that logged it and the exception it was about — not
                # the rendered text, which names another query every time.
                fingerprint=_fingerprint("log", record.levelname, record.name, normalised(str(record.msg)),
                                         type(exc).__name__ if exc else "", normalised(str(exc)) if exc else ""),
            ))
        except Exception:  # noqa: BLE001 - capturing must never fail the caller
            pass


class ErrorCaptureMiddleware:
    """Records an uncaught exception of a request and lets it go on: the answer
    is the usual 500. Plain ASGI, so that streaming and background tasks are
    untouched — an exception in a background task passes through here too."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        try:
            await self.app(scope, receive, send)
        except Exception as exc:
            try:
                if scope.get("type") == "http":
                    self._record(scope, exc)
            except Exception:  # noqa: BLE001
                pass
            raise

    @staticmethod
    def _record(scope, exc: Exception) -> None:
        method, path = scope.get("method", ""), scope.get("path", "")
        route = getattr(scope.get("route"), "path", None) or normalised(path)
        query = (scope.get("query_string") or b"").decode("latin-1")
        capture(Captured(
            at=_now(), source="request", level="error", logger="request",
            message=f"{method} {route}: {type(exc).__name__}: {exc}",
            traceback="".join(tb.format_exception(exc)),
            context={"request": f"{method} {path}" + (f"?{query[:300]}" if query else "")},
            fingerprint=_fingerprint("request", method, route, type(exc).__name__, normalised(str(exc))),
        ))


def _thread_hook(args) -> None:
    if args.exc_type is SystemExit:
        return
    logging.getLogger("app.thread").error(
        "uncaught exception in thread %s", getattr(args.thread, "name", "?"),
        exc_info=(args.exc_type, args.exc_value, args.exc_traceback))


# --- writing -----------------------------------------------------------------------------

def write(db, items: list[Captured]) -> None:
    """Into the groups: the first of a kind makes one, the rest count on it and
    leave it their text as the latest. Commits."""
    secrets = known_secrets(db)
    by_kind: dict[str, list[Captured]] = {}
    for item in items:
        by_kind.setdefault(item.fingerprint, []).append(item)
    have = {g.fingerprint: g for g in db.query(ErrorGroup).filter(ErrorGroup.fingerprint.in_(list(by_kind))).all()}
    for fingerprint, same in by_kind.items():
        last = same[-1]
        entries = [{"at": i.at.isoformat(), "message": clean(i.message, secrets)[:600],
                    "context": {k: clean(str(v), secrets)[:400] for k, v in i.context.items()}}
                   for i in same[-RECENT:]]
        group = have.get(fingerprint)
        if group is None:
            group = ErrorGroup(fingerprint=fingerprint, source=last.source, level=last.level, logger=last.logger,
                               count=0, first_at=same[0].at, recent=[])
            db.add(group)
        group.count += len(same)
        group.last_at = last.at
        group.message = clean(last.message, secrets)[:MESSAGE_LIMIT]
        # Its end is where the error is.
        group.traceback = clean(last.traceback, secrets)[-TRACEBACK_LIMIT:]
        group.recent = (list(group.recent or []) + entries)[-RECENT:]
    db.commit()
    if len(have) < len(by_kind) and db.query(ErrorGroup.id).count() > MAX_GROUPS + _SLACK:
        _trim(db)
        db.commit()


def _write_safely(items: list[Captured]) -> None:
    for attempt in range(5):
        db = SessionLocal()
        try:
            write(db, items)
            return
        except OperationalError:                 # the database is busy: not this thread's hurry
            db.rollback()
            time.sleep(1 + attempt)
        except Exception as e:  # noqa: BLE001 - a record that cannot be stored is not worth a thread
            db.rollback()
            print(f"error log: {len(items)} record(s) not stored: {type(e).__name__}", file=sys.stderr)
            return
        finally:
            db.close()


def _work() -> None:
    global _dropped
    while True:
        item = _queue.get()
        batch, stop = [], item is _STOP
        if not stop:
            batch.append(item)
        # What came meanwhile, in the same transaction.
        while not stop and len(batch) < 200:
            try:
                more = _queue.get_nowait()
            except queue.Empty:
                break
            stop = more is _STOP
            if not stop:
                batch.append(more)
        if _dropped:
            n, _dropped = _dropped, 0
            batch.append(Captured(_now(), "log", "warning", "app.error_log",
                                  f"{n} more error(s) came faster than they could be stored, and were not",
                                  "", {}, _fingerprint("dropped")))
        if batch:
            _write_safely(batch)
        if stop:
            return


# --- starting, stopping, keeping it small ----------------------------------------------

_handlers: list[tuple[logging.Logger, logging.Handler]] = []


def start() -> None:
    """Once the tables exist. Idempotent."""
    global _writer
    if _writer is not None:
        return
    _writer = threading.Thread(target=_work, name=_WRITER, daemon=True)
    _writer.start()
    app_log, root = logging.getLogger("app"), logging.getLogger()
    # The app's loggers do not propagate (main._configure_logging), so nothing
    # reaches both.
    for logger, level in ((app_log, logging.WARNING), (root, logging.ERROR)):
        handler = LogCapture(skip_app=logger is root)
        handler.setLevel(level)
        logger.addHandler(handler)
        _handlers.append((logger, handler))
    threading.excepthook = _thread_hook


def stop(timeout: float = 5.0) -> None:
    """Write what is waiting, and stop."""
    global _writer
    for logger, handler in _handlers:
        logger.removeHandler(handler)
    _handlers.clear()
    threading.excepthook = threading.__excepthook__
    thread, _writer = _writer, None
    if thread is not None:
        try:
            _queue.put(_STOP, timeout=1)
            thread.join(timeout)
        except queue.Full:
            pass


def prune(db, now: datetime | None = None) -> int:
    """Kinds not seen for the retention, the oldest beyond MAX_GROUPS, and
    "dealt with" marks nothing can need any more."""
    now = now or _now()
    cutoff = now - timedelta(days=retention(db))
    gone = db.query(ErrorGroup).filter(ErrorGroup.last_at < cutoff).delete(synchronize_session=False)
    gone += _trim(db)
    # By the LONGEST retention there is: a mark hides what happened before it,
    # and nothing older than that is listed whatever is chosen next.
    db.query(ErrorDismissal).filter(
        ErrorDismissal.dismissed_at < now - timedelta(days=max(RETENTION_OPTIONS))).delete(synchronize_session=False)
    db.commit()
    return gone


def _trim(db) -> int:
    newest = db.query(ErrorGroup.id).order_by(ErrorGroup.last_at.desc(), ErrorGroup.id.desc()).limit(MAX_GROUPS)
    keep = [i for (i,) in newest]
    if len(keep) < MAX_GROUPS:
        return 0
    return db.query(ErrorGroup).filter(ErrorGroup.id.notin_(keep)).delete(synchronize_session=False)


def retention(db) -> int:
    """For how many days an error is kept after it last happened."""
    row = db.get(AppSetting, KEY_RETENTION)
    try:
        days = int(row.value) if row else DEFAULT_RETENTION
    except (TypeError, ValueError):
        return DEFAULT_RETENTION
    return days if days in RETENTION_OPTIONS else DEFAULT_RETENTION


def set_retention(db, days: int) -> None:
    """Kept from now on; what is older than that goes at once."""
    if days not in RETENTION_OPTIONS:
        raise ValueError(f"one of {RETENTION_OPTIONS}")
    row = db.get(AppSetting, KEY_RETENTION)
    if row is None:
        db.add(AppSetting(key=KEY_RETENTION, value=str(days)))
    else:
        row.value = str(days)
    db.commit()
    prune(db)


def prune_tick() -> None:
    """The scheduler's callable (top-level, so the job store can pickle it)."""
    db = SessionLocal()
    try:
        prune(db)
    except Exception:  # noqa: BLE001
        db.rollback()
        logging.getLogger(__name__).exception("error log: pruning failed")
    finally:
        db.close()
