"""Giving back the space of what was cleared from the database.

Clearing a column leaves holes in pages that SQLite goes on counting as in use:
new rows are added at the end, and the file keeps growing (measured 2026-11-30:
1,157 sends cleared, not one page freed). VACUUM rewrites the file without the
holes. It keeps writers waiting while it runs, so it is run seldom: when what
was cleared since the last time is worth it, no check is running, and there is
room on the disk for the copies it makes. Otherwise it waits for another day.
"""
from __future__ import annotations

import logging
import shutil
import tempfile
from pathlib import Path

from sqlalchemy import text

from .db import engine
from .models import AppSetting, JobRun

log = logging.getLogger(__name__)

KEY_FREED = "db_cleared_bytes"
#: Worth it from this much, and from this share of the file.
MIN_BYTES = 10_000_000
MIN_SHARE = 0.10


def cleared(db, size: int) -> None:
    """So many bytes were cleared. Not committed here."""
    row = db.get(AppSetting, KEY_FREED)
    if row is None:
        db.add(AppSetting(key=KEY_FREED, value=str(size)))
    else:
        row.value = str(_number(row.value) + size)


def _number(value: str | None) -> int:
    try:
        return max(0, int(value or 0))
    except ValueError:
        return 0


def _file(bind) -> Path | None:
    name = bind.url.database if bind.url.get_backend_name() == "sqlite" else None
    return Path(name) if name and name != ":memory:" else None


def _room(path: Path, size: int) -> bool:
    """A copy while it is rebuilt (in the temporary folder) and one in the WAL."""
    return (shutil.disk_usage(path.parent).free > 3 * size
            and shutil.disk_usage(tempfile.gettempdir()).free > 3 * size)


def compact_if_worth_it(db, bind=None) -> bool:
    """`db` is left with no transaction open. True when it was done."""
    bind = bind or engine
    path = _file(bind)
    row = db.get(AppSetting, KEY_FREED)
    waiting = _number(row.value) if row else 0
    if path is None or not path.exists():
        return False
    size = path.stat().st_size
    if waiting < max(MIN_BYTES, MIN_SHARE * size):
        return False
    busy = db.query(JobRun.id).filter(JobRun.status.in_(["pending", "running"])).first() is not None
    if busy or not _room(path, size):
        log.info("database not compacted yet: %s", "a check is running" if busy else "not enough free disk space")
        return False
    db.rollback()                                # no reading transaction of our own in its way
    with bind.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(text("VACUUM"))
        conn.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))
    row = db.get(AppSetting, KEY_FREED)
    if row is not None:
        row.value = "0"
    db.commit()
    log.info("database compacted: %.1f MB -> %.1f MB", size / 1e6, path.stat().st_size / 1e6)
    return True
