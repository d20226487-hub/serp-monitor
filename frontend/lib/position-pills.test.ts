import { describe, expect, it } from "vitest";
import { PositionHit } from "@/lib/api";
import { pagePills, resultPills } from "@/lib/position-pills";

function hit(domain: string, slots: [number, string | null][], over: Partial<PositionHit> = {}): PositionHit {
  const positions = slots.map(([p]) => p).sort((a, b) => a - b);
  const best = slots.find(([p]) => p === positions[0])!;
  return {
    domain, amp_of: null, amp_period: null, position: positions[0], positions, share: 0,
    slots, url: best[1], linked_host: domain, shown_host: domain, substituted: false,
    unresolved: false, ...over,
  } as PositionHit;
}

describe("resultPills", () => {
  it("gives a domain at #1 and #2 two pills, each with its own page", () => {
    const pills = resultPills([
      hit("site-one.example", [[1, "https://site-one.example/"], [2, "https://site-one.example/bonus/"]]),
    ]);
    expect(pills.map(p => [p.position, p.url, p.best])).toEqual([
      [1, "https://site-one.example/", true],
      [2, "https://site-one.example/bonus/", false],
    ]);
  });

  it("orders every pill as the page does, across domains", () => {
    const pills = resultPills([
      hit("a.example", [[1, "https://a.example/"], [3, "https://a.example/x"]]),
      hit("b.example", [[2, "https://b.example/"]]),
    ]);
    expect(pills.map(p => `${p.position} ${p.hit.domain}`)).toEqual(["1 a.example", "2 b.example", "3 a.example"]);
  });

  it("without per-result URLs (an older server) still shows every position", () => {
    const h = hit("a.example", [[1, "https://a.example/"], [4, "https://a.example/y"]]);
    delete h.slots;
    expect(resultPills([h]).map(p => [p.position, p.url])).toEqual([[1, "https://a.example/"], [4, null]]);
  });
});

describe("pagePills", () => {
  const ours = (domain: string, position: number) =>
    ({ domain, position, positions: [position], url: null, slots: [[position, `https://${domain}/p${position}`]] }) as never;
  const rival = (domain: string, position: number) => ({ domain, position, url: `https://${domain}/` });

  it("is the whole page in its own order, ours and competitors together", () => {
    const { shown, folded } = pagePills([ours("site.example", 3)], [rival("a.example", 1), rival("b.example", 2)]);
    expect(shown.map(p => [p.kind, p.position])).toEqual([["rival", 1], ["rival", 2], ["ours", 3]]);
    expect(folded).toEqual([]);
  });

  it("shows the top 10 by default and folds the rest, ours included", () => {
    const others = Array.from({ length: 30 }, (_, i) => rival(`r${i + 1}.example`, i + 1)).filter(r => r.position !== 24);
    const { shown, folded } = pagePills([ours("site.example", 24)], others);
    expect(shown.map(p => p.position)).toEqual([1, 2, 3, 4, 5, 6, 7, 8, 9, 10]);
    expect(folded.length).toBe(20);
    expect(folded.filter(p => p.kind === "ours").map(p => p.position)).toEqual([24]);
  });

  it("with top 3, shows only the first three results", () => {
    const others = [rival("a.example", 1), rival("b.example", 3), rival("c.example", 4)];
    const { shown, folded } = pagePills([ours("site.example", 2), ours("site.example", 5)], others, 3);
    expect(shown.map(p => [p.kind, p.position])).toEqual([["rival", 1], ["ours", 2], ["rival", 3]]);
    expect(folded.map(p => [p.kind, p.position])).toEqual([["rival", 4], ["ours", 5]]);
  });

  it("with no competitors given, is just ours", () => {
    expect(pagePills([ours("site.example", 2)]).shown.map(p => p.kind)).toEqual(["ours"]);
  });
});
