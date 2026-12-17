from datetime import datetime, timezone
from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Project(Base):
    """A client or site being watched, and the domains that belong to it.

    The domains are what position tracking will look for in a SERP later; today
    they are only stored, so the list is deliberately dumb — normalised hosts,
    in the order pasted, with no per-domain metadata to migrate when tracking
    arrives.

    A project is also the folder the jobs list groups by. That grouping is
    derived from the association rather than stored anywhere: a project with no
    jobs simply shows no folder, and assigning the first job makes one appear.
    """
    __tablename__ = "projects"
    __table_args__ = (
        UniqueConstraint("name", name="uq_project_name"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    # Normalised hosts: lowercase, no scheme, no path, no leading "www.".
    # Subdomains are KEPT — a doorway on kz.example.com is a different target
    # from example.com, and position tracking has to tell them apart.
    domains: Mapped[list] = mapped_column(JSON, default=list)
    # The domains (bare, as in `domains`) the user wrote with "www.". Used
    # ONLY to ask the AMP rotator, which matches site names exactly: a site
    # registered there as www.domain.com answers "" for domain.com. Nothing
    # else reads it — positions, Blocks and the Proxy Checker compare the
    # bare domain, which matches both spellings already.
    www_domains: Mapped[list | None] = mapped_column(JSON, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The project's GEOs: every country this project works in, as ISO codes
    # ("KG"), set on the project page (user, 2026-10-05: "first the user should
    # specify all GEOs on the project page"). The connected tools choose among
    # them. NULL = never set: the countries the project's jobs check stand in.
    geos: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # Which of those GEOs' SERP findings go to the Proxy Checker. NULL = all
    # of the project's GEOs, including ones added to it later.
    proxy_checker_geos: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # When this project's domains found in the SERPs go to the Proxy Checker
    # (see proxy_checker.py): "inherit" | "off" | "after_run" | "daily". The
    # user asked for this to be chosen per project, on the project page, with
    # "inherit" — follow the global switch in Settings — for new projects.
    # The column's SQL default stays 'off': the projects that existed before
    # the switch kept "off".
    proxy_checker_mode: Mapped[str] = mapped_column(String(16), default="inherit")
    #: For "daily": HH:MM in UTC (the scheduler's clock).
    proxy_checker_time: Mapped[str | None] = mapped_column(String(5), nullable=True)
    # Each keyword's cluster, by the keyword in lower case without surrounding
    # spaces (user, 2026-10-29: "let the user add the cluster next to the
    # keyword (keyword, cluster)"). On the project, not in the jobs: a job's
    # keywords are plain strings, and a keyword in two jobs is one keyword of
    # the project. NULL / empty: the project has no clusters.
    keyword_clusters: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # "Check now" on the Blocks tab: what it last checked, picked again when the
    # page is opened (see proxy_checker.direct_to_send). It had a timer until
    # 2026-12-13, when the scheduled checks (group_checks.py) took its place;
    # enabled, hours and since are that timer's, and read by nothing.
    direct_check_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    direct_check_hours: Mapped[int] = mapped_column(Integer, default=24)
    #: Which of the project's domains. NULL = all of them, also ones added later.
    direct_check_domains: Mapped[list | None] = mapped_column(JSON, nullable=True)
    #: Which of the project's GEOs. NULL = all of them, also ones added later.
    direct_check_geos: Mapped[list | None] = mapped_column(JSON, nullable=True)
    direct_check_since: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # The GEOs its AMP domains are followed in for the Stats tab (amp_stats.py):
    # {"KZ": "2026-12-13T04:00:00"}, each with the moment it was chosen — AMP
    # domains named before that are not followed there. NULL / {}: none.
    amp_stats_geos: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # The scheduled check of today's AMP domains (user, 2026-12-16: "Can we
    # schedule Today's AMPs checks separately?"): every AMP domain the
    # rotators named today goes to the Proxy Checker once a day at
    # amp_check_time (HH:MM, UTC), in the GEOs sends go to. See
    # proxy_checker.amp_today_check. The newest answer is the one shown, so a
    # SERP check after it takes its place ("the check with SERPs should
    # overwrite this scheduled check if it happens later").
    amp_check_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    amp_check_time: Mapped[str | None] = mapped_column(String(5), nullable=True)
    #: Whose user agent the Proxy Checker opens them with (proxy_checker.UA_ENGINES); NULL = Google's.
    amp_check_engine: Mapped[str | None] = mapped_column(String(16), nullable=True)
    #: And "Check now"'s, the last one chosen.
    direct_check_engine: Mapped[str | None] = mapped_column(String(16), nullable=True)
    #: When it was put in the trash (naive UTC); NULL: it is not there. See
    #: trash.py, and live_projects.py for what "in the trash" hides.
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    jobs: Mapped[list["Job"]] = relationship(back_populates="project")


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    # Which project's folder this job sits in. NULL = ungrouped, which is what
    # every job created before projects existed stays. ON DELETE SET NULL:
    # deleting a project must not take a year of run history with it.
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    keywords: Mapped[list] = mapped_column(JSON, default=list)
    engines: Mapped[list] = mapped_column(JSON, default=list)        # ["google", "yandex"]
    devices: Mapped[list] = mapped_column(JSON, default=list)        # ["desktop", "mobile"]
    locations: Mapped[list] = mapped_column(JSON, default=list)      # [{"canonical_name": "...", "country_code": "kz"}, ...]
    languages: Mapped[list] = mapped_column(JSON, default=list)      # ["ru", "kk", "en"]
    google_domains: Mapped[list] = mapped_column(JSON, default=list) # ["google.kz"] (optional, derived from country if empty)

    scrape_fields: Mapped[list] = mapped_column(JSON, default=list)  # ["url","title","description"]
    top_n: Mapped[int] = mapped_column(Integer, default=10)

    cron: Mapped[str | None] = mapped_column(String(64), nullable=True)
    schedule_enabled: Mapped[bool] = mapped_column(default=False)

    # Provider that runs this job's queries: "serpapi" | "brightdata" | "oxylabs".
    provider: Mapped[str] = mapped_column(String(20), default="serpapi")
    # Compare mode only: every provider the same queries are sent to, in the
    # order their columns appear. `provider` above then holds the first of
    # them, so anything that reads a single provider still gets a real one.
    providers: Mapped[list] = mapped_column(JSON, default=list)

    # Job mode:
    #   "serp"     — the original behaviour: scrape SERPs, show domain/URL
    #                distribution. Unchanged.
    #   "analyzer" — scrape SERPs, then run Ahrefs /batch-analysis over every
    #                unique result URL (mode=exact) and surface per-keyword
    #                median metrics as a ranking-difficulty view.
    #   "compare"  — send the same queries through several providers at once
    #                and compare what each returned, side by side.
    mode: Mapped[str] = mapped_column(String(20), default="serp")
    # Ahrefs batch-analysis field ids to request in analyzer mode. Empty falls
    # back to ahrefs_batch.DEFAULT_METRICS. Each selected field bills ~1 unit
    # per URL, so this list is the cost lever.
    ahrefs_metrics: Mapped[list] = mapped_column(JSON, default=list)
    # Domain-level field selection, chosen independently of the URL-level one.
    # Empty list = domain enrichment disabled for this job.
    ahrefs_domain_metrics: Mapped[list] = mapped_column(JSON, default=list)
    # Look up domain registration dates via DataForSEO WHOIS and feed the age
    # to the AI judge. Its own switch rather than riding along with the domain
    # metrics because it bills a different provider on a different basis: ~$0.12
    # per request that needs the network, against Ahrefs units. Off by default,
    # so no existing job starts spending on it.
    whois_enabled: Mapped[bool] = mapped_column(default=False)
    # Treat the host the engine DISPLAYS as the host that ranked.
    #
    # An AMP or CDN result links to a delivery host while the engine prints
    # the publisher: by.tribuna.com displayed over a cloudfront.net link. To
    # anyone reading the SERP the publisher is what ranked, so this makes the
    # tool agree with the page.
    #
    # It cuts both ways, which is why it is a per-job switch and not the
    # default: the same field is what a doorway spoofs. begin-kz-boostwin.icu
    # prints betboostwin.net, and with this on it is REPORTED as
    # betboostwin.net. The raw host is never overwritten — `shown_host` and
    # `domain` are both stored on every result either way — so the substitution
    # is a reading of the data, reversible by unticking this or by revealing
    # the raw hosts in any table that applies it.
    prefer_shown_host: Mapped[bool] = mapped_column(default=False)

    runs: Mapped[list["JobRun"]] = relationship(back_populates="job", cascade="all,delete-orphan")
    project: Mapped["Project | None"] = relationship(back_populates="jobs")


class JobRun(Base):
    __tablename__ = "job_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending|running|done|failed|canceled
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # When the run was uploaded, for a run that was (a SERP export, see
    # serp_csv.py). `started_at` of such a run is the day its SERPs were READ,
    # which may be days earlier; the Proxy Checker's "last 24 hours" needs the
    # moment the data ARRIVED, or a file uploaded now would have nothing to
    # send. NULL on every run SERP Monitor made itself.
    uploaded_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    #: On an uploaded run: what the file was and what became of it, for the
    #: project's "CSV uploads" tab — {"file_name", "engine", "device", "rows",
    #: "queries", "geos", "empty", "unknown_geos", "bad_total", "geos_added"}.
    #: Kept on the run, not in a table of its own, so it goes when the run
    #: goes. NULL on every other run, and on uploads made before it was kept.
    upload: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    queries_total: Mapped[int] = mapped_column(Integer, default=0)
    queries_done: Mapped[int] = mapped_column(Integer, default=0)
    queries_failed: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    triggered_by: Mapped[str] = mapped_column(String(20), default="manual")  # manual|schedule

    # Money spent on this run, in USD.
    #   cost_source="actual"   → reported by the provider itself (DataForSEO)
    #   cost_source="estimate" → queries_done × the per-provider rate configured
    #                            in Settings (SerpAPI/Bright Data/Oxylabs don't
    #                            report per-request cost)
    # Stored at run time so historical runs keep the rate that applied then —
    # changing a rate later must not silently rewrite past spend.
    cost: Mapped[float | None] = mapped_column(Float, nullable=True)
    cost_source: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # Ahrefs API units billed for this run's batch-analysis phase (analyzer
    # mode only). Separate from `cost` — Ahrefs bills in units off a
    # subscription quota, not dollars per call.
    ahrefs_units: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # USD actually billed by DataForSEO for this run's WHOIS lookups. Separate
    # from `cost`, which is the SERP scrape: they are different providers on
    # different rates, and a run that answered entirely from the domain cache
    # legitimately spent 0.0 here while still costing money to scrape.
    whois_cost: Mapped[float | None] = mapped_column(Float, nullable=True)
    # Denominators for the per-domain cost. `whois_domains` is every registrable
    # domain the run needed; `whois_fetched` is how many of those were actually
    # bought rather than served from the cache. Both are stored because the
    # interesting figure changes with which one you divide by: cost per domain
    # BOUGHT says what the request fee amortised to, cost per domain KNOWN says
    # what the run paid for the answers it ended up with.
    whois_domains: Mapped[int | None] = mapped_column(Integer, nullable=True)
    whois_fetched: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Ahrefs targets served from the cross-run cache versus actually bought.
    # Reported so the units figure can be read against how much of the run was
    # paid for — a cheap run and a cached run look identical otherwise.
    ahrefs_cached: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ahrefs_fetched: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Per-run override of the opportunity formula, as JSON. NULL means "use the
    # global one", which is not the same as storing a copy of it: a run left on
    # the default follows Settings when the global changes, while a run that was
    # tuned deliberately keeps what it was tuned to.
    opportunity_formula: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # The phase this run most recently ENTERED: scrape | ahrefs | whois | ai.
    # A running run's status alone cannot say which of four phases it is in, and
    # the table fills in so unevenly — nothing visible for minutes while Ahrefs
    # and WHOIS work, then one verdict at a time — that a healthy run and a
    # stalled one look identical. Deliberately NOT cleared when the run ends: on
    # a failed run it is the answer to "where did it stop?".
    phase: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # Which provider actually produced this run. Recorded per RUN because
    # the job only carries its CURRENT provider: switching a job from
    # SerpAPI to Oxylabs silently relabelled every run it had ever made, and
    # positions are not comparable across providers, so history has to keep
    # its own answer. NULL on runs from before this was recorded.
    provider: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # Compare runs only: the providers this run sent its queries to, pinned for
    # the same reason `provider` is — the job's list is a live setting. Its
    # presence is also what marks a run as a comparison, so a job later
    # switched back to mode 1 does not re-render its old comparisons as
    # ordinary runs. NULL on every other run.
    providers: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # Compare runs only: spend per provider,
    # {provider: {"cost": usd, "source": "actual"|"estimate", "queries": n}}.
    # `cost` above stays the run's total. Kept per provider because cost is one
    # of the things being compared, and a total cannot be split back apart.
    provider_costs: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    job: Mapped[Job] = relationship(back_populates="runs")
    results: Mapped[list["Result"]] = relationship(back_populates="run", cascade="all,delete-orphan")


class AppSetting(Base):
    """Tiny key-value store for runtime-mutable settings (e.g. SerpAPI key)
    that the user can change from the UI without restarting the container."""
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class SavedLocation(Base):
    """User-curated locations. Used in the job form alongside live SerpAPI
    location search — SerpAPI's locations endpoint has thin coverage for some
    countries (notably CIS), so this lets the user maintain their own list.

    yandex_lr is Yandex's numeric region ID (Moscow=213, SPB=2, Almaty=162,
    Tashkent=10335, …). When set on a location and Yandex is the engine, we
    pass it as `lr=` to SerpAPI for true city-level Yandex targeting.
    """
    __tablename__ = "saved_locations"

    id: Mapped[int] = mapped_column(primary_key=True)
    canonical_name: Mapped[str] = mapped_column(String(300), unique=True, index=True)
    name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    country_code: Mapped[str | None] = mapped_column(String(8), nullable=True)
    target_type: Mapped[str | None] = mapped_column(String(40), nullable=True)
    yandex_lr: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Google's geo-target ID for this place, asked of SerpAPI once (see
    # provider_locations.backfill_saved_ids). NULL until then, or when SerpAPI
    # knows no place by this name.
    google_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ToolDelivery(Base):
    """One request SERP Monitor made to a connected tool (today: the Proxy
    Checker), with what it carried and what came back. Kept so that "did it
    go, and what did they say" has an answer without reading server logs."""
    __tablename__ = "tool_deliveries"

    id: Mapped[int] = mapped_column(primary_key=True)
    tool: Mapped[str] = mapped_column(String(40), index=True)
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True)
    run_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: "after_run" | "daily" | "manual" | "direct_manual" | "group_check" |
    #: "amp_stats"; "direct" on old rows (a timer there was).
    trigger: Mapped[str] = mapped_column(String(16))
    geo: Mapped[str] = mapped_column(String(8))
    domains: Mapped[list] = mapped_column(JSON, default=list)
    ok: Mapped[bool] = mapped_column(default=False)
    status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: The start of the answer — the log's one line.
    response: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: The request as it went out: {"method", "url", "headers": [[name, value],
    #: …], "body"}, the token replaced by a mark. The log's curl is built from it.
    request: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    #: The answer as received — status line, headers, body — or, when there was
    #: no HTTP answer, the transport's error. Both NULL on rows from before
    #: they were kept, and on sends older than proxy_checker.EXCHANGE_DAYS.
    response_raw: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: How long the request took, from connecting to the end of the answer —
    #: or to the failure. NULL on rows from before it was kept.
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sent_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    #: Whose user agent went with it (proxy_checker.UA_ENGINES); NULL = Google's / before the choice.
    engine: Mapped[str | None] = mapped_column(String(16), nullable=True)


class ProxyCheckerSend(Base):
    """A project's send to the Proxy Checker, planned before its first request
    (user, 2026-12-15: "make project sends continue after a restart"): every
    request it is to make, and how many of them are done. A send a restart cut
    short is the one with no `finished_at`; at start-up the rest of it is sent.
    Scheduled checks and the AMP statistics keep their own (check_group_runs,
    amp_stat_tracks)."""
    __tablename__ = "proxy_checker_sends"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(Integer, index=True)
    #: As on its tool_deliveries rows.
    trigger: Mapped[str] = mapped_column(String(16))
    run_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: [[geo, [domain, …]], …]: the requests, in order.
    plan: Mapped[list] = mapped_column(JSON, default=list)
    #: How many of them are done and saved: the rest starts there.
    done: Mapped[int] = mapped_column(Integer, default=0)
    give_up_after: Mapped[int | None] = mapped_column(Integer, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    #: How many times a restart cut it short and it went on.
    resumed: Mapped[int] = mapped_column(Integer, default=0)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    #: Why it ended before its last request: "gave_up", "error", or, when the
    #: rest was not sent after a restart, "gone" | "old" | "newer" | "no_connection".
    stopped: Mapped[str | None] = mapped_column(String(16), nullable=True)


class DomainProxyCheckLog(Base):
    """Every answer the Proxy Checker gave about a domain in a country: a
    status per proxy, in its own names and words —
    {"KG - Provider A": "PASS", "KG - Provider B": "PASS", …}.

    A log, not a latest state: the Blocks tab and the Overview both read a
    chosen day or period out of it, taking each domain's newest answer inside
    that period. (A table that kept only the newest answer overall came
    first; nothing reads it any more, and an old database may still have it.)

    `main_domain` is set when the domain was sent as an AMP domain: the
    project domain it was the AMP domain OF on that day. AMP domains change
    daily and only today's mapping is kept elsewhere, so without this a past
    AMP domain could not be told from a main one, nor tied to its site.
    """
    __tablename__ = "domain_proxy_check_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    geo: Mapped[str] = mapped_column(String(8), index=True)
    domain: Mapped[str] = mapped_column(String(255), index=True)
    main_domain: Mapped[str | None] = mapped_column(String(255), nullable=True)
    #: Proxy → status, as received.
    statuses: Mapped[dict] = mapped_column(JSON, default=dict)
    checked_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    delivery_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: Whose user agent the domain was opened with (proxy_checker.UA_ENGINES).
    #: NULL: before there was a choice — the Proxy Checker's own, Google's now.
    engine: Mapped[str | None] = mapped_column(String(16), nullable=True)


class ErrorGroup(Base):
    """One kind of error the app logged or a request died of, and how often
    (see error_log.py). Written by that module's own thread only."""
    __tablename__ = "error_groups"

    id: Mapped[int] = mapped_column(primary_key=True)
    #: What makes two occurrences the same kind.
    fingerprint: Mapped[str] = mapped_column(String(40), unique=True)
    source: Mapped[str] = mapped_column(String(16))          # log | request
    level: Mapped[str] = mapped_column(String(16))           # error | warning
    logger: Mapped[str] = mapped_column(String(120))
    #: The latest one's text and traceback, credentials removed.
    message: Mapped[str] = mapped_column(Text, default="")
    traceback: Mapped[str | None] = mapped_column(Text, nullable=True)
    count: Mapped[int] = mapped_column(Integer, default=0)
    first_at: Mapped[datetime] = mapped_column(DateTime)
    last_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    #: The latest few: [{"at", "message", "context"}], oldest first.
    recent: Mapped[list | None] = mapped_column(JSON, nullable=True)


class ErrorDismissal(Base):
    """An error marked as dealt with, on the Errors page: away until it happens
    again. By the page's own key, whichever source the error is from."""
    __tablename__ = "error_dismissals"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    dismissed_at: Mapped[datetime] = mapped_column(DateTime)


class AmpEndpoint(Base):
    """One AMP Rotator a project asks for today's AMP domain of each of its
    domains (see amp_rotator.py). Set in Settings → Tools Connection, by
    choosing the project. A project may have more than one: a rotator serves
    only the sites in its own config. The login and password are NOT here:
    every rotator takes the same pair, kept once for all of them."""
    __tablename__ = "amp_endpoints"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    url: Mapped[str] = mapped_column(String(500))
    #: When this rotator is asked each day, HH:MM in UTC. Each endpoint has its
    #: own: rotators need not all rotate at the same hour.
    fetch_time: Mapped[str] = mapped_column(String(5), default="02:00")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    # How the latest fetch went. All NULL until the first one.
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    ok: Mapped[bool | None] = mapped_column(nullable=True)
    status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: Why it failed, without the credentials.
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: How many of the project's domains were asked about.
    sent: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: The last AMP config uploaded for this rotator, as a summary: when, the
    #: file's name, how many past AMP domains it added, and per site what was
    #: taken or why not. NULL until one is uploaded.
    config: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class AmpDomain(Base):
    """The AMP domain a rotator named for one of the project's domains, the
    last time it was asked. One row per (endpoint, domain): the latest answer,
    not a history. A domain the rotator stops naming is removed."""
    __tablename__ = "amp_domains"
    __table_args__ = (UniqueConstraint("endpoint_id", "domain", name="uq_amp_domains_endpoint_domain"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    endpoint_id: Mapped[int] = mapped_column(ForeignKey("amp_endpoints.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    domain: Mapped[str] = mapped_column(String(255))
    amp_domain: Mapped[str] = mapped_column(String(255))
    #: Since when this AMP domain has been the answer for the domain. Rotation
    #: is daily, so this is normally the day it became active.
    since: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    fetched_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AmpDomainSeen(Base):
    """Every AMP domain a rotator has ever named for one of a project's
    domains — the history `amp_domains` does not keep.

    Read by the positions tables: a result on an AMP domain counts as the
    project's (user, 2026-10-13: "we have not added the today's AMP domains to
    the project BUT they appear in SERPs. Then they should be counted in
    positions as well"). AMP domains change daily and a SERP is read on some
    day in the past, so today's mapping alone would count yesterday's page as
    holding nothing of ours. A row is never removed by a rotation: a host that
    was a site's AMP domain is that site's on every page that shows it.
    """
    __tablename__ = "amp_domains_seen"
    __table_args__ = (UniqueConstraint("project_id", "domain", "amp_domain", name="uq_amp_domains_seen"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    domain: Mapped[str] = mapped_column(String(255))
    amp_domain: Mapped[str] = mapped_column(String(255))
    first_seen: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_seen: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    #: Where the pair is known from: "rotator" — a daily answer named it;
    #: "config" — a rotator's AMP config listed it among the site's earlier AMP
    #: domains (amp_rotator.import_config). A config row's dates are the day
    #: the AMP domain that came after it was first named: it was the site's
    #: AMP domain BEFORE then, nobody can say since when.
    source: Mapped[str] = mapped_column(String(16), default="rotator")


class AmpStatTrack(Base):
    """One AMP domain followed in one country until it is blocked there: what
    the Stats tab counts. See amp_stats.py for the steps and their rules."""
    __tablename__ = "amp_stat_tracks"
    __table_args__ = (UniqueConstraint("project_id", "geo", "amp_domain", name="uq_amp_stat_tracks"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(Integer, index=True)
    geo: Mapped[str] = mapped_column(String(8))
    amp_domain: Mapped[str] = mapped_column(String(255), index=True)
    main_domain: Mapped[str] = mapped_column(String(255))
    #: Since when a rotator names it (naive UTC, like every time here).
    amp_since: Mapped[datetime] = mapped_column(DateTime)
    #: "checking" | "paused" | "blocked" | "survived" | "dismissed"
    status: Mapped[str] = mapped_column(String(16), default="checking", index=True)
    #: What its next check is: "regular" | "recheck" | "confirm".
    stage: Mapped[str] = mapped_column(String(16), default="regular")
    #: The status it was dismissed from, to go back to.
    dismissed_from: Mapped[str | None] = mapped_column(String(16), nullable=True)
    #: Owed a check that was not answered yet.
    due: Mapped[bool] = mapped_column(Boolean, default=False)
    #: Periods it was checked in.
    periods: Mapped[int] = mapped_column(Integer, default=0)
    first_checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    #: Of the last answer: the operators that failed, and all of them.
    last_failed: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_total: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: The first of the failed checks it is being confirmed on.
    series_start: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    blocked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    #: "checks" | "user"
    blocked_by: Mapped[str | None] = mapped_column(String(8), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    #: The period whose check never got an answer; NULL once one came since.
    missed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(400), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AmpStatEvent(Base):
    """What happened to a followed AMP domain, in order: each answered check
    with every operator's status, each period that got no answer, and what the
    user decided. The history page is these rows."""
    __tablename__ = "amp_stat_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    track_id: Mapped[int] = mapped_column(Integer, index=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    #: A check: "regular" | "recheck" | "confirm". No answer: "missed". The
    #: user: "continue" | "block" | "dismiss" | "restore".
    kind: Mapped[str] = mapped_column(String(16))
    #: What it led to: the status after it, or "false_alarm" / "failed" / "ok".
    outcome: Mapped[str | None] = mapped_column(String(16), nullable=True)
    statuses: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    failed: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error: Mapped[str | None] = mapped_column(String(400), nullable=True)


class CheckGroup(Base):
    """A named group of domains checked for blocks on a timer, with what was
    learned of their AMP domains. The domains need not be the project's. See
    group_checks.py."""
    __tablename__ = "check_groups"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(Integer, index=True)
    name: Mapped[str] = mapped_column(String(120))
    #: [{"domain", "money": bool, "amp": entered by hand or null}], as pasted.
    domains: Mapped[list] = mapped_column(JSON, default=list)
    geos: Mapped[list] = mapped_column(JSON, default=list)
    #: Every how many hours, counted from `since` (naive UTC), the first check.
    hours: Mapped[int] = mapped_column(Integer)
    since: Mapped[datetime] = mapped_column(DateTime)
    paused: Mapped[bool] = mapped_column(Boolean, default=False)
    #: When its time was last set, or it was resumed: no check is made for a
    #: moment before that.
    armed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    #: The moment last checked for.
    last_moment: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    #: Domain → what was last found of its AMP domain (amphtml.look).
    amps: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    amps_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    #: Only the money domains, and their AMP domains, are checked; the others
    #: stay in the group (user, 2026-12-15). Means nothing with none marked.
    money_only: Mapped[bool | None] = mapped_column(Boolean, default=False, nullable=True)
    #: Whose user agent the Proxy Checker opens them with; NULL = Google's.
    engine: Mapped[str | None] = mapped_column(String(16), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class CheckGroupRun(Base):
    """One check of a group, with its domains and their AMP domains as they
    were then."""
    __tablename__ = "check_group_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int] = mapped_column(Integer, index=True)
    project_id: Mapped[int] = mapped_column(Integer, index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    geos: Mapped[list] = mapped_column(JSON, default=list)
    domains: Mapped[list] = mapped_column(JSON, default=list)
    amps: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    #: Made of the money domains only: `domains` are those, of `group_size`.
    money_only: Mapped[bool | None] = mapped_column(Boolean, default=False, nullable=True)
    group_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: The group's user agent when this check ran; NULL = Google's.
    engine: Mapped[str | None] = mapped_column(String(16), nullable=True)
    #: The requests it takes, those made, and those refused or not answered.
    requests: Mapped[int] = mapped_column(Integer, default=0)
    done: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    #: Why it ended early: "refused" | "paused" | "not_connected" | "restart" |
    #: "error". NULL: it did not.
    stopped: Mapped[str | None] = mapped_column(String(16), nullable=True)
    #: The last refusal, in the Proxy Checker's words.
    error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    #: How many domain-GEO pairs some operator did not pass, for the list of
    #: checks. NULL: nothing was answered, or it is not finished.
    blocked: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: And how many of those are a money domain, or its AMP domain.
    blocked_money: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: How many domains, AMP ones too, there is no answer about in some GEO.
    #: NULL: it is not finished, or predates the count.
    unanswered: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: When those are asked about again by themselves, and the causes that had
    #: such a retry, planned ones too: "restart", "refused", each once.
    retry_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    retries: Mapped[list | None] = mapped_column(JSON, nullable=True)


class CheckGroupAnswer(Base):
    """What each operator said of one domain in one country, in one check."""
    __tablename__ = "check_group_answers"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(Integer, index=True)
    project_id: Mapped[int] = mapped_column(Integer, index=True)
    geo: Mapped[str] = mapped_column(String(8))
    domain: Mapped[str] = mapped_column(String(255))
    #: Set when it was checked as this domain's AMP domain.
    main_domain: Mapped[str | None] = mapped_column(String(255), nullable=True)
    statuses: Mapped[dict] = mapped_column(JSON, default=dict)
    checked_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class RunUrlMetric(Base):
    """Ahrefs metrics for one unique URL within one run (analyzer mode).

    Deduped per (run_id, url): the same URL can appear in several keyword SERPs
    in a run, and Ahrefs bills per target, so we fetch each URL once and join
    back to `results` on the URL when aggregating per keyword.
    """
    __tablename__ = "run_url_metrics"
    __table_args__ = (
        UniqueConstraint("run_id", "url", name="uq_run_url_metrics_run_url"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(
        ForeignKey("job_runs.id", ondelete="CASCADE"), index=True
    )
    url: Mapped[str] = mapped_column(Text, index=True)
    # {field_id: value|None} exactly as returned by /batch-analysis. Stored raw
    # so adding a metric to the UI later needs no re-fetch for existing runs.
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)
    # Populated when this URL's chunk failed; metrics is then empty.
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class RunDomainMetric(Base):
    """Ahrefs domain-level metrics for one domain within one run.

    Separate from RunUrlMetric because the relationship is 1:many — one domain
    backs many result URLs — and because the two are fetched with different
    field sets in different Ahrefs modes.
    """
    __tablename__ = "run_domain_metrics"
    __table_args__ = (
        UniqueConstraint("run_id", "domain", name="uq_run_domain_metrics"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(
        ForeignKey("job_runs.id", ondelete="CASCADE"), index=True
    )
    domain: Mapped[str] = mapped_column(String(255), index=True)
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class KeywordVolume(Base):
    """Monthly search volume for one keyword in one country — cached globally.

    Global rather than per-run for the same reason DomainWhois is: a volume is
    a fact about the keyword, not about the run that happened to need it. A
    scheduled job would otherwise demand the numbers be re-entered every time
    it fires.

    `source` records where a figure came from. Today everything is "manual";
    the column exists so an automated fill later can be told apart from a hand
    -entered number, and so a later import never silently overwrites a figure
    the user typed on purpose.

    country_code is NULL for a figure that applies regardless of market, which
    is the fallback when no row matches the run's own country.
    """
    __tablename__ = "keyword_volumes"
    __table_args__ = (
        UniqueConstraint("keyword", "country_code", name="uq_keyword_volume"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    keyword: Mapped[str] = mapped_column(String(500), index=True)
    country_code: Mapped[str | None] = mapped_column(String(8), nullable=True)
    volume: Mapped[int] = mapped_column(Integer, default=0)
    source: Mapped[str] = mapped_column(String(20), default="manual")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class AhrefsMetricCache(Base):
    """Ahrefs metrics for one target, cached ACROSS runs.

    Distinct from RunUrlMetric/RunDomainMetric, which stay per-run on purpose:
    those are the historical record of what a run measured, and rewriting them
    from a later fetch would rewrite history. This table only exists to avoid
    re-buying a figure we already hold.

    Unlike the WHOIS cache, the TTL here is a real trade-off rather than a free
    win. DR, UR and backlink counts move daily, so caching too long makes a
    monitoring run report stale numbers — which is the thing re-running the job
    was meant to reveal. Hence a setting, defaulting to a week.

    Keyed on (target, mode) because Ahrefs answers differently per mode: the
    same host returns 9 organic keywords under mode=domain and 51,345 under
    mode=subdomains. Mixing them would be silently wrong.
    """
    __tablename__ = "ahrefs_metric_cache"
    __table_args__ = (
        UniqueConstraint("target", "mode", name="uq_ahrefs_cache_target_mode"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    target: Mapped[str] = mapped_column(Text, index=True)
    # "exact" for URL-level, "subdomains" for domain-level.
    mode: Mapped[str] = mapped_column(String(20))
    # Whatever fields were requested when this row was filled. A cached row can
    # serve a later request only if it holds EVERY field that request needs —
    # a run asking for six metrics cannot be answered from a four-metric row.
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)
    fetched_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class DomainWhois(Base):
    """WHOIS registration facts for one registrable domain — cached globally.

    Deliberately NOT scoped to a run. A registration date is a fact about the
    domain, not about when we looked: caching it across runs is what makes the
    feature affordable, because DataForSEO bills ~$0.12 per REQUEST regardless
    of how many domains it carries. A daily scheduled job therefore pays once
    and then answers from here until an unseen domain enters its SERPs.

    Keyed on the registrable domain (eTLD+1). Subdomains resolve to their
    parent's row — `by.tribuna.com` and `ua.tribuna.com` are one registration.
    """
    __tablename__ = "domain_whois"

    domain: Mapped[str] = mapped_column(String(255), primary_key=True)
    created_datetime: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    changed_datetime: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    expiration_datetime: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    registrar: Mapped[str | None] = mapped_column(String(255), nullable=True)
    epp_status_codes: Mapped[list] = mapped_column(JSON, default=list)
    # False when DataForSEO's database simply has no row for this domain. Cached
    # as a real answer rather than left absent, because otherwise every run would
    # re-pay the request fee to be told "no" again. Refreshed sooner than a hit
    # (see WHOIS_MISS_TTL) since a domain missing today can appear later.
    found: Mapped[bool] = mapped_column(default=False)
    # Which lookup answered: "rdap" (free, registry-direct) or "dataforseo"
    # (paid fallback for the ccTLDs RDAP does not serve). Recorded because the
    # two disagree on coverage, and knowing which one produced a date is what
    # makes a surprising age checkable.
    source: Mapped[str | None] = mapped_column(String(20), nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class RunKeywordAnalysis(Base):
    """AI SERP-difficulty verdict for one keyword within one run."""
    __tablename__ = "run_keyword_analysis"
    __table_args__ = (
        UniqueConstraint("run_id", "keyword", name="uq_run_keyword_analysis"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(
        ForeignKey("job_runs.id", ondelete="CASCADE"), index=True
    )
    keyword: Mapped[str] = mapped_column(String(500), index=True)
    # "low" | "medium" | "hard" | "too hard". NULL when the call failed.
    difficulty: Mapped[str | None] = mapped_column(String(20), nullable=True)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The exact text sent to the model, and the exact JSON it sent back.
    # Stored rather than rebuilt on demand: the prompt template, the metric
    # selection and the model itself can all change afterwards, so a
    # reconstruction would show what we WOULD send today, not what produced
    # this verdict. Written before the call, so a failed verdict still has its
    # prompt to look at — which is when you most want it.
    prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_response: Mapped[str | None] = mapped_column(Text, nullable=True)
    model: Mapped[str | None] = mapped_column(String(80), nullable=True)
    # Sampling temperature in force for this verdict. Without it, two runs of
    # the same SERP that disagree are indistinguishable from a settings change.
    temperature: Mapped[float | None] = mapped_column(Float, nullable=True)
    prompt_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    completion_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Result(Base):
    __tablename__ = "results"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("job_runs.id", ondelete="CASCADE"), index=True)

    keyword: Mapped[str] = mapped_column(String(500), index=True)
    engine: Mapped[str] = mapped_column(String(20), index=True)
    device: Mapped[str] = mapped_column(String(20))
    location: Mapped[str | None] = mapped_column(String(300), nullable=True)
    country_code: Mapped[str | None] = mapped_column(String(8), nullable=True)
    language: Mapped[str | None] = mapped_column(String(16), nullable=True)
    google_domain: Mapped[str | None] = mapped_column(String(64), nullable=True)

    position: Mapped[int] = mapped_column(Integer)
    url: Mapped[str | None] = mapped_column(Text, nullable=True)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    domain: Mapped[str | None] = mapped_column(String(255), index=True, nullable=True)
    # The host the engine DISPLAYED for this result, when the engine reported
    # one. Kept beside `domain` rather than replacing it: a result can be
    # printed under one brand and link to another, and collapsing the two
    # would hide exactly the case worth seeing. NULL means the provider
    # reported nothing — never "same as the link".
    shown_host: Mapped[str | None] = mapped_column(String(255), index=True, nullable=True)
    # Which provider returned this row. Needed the moment one run holds several
    # providers' SERPs for the same query. NULL on rows written before it was
    # recorded — those runs had exactly one provider, `JobRun.provider`.
    provider: Mapped[str | None] = mapped_column(String(20), nullable=True)

    run: Mapped[JobRun] = relationship(back_populates="results")


class RunQuery(Base):
    """What happened to one query on one provider, in a compare run.

    The results table alone cannot tell the three outcomes a comparison has to
    keep apart: a provider that returned an EMPTY SERP, one whose request
    FAILED, and one that cannot run this engine at all (DataForSEO has no
    Yandex endpoint). All three leave zero result rows. Reported as one they
    would make a known gap look like a failure and a failure look like an
    empty SERP — and the counts table exists to show which is which.

    `variant_key` is the query's identity (engine, keyword, device, location,
    language, google_domain) as one string, built by tasks._variant_key and
    nowhere else, so results and outcomes always join the same way.
    """
    __tablename__ = "run_queries"
    __table_args__ = (
        UniqueConstraint("run_id", "provider", "variant_key", name="uq_run_queries"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(
        ForeignKey("job_runs.id", ondelete="CASCADE"), index=True
    )
    provider: Mapped[str] = mapped_column(String(20))
    variant_key: Mapped[str] = mapped_column(Text)
    keyword: Mapped[str] = mapped_column(String(500))
    engine: Mapped[str] = mapped_column(String(20))
    device: Mapped[str] = mapped_column(String(20))
    location: Mapped[str | None] = mapped_column(String(300), nullable=True)
    country_code: Mapped[str | None] = mapped_column(String(8), nullable=True)
    language: Mapped[str | None] = mapped_column(String(16), nullable=True)
    google_domain: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # ok | failed | unsupported
    status: Mapped[str] = mapped_column(String(16))
    result_count: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # How many tries the last attempt at this query took, counting the
    # automatic retries of transient failures. Recorded because otherwise the
    # retries would hide exactly what a comparison should show: a provider that
    # needs three tries per answer looks identical to one that answers first
    # time. NULL on rows from before retries existed (= 1).
    attempts: Mapped[int | None] = mapped_column(Integer, default=1, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
