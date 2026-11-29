// The "Our positions" column as separate pills: one per result the project
// holds on a page, in the order the page shows them.
//
// A domain with two results at #1 and #2 is two pills, "1 site" and "2 site",
// each linking to — and, on hover, naming — the page that ranks there (user,
// 2026-11-29: "Separate them altogether and when the user hovers show the
// actual page ranking"). Monopolisation already counts every slot; the column
// now shows every slot too.

import { PositionHit } from "@/lib/api";

export type ResultPill = {
  hit: PositionHit;
  position: number;
  /** The page that ranks at this position. */
  url: string | null;
  /** The domain's best result — the one its headline fields (the displayed
   *  host, the substitution flag) were measured from, so the markers that
   *  describe them belong on this pill and not on the others. */
  best: boolean;
};

export function resultPills(hits: PositionHit[]): ResultPill[] {
  const out: ResultPill[] = [];
  for (const hit of hits) {
    // `slots` carries each result's own URL. Without it (an older server),
    // the best result's URL is the only one known.
    const slots: [number, string | null][] = hit.slots?.length
      ? hit.slots
      : (hit.positions?.length ? hit.positions : [hit.position])
          .map(p => [p, p === hit.position ? hit.url : null] as [number, string | null]);
    for (const [position, url] of slots) {
      out.push({ hit, position, url, best: position === hit.position });
    }
  }
  return out.sort((a, b) => a.position - b.position || a.hit.domain.localeCompare(b.hit.domain));
}
