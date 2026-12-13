/**
 * When a host was the AMP domain of its site, as the tables show it (user,
 * 2026-10-14: "give the date when the domain was AMP for the main domain
 * inside the overview, block, and position tables").
 *
 * The days are the ones the AMP Rotator NAMED it on — the rotator says which
 * host is current, never since when — so "since 13.10" means "named since
 * 13.10", and it may have been the AMP domain before.
 */
export type AmpPeriod = {
  /** The first time a rotator named it for its site. */
  from: string | null;
  /** The last time; null while the latest answer still names it. */
  to: string | null;
  /** "config": known from an uploaded AMP config, which listed it before the
   *  AMP domain then current — `to` is then only "before this day". */
  source?: string;
};

/** Server times are UTC without saying so; read as local they are hours off. */
export function ampDay(iso: string): string {
  const at = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`);
  return at.toLocaleDateString(undefined, { day: "2-digit", month: "2-digit" });
}

/** "since 13.10" while it still is; "12.10–13.10" once the rotator has moved
 *  on; "13.10" for a single day; "before 13.10" for one known from an AMP
 *  config. null when nothing is known. */
export function ampPeriodText(
  period: AmpPeriod | null | undefined,
  since: (day: string) => string,
  before: (day: string) => string = since,
): string | null {
  if (!period?.from) return null;
  if (period.source === "config") return before(ampDay(period.to ?? period.from));
  const from = ampDay(period.from);
  if (period.to === null) return since(from);
  const to = ampDay(period.to);
  return from === to ? from : `${from}–${to}`;
}

/** The reader's calendar day of a server time, as a comparable number. */
function localDay(iso: string): number {
  const at = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`);
  return at.getFullYear() * 10_000 + (at.getMonth() + 1) * 100 + at.getDate();
}

/** Whether, on the day of a check, the host was no longer its site's AMP
 *  domain — the SERP still shows one the rotator had moved on from (user,
 *  2026-11-29: "If the AMP is older than the latest check, can you color the
 *  date with orange?"). Days are the reader's, as ampDay prints them.
 *
 *  Named last on an earlier day than the check: older. Known from an AMP
 *  config as in use "before" a day: older from that day on. Still named
 *  (`to` null), or named on the day of the check itself: not older. */
export function ampOlderThanCheck(period: AmpPeriod | null | undefined, checkedAt: string | null | undefined): boolean {
  if (!period?.from || !checkedAt) return false;
  const checked = localDay(checkedAt);
  if (period.source === "config") return checked >= localDay(period.to ?? period.from);
  return period.to !== null && localDay(period.to) < checked;
}

/** Whether the host is not TODAY's AMP domain (user, 2026-12-13: "make the date
 *  orange for such domains"): the rotator has moved on from it, or still names
 *  it but has not switched the site today — the same rule, and the same
 *  orange, as "Active since" on the "AMP domains today" card. */
export function ampNotTodays(period: AmpPeriod | null | undefined, now: Date = new Date()): boolean {
  if (!period?.from) return false;
  return period.to !== null || localDay(period.from) !== localDay(now.toISOString());
}

/** Whether the host was not that day's AMP domain on the day of a check: it
 *  became its site's on an earlier day — whether the rotator had moved on
 *  (ampOlderThanCheck) or had not switched the site (user, 2026-11-30: "the
 *  not today's AMP dates colored in orange", as on the "AMP domains today"
 *  card). One from a config is only known to be from before a day. */
export function ampNotThatDays(period: AmpPeriod | null | undefined, checkedAt: string | null | undefined): boolean {
  if (!period?.from || !checkedAt) return false;
  if (period.source === "config") return ampOlderThanCheck(period, checkedAt);
  return localDay(period.from) < localDay(checkedAt);
}
