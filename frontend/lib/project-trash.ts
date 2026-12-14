// Deleting a project (user, 2026-11-30): its name typed to confirm, and the
// days it has left in the trash. The server checks the name too (trash.py,
// same_name) — this only decides when the button can be pressed.

/** Case and spacing do not count: the point is that the right project was read
 *  and named, not how well it was typed. */
export function sameName(typed: string, name: string): boolean {
  const plain = (s: string) => s.normalize("NFC").split(/\s+/).filter(Boolean).join(" ").toLowerCase();
  return plain(typed) !== "" && plain(typed) === plain(name);
}

/** Whole days until `expires` (a server time), counted up: on the last day it
 *  is 1, and 0 once it is over. */
export function daysLeft(expires: string, now: Date = new Date()): number {
  const at = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(expires) ? expires : `${expires}Z`);
  return Math.max(0, Math.ceil((at.getTime() - now.getTime()) / 86_400_000));
}

/** What deleting a project concerns, as the server counts it. */
export type ProjectContents = {
  jobs: number;
  runs: number;
  results: number;
  scheduled_jobs: string[];
  sends_on_schedule: boolean;
  amp_endpoints: number;
  domains: number;
  geos: number;
  clusters: number;
  notes: boolean;
  amp_history: number;
  amp_stats: number;
  check_groups: number;
  answers: number;
  sends: number;
};

/** The server's message out of a failed request ("409: {"detail":"…"}"). */
export function serverMessage(e: unknown): string {
  const text = e instanceof Error ? e.message : String(e);
  const body = text.match(/^\d{3}: ([\s\S]*)$/)?.[1];
  if (!body) return text;
  try {
    const detail = JSON.parse(body)?.detail;
    return typeof detail === "string" ? detail : text;
  } catch {
    return text;
  }
}

/** The server's answer about a project that is in the trash (live_projects.py). */
export function saysInTrash(message: string): boolean {
  return message.startsWith("This project is in the trash");
}
