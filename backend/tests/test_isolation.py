"""That the tests cannot touch anything real. See conftest.py for why."""
import socket

import httpx
import pytest

from app import tasks
from app.config import settings
from app.db import SessionLocal, engine


def test_the_apps_own_database_is_not_the_real_one():
    """Also the one a background task opens for itself."""
    for url in (settings.database_url, str(engine.url), str(SessionLocal().get_bind().url),
                str(tasks.SessionLocal().get_bind().url)):
        assert "never-the-real-one.db" in url


def test_nothing_goes_out():
    for attempt in (lambda: httpx.get("https://example.com"),
                    lambda: socket.create_connection(("example.com", 443), timeout=1),
                    lambda: socket.create_connection(("93.184.216.34", 443), timeout=1)):
        with pytest.raises(Exception, match="tests do not use the network"):
            attempt()
