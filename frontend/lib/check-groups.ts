/**
 * Scheduled checks (user, 2026-12-13): named groups of domains checked for
 * blocks on a timer. The rules are the server's — backend/app/group_checks.py;
 * here is what the page works out from them.
 */
import { normalizeDomain, parseDomains } from "./domain-paste";

/** Why a site's AMP domain could not be read off its home page. */
export type AmpProblem = {
  kind: "http" | "challenge" | "timeout" | "dns" | "connect" | "ssl" | "redirects" | "not_html" | "private" | "other";
  url?: string;
  status?: number;
  reason?: string;
  /** Who answered, and the request's id there, for the site's developer. */
  server?: string;
  ray?: string;
  bytes?: number;
  seconds?: number;
  detail?: string;
};

/** A domain's AMP domain, and who named it: an AMP Rotator, the site's own
 *  home page, or — neither did — the user. `same`: the site's AMP page is on
 *  the domain itself; `none`: the page opened and names none. */
export type FoundAmp = {
  source: "rotator" | "site" | "manual" | "same" | "none" | "failed";
  hosts: string[];
  at?: string;
  problem?: AmpProblem;
};

export type CheckGroupDomain = {
  domain: string;
  money: boolean;
  /** Entered by hand: used when no AMP domain is found. */
  manual: string | null;
  /** null = not looked up yet. */
  amp: FoundAmp | null;
};

export type CheckGroupRun = {
  id: number;
  started_at: string;
  /** null while it is being made. */
  finished_at: string | null;
  requests: number;
  done: number;
  failed: number;
  /** Why it ended early; null = it did not. */
  stopped: "refused" | "paused" | "not_connected" | "restart" | "error" | null;
  error: string | null;
  /** How many domain–GEO pairs did not pass; null = nothing was answered. */
  blocked: number | null;
  /** How many of those are a money domain, or its AMP domain. */
  blocked_money: number | null;
  /** Domains, AMP ones too, with no answer in some GEO; null = not known. */
  unanswered: number | null;
  /** When they are asked about again by themselves; null = they are not. */
  retry_at: string | null;
  /** They were, or a pause called it off: they will not be. */
  retried: boolean;
  /** Made of the money domains only, of `group_size` in the group then. */
  money_only: boolean;
  group_size: number | null;
  /** Whose user agent it was made with. */
  engine?: string;
};

export type CheckGroup = {
  id: number;
  name: string;
  geos: string[];
  hours: number;
  /** The first check; the others follow every `hours`. */
  since: string;
  paused: boolean;
  /** Only the money domains, and their AMP domains, are checked. */
  money_only: boolean;
  /** Whose user agent the Proxy Checker opens its domains with. */
  engine: string;
  next_run: string | null;
  amps_at: string | null;
  /** The AMP domains are being looked up now. */
  looking: boolean;
  /** Domains whose AMP domain was entered by hand after the latest check, with
   *  no answer about it yet, and how many requests asking takes. */
  waiting: { domains: string[]; requests: number };
  /** AMP domains are being looked up or asked about out of turn. */
  catching_up: boolean;
  /** A check the user asked for is about to start. */
  starting: boolean;
  /** What the latest check got no answer about is being sent again. */
  resending: boolean;
  /** Its next request waits in the Proxy Checker's queue behind that many; null = not. */
  queued: number | null;
  domains: CheckGroupDomain[];
  /** The newest first. */
  runs: CheckGroupRun[];
};

export type CheckGroups = {
  groups: CheckGroup[];
  project_geos: string[];
  connected: boolean;
  hours_range: [number, number];
  per_request: number;
  max_domains: number;
  /** The demo project: its groups are never checked. */
  made_up: boolean;
  user_agent: string;
};

export type CheckGroupIn = {
  name: string;
  domains: { domain: string; money: boolean }[];
  geos: string[];
  hours: number;
  since: string;
  money_only: boolean;
  engine: string;
};

