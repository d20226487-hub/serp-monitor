import type { CheckGroupIn, CheckGroupResult, CheckGroups } from "./check-groups";
import type { AmpPeriod } from "@/lib/amp-period";
import type { OpportunityFormula } from "@/lib/opportunity";
import type { ErrorDetail, ErrorGroup } from "@/lib/error-list";
import type { ProjectContents } from "@/lib/project-trash";
import type { AmpStatAction, AmpStatAlerts, AmpStatHistory, AmpStats, AmpStatsSetting } from "@/lib/amp-stats";

const BASE = process.env.NEXT_PUBLIC_API_BASE || "/api";

async function req<T = any>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    headers: { "content-type": "application/json", ...(init?.headers || {}) },
    cache: "no-store",
    ...init,
  });
  if (!res.ok) throw new Error(`${res.status}: ${await res.text()}`);
  if (res.status === 204) return undefined as T;
  const ct = res.headers.get("content-type") || "";
  return ct.includes("application/json") ? res.json() : (res.text() as any);
}

export type LocationRef = {
  canonical_name: string;
  name?: string | null;
  country_code?: string | null;
  target_type?: string | null;
  /** Google's geo-target ID: the identity providers' location lists share when
   *  their names for a place differ. Absent on locations picked before 2026-10-05. */
  google_id?: number | null;
};

/** One request SERP Monitor made to a connected tool, and what came back. */
export type ToolDelivery = {
  id: number;
  project_id: number | null;
  project_name: string | null;
  run_id: number | null;
  trigger: string;            // "after_run" | "daily" | "manual"
  geo: string;
  domains: string[];
  ok: boolean;
  status_code: number | null;
  /** The start of the answer. */
  response: string | null;
  /** The request as one curl line (the token replaced by `<token>`) and the
   *  answer as received: status line, headers, body. Both null on sends made
   *  before they were kept. */
  curl: string | null;
  response_raw: string | null;
  sent_at: string;
  /** How long the request took, to the answer or the failure; null on sends
   *  made before that was kept. */
  duration_ms?: number | null;
};

/** "inherit" follows the global switch in Settings → Tools Connection. */
export type ProxyCheckerMode = "inherit" | "off" | "after_run" | "daily";
/** What a mode comes to: "inherit" is "after_run" while the switch is on. */
export type ProxyCheckerEffectiveMode = "off" | "after_run" | "daily";

/** What was left out of an uploaded SERP export, and why. */
export type SerpCsvReport = {
  /** Positions the file listed with nothing on them. */
  empty: number;
  /** GEO value → rows left out because the country was not recognised. */
  unknown_geos: Record<string, number>;
  bad: { line: number; why: string }[];
  bad_total: number;
};
/** An uploaded SERP export, stored as a run of the project. */
export type SerpCsvUpload = SerpCsvReport & {
  run_id: number;
  job_id: number;
  checked_at: string;
  rows: number;
  queries: number;
  keywords: number;
  /** ISO country code → rows stored for it. */
  geos: Record<string, number>;
  engine: string;
  device: string;
  /** The project sends to the Proxy Checker after a run, so after this too. */
  proxy_checker_after: boolean;
  /** Countries of the file that were added to the project's saved GEO list. */
  geos_added: string[];
};
/** One upload in the project's log. The file's name and what it skipped are
 *  null for uploads made before they were recorded. */
export type SerpCsvLogEntry = {
  run_id: number;
  uploaded_at: string | null;
  /** The day the SERPs were read. */
  checked_at: string;
  file_name: string | null;
  engine: string | null;
  device: string | null;
  rows: number;
  queries: number;
  geos: Record<string, number>;
  empty: number | null;
  /** Rows left out: a country not recognised, or a line that could not be read. */
  not_loaded: number | null;
  unknown_geos: Record<string, number> | null;
  bad_total: number | null;
  geos_added: string[] | null;
  /** What went to the Proxy Checker after it; null = nothing was sent. */
  proxy_checker: { requests: number; accepted: number; no_answer: number; refused: number; at: string | null } | null;
};
/** An upload the server refused, with what it found in the file when it got that far. */
export class SerpCsvError extends Error {
  report?: SerpCsvReport;
}

/** One AMP Rotator a project asks for today's AMP domain of each of its
 *  domains. It has no login of its own: every rotator takes the same pair. */
export type AmpEndpoint = {
  id: number;
  project_id: number;
  project_name: string | null;
  url: string;
  /** When this rotator is asked each day (HH:MM, UTC), and when that is next. */
  time: string;
  next_run: string | null;
  /** How the latest fetch went; all null until the first one. */
  fetched_at: string | null;
  ok: boolean | null;
  status_code: number | null;
  error: string | null;
  /** Domains asked about, and how many of them the rotator named an AMP host for. */
  sent: number | null;
  amp_count: number;
  /** The last AMP config uploaded for this rotator; null until one is. */
  config: AmpConfigSummary | null;
};
/** What an uploaded AMP config added: the site's AMP domains listed before
 *  the one SERP Monitor's daily checks named last. */
export type AmpConfigSummary = {
  uploaded_at: string;
  file_name: string | null;
  sites: number;
  /** Past AMP domains added, and ones that were known already. */
  added: number;
  known: number;
  report: {
    site: string;
    status: "ok" | "not_in_project" | "never_checked" | "current_not_listed";
    current?: string;
    past?: string[];
  }[];
  problems: string[];
};
/** Settings → Tools Connection. One login and password for every rotator —
 *  the password itself never comes back, only whether one is saved.
 *  `default_time` (HH:MM, UTC) is what a new endpoint's request time starts as. */
export type AmpRotatorState = {
  username: string;
  has_password: boolean;
  /** A login and a password are both saved, so the rotators can be asked. */
  ready: boolean;
  default_time: string;
  endpoints: AmpEndpoint[];
};
/** A project's page: its endpoints and what they last answered. */
export type ProjectAmpDomains = {
  endpoints: AmpEndpoint[];
  rows: {
    domain: string;
    amp_domain: string;
    /** Since when this AMP domain has been the answer. */
    since: string;
    fetched_at: string;
    endpoint_id: number;
    rotator: string | null;
  }[];
};

/** The AMP domains the project's sites had in a period, the latest first. */
/** An AMP domain's newest answer in one country: the Blocks tab's words for it. */
export type AmpCheck = {
  kind: "not_pass" | "pass" | "unchecked";
  /** The proxies that did not say PASS. */
  failing: string[];
  proxies: number;
  checked_at: string;
  /** The send it came with (its trigger), e.g. "amp_today" or "after_run". */
  via?: string | null;
};
/** The scheduled check of today's AMP domains (time: HH:MM, UTC). */
export type AmpCheckSchedule = {
  enabled: boolean;
  time: string | null;
  /** Whose user agent: "google" | "yandex". */
  engine: string;
  next_run: string | null;
  /** Where it goes, and how many AMP domains it carries today. */
  geos: string[];
  domains: number;
  connected: boolean;
};
/** Today's AMP domains at the Proxy Checker in a period: domain → country →
 *  user agent ("google" | "yandex") → answer. */
export type ProjectAmpChecks = { geos: string[]; checks: Record<string, Record<string, Record<string, AmpCheck>>> };
export type ProjectAmpHistory = { rows: { domain: string; amp_domain: string; period: AmpPeriod }[] };

/** The Blocks tab: one of the project's domains, in one country.
 *  `kind` only orders and filters the rows — it is never shown as a label:
 *  what is shown is each proxy's own status. */
