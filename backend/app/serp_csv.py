"""A SERP read by another tool, uploaded to a project as a CSV.

User, 2026-10-13: "we will use an internal tool to check the SERP, then we
will upload a CSV to each project", with an example export, and which of its
columns count: "Take only these 4 — Keywords, GEO, Domain / URL, Position.
You can ignore … Project, Tags, SEO, Partner, Neutral, Position score, Quality
Status and others unspecified above". An upload "will equal прогон": it
becomes a run of the project like any other.

The example:

    Project,Keywords,GEO,Result type,Domain / URL,Tags,Position,SEO,…
    Example project,casino az,Azerbaijan,Organic,https://url1.com,…,1,No,…
    Example project,casino az,Azerbaijan,Organic,–,–,7,–,…

* A row is one position of one keyword in one country.
* GEO is a country, by its English name ("Azerbaijan") or its ISO code; a row
  whose country is not recognised is left out and reported, not guessed at.
* "–" in Domain / URL is a position the tool listed with nothing on it: no
  result to store, so the row is skipped (counted, not an error).
* The file says nothing of the search engine or the device, and a run's SERPs
  are told apart by both — so those two are given with the upload.

Everything here is pure: text in, rows and a report out. The router does the
decoding, the countries and the writing.

The rows come one at a time (`rows`), so an upload is written as it is read
(user, 2026-11-29: "Upload: read and write in batches"): a file at the 20 MB
limit — about 250k rows — held as a list of rows, then as one ORM object a
row, took the API to 1 GB.
"""
from __future__ import annotations

import csv
import re
import unicodedata
from collections import Counter
from collections.abc import Iterator
from typing import NamedTuple
from urllib.parse import urlparse

#: The four columns that are read, by the names they may carry (compared in
#: lower case, spaces collapsed, none around a slash).
COLUMNS = {
    "keyword": ("keywords", "keyword"),
    "geo": ("geo", "country"),
    "url": ("domain/url", "url/domain", "url", "domain"),
    "position": ("position", "pos"),
}
#: What an export writes where there is nothing.
EMPTY = {"", "-", "–", "—", "n/a", "none", "null"}
#: Country names an export may still use that today's lists spell otherwise.
ALIASES = {
    "turkey": "TR", "czech republic": "CZ", "russian federation": "RU", "kyrgyz republic": "KG",
    "usa": "US", "united states of america": "US", "uk": "GB", "great britain": "GB", "uae": "AE",
    "south korea": "KR", "ivory coast": "CI", "moldova": "MD", "vietnam": "VN",
}


class Row(NamedTuple):
    keyword: str
    geo: str            # ISO code, upper case
    url: str
    domain: str
    position: int


class Parsed(NamedTuple):
    rows: list[Row]
    #: Positions listed with nothing on them.
    empty: int
    #: GEO value → how many rows were left out because of it.
    unknown_geos: dict[str, int]
    #: (line number, why) for rows that could not be read at all.
    bad: list[tuple[int, str]]


class Report:
    """What reading a file found besides its rows, filled in as they are read."""

    #: The unreadable rows kept with the reason: enough to see what is wrong
    #: with a file; the rest are counted.
    KEEP_BAD = 20

    def __init__(self) -> None:
        self.empty = 0
        self.unknown: Counter[str] = Counter()
        self.bad: list[tuple[int, str]] = []
        self.bad_total = 0

    def unreadable(self, line: int, why: str) -> None:
        self.bad_total += 1
        if len(self.bad) < self.KEEP_BAD:
            self.bad.append((line, why))


class MissingColumns(ValueError):
    """The file has no column for one of the four that are read."""

    def __init__(self, missing: list[str], found: list[str]):
        super().__init__(f"missing columns: {', '.join(missing)}")
        self.missing, self.found = missing, found


