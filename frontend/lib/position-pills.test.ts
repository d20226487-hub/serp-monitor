import { describe, expect, it } from "vitest";
import { PositionHit } from "@/lib/api";
import { resultPills } from "@/lib/position-pills";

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