export type BlockKind = "not_pass" | "pass" | "unchecked";
export type BlockRow = {
  geo: string;
  domain: string;
  /** Whose user agent its answer is (or would be) from: "google" | "yandex".
   *  A domain both engines show is a row for each. */
  ua: string;
  /** On an AMP row: the project domain this is the AMP domain of. */
  main_domain?: string;
  /** On an AMP row: a SERP shows this AMP domain itself, and the standing
   *  below is its own. False: it is there as today's AMP domain of a domain
   *  in the SERPs, and the standing is that domain's. */
  own_standing?: boolean;
  /** On an AMP row: when the rotator named it as its site's AMP domain. */
  amp_period?: AmpPeriod | null;
  /** On an AMP row: today's — the one the rotator named last — not an earlier one. */
  amp_current?: boolean;
  kind: BlockKind;
  /** Proxy → status, as the Proxy Checker gave them ({"KG - Provider B": "PASS"}).
   *  null while no proxy has reported. */
  proxies: Record<string, string> | null;
  /** When the proxies reported; null while none has. */
  checked_at: string | null;
  /** Distinct keywords it ranks for there, in each query's latest check. */
  keywords: number;
  engines: string[];
  best_position: number | null;
  best_keyword: string | null;
  best_engine: string | null;
  last_seen: string | null;
  /** The same standing per search engine ({"google": {…}, "yandex": {…}});
   *  empty where no SERP on record shows it. */
  by_engine?: Record<string, {
    keywords: number; best_position: number | null; best_keyword: string | null; last_seen: string | null;
  }>;
  /** Its country is switched on for sending to the Proxy Checker. Not on the
   *  Overview's period list, which is about what was checked, not what will be. */
  sending?: boolean;
  /** The last time it was sent for this country, and how that went. */
  last_send?: { at: string; ok: boolean; status_code: number | null } | null;
  /** On a row no proxy reported on in the period: when one last did, in any. */
  last_check?: string | null;
  /** Its statuses come from a check without a SERP (the Blocks tab's timer
   *  or its "Check now"), so it may stand nowhere. */
  direct?: boolean;
};
/** The Overview: what did not pass in a chosen period — each domain by its
 *  newest check inside that period. The period is about when the proxies
 *  answered, not when the SERP was read. */
/** A result on a positions row that is not the project's — a competitor. */
export type PageRival = { position: number; domain: string; url: string | null };

export type EngineCheck = { read: boolean; in_serps: number; checked: number };

export type ProjectFailing = {
  /** How many of the project's domains, and how many of today's AMP domains,
   *  some proxy reported on inside the period. Earlier AMP domains are left
   *  out of this list and its counts (they are on the Blocks tab). */
  checked: number;
  amp_checked: number;
  /** In the SERPs around then, and not reported on inside the period. */
  unchecked: number;
  has_amp: boolean;
  /** Earlier AMP domains that did not pass: left out of `amp_rows`. */
  amp_earlier: number;
  /** Per search engine, what an empty list means: whether any of its SERPs was
   *  read around the period, how many of the project's domains they show, and
   *  how many of those some proxy reported on inside the period. */
  engines: Record<string, EngineCheck>;
  /** A row's standing (best position and so on) is null when no SERP on
   *  record around the period shows the domain. */
  rows: BlockRow[];
  amp_rows: BlockRow[];
};
export type ProjectBlocks = {
  /** The proxies' statuses are made up (the rows are real): a preview. */
  demo: boolean;
  /** Some proxy has reported on at least one of the rows. */
  has_real: boolean;
  connected: boolean;
  geos: string[];
  /** Country → the proxies that reported there: that country's columns. */
  proxies: Record<string, string[]>;
  counts: { in_serps: number; not_pass: number; pass: number; unchecked: number };
  /** The same for the AMP domains of those rows — the second table.
   *  `has_amp`: the project's AMP Rotators have named at least one. */
  has_amp: boolean;
  amp_proxies: Record<string, string[]>;
  amp_counts: { in_serps: number; not_pass: number; pass: number; unchecked: number };
  amp_rows: BlockRow[];
  rows: BlockRow[];
};

/** Settings → Tools Connection. The token itself never comes back. */
export type ProxyCheckerConnection = {
  /** "" until one is entered: no address is built in. */
  url: string;
  /** An address AND a token are saved, so something can be sent. */
  connected: boolean;
  token: { configured: boolean; last4?: string; length?: number };
  /** The global switch: send after every SERP check and CSV upload, for the
   *  projects on "inherit". On unless turned off. */
  auto_after_run: boolean;
  /** How long an answer is waited for, in minutes, and the range allowed. */
  timeout_minutes: number;
  timeout_range: [number, number];
  /** At most how many domains in one request, the range allowed, and the default. */
  per_request: number;
  per_request_range: [number, number];
  per_request_default: number;
  /** The longest answered request of the last 30 days; null = none. */
  slowest: { seconds: number; domains: number } | null;
  /** How many requests may be out at the same time, and the range allowed. */
  at_once: number;
  at_once_range: [number, number];
  /** Engine → the user agent its checks go with ("" = the Proxy Checker's own), and the defaults. */
  user_agents: Record<string, string>;
  user_agent_defaults: Record<string, string>;
  projects: {
    id: number; name: string; mode: ProxyCheckerMode; time: string | null;
    effective_mode: ProxyCheckerEffectiveMode;
  }[];
  deliveries: ToolDelivery[];
};

/** A send to the Proxy Checker running now on the server. It goes on whether
 *  or not the page that started it is still open. */
export type SendInProgress = {
  trigger: string;
  started_at: string;
  geos: string[];
  /** The requests it makes: a GEO's domains go 3 to a request. */
  requests: number;
  /** How many of them are finished — and already saved. */
  done: number;
  /** Waiting in the Proxy Checker's queue behind that many requests; null = not waiting. */
  queued: number | null;
  /** A restart cut it short and it went on from where it was. */
  resumed: boolean;
};

/** One request in the Proxy Checker's queue: whose it is. */
export type QueueEntry = {
  kind: "project" | "group" | "stats" | null;
  project_id: number | null; project: string | null;
  group_id: number | null; group: string | null;
  trigger: string | null;
  /** The user pressed a button for it: it goes first. */
  urgent: boolean;
  since: string;
  started: string | null;
};
export type ProxyCheckerQueue = { at_once: number; active: QueueEntry[]; waiting: QueueEntry[] };

/** One project's Proxy Checker schedule. `time` is HH:MM in UTC. */
export type ProjectProxyChecker = {
  mode: ProxyCheckerMode;
  /** The global switch "inherit" follows, and what the mode comes to now. */
  auto_after_run: boolean;
  effective_mode: ProxyCheckerEffectiveMode;
  time: string | null;
  next_run: string | null;
  connected: boolean;
  window_hours: number;
  /** The project's GEOs (set in the card above this one). */
  project_geos: string[];
  /** Which of them are sent. null = all, also ones added to the project later. */
  geos: string[] | null;
  /** Country → what a send would carry: the project's domains found in the
   *  SERPs in the last 24 h, the AMP domains found there themselves, and the
   *  AMP domain of the day of each domain a Google SERP found (Yandex has no
   *  AMP). For every project GEO (the
   *  page narrows it to the chosen ones). */
  preview: Record<string, string[]>;
  /** Country → which of those are AMP domains. */
  preview_amp: Record<string, string[]>;
  /** Country → how many of those the SERPs showed; the rest ride along. */
  preview_found: Record<string, number>;
  deliveries: ToolDelivery[];
  /** The project's sends running now, of any kind. */
  sending: SendInProgress[];
};

/** "Check now": chosen domains checked for blocks once, without a SERP. */
export type DirectCheck = {
  project_domains: string[];
  /** Which were checked the last time, to be picked again. null = all. */
  domains: string[] | null;
  /** The project's GEOs, or — `geos_set` false — the countries its jobs
   *  check, standing in until they are set. */
  project_geos: string[];
  geos_set: boolean;
  /** Which of them were checked the last time. null = all. */
  geos: string[] | null;
  /** Domain → its AMP domain(s) of the day, which go with it. */
  amp: Record<string, string[]>;
  last_at: string | null;
  /** Whose user agent: the one chosen the last time, else Google's. */
  engine: string;
  connected: boolean;
  /** The project's sends running now, of any kind. */
  sending: SendInProgress[];
};

/** The project's GEOs: ISO country codes. */
export type ProjectGeos = {
  /** null = never saved; `effective` (the jobs' countries) then stands in. */
  geos: string[] | null;
  effective: string[];
  from_jobs: string[];
};

