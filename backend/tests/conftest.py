"""No test can reach the real database or the network.

2026-11-30: a test container had the real data folder mounted (`docker compose
run` mounts whatever the service does). A test, its guard broken on purpose to
see that the tests notice, started run 9 of its scratch database — and the
background runner, opening its own session, ran run 9 of the REAL one: an old
run was scraped again, twice, and its record overwritten.

So: this process's database is an empty temporary file, set before any of the
app is imported, whatever DATABASE_URL or .env say. And a connection to anything
but this machine is refused. A test that needs either is wrong.
"""
import os
import socket
import tempfile
from pathlib import Path

_DIR = tempfile.mkdtemp(prefix="serp-monitor-tests-")
os.environ["DATABASE_URL"] = f"sqlite:///{Path(_DIR).as_posix()}/never-the-real-one.db"

import pytest  # noqa: E402

from app.config import settings  # noqa: E402

if "/data/" in settings.database_url or _DIR.replace("\\", "/") not in settings.database_url:
    raise SystemExit(f"the tests would use {settings.database_url}: refusing to run")


@pytest.fixture(autouse=True, scope="session")
def _empty_database():
    """Its tables, with nothing in them: what reads a setting finds none."""
    from app import models  # noqa: F401 - registers the tables
    from app.db import Base, engine
    Base.metadata.create_all(engine)


_connect, _connect_ex, _getaddrinfo = socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo
_LOCAL = {"localhost", "127.0.0.1", "::1", "", None}


class NetworkBlocked(RuntimeError):
    """A test tried to reach something outside this machine."""


def _check(address) -> None:
    host = address[0] if isinstance(address, tuple) else None      # a unix socket: a path
    if host not in _LOCAL:
        raise NetworkBlocked(f"tests do not use the network: {host}")


@pytest.fixture(autouse=True, scope="session")
def _no_network():
    def connect(self, address):
        _check(address)
        return _connect(self, address)

    def connect_ex(self, address):
        _check(address)
        return _connect_ex(self, address)

    def getaddrinfo(host, *args, **kwargs):
        _check((host.decode() if isinstance(host, bytes) else host,))
        return _getaddrinfo(host, *args, **kwargs)

    socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo = connect, connect_ex, getaddrinfo
    yield
    socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo = _connect, _connect_ex, _getaddrinfo
