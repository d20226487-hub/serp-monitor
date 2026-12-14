/**
 * The AMP statistics (user, 2026-12-13): AMP domains followed until they are
 * blocked. The rules are the server's — backend/app/amp_stats.py; here is only
 * how they read.
 */
import type { AmpPeriod } from "./amp-period";

export type AmpStatStatus = "checking" | "paused" | "blocked" | "survived" | "dismissed";
export type AmpStatStage = "regular" | "recheck" | "confirm";
export type AmpStatAction = "continue" | "block" | "dismiss" | "restore";

export type AmpStatTrack = {
  id: number;
  geo: string;
  amp_domain: string;
  main_domain: string;
  /** Since when a rotator names it. */
  amp_since: string;
  amp_period: AmpPeriod | null;
  status: AmpStatStatus;
  stage: AmpStatStage;
  /** In how many periods it was checked. */
  periods: number;
  /** Owed a check now: being made, or waiting for the retry. */
  due: boolean;
  first_checked_at: string | null;
  last_checked_at: string | null;
  last_failed: number | null;
  last_total: number | null;
  series_start: string | null;
  blocked_at: string | null;
  blocked_by: "checks" | "user" | null;
  /** Blocked at its first check: since when, nobody knows. */
  at_first: boolean;
  /** From becoming AMP to the block. */
  hours: number | null;
  ended_at: string | null;
  missed_at: string | null;
  last_error: string | null;
};

export type AmpStatLine = {
  blocked: number;
  avg_hours: number | null;
  min_hours: number | null;
  max_hours: number | null;
  at_first: number;
  survived: number;
  checking: number;
};

export type AmpStatKept = {
  rows: {
    geo: string; amp_domain: string; domain: string;
    /** Days, "2026-12-13". */
    replaced: string; last_seen: string;
    days: number; still: boolean;
  }[];
  gone: number;
  left: number;
  still: number;
  avg_days: number | null;
  max_days: number | null;
  newest_upload: string | null;
};

type Base = {
  hours: number;
  periods_limit: number;
  connected: boolean;
  has_rotator: boolean;
  project_geos: string[];
  /** The GEOs its AMP domains are followed in. */
  geos: string[];
  next_run: string | null;
  next_retry: string | null;
  running: boolean;
};
export type AmpStatsOn = Base & {
  enabled: true;
  /** The GEOs to filter by: chosen now, or with statistics from before. */
  data_geos: string[];
  speed: AmpStatLine & { by_domain: (AmpStatLine & { domain: string })[] };
  kept: AmpStatKept;
  counts: Record<AmpStatStatus, number>;
  due: number;
  tracks: AmpStatTrack[];
};
export type AmpStats = AmpStatsOn | (Base & { enabled: false });

export type AmpStatEvent = {
  id: number;
  at: string;
  kind: AmpStatStage | "missed" | AmpStatAction;
  outcome: string | null;
  statuses: Record<string, string>;
  failed: number | null;
  total: number | null;
  error: string | null;
};
export type AmpStatHistory = {
  project: { id: number; name: string };
  enabled: boolean;
  hours: number;
  periods_limit: number;
  tracks: (AmpStatTrack & { events: AmpStatEvent[] })[];
};

export type AmpStatsSetting = {
  enabled: boolean;
  /** HH:MM, UTC. */
  time: string;
  hours: number;
  periods: number;
  hours_range: [number, number];
  periods_range: [number, number];
  next_run: string | null;
  connected: boolean;
  /** When the AMP Rotators are asked: HH:MM, UTC. */
  rotator_times: string[];
  /** `geos`: where its AMP domains are checked; none = it is left out. */
  projects: { id: number; name: string; geos: string[]; project_geos: string[]; has_rotator: boolean }[];
};

export type AmpStatAlerts = { open: number; projects: { id: number; name: string; paused: number; missed: number }[] };

/** A length of time in the unit it reads best in: hours under two days, then
 *  days with one decimal. */
export function inBestUnit(hours: number): { n: number; unit: "hours" | "days" } {
  if (hours < 48) return { n: Math.round(hours), unit: "hours" };
  return { n: Math.round(hours / 2.4) / 10, unit: "days" };
}

/** How many hours after a rotator is asked the next check comes — how old
 *  today's AMP domains are when first looked at. Checks every `hours` from
 *  `check`, both HH:MM on one clock; an interval of a day or more: that time
 *  of day. The longest wait, over several rotators. */
export function hoursUntilCheck(check: string, rotators: string[], hours: number): number | null {
  const minutes = (hhmm: string) => {
    const [h, m] = hhmm.split(":").map(Number);
    return h * 60 + m;
  };
  if (!/^\d\d:\d\d$/.test(check) || rotators.length === 0) return null;
  const every = Math.min(hours, 24) * 60;
  return Math.max(...rotators.map(r => {
    const wait = (((minutes(check) - minutes(r)) % every) + every) % every;
    return wait / 60;
  }));
}

/** Every operator named in a history, in order: its table's columns. */
export function operatorsOf(events: AmpStatEvent[]): string[] {
  return [...new Set(events.flatMap(e => Object.keys(e.statuses)))].sort((a, b) => a.localeCompare(b));
}