/** What the job's providers make of a location already on the job. */
export type LocationCheck = {
  canonical_name: string;
  /** Providers that cannot search this location at all. */
  unsupported_by: string[];
  /** For a provider with its own location list: the entry it will be sent. */
  resolved: Record<string, { code: number; name: string }>;
};

/** A client or site being watched, and the domains that belong to it.
 *  Also the folder the jobs list groups by. */
/** A project in the trash (backend/app/trash.py). */
export type TrashedProject = {
  id: number;
  name: string;
  deleted_at: string;
  /** When it goes for good. */
  expires_at: string;
  contents: ProjectContents;
};

export type Project = {
  id: number;
  name: string;
  /** Normalised hosts: lowercase, no scheme or path, no leading "www.".
   *  Subdomains are kept. Stored for position tracking to use later. */
  domains: string[];
  /** Of `domains`, the ones written with "www." — asked about that way at
   *  the AMP rotator, and nowhere else. */
  www_domains?: string[];
  notes: string | null;
  /** What this project's jobs add up to, computed per response — the jobs
   *  decide all of it, so a stored copy would drift. */
  job_count: number;
  keyword_count: number;
  /** Locations its jobs target, deduplicated. */
  geos: string[];
  /** Engines its jobs run on. */
  engines: string[];
  /** Keyword (lower case, trimmed) → its cluster. */
  keyword_clusters: Record<string, string>;
  created_at: string;
  updated_at: string;
};

/** One project domain's place on a SERP. Only ranked domains get one, so a
 *  project watching ten sites does not carry ten nulls per keyword. */
export type PositionHit = {
  /** The host that ranked: a project domain, or an AMP domain of one. */
  domain: string;
  /** Set when `domain` is an AMP domain: the project domain it is the AMP
   *  domain of. The project never lists AMP domains — they change daily — so
   *  the ones its AMP Rotator has named are counted as its own. */
  amp_of: string | null;
  /** On an AMP domain: when the rotator named it as that site's. */
  amp_period: AmpPeriod | null;
  /** The best slot this domain holds — the position it "has". */
  position: number;
  /** Every slot it holds on this page, ascending. A site with three listings
   *  has taken three slots off the page, which is what a share counts. */
  positions: number[];
  /** What those slots are worth together, as a share of the page. */
  share: number;
  /** Every slot as [position, the URL ranking there], ascending — so each
   *  result can be shown, and linked, on its own. */
  slots?: [number, string | null][];
  url: string | null;
  /** The host the link actually opens. */
  linked_host: string | null;
  /** The host the engine printed, when it reported one. */
  shown_host: string | null;
  /** The two differ: an AMP publisher, a CDN, or a doorway printing someone
   *  else's brand. Worth showing either way. */
  substituted: boolean;
  /** The job resolves to the displayed host, but the engine reported none for
   *  this result, so the raw link was used. A visible gap beats a silent
   *  fallback. */
  unresolved: boolean;
};

export type PositionRow = {
  keyword: string;
  run_id: number;
  job_id: number;
  job_name: string | null;
  checked_at: string;
  /** How much of this page the project holds between all its domains, and the
   *  raw count behind it — "44%" means nothing without "3 of 8". */
  share: number;
  slots: number;
  slots_total: number;
  /** The page was shorter than the weight curve, so the missing slots' weight
   *  was spread over the ones that were there and every share on this row is
   *  larger than it would be on a full page. A genuinely short SERP and a
   *  scrape that came back thin both land here; the slot count tells them
   *  apart. */
  short_page: boolean;
  /** What ranked, best position first. Empty = nothing of ours was in the
   *  positions that run captured. */
  hits: PositionHit[];
  /** The rest of the page: every result that is not the project's, in page
   *  order (the latest view only). */
  others?: PageRival[];
};

/** One results page.
 *
 *  A SERP is the whole tuple below: each field changes the page the engine
 *  returns, so two of them never share a table. */
export type SerpIdentity = {
  /** Stable identity of the tuple, for React keys. */
  key: string;
  engine: string;
  device: string;
  country_code: string | null;
  language: string | null;
  location: string | null;
  google_domain: string | null;
};

/** One results page, and every keyword measured on it. */
export type SerpGroup = SerpIdentity & {
  /** How much of this SERP the project holds on an average keyword. Averaged
   *  rather than summed: each keyword is its own page. */
  share: number;
  rows: PositionRow[];
};

/** One project domain's record on one keyword, across a window of runs. */
export type AverageHit = {
  domain: string;
  /** This line is the domain's AMP side: its results on its AMP domains, as
   *  one line because the host changes daily. `amp_hosts` are the ones the
   *  readings were on. */
  amp: boolean;
  amp_hosts: ({ host: string } & AmpPeriod)[];
  /** Mean of the runs where it RANKED. Absences have no position to average,
   *  so they are counted below instead of folded into this number. */
  avg_position: number;
  best: number;
  worst: number;
  /** How many runs it appeared in, out of how many measured the keyword. */
  ranked_in: number;
  runs: number;
  /** The same pair as a share. Presence is not rank. */
  present_pct: number;
  absent_pct: number;
  /** Share of the page this domain held, averaged over every run including
   *  the ones it was absent from. Position and presence on one scale. */
  visibility: number;
  /** Who measured the runs behind this average. */
  providers: string[];
  /** Two providers number the same slot differently — DataForSEO counts ads
   *  and AI blocks, SerpAPI does not — so this average blends two rulers. */
  mixed_providers: boolean;
  /** Readings from runs made before the provider was recorded. Not proof of a
   *  mix, but not proof against one either. */
  unknown_providers: number;
  /** How many of the readings were credited to the host the engine displayed
   *  rather than the one the link opens. */
  substituted_in: number;
};

export type AverageRow = {
  keyword: string;
  /** Runs that measured this keyword on this SERP. */
  runs: number;
  /** How much of this page the project holds between all its domains. Shares
   *  are fractions of one page, so they add up: owning every slot is 100. */
  visibility: number;
  /** What ranked at least once, best average first. Empty = nothing of ours
   *  appeared in any run of the window. */
  hits: AverageHit[];
};

export type AverageSerpGroup = SerpIdentity & { runs: number; rows: AverageRow[] };

type RunRef = {
  id: number; job_id: number; job_name: string | null;
  status: string; started_at: string;
  /** Which provider produced the run. null on runs from before this was
   *  recorded — positions are not comparable across providers. */
  provider: string | null;
};

export type ProjectPositions = {
  project: { id: number; name: string; domains: string[] };
  runs: RunRef[];
  serps: SerpGroup[];
};

/** The visibility curve: one weight per SERP position, position 1 first.
 *
 *  Any positive scale works — every score is divided by the weight in play on
 *  the page being measured — so the list need not sum to anything. The running
 *  totals come from the server so there is one definition of the arithmetic. */
export type VisibilityWeights = {
  weights: number[];
  cumulative: number[];
  defaults: number[];
};

/** The same window, averaged per (keyword, domain) instead of reduced to its
 *  most recent run. */
/** Position Tracking, one SERP: how many of the project's positions are in
 *  each top N at the latest check of every keyword, and the same for the
 *  previous period (null: none of its keywords was checked then). */
export type TrackingSerp = {
  engine: string;
  device: string | null;
  country_code: string | null;
  language: string | null;
  location: string | null;
  google_domain: string | null;
  key: string;
  keywords: number;
  /** The deepest position those checks reached: a top 20 read off pages of
   *  ten is the top 10 again. */
  depth: number;
  /** "3" | "5" | … | "100" → positions. */
  now: Record<string, number>;
  before: Record<string, number> | null;
  /** The same at each keyword's check before its latest one; null when none
   *  of them had one. */
  before_check: Record<string, number> | null;
  /** Each keyword's best place of the project's: now, at its previous check
   *  and in the previous period. `had_*` false: no such check; a null place:
   *  none of the project's was on that page. */
  keywords_best: KeywordBest[];
};

export type KeywordBest = {
  keyword: string;
  now: number | null;
  had_check: boolean;
  check: number | null;
  had_period: boolean;
  period: number | null;
};

/** A check of a keyword: when, and where the URL stood (null: not on it). */
export type TrackingPoint = { at: string; position: number | null };

