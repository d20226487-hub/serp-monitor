// The Overview's "not passing" main domains, split by search engine (user,
// 2026-11-29: "For the main domains I want to add a subgroup: Yandex vs Google
// because each is handled differently").
//
// A row is one (country, domain): a proxy check is about reaching a domain
// from a country, whichever engine showed it. So a domain both engines show is
// listed under each, with the place it holds in THAT engine — the reader
// handling Yandex needs its Yandex position, not a better one in Google. A
// domain no SERP on record shows (checked from the Blocks tab without a SERP,
// or shown by a SERP older than the lookup) is listed apart: it belongs to
// neither.

import { BlockRow, EngineCheck } from "@/lib/api";

/** Always shown, in this order, even when empty: "none in Yandex" is an answer. */
export const MAIN_ENGINES = ["google", "yandex"] as const;

export type EngineGroup = { engine: string; rows: BlockRow[] };

function notPassing(r: BlockRow): number {
  return Object.values(r.proxies ?? {}).filter(s => s.trim().toUpperCase() !== "PASS").length;
}

/** As the server orders a list (blocks.ordered): the more proxies not passing
 *  the higher, then by the position — here, the position in this engine. */
function byTrouble(a: BlockRow, b: BlockRow): number {
  return notPassing(b) - notPassing(a)
    || (a.best_position ?? 10_000) - (b.best_position ?? 10_000)
    || a.geo.localeCompare(b.geo) || a.domain.localeCompare(b.domain);
}

/** The row as one engine sees it: that engine's standing in place of the
 *  overall best. The other engines stay in `by_engine` for an "also" note. */
export function inEngine(r: BlockRow, engine: string): BlockRow {
  const s = r.by_engine?.[engine];
  return {
    ...r,
    engines: [engine],
    best_engine: engine,
    ...(s && { keywords: s.keywords, best_position: s.best_position, best_keyword: s.best_keyword, last_seen: s.last_seen }),
  };
}

/** {groups, nowhere}: one group per engine — Google and Yandex always, any
 *  other engine a SERP showed after them — and the rows no SERP shows. */
export function byEngine(rows: BlockRow[]): { groups: EngineGroup[]; nowhere: BlockRow[] } {
  const groups = new Map<string, BlockRow[]>(MAIN_ENGINES.map(e => [e, []]));
  const nowhere: BlockRow[] = [];
  for (const r of rows) {
    if (!r.engines?.length) {
      nowhere.push(r);
      continue;
    }
    for (const e of r.engines) {
      if (!groups.has(e)) groups.set(e, []);
      groups.get(e)!.push(inEngine(r, e));
    }
  }
  return {
    groups: [...groups].map(([engine, list]) => ({ engine, rows: list.sort(byTrouble) })),
    nowhere,
  };
}

/** Why an engine's list of blocked domains is empty (user, 2026-12-13: with
 *  nothing blocked, "none in this engine's SERPs" read as if its SERPs had
 *  never been loaded):
 *
 *   notRead     — no SERP of it was read around the period;
 *   noneOfOurs  — its SERPs were, and show none of the project's domains;
 *   notChecked  — they show some, and no proxy reported on any in the period;
 *   allPass     — the ones checked all pass. */
export type EmptyEngine = "notRead" | "noneOfOurs" | "notChecked" | "allPass";
export function whyEmpty(e: EngineCheck | undefined): EmptyEngine {
  if (!e?.read) return "notRead";
  if (e.in_serps === 0) return "noneOfOurs";
  return e.checked === 0 ? "notChecked" : "allPass";
}

/** Where else a row's domain stands, for the note under its position:
 *  [["yandex", 2]] on the Google row of a domain Yandex shows at #2. */
export function elsewhere(r: BlockRow, engine: string): [string, number][] {
  return Object.entries(r.by_engine ?? {})
    .filter(([e, s]) => e !== engine && s.best_position !== null)
    .map(([e, s]) => [e, s.best_position as number]);
}

/** Rows by country, one table each (user, 2026-11-29: "Search Engine + GEO
 *  tables … for better readability"): countries alphabetically, as the
 *  Blocks tab orders them, each keeping the rows' order. */
export function byGeo<R extends { geo: string }>(rows: R[]): [string, R[]][] {
  const out = new Map<string, R[]>();
  for (const r of rows) {
    if (!out.has(r.geo)) out.set(r.geo, []);
    out.get(r.geo)!.push(r);
  }
  return [...out].sort(([a], [b]) => a.localeCompare(b));
}