def fold(value: str) -> str:
    """A name as it is compared: lower case, no accents, single spaces."""
    text = unicodedata.normalize("NFKD", value or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", text).strip().lower()


def _header(value: str) -> str:
    return re.sub(r"\s*/\s*", "/", fold(value.lstrip("﻿")))


def delimiter(header_line: str) -> str:
    """Comma from a spreadsheet export, semicolon from a Russian-locale Excel,
    tab from a copy: whichever the header has most of."""
    return max((",", ";", "\t"), key=header_line.count)


def countries_index(pairs: list[tuple[str, str]]) -> dict[str, str]:
    """Name or code, folded → ISO code. `pairs` are (name, ISO code)."""
    index = {fold(alias): code for alias, code in ALIASES.items()}
    for name, code in pairs:
        if name and code:
            index[fold(name)] = code.upper()
            index[code.lower()] = code.upper()
    return index


def target(value: str) -> tuple[str, str] | None:
    """(url, host) for a Domain / URL cell — a full address or a bare domain."""
    value = value.strip()
    if fold(value) in EMPTY or " " in value:
        return None
    url = value if re.match(r"^[a-z][a-z0-9+.-]*://", value, flags=re.I) else f"https://{value}"
    try:
        host = (urlparse(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return None
    return (url, host) if "." in host else None


def _lines(text: str) -> Iterator[str]:
    """The text's lines one at a time, each with its end — rather than a list
    of them, or a file-like copy of a 20 MB text (four bytes a character)."""
    start, end = 0, len(text)
    while start < end:
        stop = text.find("\n", start)
        stop = end if stop < 0 else stop + 1
        yield text[start:stop]
        start = stop


def parse(text: str, countries: dict[str, str]) -> Parsed:
    """The whole file at once: its rows as a list, and the report."""
    report = Report()
    found = list(rows(text, countries, report))
    return Parsed(found, report.empty, dict(report.unknown), report.bad)


def rows(text: str, countries: dict[str, str], report: Report) -> Iterator[Row]:
    """Read the four columns out of an export, a row at a time; what is left
    out is told to `report` as it is met. Raises MissingColumns, before the
    first row, when one of them is not there."""
    text = text.lstrip("\ufeff")
    first = next((line for line in _lines(text) if line.strip()), "")
    reader = csv.reader(_lines(text), delimiter=delimiter(first))
    header: list[str] | None = None
    where: dict[str, int] = {}
    for cells in reader:
        if header is None:
            if not any(c.strip() for c in cells):
                continue
            header = [_header(c) for c in cells]
            for field, names in COLUMNS.items():
                at = next((header.index(n) for n in names if n in header), None)
                if at is not None:
                    where[field] = at
            missing = [COLUMNS[f][0] for f in COLUMNS if f not in where]
            if missing:
                raise MissingColumns(missing, [c.strip() for c in cells if c.strip()])
            continue
        line = reader.line_num
        if not any(c.strip() for c in cells):
            continue

        def cell(field: str) -> str:
            at = where[field]
            return cells[at].strip() if at < len(cells) else ""

        keyword, geo_text = cell("keyword"), cell("geo")
        found = target(cell("url"))
        if found is None:
            # "–": the tool listed the position and had nothing for it.
            if fold(cell("url")) in EMPTY:
                report.empty += 1
            else:
                report.unreadable(line, f"not an address or a domain: {cell('url')[:60]!r}")
            continue
        if not keyword:
            report.unreadable(line, "no keyword")
            continue
        try:
            position = int(float(cell("position").replace(",", ".")))
        except ValueError:
            report.unreadable(line, f"position is not a number: {cell('position')[:20]!r}")
            continue
        if position < 1:
            report.unreadable(line, f"position is not a number from 1 up: {position}")
            continue
        code = countries.get(fold(geo_text))
        if code is None:
            report.unknown[geo_text or "(empty)"] += 1
            continue
        yield Row(keyword, code, found[0], found[1], position)
    if header is None:
        raise MissingColumns([COLUMNS[f][0] for f in COLUMNS], [])


def with_geos(saved: list[str] | None, uploaded: list[str]) -> tuple[list[str] | None, list[str]]:
    """(the project's saved GEO list after an upload, the GEOs it gained).

    The countries of an upload join the project's GEOs the way its keywords
    join the project's keywords (user, 2026-10-13: "the project GEOs should be
    added like keywords are (from the GEO column)") — only the ones not there
    yet, after the ones that are. A project whose GEOs were never saved (None)
    stays that way: the countries of its jobs stand in for the list, and the
    upload's are among them already.
    """
    if saved is None:
        return None, []
    have = [g.upper() for g in saved]
    added = [g for g in uploaded if g not in have]
    return have + added, added


def decode(raw: bytes) -> str:
    """UTF-8 as spreadsheets export it; Windows-1251 as a Russian-locale Excel
    saves it — tried in that order, since a 1251 file is not valid UTF-8."""
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1251", errors="replace")
