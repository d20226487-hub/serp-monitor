// The positions column ("SERP" / «Выдача») as separate pills: one per result the project
// holds on a page, in the order the page shows them.
//
// A domain with two results at #1 and #2 is two pills, "1 site" and "2 site",
// each linking to — and, on hover, naming — the page that ranks there (user,
// 2026-11-29: "Separate them altogether and when the user hovers show the
// actual page ranking"). Monopolisation already counts every slot; the column
// now shows every slot too.

import { PageRival, PositionHit } from "@/lib/api";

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

// The whole page (user, 2026-11-29: "display all the results as they are, not
// only the project domains. And for competitors … add brownish color with
// this emoji 💩"): our pills and the competitors' in one row, in page order.

export type PagePill =
  | ({ kind: "ours" } & ResultPill)
  | { kind: "rival"; position: number; domain: string; url: string | null };

/** How deep a row shows, as the reader picks it per engine (user,
 *  2026-11-29: "add the filter, top 3, top 10 … By default, top 10 is
 *  selected"). */
export const TOP_CHOICES = [3, 10] as const;
export type Top = (typeof TOP_CHOICES)[number];

/** Every result of a row in page order, split at the depth chosen: the top
 *  `top` shown, the rest folded behind a button — on a 100-deep page a row of
 *  a hundred pills would bury the table. Ours below the cut fold too ("only
 *  the top 3 results per each query will be displayed"); the button counts
 *  them, so none goes missing without a word. */
export function pagePills(hits: PositionHit[], others: PageRival[] = [], top: number = 10): {
  all: PagePill[]; shown: PagePill[]; folded: PagePill[];
} {
  const all: PagePill[] = [
    ...resultPills(hits).map(p => ({ kind: "ours" as const, ...p })),
    ...others.map(o => ({ kind: "rival" as const, ...o })),
  ].sort((a, b) => a.position - b.position || (a.kind === "ours" ? -1 : 1));
  const deep = (p: PagePill) => p.position > top;
  return { all, shown: all.filter(p => !deep(p)), folded: all.filter(deep) };
}
