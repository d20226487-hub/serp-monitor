"""A site's AMP domain, read off the site: the `<link rel="amphtml">` in the head
of its home page (user, 2026-12-13: "use something lightweight to get an
amphtml from the specified site because not all domains will be in the AMP
rotator"). One plain request, asking as a phone does; no browser.

When it cannot be read, WHY is the point (user: "Report why the retrieval of
AMP failed like 403, or 500 error, so the user can go to the dev and tell about
the case"): the page that was asked for, the HTTP status, what served it and
its request id — a `problem`, which the page words and offers to copy. "The
page opened and names no AMP" is an answer, not a problem.

The address comes from what a user pasted, and a page can redirect anywhere,
so a host that resolves to a private address is refused at every step.
"""
from __future__ import annotations

import ipaddress
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Callable, Iterable
from urllib.parse import urljoin, urlsplit

import httpx
from selectolax.parser import HTMLParser

from .providers.domain_paste import normalize_domain

#: Asked as a phone: some sites name their AMP page only to one.
USER_AGENT = ("Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/131.0.0.0 Mobile Safari/537.36")
HEADERS = {"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml", "Accept-Language": "ru,en;q=0.8"}
TIMEOUT = httpx.Timeout(15.0, connect=10.0)
#: The link is in the head: what is read of a page that never closes it.
MAX_BYTES = 1_000_000
MAX_REDIRECTS = 5
#: However slowly it drips in.
MAX_SECONDS = 30.0
AT_ONCE = 8

#: Problems where nothing answered: "www." may.
_NO_ANSWER = ("dns", "connect", "ssl")


class Problem(Exception):
    """Why a page could not be read: `kind`, and what is known about it."""

    def __init__(self, kind: str, **known):
        super().__init__(kind)
        self.known = {"kind": kind, **{k: v for k, v in known.items() if v not in (None, "")}}


def addresses(host: str) -> list[str]:
    return [info[4][0] for info in socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)]


def _refuse_private(host: str, url: str, resolve: Callable[[str], list[str]]) -> None:
    try:
        found = resolve(host)
    except OSError as e:
        raise Problem("dns", url=url, detail=str(e)[:200])
    if not found or not all(ipaddress.ip_address(a.split("%", 1)[0]).is_global for a in found):
        raise Problem("private", url=url)


def _failed(e: Exception, url: str) -> Problem:
    detail = f"{type(e).__name__}: {e}"[:200]
    if isinstance(e, httpx.TimeoutException):
        return Problem("timeout", url=url, detail=detail)
    if isinstance(e, httpx.ConnectError):
        text = str(e).lower()
        return Problem("ssl" if "ssl" in text or "certificate" in text else "connect", url=url, detail=detail)
    return Problem("other", url=url, detail=detail)


def read_page(url: str, client: httpx.Client, resolve: Callable[[str], list[str]] = addresses) -> tuple[str, str]:
    """(the address it ended at, the HTML as far as the end of its head)."""
    for _ in range(MAX_REDIRECTS + 1):
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise Problem("other", url=url, detail="redirected to an address that is not a web page")
        _refuse_private(parts.hostname, url, resolve)
        started = time.monotonic()
        try:
            with client.stream("GET", url, headers=HEADERS, follow_redirects=False) as r:
                if r.is_redirect and r.headers.get("location"):
                    url = urljoin(url, r.headers["location"])
                    continue
                body = bytearray()
                for chunk in r.iter_bytes():
                    body += chunk
                    if len(body) >= MAX_BYTES or b"</head>" in body.lower():
                        break
                    if time.monotonic() - started > MAX_SECONDS:
                        raise Problem("timeout", url=url, detail=f"not read within {MAX_SECONDS:.0f} s")
                if r.status_code >= 400:
                    raise Problem(
                        "challenge" if r.headers.get("cf-mitigated") == "challenge" else "http",
                        url=url, status=r.status_code, reason=r.reason_phrase, server=r.headers.get("server"),
                        ray=r.headers.get("cf-ray"), bytes=len(body), seconds=round(time.monotonic() - started, 1))
                kind = r.headers.get("content-type", "")
                if kind and "html" not in kind.lower():
                    raise Problem("not_html", url=url, status=r.status_code, detail=kind[:100])
                return url, bytes(body).decode(r.charset_encoding or "utf-8", errors="replace")
        except (httpx.HTTPError, httpx.InvalidURL, LookupError) as e:
            raise _failed(e, url)
    raise Problem("redirects", url=url)


def amp_link(html: str, base: str) -> str | None:
    """The address the page names as its AMP page."""
    for link in HTMLParser(html).css("link"):
        if "amphtml" in (link.attributes.get("rel") or "").lower().split():
            href = (link.attributes.get("href") or "").strip()
            if href:
                return urljoin(base, href)
    return None


def look(domain: str, client: httpx.Client | None = None,
         resolve: Callable[[str], list[str]] = addresses) -> dict:
    """What the site says of its AMP domain:

    {"source": "site", "hosts": [host], "link", "url", "at"}   it names one;
    {"source": "same", "hosts": [], …}      its AMP page is on the same domain;
    {"source": "none", "hosts": [], …}      the page opened and names none;
    {"source": "failed", "hosts": [], "problem": {…}, "at"}    it did not open.
    """
    at = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0).isoformat()
    own = client is None
    client = client or httpx.Client(timeout=TIMEOUT)
    try:
        try:
            url, html = read_page(f"https://{domain}/", client, resolve)
        except Problem as first:
            if first.known["kind"] not in _NO_ANSWER:
                raise
            try:
                url, html = read_page(f"https://www.{domain}/", client, resolve)
            except Problem:
                raise first
        link = amp_link(html, url)
        host = normalize_domain(link) if link else None
        if host is None:
            return {"source": "none", "hosts": [], "url": url, "at": at}
        if host in (domain, normalize_domain(url)):
            return {"source": "same", "hosts": [], "link": link[:500], "url": url, "at": at}
        return {"source": "site", "hosts": [host], "link": link[:500], "url": url, "at": at}
    except Problem as p:
        return {"source": "failed", "hosts": [], "problem": p.known, "at": at}
    except Exception as e:  # noqa: BLE001 - one odd page must not end the others
        return {"source": "failed", "hosts": [], "at": at,
                "problem": {"kind": "other", "url": f"https://{domain}/", "detail": f"{type(e).__name__}: {e}"[:200]}}
    finally:
        if own:
            client.close()


def look_all(domains: Iterable[str]) -> dict[str, dict]:
    """Every domain's answer, AT_ONCE at a time."""
    domains = list(domains)
    if not domains:
        return {}
    with httpx.Client(timeout=TIMEOUT) as client, ThreadPoolExecutor(AT_ONCE) as pool:
        return dict(zip(domains, pool.map(lambda d: look(d, client), domains)))