export type CheckGroupRow = {
  geo: string;
  domain: string;
  /** Set on an AMP domain's row: whose it is. */
  main_domain: string | null;
  money: boolean;
  proxies: Record<string, string>;
  checked_at: string;
};

export type CheckGroupResult = CheckGroupRun & {
  geos: string[];
  /** How many requests asking about the unanswered ones takes. */
  rest_requests: number;
  /** What was asked about: the domains, with the AMP domains they had then. */
  domains: { domain: string; amps: string[] }[];
  /** GEO → domain → whether every proxy passed it; not there = no answer. */
  verdicts: Record<string, Record<string, boolean>>;
  rows: CheckGroupRow[];
  amp_rows: CheckGroupRow[];
  /** Domain–GEO pairs the Proxy Checker answered about, and those asked. */
  checked: number;
  asked: number;
  amp_checked: number;
  amp_asked: number;
  /** Checked without an AMP domain, which could not be learned. */
  amp_unknown: { domain: string; problem: AmpProblem }[];
};

/** One domain in a check: the GEOs it failed in, got no answer in, passed in. */
export type Verdict = { failed: string[]; silent: string[]; passed: string[] };

export function verdictOf(r: CheckGroupResult, host: string): Verdict {
  const out: Verdict = { failed: [], silent: [], passed: [] };
  for (const geo of r.geos) {
    const ok = r.verdicts[geo]?.[host];
    out[ok === undefined ? "silent" : ok ? "passed" : "failed"].push(geo);
  }
  return out;
}

/** What a check says of a group's domain and the AMP domains it had then;
 *  null = it was not in that check. `worst` is what the table is filtered by:
 *  a failure anywhere, then an answer missing, then passed. */
export type DomainStatus = {
  main: Verdict;
  amps: { host: string; verdict: Verdict }[];
  worst: "failed" | "silent" | "passed";
};

export function domainStatuses(r: CheckGroupResult): Map<string, DomainStatus> {
  return new Map(r.domains.map(d => {
    const main = verdictOf(r, d.domain);
    const amps = d.amps.map(host => ({ host, verdict: verdictOf(r, host) }));
    const all = [main, ...amps.map(a => a.verdict)];
    const worst = all.some(v => v.failed.length) ? "failed" : all.some(v => v.silent.length) ? "silent" : "passed";
    return [d.domain, { main, amps, worst }];
  }));
}

/** The intervals offered; any other number of hours is "own". */
export const USUAL_HOURS = [12, 24, 168];

/** How many domains a check sends: the money ones, if only those are to be
 *  and there are any; else all. */
export function checkedCount(domains: { money: boolean }[], moneyOnly: boolean): number {
  const money = domains.filter(d => d.money).length;
  return moneyOnly && money > 0 ? money : domains.length;
}

/** The most requests one check can take: an AMP domain may go with each
 *  domain, and each GEO is asked about on its own. */
export function requestsPerCheck(domains: number, geos: number, perRequest: number): number {
  return geos * Math.ceil((2 * domains) / perRequest);
}

/** The first check from `since` on, every `hours`, that is after `now`. */
export function nextCheck(since: Date, hours: number, now: Date): Date {
  const step = hours * 3600_000;
  if (since > now) return since;
  return new Date(since.getTime() + (Math.floor((now.getTime() - since.getTime()) / step) + 1) * step);
}

/** A pasted list as bare domains — the server keeps them so. */
export function pastedDomains(text: string): { domains: string[]; rejected: string[] } {
  const parsed = parseDomains(text);
  return { domains: parsed.domains.map(d => normalizeDomain(d) ?? d), rejected: parsed.rejected };
}

/** A pasted list of money domains against the group's own: those to mark, and
 *  those the group does not have. */
export function markPasted(domains: string[], text: string): { found: string[]; unknown: string[] } {
  const pasted = pastedDomains(text);
  const have = new Set(domains);
  return {
    found: pasted.domains.filter(d => have.has(d)),
    unknown: [...pasted.domains.filter(d => !have.has(d)), ...pasted.rejected],
  };
}