/** Position Tracking, one URL of the project's on one keyword in one SERP. */
export type TrackingRow = {
  /** TrackingSerp.key */
  serp: string;
  keyword: string;
  /** The keyword's cluster, when the project gives it one. */
  cluster: string | null;
  url: string;
  domain: string;
  /** On an AMP domain: the project domain it is the AMP domain of. */
  amp_of: string | null;
  /** At the latest check of the period; null = not on that page. */
  position: number | null;
  checked_at: string;
  /** Over every check of the period it ranked in. */
  best: number | null;
  average: number | null;
  /** The positions behind the average, summed. */
  position_sum: number;
  checks: number;
  ranked_in: number;
  /** The latest checks of the period, oldest first, for the sparkline. */
  readings: TrackingPoint[];
  /** The check before the latest one — even from before the period — and the
   *  latest of the previous period; null when the keyword had none. */
  previous_check: TrackingPoint | null;
  previous_period: TrackingPoint | null;
};

export type ProjectTracking = {
  project: { id: number; name: string; domains: string[] };
  thresholds: number[];
  has_previous_period: boolean;
  /** The project has clusters: the cluster column, filter and export choice
   *  are shown — whatever this period checked. */
  has_clusters: boolean;
  /** The project's cluster names, sorted. */
  clusters: string[];
  serps: TrackingSerp[];
  rows: TrackingRow[];
};

export type ProjectAverages = {
  project: { id: number; name: string; domains: string[] };
  runs: RunRef[];
  serps: AverageSerpGroup[];
};

export type Job = {
  id: number;
  name: string;
  /** The project folder this job sits in. null = ungrouped. */
  project_id: number | null;
  keywords: string[];
  engines: string[];
  devices: string[];
  locations: LocationRef[];
  languages: string[];
  google_domains: string[];
  scrape_fields: string[];
  top_n: number;
  cron: string | null;
  schedule_enabled: boolean;
  provider: string;
  /** Compare mode: every provider the queries go to. Empty otherwise. */
  providers: string[];
  /** "serp" = SERP monitoring only. "analyzer" = + Ahrefs URL metrics.
   *  "compare" = the same queries through several providers, side by side. */
  mode: JobMode;
  /** Ahrefs batch-analysis field ids for the URL-level (exact mode) pass. */
  ahrefs_metrics: string[];
  /** Field ids for the domain-level pass. Empty = domain enrichment off. */
  ahrefs_domain_metrics: string[];
  /** Look up domain registration dates via DataForSEO WHOIS and feed the age
   *  to the AI judge. Bills dollars per request, so it is opt-in per job. */
  whois_enabled: boolean;
  /** Report the host the engine DISPLAYED (an AMP/CDN publisher) as the host
   *  that ranked. Raw hosts are stored either way and stay revealable. */
  prefer_shown_host: boolean;
  created_at: string;
  updated_at: string;
};

export type AhrefsSettings = {
  configured: boolean;
  last4: string;
  length: number;
  /** `units` is the per-row unit cost of that field. */
  metrics: { id: string; label: string; units: number }[];
  default_metrics: string[];
  default_domain_metrics: string[];
  url_only_metrics: string[];
  batch_size: number;
  base_request_units: number;
  /** How long a fetched metric may be reused across runs. 0 = cache off. */
  cache_ttl_days: number;
  cache_ttl_default: number;
  cache_ttl_max: number;
};

export type AnalysisUrl = {
  /** The URL as it ranked in the SERP. */
  url: string;
  /** The canonical URL actually sent to Ahrefs (AMP/tracking stripped). */
  analyzed_url: string;
  normalized: boolean;
  /** Best SERP slot this page reached across every engine/device/location. */
  position: number;
  /** Every slot it held — a page can rank #2 in one city and #9 in another. */
  positions: number[];
  /** Host of the canonical URL, www-stripped. Used to keep one site from
   *  taking more than one place in the weakest-competitors cohort. */
  domain: string;
  metrics: Record<string, number | null>;
  error: boolean;
  analysed: boolean;
};

export type AnalysisDomain = {
  domain: string;
  metrics: Record<string, number | null>;
  analysed: boolean;
  /** The registrable parent's own Ahrefs figures, when this host is a
   *  subdomain. Separate from `metrics` because they describe a different
   *  entity — an empty subdomain can sit on an enormous platform. */
  parent_metrics: Record<string, number | null> | null;
  /** The registration this domain's WHOIS facts belong to (eTLD+1). */
  registrable: string | null;
  /** True when `domain` sits below `registrable` — the age describes the
   *  parent registration, not this host on its own. */
  is_subdomain: boolean;
  age_days: number | null;
  created: string | null;
  registrar: string | null;
  /** False = never looked up. True with a null age = looked up, and
   *  DataForSEO's database has no record for it. */
  whois_checked: boolean;
};

export type AnalysisRow = {
  keyword: string;
  urls_total: number;
  urls_analysed: number;
  /** Every page in this keyword's SERP, ordered by position. The UI reduces
   *  this to the weakest-domain cohort at the selected depth and averages it —
   *  see lib/serp-strength. */
  urls: AnalysisUrl[];
  domains: AnalysisDomain[];
  /** Monthly search volume for the run's primary country, or the
   *  country-agnostic figure. null = never entered, which is NOT zero demand. */
  volume: number | null;
  /** Which country the volume was priced in; null = country-agnostic entry. */
  volume_country: string | null;
  volume_source: string | null;
  /** AI verdict: "low" | "medium" | "hard" | "too hard", or null. */
  difficulty: string | null;
  /** 1-3 sentence AI explanation of this SERP's nuances. */
  comment: string | null;
  /** Set when the AI call failed for this keyword. */
  ai_error: string | null;
  /** The exact text sent to the model, recorded before the call so a failed
   *  verdict still has its prompt. Null on runs made before this was stored. */
  ai_prompt: string | null;
  /** The model's own JSON reply, before parsing. */
  ai_raw: string | null;
  ai_model: string | null;
  ai_prompt_tokens: number | null;
  ai_completion_tokens: number | null;
};

export type AIAnalysisSettings = {
  prompt: string;
  is_custom: boolean;
  default: string;
  default_ru: string;
  /** Guidance shown above the domain-level table (separately editable). */
  domain_prompt: string;
  domain_is_custom: boolean;
  domain_default: string;
  domain_default_ru: string;
  provider: string | null;
  available: string[];
  /** Sampling temperature. Measured to have little effect on the verdict. */
  temperature: number;
  temperature_default: number;
  temperature_max: number;
  /** Reasoning-token allowance. 0 = thinking off. Measured to shift the
   *  verdict substantially — see the note in the settings UI. */
  thinking_budget: number;
  thinking_budget_default: number;
  thinking_budget_max: number;
  /** Answer cap. Thinking is billed against this same allowance. */
  max_output_tokens: number;
  max_output_tokens_default: number;
};

export type JobMode = "serp" | "analyzer" | "compare";

export type RunAnalysis = {
  mode: JobMode;
  metrics: string[];
  domain_metrics: string[];
  rows: AnalysisRow[];
  ahrefs_units: number | null;
  /** Targets served from the cross-run cache versus actually bought. Lets the
   *  unit figure be read against how much of the run was paid for. */
  ahrefs_cached: number | null;
  ahrefs_fetched: number | null;
  /** USD billed by DataForSEO for this run's WHOIS lookups. 0 when the domain
   *  cache covered everything, which is the steady state for a recurring job. */
  whois_cost: number | null;
  /** Registrable domains this run needed, cached ones included. */
  whois_domains: number | null;
  /** How many of those were actually bought rather than read from the cache. */
  whois_fetched: number | null;
  whois_enabled: boolean;
  /** The run's primary market — the country most of its results came from.
   *  Volume edits are written back against this. */
  country: string | null;
  /** Every country the run touched. More than one means the score prices
   *  demand in `country` alone and ignores the rest. */
  countries: string[];
  /** The formula this run is scored with — its override if it has one,
   *  otherwise the global. Already resolved by the server. */
  formula: OpportunityFormula;
  formula_is_override: boolean;
  formula_global: OpportunityFormula;
  formula_defaults: OpportunityFormula;
  /** True when the run targeted a city or region rather than a whole country.
   *  Keyword tools report volume per COUNTRY, so the figure is country-wide
   *  even though the SERP was measured from one city. */
  sub_national: boolean;
};

