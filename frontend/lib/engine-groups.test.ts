import { describe, expect, it } from "vitest";
import { BlockRow } from "@/lib/api";
import { byEngine, byGeo, elsewhere, whyEmpty } from "@/lib/engine-groups";

const standing = (best_position: number, best_keyword = "kw", keywords = 1) =>
  ({ keywords, best_position, best_keyword, last_seen: "2026-11-29T05:00:00" });

function row(domain: string, by: Record<string, ReturnType<typeof standing>>, failing = 1): BlockRow {
  const engines = Object.keys(by).sort();
  const best = Object.entries(by).sort((a, b) => a[1].best_position - b[1].best_position)[0];
  const proxies: Record<string, string> = { "KZ - A": "PASS", "KZ - B": "PASS", "KZ - C": "PASS" };
  Object.keys(proxies).slice(0, failing).forEach(k => { proxies[k] = "FAIL"; });
  return {
    geo: "KZ", domain, ua: "google", kind: "not_pass", proxies, checked_at: "2026-11-29T06:00:00",
    keywords: best ? best[1].keywords : (null as unknown as number), engines,
    best_position: best ? best[1].best_position : null, best_keyword: best ? best[1].best_keyword : null,
    best_engine: best ? best[0] : null, last_seen: null, by_engine: by,
  };
}

describe("byEngine", () => {
  it("always has a Google and a Yandex group, in that order", () => {
    const { groups, nowhere } = byEngine([]);
    expect(groups.map(g => [g.engine, g.rows.length])).toEqual([["google", 0], ["yandex", 0]]);
    expect(nowhere).toEqual([]);
  });

  it("lists a domain both engines show under each, with its place in that engine", () => {
    const both = row("both.example", { google: standing(9, "g kw"), yandex: standing(2, "y kw") });
    const { groups } = byEngine([both]);
    const [google, yandex] = groups.map(g => g.rows);
    expect([google[0].best_position, google[0].best_keyword, google[0].engines]).toEqual([9, "g kw", ["google"]]);
    expect([yandex[0].best_position, yandex[0].best_keyword, yandex[0].engines]).toEqual([2, "y kw", ["yandex"]]);
    expect(elsewhere(google[0], "google")).toEqual([["yandex", 2]]);
    expect(elsewhere(yandex[0], "yandex")).toEqual([["google", 9]]);
  });

  it("keeps a domain no SERP shows apart, in neither engine", () => {
    const direct = row("direct.example", {});
    const { groups, nowhere } = byEngine([direct]);
    expect(groups.every(g => g.rows.length === 0)).toBe(true);
    expect(nowhere.map(r => r.domain)).toEqual(["direct.example"]);
  });

  it("orders each group by its own positions, the most proxies failing first", () => {
    const rows = [
      row("a.example", { google: standing(1), yandex: standing(8) }),
      row("b.example", { google: standing(5), yandex: standing(3) }),
      row("c.example", { yandex: standing(6) }, 3),
    ];
    const [google, yandex] = byEngine(rows).groups.map(g => g.rows.map(r => r.domain));
    expect(google).toEqual(["a.example", "b.example"]);
    expect(yandex).toEqual(["c.example", "b.example", "a.example"]);
  });
});

describe("byGeo", () => {
  it("one group per country, alphabetically, rows in their order", () => {
    const rows = [
      { ...row("a.example", { google: standing(1) }), geo: "KZ" },
      { ...row("b.example", { google: standing(2) }), geo: "KG" },
      { ...row("c.example", { google: standing(3) }), geo: "KZ" },
    ];
    expect(byGeo(rows).map(([geo, list]) => [geo, list.map(r => r.domain)])).toEqual([
      ["KG", ["b.example"]],
      ["KZ", ["a.example", "c.example"]],
    ]);
    expect(byGeo([])).toEqual([]);
  });
});

describe("whyEmpty", () => {
  it("tells SERPs never loaded from SERPs with nothing blocked in them", () => {
    expect(whyEmpty(undefined)).toBe("notRead");
    expect(whyEmpty({ read: false, in_serps: 0, checked: 0 })).toBe("notRead");
    expect(whyEmpty({ read: true, in_serps: 0, checked: 0 })).toBe("noneOfOurs");
    expect(whyEmpty({ read: true, in_serps: 4, checked: 0 })).toBe("notChecked");
    expect(whyEmpty({ read: true, in_serps: 4, checked: 3 })).toBe("allPass");
  });
});