const two = (n: number) => String(n).padStart(2, "0");

/** A moment as <input type="datetime-local"> takes it: the reader's clock. */
export function toLocalInput(d: Date): string {
  return `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}T${two(d.getHours())}:${two(d.getMinutes())}`;
}

/** The facts for a site's developer: what came back, and who sent it. */
export function problemFacts(p: AmpProblem): { answer: string; served: string } {
  const answer = p.status !== undefined
    ? [`HTTP ${p.status}`, p.reason].filter(Boolean).join(" ")
    : p.detail ?? p.kind;
  const served = [
    p.server && `Server: ${p.server}`,
    p.ray && `CF-Ray: ${p.ray}`,
    p.bytes !== undefined && `${p.bytes} B`,
    p.seconds !== undefined && `${p.seconds} s`,
  ].filter(Boolean).join(" · ");
  return { answer, served };
}

/** AMP domains being typed, by the domain they are for. */
export type AmpDrafts = Record<string, string>;

/** What of the drafts is to be saved: the changed ones of the domains that can
 *  be typed for now, and those of them that are no AMP domain. */
export function changedAmps(domains: CheckGroupDomain[], drafts: AmpDrafts): { amps: Record<string, string | null>; wrong: string[] } {
  const amps: Record<string, string | null> = {};
  const wrong: string[] = [];
  for (const d of domains) {
    const text = drafts[d.domain]?.trim();
    if (text === undefined || text === (d.manual ?? "")) continue;
    const host = text ? normalizeDomain(text) : null;
    if (text && (host === null || host === d.domain)) wrong.push(d.domain);
    else if (host === d.manual) continue;         // the same one, written another way
    amps[d.domain] = text ? host ?? text : null;
  }
  return { amps, wrong };
}

const draftsKey = (group: number) => `check-group-${group}:amps`;

/** Typed and not saved yet, they outlive a refresh or a closed tab (user,
 *  2026-12-14: "3 of 10 domains they enter will be gone?"). */
export function readDrafts(group: number): AmpDrafts {
  try {
    const saved: unknown = JSON.parse(localStorage.getItem(draftsKey(group)) ?? "{}");
    if (!saved || typeof saved !== "object" || Array.isArray(saved)) return {};
    return Object.fromEntries(Object.entries(saved).filter((e): e is [string, string] => typeof e[1] === "string"));
  } catch { return {}; }
}

export function keepDrafts(group: number, drafts: AmpDrafts): void {
  try {
    if (Object.keys(drafts).length) localStorage.setItem(draftsKey(group), JSON.stringify(drafts));
    else localStorage.removeItem(draftsKey(group));
  } catch { /* no room, or not allowed: they last as long as the page */ }
}

/** Is anything going on that the page should keep reading for? */
export function isBusy(data: CheckGroups | null): boolean {
  return !!data && data.groups.some(g => g.looking || g.catching_up || g.starting || g.resending || g.runs.some(r => r.finished_at === null));
}

/** The check shown unless the reader opens another: the newest finished one —
 *  or, before there is one, the one being made. */
export function defaultRun(runs: CheckGroupRun[]): CheckGroupRun | null {
  return runs.find(r => r.finished_at !== null) ?? runs[0] ?? null;
}

/** The checks by month, the newest first: up to a hundred are kept. */
export function byMonth(runs: CheckGroupRun[], locale: string): [string, CheckGroupRun[]][] {
  const out = new Map<string, CheckGroupRun[]>();
  for (const r of runs) {
    // Server times are UTC without saying so.
    const month = new Date(`${r.started_at.replace(/Z$/, "")}Z`).toLocaleString(locale, { month: "long", year: "numeric" });
    if (!out.has(month)) out.set(month, []);
    out.get(month)!.push(r);
  }
  return [...out];
}