export type KeywordVolumeRow = {
  keyword: string;
  country_code: string | null;
  volume: number;
  source: string;
};

export type JobRun = {
  id: number;
  job_id: number;
  status: "pending" | "running" | "done" | "failed" | "canceled";
  started_at: string;
  finished_at: string | null;
  queries_total: number;
  queries_done: number;
  queries_failed: number;
  error: string | null;
  triggered_by: "manual" | "schedule";
  /** USD spent on this run. null on runs that predate cost tracking. */
  cost: number | null;
  /** "actual" = reported by the provider, "estimate" = queries × configured rate. */
  cost_source: "actual" | "estimate" | null;
  /** The phase most recently ENTERED. Kept after the run ends, so on a failed
   *  run it says where it stopped. null on runs that predate phase tracking. */
  phase?: RunPhase | null;
  /** The single provider that produced the run; null on compare runs. */
  provider?: string | null;
  /** Compare runs only: the providers compared. Its presence is what marks a
   *  run as a comparison, whatever mode the job is in now. */
  providers?: string[] | null;
  /** Compare runs only: each provider's spend. */
  provider_costs?: Record<string, ProviderCost> | null;
};

export type ProviderCost = {
  cost: number;
  source: "actual" | "estimate";
  /** Queries this provider answered. */
  queries: number;
};

/** One query's outcome on one provider, in a compare run. */
export type RunQuery = {
  provider: string;
  keyword: string;
  engine: string;
  device: string;
  location: string | null;
  country_code: string | null;
  language: string | null;
  google_domain: string | null;
  /** ok = answered (possibly with 0 results); failed = the request failed;
   *  unsupported = never sent, the provider cannot run this engine. */
  status: "ok" | "failed" | "unsupported";
  result_count: number;
  error: string | null;
  /** Tries it took, counting automatic retries of transient failures.
   *  null on outcomes recorded before retries existed (= 1). */
  attempts?: number | null;
};

export type RunPhase = "scrape" | "ahrefs" | "whois" | "ai";

export type ProviderRates = {
  rates: Record<string, number>;
  defaults: Record<string, number>;
};

export type AIProviderStatus = {
  provider: string;
  fields: Record<
    string,
    { configured: boolean; last4?: string; length?: number; value?: string }
  >;
  /** Vertex only: which auth mode the stored config will actually use. */
  auth_mode: "service_account" | "express" | null;
};

export type AIProviderConfigInput = {
  api_key?: string;
  service_account_json?: string;
  project_id?: string;
  location?: string;
  model?: string;
};

export type AITestResult = {
  ok: boolean;
  model?: string;
  text?: string;
  prompt_tokens?: number | null;
  completion_tokens?: number | null;
};

export type Result = {
  id: number;
  keyword: string;
  engine: string;
  device: string;
  location: string | null;
  country_code: string | null;
  language: string | null;
  google_domain: string | null;
  position: number;
  url: string | null;
  title: string | null;
  description: string | null;
  domain: string | null;
  /** Which provider returned the row. null on rows from before this was
   *  recorded — those came from the run's single provider. */
  provider?: string | null;
  /** The host the engine DISPLAYED, when it reported one (null = nothing
   *  reported — never "same as the link"). */
  shown_host?: string | null;
};

