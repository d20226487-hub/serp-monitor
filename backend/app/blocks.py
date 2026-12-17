"""Which of a project's domains are in the SERPs, and what each proxy says of them.

User, 2026-10-06: "The goals is to understand which domains are blocked and are
in the SERPs", and, on seeing a first table that reduced the answer to blocked
/ not blocked: "we do not show blocked or not blocked we display the status by
each proxy" — "there may be multiple proxies".

One row per (country, domain), joined from two sources:

* In the SERPs — read off the positions tables' own answer (the latest run per
  query and SERP inside the window), so this table and the Positions tab can
  never disagree about what ranks now. A domain that ranked last week and is
  gone from the latest run is not "in the SERPs".
* The proxies' statuses — what the Proxy Checker said about that domain in
  that country, in the period being looked at (models.DomainProxyCheckLog,
  the newest answer inside the period): a status per proxy, in its own names
  and words ({"KG - Provider A": "PASS", …}), shown as given.

An AMP domain is a row too, in a table of its own, for either of two reasons
(user, 2026-10-13: "Yes, send them and show in Blocks"): a SERP shows it
ITSELF — then the row carries its own standing (`own_standing`) — or it is
today's AMP domain of a project domain a GOOGLE SERP shows, and then it carries
that domain's Google standing: Yandex has no AMP (AMP_ENGINE). Both are sent to
the Proxy Checker; see proxy_checker.

The period is the same choice everywhere on the project page — today,
yesterday, this week … — and it is about WHEN THE PROXIES ANSWERED. Where a
domain ranks is read a week further back (STANDING_DAYS): a domain is sent to
the Proxy Checker because a SERP showed it, and that SERP may have been read
the evening before.

A domain can also be checked without any SERP showing it — chosen on the
Blocks tab and sent on a timer (proxy_checker.direct_to_send). Its answers are
rows like any other, with `direct` set and, where no SERP shows it, its
standing empty.

Nothing here turns those statuses into a verdict of ours. The one thing read
into them is whether every proxy said PASS — the only status seen so far — and
that is used for the ORDER of the rows and for a filter, never as a label.

Everything here is pure: the router does the loading. `demo_statuses` exists
because the Proxy Checker had not answered a single request when this was
built, and the user asked to see the table on mock data meanwhile; a demo row
keeps its real domain, country and positions, and only its proxies are made up.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta

#: The status that means a proxy reached the domain. The only one seen so far.
PASS_WORD = "PASS"
NOT_PASS, UNCHECKED, PASS = "not_pass", "unchecked", "pass"
#: Rows with a proxy that did not say PASS first — a domain that ranks and is
#: not reachable is what the table is opened for — then the ones no proxy has
#: reported on, then the ones every proxy passed.
_ORDER = {NOT_PASS: 0, UNCHECKED: 1, PASS: 2}

#: The one engine with AMP. User, 2026-11-29: "We do not use AMP for Yandex.
#: Yandex does not support it." A visitor from a Yandex SERP lands on the site
#: itself, so a site's AMP domain rides with it only where GOOGLE shows the
#: site — and stands where the site stands in Google, never in Yandex.
AMP_ENGINE = "google"

#: The engines with a user agent of their own at the Proxy Checker (user,
#: 2026-12-17: "specify user agents per search engines"); a SERP of any other
#: engine is checked with Google's. A row is one (country, domain, user
#: agent): a domain both engines show is checked once with each — "send the
#: same domain separately for Yandex and Google" — and each answer is its own
#: row, `ua`, beside that engine's standing. See proxy_checker.
UA_ENGINES = ("google", "yandex")
DEFAULT_UA = "google"


def ua_of(engine: str | None) -> str:
    """Whose user agent a check of `engine` goes with; none / an answer from
    before the choice: Google's (the Proxy Checker's own, as then)."""
    return engine if engine in UA_ENGINES else DEFAULT_UA


def by_ua(standing: list[dict]) -> list[dict]:
    """in_serps rows, each once per user agent its engines go with — a domain
    Google and Yandex both show is two rows — with that engine's standing
    (by_engine keeps all of them, for the "also in" note) and `ua` set."""
    out: list[dict] = []
    for r in standing:
        groups: dict[str, list[str]] = {}
        for e in r["engines"]:
            groups.setdefault(ua_of(e), []).append(e)
        for ua, engines in sorted(groups.items()):
            per = [(e, r["by_engine"][e]) for e in engines if e in r.get("by_engine", {})]
            if not per:
                out.append({**r, "engines": engines, "ua": ua})
                continue
            best_engine, best = min(per, key=lambda p: (p[1]["best_position"] is None, p[1]["best_position"] or 0))
            seen = [s["last_seen"] for _, s in per if s.get("last_seen") is not None]
            out.append({**r, "engines": engines, "ua": ua,
                        "keywords": sum(s["keywords"] for _, s in per),
                        "best_position": best["best_position"], "best_keyword": best["best_keyword"],
                        "best_engine": best_engine, "last_seen": max(seen) if seen else None})
    return out


#: Demo only. Named so that nobody takes them for the Proxy Checker's own.
DEMO_PROXIES = ("Demo 1", "Demo 2", "Demo 3")
DEMO_NOT_PASS = "FAIL"


def in_serps(positions: dict, geos: list[str]) -> list[dict]:
    """The project's domains found in the latest SERPs, per country — and the
    AMP domains found there themselves, each naming its site (`main_domain`).

    `positions` is project_positions()'s answer. Only the project's own GEOs
    count: a page checked in a country the project does not work in is not a
    place its domains need to be reachable. A SERP with no country has no GEO
    and is left out for the same reason it is never sent.

    Every AMP host on a page is a hit of its own, so yesterday's AMP domain
    still listed beside today's is a row here as well.

    `by_engine` is the same standing per search engine — {"google": {keywords,
    best_position, best_keyword, last_seen}, "yandex": …} — because the two are
    handled differently (user, 2026-11-29: "add a subgroup: Yandex vs Google
    because each is handled differently"): a domain at #2 in Yandex and #9 in
    Google is listed under each with its own place there.
    """
    allowed = set(geos)
    found: dict[tuple[str, str], dict] = {}
    for serp in positions.get("serps", []):
        geo = (serp.get("country_code") or "").strip().upper()
        if not geo or geo not in allowed:
            continue
        for row in serp.get("rows", []):
            for hit in row.get("hits", []):
                entry = found.setdefault((geo, hit["domain"]), {
                    "geo": geo, "domain": hit["domain"], "keywords": set(), "engines": set(),
                    "best_position": None, "best_keyword": None, "best_engine": None, "last_seen": None,
                    # On an AMP domain: the project domain it is the AMP domain of.
                    **({"main_domain": hit["amp_of"]} if hit.get("amp_of") else {}),
                })
                engine = serp["engine"]
                entry["engines"].add(engine)
                per = entry.setdefault("by_engine", {}).setdefault(engine, {
                    "keywords": set(), "best_position": None, "best_keyword": None, "last_seen": None})
                seen = row.get("checked_at")
                for target in (entry, per):
                    target["keywords"].add(row["keyword"].strip().lower())
                    if target["best_position"] is None or hit["position"] < target["best_position"]:
                        target.update(best_position=hit["position"], best_keyword=row["keyword"])
                        if target is entry:
                            entry["best_engine"] = engine
                    if seen is not None and (target["last_seen"] is None or seen > target["last_seen"]):
                        target["last_seen"] = seen
    return [
        {**e, "keywords": len(e["keywords"]), "engines": sorted(e["engines"]),
         "by_engine": {k: {**v, "keywords": len(v["keywords"])} for k, v in sorted(e["by_engine"].items())}}
        for e in found.values()
    ]


def engines_read(positions: dict, geos: list[str]) -> set[str]:
    """The search engines a SERP was read in for one of the project's GEOs —
    whatever it showed. Tells "no SERP of this engine was loaded" from "its
    SERPs were, and nothing of ours in them is blocked": the same empty list."""
    allowed = set(geos)
    return {serp["engine"] for serp in positions.get("serps", [])
            if serp.get("rows") and (serp.get("country_code") or "").strip().upper() in allowed}


def amp_standing(row: dict | None) -> dict | None:
    """A site's standing as its AMP domain inherits it: the site's place in
    Google's SERPs only (AMP_ENGINE). None where Google does not show the
    site — then it brings no AMP domain along."""
    s = (row or {}).get("by_engine", {}).get(AMP_ENGINE)
    if not s:
        return None
    return {**row, **s, "engines": [AMP_ENGINE], "best_engine": AMP_ENGINE, "by_engine": {AMP_ENGINE: s}}


def amp_rows(rows: list[dict], amp: dict[str, list[str]]) -> list[dict]:
    """The AMP domains that ride with a project domain: one row per (country,
    AMP domain) for every row whose domain has an AMP domain today and is in
    Google's SERPs of the country — Yandex has no AMP (AMP_ENGINE).

    Such a row is there because its main domain is in those SERPs, so it
    carries the main domain's Google standing (keywords, best position, last
    seen) and names that domain. `rows` are project domains; an AMP domain a
    SERP shows itself has a row of its own (in_serps).
    """
    out: list[dict] = []
    for r in rows:
        # A row of another user agent's: its site's Google row brings it.
        g = amp_standing(r) if ua_of(r.get("ua")) == AMP_ENGINE else None
        if g is None:
            continue
        for host in amp.get(r["domain"], []):
            out.append({
                "geo": g["geo"], "domain": host, "main_domain": g["domain"],
                "keywords": g["keywords"], "engines": g["engines"],
                "best_position": g["best_position"], "best_keyword": g["best_keyword"],
                "best_engine": g["best_engine"], "last_seen": g["last_seen"],
                "by_engine": g["by_engine"],
            })
    return out


#: "Where does it rank" is read from the SERPs of the period and of this many
#: days before it: a domain is sent to the Proxy Checker because a SERP showed
#: it, but that SERP may have been read the evening before the check.
STANDING_DAYS = 7


def period_rows(standing: list[dict], checks: list[dict],
                amp_now: dict[str, list[str]]) -> tuple[list[dict], list[dict]]:
    """The Blocks tab for a period: (main rows, AMP rows), every row with its
    `proxies` and `checked_at` — None where no proxy answered in the period.

    `standing` are the project's domains in the SERPs around the period, and
    the AMP domains in them (in_serps; `main_domain` on an AMP domain).
    `checks` are the newest answers INSIDE the period, one per (country,
    domain), `main_domain` set on a domain that was sent as an AMP domain.
    `amp_now` is today's domain → AMP domain(s) mapping, given only when the
    period reaches today: it adds the AMP domains that have not been checked
    yet, which for a past period nobody knows.

    A checked domain that no SERP on record around the period shows is still
    a row — sent because a SERP showed it, or checked without one (`direct`
    on its check) — with its standing empty.

    An AMP row says whose standing it carries: its own (`own_standing`), when
    a SERP shows the AMP domain itself, or else its main domain's in Google
    (amp_standing — Yandex has no AMP).
    """
    def key(r: dict) -> tuple[str, str, str]:
        return r["geo"], r["domain"], ua_of(r.get("ua"))

    sites = [r for r in standing if not r.get("main_domain")]
    amp_found = {key(r): r for r in standing if r.get("main_domain")}
    by_key = {key(r): r for r in sites}
    main_checks = {key(c): c for c in checks if not c.get("main_domain")}
    amp_checks = {key(c): c for c in checks if c.get("main_domain")}

    def empty(geo: str, domain: str, ua: str) -> dict:
        return {"geo": geo, "domain": domain, "keywords": None, "engines": [], "best_position": None,
                "best_keyword": None, "best_engine": None, "last_seen": None, "by_engine": {}, "ua": ua}

    def with_check(row: dict, check: dict | None) -> dict:
        proxies = dict(check["statuses"] or {}) if check else None
        return {**row, "proxies": proxies or None, "checked_at": check["checked_at"] if check else None,
                "kind": kind_of(proxies), "direct": bool(check and check.get("direct"))}

    main = [with_check(r, main_checks.get(key(r))) for r in sites]
    main += [with_check(empty(*k), c) for k, c in main_checks.items() if k not in by_key]

    amp: list[dict] = []
    seen: set[tuple[str, str, str]] = set()
    for (geo, domain, ua), c in amp_checks.items():
        own = amp_found.get((geo, domain, ua))
        # An AMP domain stands where its site stands in Google (amp_standing).
        site = own or amp_standing(by_key.get((geo, c["main_domain"], AMP_ENGINE))) or empty(geo, c["main_domain"], ua)
        amp.append(with_check(
            {**site, "domain": domain, "main_domain": c["main_domain"], "own_standing": own is not None, "ua": ua}, c))
        seen.add((geo, domain, ua))
    # In the SERPs themselves, and no proxy has answered about them in the period.
    for k, r in amp_found.items():
        if k not in seen:
            amp.append(with_check({**r, "own_standing": True}, None))
            seen.add(k)
    # Today's AMP domain of a domain in Google's SERPs, likewise unanswered —
    # with Google's user agent, as it goes.
    for r in amp_rows(sites, amp_now):
        if (r["geo"], r["domain"], AMP_ENGINE) not in seen:
            amp.append(with_check({**r, "own_standing": False, "ua": AMP_ENGINE}, None))
    return ordered(main), ordered(amp)


def not_passing(checks: list[dict], standing: dict[tuple[str, str, str], dict]) -> tuple[list[dict], list[dict]]:
    """What did not pass in a period: (main rows, AMP rows).

    `checks` are the newest answers INSIDE the period, one per (country,
    domain) — {"geo", "domain", "main_domain", "statuses", "checked_at"}, with
    `main_domain` set on a domain that was sent as an AMP domain. The period
    is about when the proxies answered: a domain that failed on Monday and
    passed on Wednesday is not listed for the week, and one checked today is
    today's whenever its SERP was read.

    `standing` says where a domain ranks in a country (by_ua rows by
    (country, domain, ua)): a project domain, or an AMP domain a SERP shows
    itself. An AMP row takes its own when it has one (`own_standing`), else
    its main domain's in Google (amp_standing). A check of a domain with no standing on record is
    still listed — it was sent because a SERP showed it — with that part
    empty.
    """
    main: list[dict] = []
    amp: list[dict] = []
    for check in checks:
        proxies = dict(check["statuses"] or {})
        if kind_of(proxies) != NOT_PASS:
            continue
        site = check.get("main_domain")
        ua = ua_of(check.get("ua"))
        own = standing.get((check["geo"], check["domain"], ua))
        where = own or (amp_standing(standing.get((check["geo"], site, AMP_ENGINE))) if site else None) or {}
        row = {
            "geo": check["geo"], "domain": check["domain"], "ua": ua,
            "keywords": where.get("keywords"), "engines": where.get("engines") or [],
            "best_position": where.get("best_position"), "best_keyword": where.get("best_keyword"),
            "best_engine": where.get("best_engine"), "last_seen": where.get("last_seen"),
            "by_engine": where.get("by_engine") or {},
            "proxies": proxies, "checked_at": check["checked_at"], "kind": NOT_PASS,
            "direct": bool(check.get("direct")),
        }
        if site:
            amp.append({**row, "main_domain": site, "own_standing": own is not None})
        else:
            main.append(row)
    return ordered(main), ordered(amp)


#: The engines the Overview always speaks of, loaded or not.
OVERVIEW_ENGINES = ("google", "yandex")


def overview_list(checks: list[dict], standing: dict[tuple[str, str, str], dict],
                  current_amp: set[str], read: set[str] | frozenset = frozenset()) -> dict:
    """The Overview's list for a period: not_passing, and the counts the card
    words its state with.

    Only today's AMP domains (user, 2026-11-29: "in Обзор … show only the
    today's AMPs"): `current_amp` are the AMP domains the project's rotators
    named in their latest answers. An earlier AMP domain — checked in the
    period, or shown by a SERP itself — is left out of the rows AND the
    counts here; the Blocks tab still lists it, and `amp_earlier` says how
    many such did not pass.

    `engines` is what an engine's EMPTY list means (user, 2026-12-13: a Google
    with nothing blocked read as a Google whose SERPs were never loaded):
    whether its SERPs were `read` (engines_read), how many of the project's
    domains they show (`in_serps`) and how many of those were `checked` inside
    the period. Main domains only; one in two countries counts in each.
    """
    main, amp = not_passing(checks, standing)
    checked = {(c["geo"], c["domain"], ua_of(c.get("ua"))) for c in checks}
    engines = {e: {"read": e in read, "in_serps": 0, "checked": 0} for e in (*OVERVIEW_ENGINES, *sorted(read))}
    for key, r in standing.items():
        if r.get("main_domain"):
            continue
        for e in r["engines"]:
            entry = engines.setdefault(e, {"read": True, "in_serps": 0, "checked": 0})
            entry["read"] = True
            entry["in_serps"] += 1
            entry["checked"] += key in checked
    return {
        # How many of the project's domains some proxy reported on inside the
        # period, and how many of today's AMP domains.
        "checked": len({(c["geo"], c["domain"]) for c in checks if not c.get("main_domain")}),
        "amp_checked": sum(1 for c in checks if c.get("main_domain") and c["domain"] in current_amp),
        # In the SERPs around then — a project domain, or today's AMP domain
        # shown itself — and not reported on inside the period.
        "unchecked": sum(1 for key, r in standing.items()
                         if key not in checked and (not r.get("main_domain") or key[1] in current_amp)),
        "rows": main,
        "amp_rows": [r for r in amp if r["domain"] in current_amp],
        "amp_earlier": sum(r["domain"] not in current_amp for r in amp),
        "engines": engines,
    }


def amp_checks(newest: dict[tuple, tuple],
               send_geos: list[str]) -> dict:
    """How each AMP domain did in each country, by its newest answer (user,
    2026-12-15: "show which AMP domains is blocked inside the Today's AMP
    section"): {"geos": [...], "checks": {domain: {geo: {ua: {"kind",
    "failing", "proxies", "checked_at", "via"}}}}} — one per user agent the
    domain was opened with, keyed (geo, domain[, ua]) in `newest` (no ua:
    Google's). `kind` as kind_of — the Blocks tab's and the
    Overview's word for it; `failing` = the proxies that did not say PASS;
    `via` = the send it came with (its trigger), when the value has a third
    element: (statuses, checked_at[, trigger]).
    The countries are the ones sends go to, then any other an answer came
    from; a domain with no answer in one of them was not checked there."""
    checks: dict[str, dict[str, dict]] = {}
    for (geo, domain, *ua), (statuses, at, *via) in newest.items():
        checks.setdefault(domain, {}).setdefault(geo, {})[ua_of(ua[0] if ua else None)] = {
            "kind": kind_of(statuses),
            "failing": sorted(name for name, s in (statuses or {}).items() if not passed(s)),
            "proxies": len(statuses or {}),
            "checked_at": at,
            "via": via[0] if via else None,
        }
    geos = list(dict.fromkeys([*send_geos, *sorted({k[0] for k in newest})]))
    return {"geos": geos, "checks": checks}


def passed(status: str) -> bool:
    return status.strip().upper() == PASS_WORD


def kind_of(proxies: dict[str, str] | None) -> str:
    """How a row sorts and filters: no proxy has reported, every proxy passed,
    or at least one said something else."""
    if not proxies:
        return UNCHECKED
    return PASS if all(passed(s) for s in proxies.values()) else NOT_PASS


def demo_statuses(geo: str, domain: str, now: datetime) -> tuple[dict[str, str] | None, datetime | None]:
    """Made-up proxies for one row, in the Proxy Checker's own shape
    ({"KG - Demo 1": "PASS", …}): the same on every visit (read off the names,
    not rolled), most rows all-PASS, some with one or more proxies failing, a
    few left unchecked."""
    def roll(*parts: str) -> int:
        return int(hashlib.sha1("|".join(parts).encode()).hexdigest(), 16) % 100

    n = roll(geo, domain)
    if n >= 90:
        return None, None
    proxies = {}
    for name in DEMO_PROXIES:
        # A third of the rows have trouble; within those, each proxy fails or
        # not on its own, so "one of three" and "all three" both show up.
        failing = n < 33 and roll(geo, domain, name) < 60
        proxies[f"{geo} - {name}"] = DEMO_NOT_PASS if failing else PASS_WORD
    return proxies, now - timedelta(hours=1 + n % 20)


def ordered(rows: list[dict]) -> list[dict]:
    """By kind, then — among rows with trouble — the more proxies not passing
    the higher, then by best position."""
    def not_passing(r: dict) -> int:
        return sum(not passed(s) for s in (r.get("proxies") or {}).values())

    return sorted(rows, key=lambda r: (
        _ORDER[r["kind"]], -not_passing(r),
        r["best_position"] if r["best_position"] is not None else 10_000,
        r["geo"], r["domain"], r.get("ua") or "",
    ))


def counts(rows: list[dict]) -> dict:
    return {
        "in_serps": len(rows),
        NOT_PASS: sum(r["kind"] == NOT_PASS for r in rows),
        PASS: sum(r["kind"] == PASS for r in rows),
        UNCHECKED: sum(r["kind"] == UNCHECKED for r in rows),
    }


def proxies_by_geo(rows: list[dict]) -> dict[str, list[str]]:
    """The proxies that reported for each country — the table's columns there.
    Each country has its own: a proxy is an ISP in that country."""
    seen: dict[str, set[str]] = {}
    for r in rows:
        seen.setdefault(r["geo"], set()).update(r.get("proxies") or {})
    return {geo: sorted(names) for geo, names in sorted(seen.items())}
