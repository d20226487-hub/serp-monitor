// Is a project's AMP domain today's — and if not, why not?
//
// The rotators switch every site to a new AMP domain once a day, so an AMP
// domain the card shows as "active since" an earlier day is a warning. But the
// cause decides what to do about it, and there are three:
//
//   failed     — today's request to the rotator failed: we do not know today's
//                answer. Fix the connection, or wait for the next request.
//   not_today  — no request has been made today yet (the request time has not
//                come, or the server was down at it): the rows are the last
//                answer, from an earlier day.
//   today      — the rotator answered today. A row still dated earlier is the
//                rotator naming the SAME AMP domain as before: it did not
//                switch that site today. That is the one about the rotator.
//
// Dates are compared in the reader's own day, the same clock the card prints
// them in.

import { AmpCheck, AmpEndpoint, ProjectAmpChecks, ProjectAmpDomains } from "@/lib/api";

export type EndpointState = "never" | "failed" | "not_today" | "today";

/** Server timestamps are naive UTC unless they say otherwise. */
function serverTime(iso: string | null | undefined): Date | null {
  if (!iso) return null;
  return new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`);
}

function sameLocalDay(a: Date, b: Date): boolean {
  return a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();
}

/** Whether a server timestamp falls on the reader's today. */
export function isToday(iso: string | null | undefined, now: Date = new Date()): boolean {
  const d = serverTime(iso);
  return !!d && sameLocalDay(d, now);
}

export function endpointState(e: AmpEndpoint, now: Date = new Date()): EndpointState {
  if (!e.fetched_at) return "never";
  // The latest attempt failed, whenever it was: what the card shows is an
  // older answer, and the failure is what to say first.
  if (e.ok === false) return "failed";
  return isToday(e.fetched_at, now) ? "today" : "not_today";
}

type Row = ProjectAmpDomains["rows"][number];

/** Rows of endpoints that answered today whose AMP domain is still not
 *  today's — the rotator did not switch them. Rows of endpoints that failed or
 *  were not asked today are left out: their dates are old for that reason. */
export function notSwitched(data: ProjectAmpDomains, now: Date = new Date()): Row[] {
  const answeredToday = new Set(
    data.endpoints.filter(e => endpointState(e, now) === "today").map(e => e.id),
  );
  return data.rows.filter(r => answeredToday.has(r.endpoint_id) && !isToday(r.since, now));
}

// How today's AMP domains did at the Proxy Checker (user, 2026-12-15: "show
// which AMP domains is blocked inside the Today's AMP section").

/** One AMP domain's answer in each country sends go to, in their order;
 *  null = not checked there in the period. */
/** One line per country, and in it one answer per user agent it was opened
 *  with — Google's first; none yet: `checks` empty. */
export function ampCells(checks: ProjectAmpChecks, amp: string): { geo: string; checks: { ua: string; check: AmpCheck }[] }[] {
  const mine = checks.checks[amp] ?? {};
  return checks.geos.map(geo => ({
    geo,
    checks: Object.entries(mine[geo] ?? {})
      .sort(([a], [b]) => (a === "google" ? -1 : b === "google" ? 1 : a.localeCompare(b)))
      .map(([ua, check]) => ({ ua, check })),
  }));
}

/** How many of the AMP domains some proxy did not pass in some country, and
 *  how many were checked at all. */
export function ampCheckCounts(checks: ProjectAmpChecks, amps: string[]): { notPass: number; checked: number } {
  const unique = [...new Set(amps)];
  const answers = unique.map(a => Object.values(checks.checks[a] ?? {}).flatMap(byUa => Object.values(byUa)));
  return {
    notPass: answers.filter(list => list.some(c => c.kind === "not_pass")).length,
    checked: answers.filter(list => list.length > 0).length,
  };
}