export const api = {
  base: BASE,
  /** One page of jobs. `q` matches the name or any keyword. */
  listJobs: (p?: {
    q?: string; projectId?: number | null; ungrouped?: boolean;
    limit?: number; offset?: number;
  }) => {
    const qs = new URLSearchParams();
    if (p?.q?.trim()) qs.set("q", p.q.trim());
    if (p?.projectId != null) qs.set("project_id", String(p.projectId));
    if (p?.ungrouped) qs.set("ungrouped", "true");
    if (p?.limit != null) qs.set("limit", String(p.limit));
    if (p?.offset) qs.set("offset", String(p.offset));
    const tail = qs.toString();
    return req<{ items: Job[]; total: number; limit: number; offset: number }>(
      `/jobs${tail ? `?${tail}` : ""}`,
    );
  },
  listProjects: () => req<Project[]>("/projects"),
  /** Where the project's domains rank, per keyword, over a time window.
   *  `start`/`end` are ISO UTC; the window is half-open [start, end). */
  projectPositions: (id: number, range?: { start: string; end: string }) => {
    const qs = new URLSearchParams();
    if (range) { qs.set("start", range.start); qs.set("end", range.end); }
    const tail = qs.toString();
    return req<ProjectPositions>(`/projects/${id}/positions${tail ? `?${tail}` : ""}`);
  },
  /** The latest-view tables as a CSV download (a plain link, like a run's export).
   *  `tz` is the reader's offset from UTC in minutes east, so "checked" reads in
   *  their own clock as it does on the page. */
  projectPositionsCsvUrl: (
    id: number,
    opts: {
      range?: { start: string; end: string };
      layout: "grid" | "list";
      sites: "all" | "ours";
      lang: "ru" | "en";
    },
  ) => {
    const qs = new URLSearchParams({
      layout: opts.layout, sites: opts.sites, lang: opts.lang,
      tz: String(-new Date().getTimezoneOffset()),
    });
    if (opts.range) { qs.set("start", opts.range.start); qs.set("end", opts.range.end); }
    return `${BASE}/projects/${id}/positions/export.csv?${qs}`;
  },
  /** The same window averaged per (keyword, domain) rather than reduced to the
   *  latest run. Fetched separately because it reads every run in the range,
   *  and most visits only want where things stand. */
  projectAverages: (id: number, range?: { start: string; end: string }) => {
    const qs = new URLSearchParams();
    if (range) { qs.set("start", range.start); qs.set("end", range.end); }
    const tail = qs.toString();
    return req<ProjectAverages>(
      `/projects/${id}/positions/average${tail ? `?${tail}` : ""}`,
    );
  },
  /** Position Tracking for a period, compared with the previous one. */
  projectTracking: (
    id: number, range: { start: string; end: string }, previous: { start: string; end: string } | null,
  ) => {
    const qs = new URLSearchParams({ start: range.start, end: range.end });
    if (previous) { qs.set("prev_start", previous.start); qs.set("prev_end", previous.end); }
    return req<ProjectTracking>(`/projects/${id}/positions/tracking?${qs}`);
  },
  /** What each SERP slot is worth, as a share of the page, plus its running
   *  totals and the built-in curve to revert to. */
  getVisibility: () => req<VisibilityWeights>("/settings/visibility"),
  setVisibility: (weights: number[]) =>
    req<VisibilityWeights>("/settings/visibility", {
      method: "PUT",
      body: JSON.stringify({ weights }),
    }),
  resetVisibility: () =>
    req<VisibilityWeights>("/settings/visibility", { method: "DELETE" }),
  getProject: (id: number) => req<Project>(`/projects/${id}`),
  /** Take keywords out of every job of the project; `all` empties them all. */
  removeProjectKeywords: (id: number, body: { keywords?: string[]; all?: boolean }) =>
    req<{ jobs_changed: number; removed: number }>(`/projects/${id}/keywords/remove`, {
      method: "POST", body: JSON.stringify(body),
    }),
  /** Add keywords to the project's own list (or to one job of it). */
  /** Add keywords to the project's own list (or a job of it), and set the
   *  clusters given: keyword → cluster, "" or null to take one away. */
  addProjectKeywords: (id: number, keywords: string[], clusters?: Record<string, string | null>, jobId?: number) =>
    req<{ added: number; job_id: number | null; clusters: number }>(`/projects/${id}/keywords/add`, {
      method: "POST",
      body: JSON.stringify({ keywords, ...(clusters ? { clusters } : {}), ...(jobId !== undefined ? { job_id: jobId } : {}) }),
    }),
  createProject: (body: { name: string; domains: string[]; notes?: string | null }) =>
    req<Project>("/projects", { method: "POST", body: JSON.stringify(body) }),
  updateProject: (
    id: number,
    body: Partial<{ name: string; domains: string[]; notes: string | null }>,
  ) => req<Project>(`/projects/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  /** The Errors page: kinds of error of the last `days`. */
  listErrors: (days: number) =>
    req<{ groups: ErrorGroup[]; retention_days: number; retention_options: number[] }>(`/errors?days=${days}`),
  /** How long errors are kept; shortening it deletes the server's older ones. */
  setErrorRetention: (days: number) =>
    req<{ retention_days: number }>("/errors/retention", { method: "PUT", body: JSON.stringify({ days }) }),
  /** How many are open, for the header. */
  errorsSummary: () => req<{ days: number; open: number }>("/errors/summary"),
  serverError: (fingerprint: string) => req<ErrorDetail>(`/errors/server/${fingerprint}`),
  dismissErrors: (keys: string[]) =>
    req<{ ok: boolean }>("/errors/dismiss", { method: "POST", body: JSON.stringify({ keys }) }),
  restoreErrors: (keys: string[]) =>
    req<{ ok: boolean }>("/errors/restore", { method: "POST", body: JSON.stringify({ keys }) }),
  /** What deleting a project concerns, counted: the confirmation's list. */
  projectDeletion: (id: number) =>
    req<{ days: number; contents: ProjectContents }>(`/projects/${id}/deletion`),
  /** Into the trash. `confirm` is its name, as typed: the server checks it. */
  deleteProject: (id: number, confirm: string) =>
    req<{ ok: boolean; expires_at: string }>(
      `/projects/${id}`, { method: "DELETE", body: JSON.stringify({ confirm }) },
    ),
  projectsTrash: () => req<{ days: number; projects: TrashedProject[] }>("/projects/trash"),
  restoreProject: (id: number) => req<{ ok: boolean }>(`/projects/${id}/restore`, { method: "POST" }),
  /** One that is in the trash, now. */
  deleteProjectForever: (id: number, confirm: string) =>
    req<{ ok: boolean; jobs_ungrouped: number }>(
      `/projects/${id}/forever`, { method: "DELETE", body: JSON.stringify({ confirm }) },
    ),
  getJob: (id: number) => req<Job>(`/jobs/${id}`),
  createJob: (body: Partial<Job>) =>
    req<Job>("/jobs", { method: "POST", body: JSON.stringify(body) }),
  updateJob: (id: number, body: Partial<Job>) =>
    req<Job>(`/jobs/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  deleteJob: (id: number) => req(`/jobs/${id}`, { method: "DELETE" }),
  estimate: (id: number) =>
    req<{ total_queries: number; by_engine: Record<string, number>; by_provider?: Record<string, number> }>(`/jobs/${id}/estimate`),
  runJob: (id: number) => req<JobRun>(`/jobs/${id}/run`, { method: "POST" }),
  listRuns: (id: number) => req<JobRun[]>(`/jobs/${id}/runs`),
  getRun: (id: number) => req<JobRun>(`/runs/${id}`),
  getRunQueries: (id: number) => req<RunQuery[]>(`/runs/${id}/queries`),
  getResults: (id: number, q?: { keyword?: string; engine?: string }) => {
    const qs = new URLSearchParams();
    if (q?.keyword) qs.set("keyword", q.keyword);
    if (q?.engine) qs.set("engine", q.engine);
    const tail = qs.toString();
    return req<Result[]>(`/runs/${id}/results${tail ? `?${tail}` : ""}`);
  },
  listKeywordVolumes: (keywords?: string[], country?: string | null) => {
    const qs = new URLSearchParams();
    if (keywords?.length) qs.set("keywords", keywords.join(","));
    if (country) qs.set("country", country);
    const tail = qs.toString();
    return req<KeywordVolumeRow[]>(`/keyword-volumes${tail ? `?${tail}` : ""}`);
  },
  saveKeywordVolumes: (items: { keyword: string; country_code: string | null; volume: number }[]) =>
    req<KeywordVolumeRow[]>("/keyword-volumes", {
      method: "PUT", body: JSON.stringify(items),
    }),
  setAITuning: (body: {
    temperature: number | null;
    thinking_budget: number | null;
    max_output_tokens: number | null;
  }) =>
    req<{ temperature: number; thinking_budget: number; max_output_tokens: number }>(
      "/settings/ai-analysis/tuning", { method: "PUT", body: JSON.stringify(body) },
    ),
  setAhrefsCacheTtl: (days: number | null) =>
    req<{ cache_ttl_days: number }>("/settings/ahrefs/cache-ttl", {
      method: "PUT", body: JSON.stringify({ days }),
    }),
  clearAhrefsCache: () =>
    req<{ cleared: number }>("/settings/ahrefs/cache", { method: "DELETE" }),
  getOpportunityFormula: () =>
    req<{ formula: OpportunityFormula; defaults: OpportunityFormula }>("/settings/opportunity"),
  saveOpportunityFormula: (formula: Partial<OpportunityFormula>) =>
    req<{ formula: OpportunityFormula; defaults: OpportunityFormula }>("/settings/opportunity", {
      method: "PUT", body: JSON.stringify(formula),
    }),
  resetOpportunityFormula: () =>
    req<{ formula: OpportunityFormula; defaults: OpportunityFormula }>("/settings/opportunity", {
      method: "DELETE",
    }),
  setRunFormula: (runId: number, formula: Partial<OpportunityFormula>) =>
    req<{ formula: OpportunityFormula; formula_is_override: boolean }>(
      `/runs/${runId}/opportunity`, { method: "PUT", body: JSON.stringify(formula) },
    ),
  clearRunFormula: (runId: number) =>
    req<{ formula: OpportunityFormula; formula_is_override: boolean }>(
      `/runs/${runId}/opportunity`, { method: "DELETE" },
    ),
  /** `lang` "ru" separates fields with ";", as Excel with Russian regional
   *  settings expects; "en" with ",". */
  exportUrl: (id: number, top: number, lang: "ru" | "en") =>
    `${BASE}/runs/${id}/export.csv?top=${top}&lang=${lang}`,
  /** `providers`: only places every one of them can search (see the backend's
   *  provider_locations.py — DataForSEO has a location list of its own). */
  searchLocations: (q: string, providers: string[] = []) => {
    const qs = new URLSearchParams({ q });
    if (providers.length) qs.set("providers", providers.join(","));
    return req<LocationRef[]>(`/lookup/locations?${qs}`);
  },
  getProxyChecker: () => req<ProxyCheckerConnection>("/settings/tools/proxy-checker"),
  getProxyCheckerQueue: () => req<ProxyCheckerQueue>("/settings/tools/proxy-checker/queue"),
  saveProxyChecker: (body: { url?: string; token?: string; auto_after_run?: boolean; timeout_minutes?: number; per_request?: number; at_once?: number; user_agents?: Record<string, string | null> }) =>
    req<ProxyCheckerConnection>("/settings/tools/proxy-checker", { method: "PUT", body: JSON.stringify(body) }),
  clearProxyChecker: () =>
    req<ProxyCheckerConnection>("/settings/tools/proxy-checker", { method: "DELETE" }),
  getProjectFailing: (id: number, range: { start: string; end: string }) =>
    req<ProjectFailing>(
      `/projects/${id}/blocks/failing?start=${encodeURIComponent(range.start)}&end=${encodeURIComponent(range.end)}`,
    ),
  getProjectBlocks: (id: number, range: { start: string; end: string }, demo: boolean) =>
    req<ProjectBlocks>(
      `/projects/${id}/blocks?start=${encodeURIComponent(range.start)}&end=${encodeURIComponent(range.end)}`
      + `&demo=${demo ? "true" : "false"}`,
    ),
  getAmpRotator: () => req<AmpRotatorState>("/settings/tools/amp-rotator"),
  saveAmpCredentials: (body: { username?: string; password?: string }) =>
    req<AmpRotatorState>("/settings/tools/amp-rotator/credentials", { method: "PUT", body: JSON.stringify(body) }),
  clearAmpCredentials: () =>
    req<AmpRotatorState>("/settings/tools/amp-rotator/credentials", { method: "DELETE" }),
  addAmpEndpoint: (body: { project_id: number; url: string; time: string }) =>
    req<AmpRotatorState>("/settings/tools/amp-rotator/endpoints", { method: "POST", body: JSON.stringify(body) }),
  editAmpEndpoint: (
    id: number, body: { project_id?: number; url?: string; time?: string },
  ) => req<AmpRotatorState>(`/settings/tools/amp-rotator/endpoints/${id}`, { method: "PUT", body: JSON.stringify(body) }),
  deleteAmpEndpoint: (id: number) =>
    req<AmpRotatorState>(`/settings/tools/amp-rotator/endpoints/${id}`, { method: "DELETE" }),
  uploadAmpConfig: async (id: number, file: File): Promise<AmpRotatorState & { imported: AmpConfigSummary }> => {
    const form = new FormData();
    form.append("file", file);
    const res = await fetch(`${BASE}/settings/tools/amp-rotator/endpoints/${id}/config`, {
      method: "POST", body: form, cache: "no-store",
    });
    const body = await res.json().catch(() => null);
    if (!res.ok) throw new Error(typeof body?.detail === "string" ? body.detail : `HTTP ${res.status}`);
    return body;
  },
  fetchAmpEndpoint: (id: number) =>
    req<AmpRotatorState>(`/settings/tools/amp-rotator/endpoints/${id}/fetch`, { method: "POST" }),
  getProjectAmpDomains: (id: number) => req<ProjectAmpDomains>(`/projects/${id}/amp-domains`),
  getProjectAmpChecks: (id: number, range: { start: string; end: string }) =>
    req<ProjectAmpChecks>(
      `/projects/${id}/amp-domains/checks?start=${encodeURIComponent(range.start)}&end=${encodeURIComponent(range.end)}`,
    ),
  getAmpCheckSchedule: (id: number) => req<AmpCheckSchedule>(`/projects/${id}/amp-domains/check-schedule`),
  setAmpCheckSchedule: (id: number, body: { enabled: boolean; time?: string | null; engine?: string }) =>
    req<AmpCheckSchedule>(`/projects/${id}/amp-domains/check-schedule`, { method: "PUT", body: JSON.stringify(body) }),
  getProjectAmpHistory: (id: number, range: { start: string; end: string }) =>
    req<ProjectAmpHistory>(
      `/projects/${id}/amp-domains/history?start=${encodeURIComponent(range.start)}&end=${encodeURIComponent(range.end)}`,
    ),
  refreshProjectAmpDomains: (id: number) =>
    req<ProjectAmpDomains>(`/projects/${id}/amp-domains/refresh`, { method: "POST" }),
  /** A file, so multipart and not the JSON helper above. The uploader's
   *  offset from UTC goes along: the day of the check is a day on their clock. */
  getProjectSerpCsvUploads: (id: number) =>
    req<{ uploads: SerpCsvLogEntry[] }>(`/projects/${id}/serp-csv`),
  deleteProjectSerpCsvUpload: (id: number, runId: number) =>
    req<{ uploads: SerpCsvLogEntry[] }>(`/projects/${id}/serp-csv/${runId}`, { method: "DELETE" }),
  uploadProjectSerpCsv: async (
    id: number, file: File, opts: { engine: string; device: string; checkedOn: string },
  ): Promise<SerpCsvUpload> => {
    const form = new FormData();
    form.append("file", file);
    form.append("engine", opts.engine);
    form.append("device", opts.device);
    form.append("checked_on", opts.checkedOn);
    form.append("tz", String(-new Date().getTimezoneOffset()));
    const res = await fetch(`${BASE}/projects/${id}/serp-csv`, { method: "POST", body: form, cache: "no-store" });
    const body = await res.json().catch(() => null);
    if (!res.ok) {
      const detail = body?.detail;
      const err = new SerpCsvError(
        typeof detail === "string" ? detail : detail?.message ?? `HTTP ${res.status}`,
      );
      if (detail && typeof detail === "object" && "empty" in detail) err.report = detail as SerpCsvReport;
      throw err;
    }
    return body as SerpCsvUpload;
  },
  getProjectProxyChecker: (id: number) => req<ProjectProxyChecker>(`/projects/${id}/proxy-checker`),
  getCountries: () => req<{ code: string; name: string }[]>("/lookup/countries"),
  getProjectGeos: (id: number) => req<ProjectGeos>(`/projects/${id}/geos`),
  saveProjectGeos: (id: number, geos: string[] | null) =>
    req<ProjectGeos>(`/projects/${id}/geos`, { method: "PUT", body: JSON.stringify({ geos }) }),
  saveProjectProxyChecker: (
    id: number, body: { mode: ProxyCheckerMode; time: string | null; geos?: string[] | null },
  ) =>
    req<ProjectProxyChecker>(`/projects/${id}/proxy-checker`, { method: "PUT", body: JSON.stringify(body) }),
  sendProjectProxyChecker: (id: number) =>
    req<ProjectProxyChecker & { sent: ToolDelivery[] }>(`/projects/${id}/proxy-checker/send`, { method: "POST" }),
  getDirectCheck: (id: number) => req<DirectCheck>(`/projects/${id}/direct-check`),
  /** Check these domains in these GEOs once, now (null = all). `stopped`: the
   *  Proxy Checker refused several requests in a row, and the rest was not sent. */
  runDirectCheck: (id: number, domains: string[] | null, geos: string[] | null, engine?: string) =>
    req<DirectCheck & { sent: ToolDelivery[]; stopped: boolean }>(`/projects/${id}/direct-check/run`, {
      method: "POST", body: JSON.stringify({ domains, geos, ...(engine ? { engine } : {}) }),
    }),
  // The scheduled checks: the groups, and what one check found.
  getCheckGroups: (id: number) => req<CheckGroups>(`/projects/${id}/check-groups`),
  createCheckGroup: (id: number, body: CheckGroupIn) =>
    req<CheckGroups>(`/projects/${id}/check-groups`, { method: "POST", body: JSON.stringify(body) }),
  saveCheckGroup: (id: number, group: number, body: CheckGroupIn) =>
    req<CheckGroups>(`/projects/${id}/check-groups/${group}`, { method: "PUT", body: JSON.stringify(body) }),
  pauseCheckGroup: (id: number, group: number, paused: boolean) =>
    req<CheckGroups>(`/projects/${id}/check-groups/${group}/pause`, { method: "POST", body: JSON.stringify({ paused }) }),
  deleteCheckGroup: (id: number, group: number) =>
    req<CheckGroups>(`/projects/${id}/check-groups/${group}`, { method: "DELETE" }),
  /** AMP domains entered by hand, by domain; null takes one away. Only saved. */
  setCheckGroupAmps: (id: number, group: number, amps: Record<string, string | null>) =>
    req<CheckGroups>(`/projects/${id}/check-groups/${group}/amps`, { method: "PUT", body: JSON.stringify({ amps }) }),
  /** Sends what the latest check was made without: the AMP domains "entered" by
   *  hand; all of them once the sites have been read again ("look"); or what
   *  it got no answer about ("rest"). */
  catchUpCheckGroup: (id: number, group: number, what: "entered" | "look" | "rest") =>
    req<CheckGroups>(`/projects/${id}/check-groups/${group}/catch-up`, { method: "POST", body: JSON.stringify({ what }) }),
  /** Checks the whole group now; its timer goes on as it was. */
  checkGroupNow: (id: number, group: number) =>
    req<CheckGroups>(`/projects/${id}/check-groups/${group}/check`, { method: "POST" }),
  getCheckGroupRun: (id: number, run: number) =>
    req<CheckGroupResult>(`/projects/${id}/check-groups/runs/${run}`),
  // The AMP statistics: the setting for all projects, a project's Stats tab,
  // one AMP domain's history, and the header's count.
  getAmpStatsSetting: () => req<AmpStatsSetting>("/settings/tools/amp-stats"),
  /** `projects`: the changed ones, with the GEOs to check each in. */
  saveAmpStatsSetting: (body: { enabled: boolean; time: string; hours: number; periods: number; engine?: string; projects: Record<number, string[]> }) =>
    req<AmpStatsSetting>("/settings/tools/amp-stats", { method: "PUT", body: JSON.stringify(body) }),
  ampStatsAlerts: () => req<AmpStatAlerts>("/amp-stats/alerts"),
  getAmpStats: (id: number, geo: string | null) =>
    req<AmpStats>(`/projects/${id}/amp-stats${geo ? `?geo=${encodeURIComponent(geo)}` : ""}`),
  saveAmpStatsGeos: (id: number, geos: string[]) =>
    req<AmpStats>(`/projects/${id}/amp-stats/geos`, { method: "PUT", body: JSON.stringify({ geos }) }),
  getAmpStatHistory: (id: number, domain: string) =>
    req<AmpStatHistory>(`/projects/${id}/amp-stats/history?domain=${encodeURIComponent(domain)}`),
  decideAmpStat: (id: number, track: number, action: AmpStatAction) =>
    req<{ ok: boolean }>(`/projects/${id}/amp-stats/${track}`, { method: "POST", body: JSON.stringify({ action }) }),
  checkLocations: (providers: string[], locations: LocationRef[]) =>
    req<LocationCheck[]>("/lookup/locations/check", {
      method: "POST", body: JSON.stringify({ providers, locations }),
    }),
  listLanguages: () => req<{ code: string; name: string }[]>("/lookup/languages"),
  listGoogleDomains: () => req<{ domain: string; country: string }[]>("/lookup/google-domains"),

  // Saved (manual) locations
  listSavedLocations: (q?: string, providers: string[] = []) => {
    const qs = new URLSearchParams();
    if (q) qs.set("q", q);
    if (providers.length) qs.set("providers", providers.join(","));
    const tail = qs.toString();
    return req<SavedLocation[]>(`/lookup/saved-locations${tail ? `?${tail}` : ""}`);
  },
  createSavedLocation: (body: SavedLocationInput) =>
    req<SavedLocation>("/lookup/saved-locations", { method: "POST", body: JSON.stringify(body) }),
  updateSavedLocation: (id: number, body: SavedLocationInput) =>
    req<SavedLocation>(`/lookup/saved-locations/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  deleteSavedLocation: (id: number) =>
    req(`/lookup/saved-locations/${id}`, { method: "DELETE" }),
  importSavedLocations: (items: SavedLocationInput[]) =>
    req<{ added: number; skipped: number }>("/lookup/saved-locations/import", {
      method: "POST", body: JSON.stringify({ items }),
    }),

  // SerpAPI key (runtime settings)
  getApiKeyStatus: () =>
    req<ApiKeyStatus>("/settings/api-key"),
  setApiKey: (api_key: string) =>
    req<ApiKeyStatus>("/settings/api-key", { method: "PUT", body: JSON.stringify({ api_key }) }),
  clearApiKey: () =>
    req<ApiKeyStatus>("/settings/api-key", { method: "DELETE" }),
  testApiKey: () =>
    req<ApiKeyTestResult>("/settings/api-key/test", { method: "POST" }),

  // Scheduler
  getScheduleInfo: (jobId: number) =>
    req<ScheduleInfo>(`/jobs/${jobId}/schedule-info`),
  getSchedulerStatus: () =>
    req<{ timezone: string }>("/settings/scheduler"),

  getAnalysis: (runId: number) => req<RunAnalysis>(`/runs/${runId}/analysis`),
  /** Re-issue the queries a run never got results for, then top up the
   *  analyzer phases for whatever those queries add. */
  retryRun: (runId: number) =>
    req<{ missing: number; started: boolean }>(
      `/runs/${runId}/retry`, { method: "POST" },
    ),
  /** Re-enter the AI phase for a run that already holds its SERP and metrics.
   *  Only keywords without a verdict are judged, so the cost is tokens for
   *  what is actually missing. Returns the counts before the work starts. */
  rescoreAi: (runId: number) =>
    req<{ keywords: number; judged: number; pending: number }>(
      `/runs/${runId}/ai`, { method: "POST" },
    ),

  // AI SERP-difficulty prompt + provider choice
  getAIAnalysisSettings: () => req<AIAnalysisSettings>("/settings/ai-analysis"),
  setAIPrompt: (prompt: string | null) =>
    req<AIAnalysisSettings>("/settings/ai-analysis/prompt", {
      method: "PUT", body: JSON.stringify({ prompt }),
    }),
  setAIDomainPrompt: (prompt: string | null) =>
    req<AIAnalysisSettings>("/settings/ai-analysis/domain-prompt", {
      method: "PUT", body: JSON.stringify({ prompt }),
    }),
  setAIAnalysisProvider: (provider: string | null) =>
    req<{ provider: string | null }>("/settings/ai-analysis/provider", {
      method: "PUT", body: JSON.stringify({ provider }),
    }),

  // Ahrefs (analyzer mode)
  getAhrefs: () => req<AhrefsSettings>("/settings/ahrefs"),
  setAhrefsKey: (api_key: string) =>
    req<AhrefsSettings>("/settings/ahrefs", {
      method: "PUT", body: JSON.stringify({ api_key }),
    }),
  clearAhrefsKey: () => req("/settings/ahrefs", { method: "DELETE" }),
  testAhrefs: () =>
    req<{ ok: boolean; units_billed?: number; sample_dr?: number | null }>(
      "/settings/ahrefs/test", { method: "POST" }
    ),

  // AI providers (Gemini via Google AI Studio / Vertex AI)
  listAIProviders: () => req<AIProviderStatus[]>("/settings/ai-providers"),
  setAIProviderConfig: (provider: string, body: AIProviderConfigInput) =>
    req<AIProviderStatus>(`/settings/ai-providers/${provider}`, {
      method: "PUT", body: JSON.stringify(body),
    }),
  clearAIProviderConfig: (provider: string) =>
    req<AIProviderStatus>(`/settings/ai-providers/${provider}`, { method: "DELETE" }),
  testAIProvider: (provider: string) =>
    req<AITestResult>(`/settings/ai-providers/${provider}/test`, { method: "POST" }),

  // Per-provider cost rates ($/search)
  getRates: () => req<ProviderRates>("/settings/rates"),
  setRates: (rates: Record<string, number | string | null>) =>
    req<ProviderRates>("/settings/rates", {
      method: "PUT", body: JSON.stringify({ rates }),
    }),

  // Provider credentials (Bright Data, Oxylabs, SerpAPI)
  listProviderStatuses: () =>
    req<ProviderStatus[]>("/settings/providers"),
  getProviderStatus: (provider: string) =>
    req<ProviderStatus>(`/settings/providers/${provider}`),
  setProviderCreds: (provider: string, body: Partial<ProviderCredsInput>) =>
    req<ProviderStatus>(`/settings/providers/${provider}`, {
      method: "PUT", body: JSON.stringify(body),
    }),
  clearProviderCreds: (provider: string) =>
    req<ProviderStatus>(`/settings/providers/${provider}`, { method: "DELETE" }),
  testProvider: (provider: string) =>
    req<Record<string, any>>(`/settings/providers/${provider}/test`, { method: "POST" }),
};

export type ProviderStatus = {
  provider: string;
  fields: Record<string, { configured: boolean; last4?: string; length?: number; value?: string }>;
};

export type ProviderCredsInput = {
  api_key?: string;
  token?: string;
  zone?: string;
  zone_raw?: string;
  username?: string;
  password?: string;
  login?: string; // DataForSEO
};

export type ScheduleInfo = {
  registered: boolean;
  next_run_time: string | null;
  timezone: string;
};

export type ApiKeyStatus = {
  source: "db" | "env" | "none";
  configured: boolean;
  last4: string;
  length: number;
};
export type ApiKeyTestResult = {
  ok: boolean;
  plan?: string | null;
  searches_left?: number | null;
  this_month?: number | null;
};

export type SavedLocationInput = {
  canonical_name: string;
  name?: string | null;
  country_code?: string | null;
  target_type?: string | null;
  yandex_lr?: number | null;
  notes?: string | null;
};

export type SavedLocation = SavedLocationInput & { id: number; google_id?: number | null };
