// The Errors page's list (backend/app/routers/errors.py): which groups are
// shown, and how one reads as text — copied, or in the CSV.

export const ERROR_SOURCES = ["run", "send", "amp", "server"] as const;
export type ErrorSource = (typeof ERROR_SOURCES)[number];

export type ErrorGroup = {
  /** Identifies the kind of error; what marking it as dealt with goes by. */
  key: string;
  source: ErrorSource;
  level: "error" | "warning";
  /** The latest occurrence's. */
  message: string;
  count: number;
  first_at: string;
  last_at: string;
  /** Marked as dealt with, and not happened since. */
  dismissed_at: string | null;
  project_id?: number | null;
  project?: string | null;
  job_id?: number;
  job?: string;
  run_id?: number;
  status?: string;
  provider?: string | null;
  status_code?: number | null;
  geos?: string[];
  rotator?: string;
  logger?: string;
  request?: boolean;
};

export type ErrorDetail = {
  message: string;
  traceback: string;
  recent: { at: string; message?: string; context?: Record<string, string> }[];
};

export const ERROR_STATUSES = ["open", "dismissed", "all"] as const;
export type ErrorStatus = (typeof ERROR_STATUSES)[number];

/** Days back, as far as errors are kept: the last one is all there is. */
export function periods(kept: number): number[] {
  return [...[1, 7, 15, 30].filter(d => d < kept), kept];
}

export type ErrorFilter = { status: ErrorStatus; warnings: boolean; source: ErrorSource | "all"; query: string };

export function matches(g: ErrorGroup, f: ErrorFilter): boolean {
  if (f.source !== "all" && g.source !== f.source) return false;
  return matchesButSource(g, f);
}

/** What the counts on the source chips are of: everything the other filters
 *  leave, whichever source is picked. */
export function matchesButSource(g: ErrorGroup, f: ErrorFilter): boolean {
  if (!f.warnings && g.level === "warning") return false;
  if (f.status === "open" && g.dismissed_at) return false;
  if (f.status === "dismissed" && !g.dismissed_at) return false;
  const q = f.query.trim().toLowerCase();
  if (!q) return true;
  return [g.message, g.project, g.job, g.rotator, g.logger, g.provider, g.geos?.join(" "), g.status_code]
    .some(v => v !== null && v !== undefined && String(v).toLowerCase().includes(q));
}

/** Where an error is from, for a line of text: "Acme · nightly · run 12". */
export function where(g: ErrorGroup, words: { run: (id: number) => string }): string[] {
  return [
    g.project, g.job, g.run_id !== undefined ? words.run(g.run_id) : null, g.rotator,
    g.geos?.length ? g.geos.join(", ") : null, g.logger && g.logger !== "request" ? g.logger : null,
  ].filter((v): v is string => !!v);
}

/** One error as text, to paste somewhere: what it is, how often, and where. */
export function asText(
  g: ErrorGroup, head: string, places: string[], when: (iso: string) => string, detail?: ErrorDetail | null,
): string {
  const lines = [
    `[${g.source}] ${head}`,
    `×${g.count} · ${when(g.first_at)} – ${when(g.last_at)}${places.length ? ` · ${places.join(" · ")}` : ""}`,
  ];
  if (g.message && g.message !== head) lines.push("", g.message);
  if (detail?.traceback) lines.push("", detail.traceback.trimEnd());
  return lines.join("\n");
}

/** For the CSV. A spreadsheet runs a cell that starts like a formula, and the
 *  text of an error is whatever some server answered. */
export function plainCell(v: string): string {
  return /^[=+\-@\t\r]/.test(v) ? `'${v}` : v;
}
