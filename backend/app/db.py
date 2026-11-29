from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import settings
from .search import register_sqlite_functions

IS_SQLITE = settings.database_url.startswith("sqlite")

engine = create_engine(
    settings.database_url,
    # A writer waits this long for another to finish before "database is
    # locked": in WAL mode writers still take turns, and an upload at the
    # size limit writes for a few seconds.
    connect_args={"check_same_thread": False, "timeout": 30} if IS_SQLITE else {},
    pool_pre_ping=True,
)

if IS_SQLITE:
    @event.listens_for(engine, "connect")
    def _register_sqlite_functions(dbapi_connection, _record):
        """Per CONNECTION, not per engine: SQLite user functions live on the
        connection, and the pool opens several. A function registered once at
        startup would be missing from every connection opened afterwards."""
        register_sqlite_functions(dbapi_connection)

    @event.listens_for(engine, "connect")
    def _wal(dbapi_connection, _record):
        """WAL (user, 2026-11-29, for a small shared server): in SQLite's
        default mode a write large enough to spill out of its cache — an
        upload of thousands of rows — locks every reader out until it
        commits, and a page load waiting more than the timeout fails. In WAL
        readers go on reading what was committed while a write is under way.
        NORMAL is WAL's usual sync level: no corruption on a crash, at most the
        last commits lost on a power cut. The WAL file is cut back to 64 MB
        after a checkpoint, rather than staying the size of the largest
        upload. Journal mode is kept in the file; the other two are per
        connection."""
        dbapi_connection.execute("PRAGMA journal_mode=WAL")
        dbapi_connection.execute("PRAGMA synchronous=NORMAL")
        dbapi_connection.execute("PRAGMA journal_size_limit=67108864")

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
