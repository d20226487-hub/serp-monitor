import { describe, expect, it } from "vitest";
import { CheckGroupResult, CheckGroupRun, byMonth, changedAmps, defaultRun, domainStatuses, markPasted, nextCheck, pastedDomains, problemFacts, requestsPerCheck, toLocalInput } from "./check-groups";
import { checkedCount } from "./check-groups";

const run = (id: number, finished: string | null): CheckGroupRun =>
  ({ id, started_at: "2026-12-13T09:00:00", finished_at: finished, requests: 1, done: 0, failed: 0, stopped: null, error: null, blocked: null, blocked_money: null, unanswered: null, retry_at: null, retried: false, money_only: false, group_size: null });

describe("scheduled checks", () => {
  it("counts the most a check can send: an AMP domain with each, each GEO apart", () => {
    expect(requestsPerCheck(1, 1, 3)).toBe(1);
    expect(requestsPerCheck(10, 2, 3)).toBe(14);
    expect(requestsPerCheck(0, 2, 3)).toBe(0);
  });

  it("finds the next check, the first one included", () => {
    const first = new Date("2026-12-01T09:00:00Z");
    expect(nextCheck(first, 24, new Date("2026-11-30T09:00:00Z"))).toEqual(first);
    expect(nextCheck(first, 24, first)).toEqual(new Date("2026-12-02T09:00:00Z"));
    expect(nextCheck(first, 168, new Date("2026-12-13T10:00:00Z"))).toEqual(new Date("2026-12-15T09:00:00Z"));
  });

  it("reads a paste as bare domains and names what it refused", () => {
    expect(pastedDomains("https://www.Site.example/x, site.example other.example nonsense")).toEqual({
      domains: ["site.example", "other.example"], rejected: ["nonsense"],
    });
  });

  it("saves of the typed AMP domains what changed, and names what is none", () => {
    const d = (domain: string, manual: string | null = null) => ({ domain, money: false, manual, amp: null });
    const domains = [d("a.example"), d("b.example", "amp-b.example"), d("c.example", "amp-c.example"), d("d.example")];
    expect(changedAmps(domains, {
      "a.example": " https://www.amp-a.example/x ", "b.example": "", "c.example": "https://amp-c.example/", "gone.example": "amp.example",
    })).toEqual({ amps: { "a.example": "amp-a.example", "b.example": null }, wrong: [] });
    expect(changedAmps(domains, { "a.example": "nonsense", "d.example": "d.example" }).wrong).toEqual(["a.example", "d.example"]);
    expect(changedAmps(domains, { "a.example": "", "b.example": "amp-b.example" })).toEqual({ amps: {}, wrong: [] });
  });

  it("marks money domains by a pasted list and names those the group lacks", () => {
    expect(markPasted(["a.example", "b.example", "c.example"], "https://www.A.example/promo\nc.example, d.example\na.example"))
      .toEqual({ found: ["a.example", "c.example"], unknown: ["d.example"] });
    expect(markPasted(["a.example"], "")).toEqual({ found: [], unknown: [] });
  });

  it("says of each domain where it failed, passed or got no answer, with the AMP domain it had then", () => {
    const r = {
      geos: ["KZ", "KG"],
      domains: [{ domain: "a.example", amps: ["amp-a.example"] }, { domain: "b.example", amps: [] }, { domain: "c.example", amps: [] }],
      verdicts: { KZ: { "a.example": true, "amp-a.example": false, "b.example": true, "c.example": true }, KG: { "a.example": true, "c.example": true } },
    } as unknown as CheckGroupResult;
    const s = domainStatuses(r);
    expect(s.get("a.example")).toEqual({
      main: { failed: [], silent: [], passed: ["KZ", "KG"] },
      amps: [{ host: "amp-a.example", verdict: { failed: ["KZ"], silent: ["KG"], passed: [] } }],
      worst: "failed",
    });
    expect([s.get("b.example")?.worst, s.get("c.example")?.worst, s.get("new.example")]).toEqual(["silent", "passed", undefined]);
  });

  it("writes a moment for the date field in the reader's clock", () => {
    expect(toLocalInput(new Date(2026, 0, 5, 7, 3))).toBe("2026-01-05T07:03");
  });

  it("tells the developer what came back, or why nothing did", () => {
    expect(problemFacts({ kind: "http", status: 403, reason: "Forbidden", server: "cloudflare", ray: "abc", bytes: 0, seconds: 0.4 }))
      .toEqual({ answer: "HTTP 403 Forbidden", served: "Server: cloudflare · CF-Ray: abc · 0 B · 0.4 s" });
    expect(problemFacts({ kind: "timeout", detail: "ReadTimeout: slow" })).toEqual({ answer: "ReadTimeout: slow", served: "" });
  });

  it("lists the checks by month, in their order", () => {
    const at = (id: number, started_at: string) => ({ ...run(id, started_at), started_at });
    const months = byMonth([at(3, "2026-12-13T09:00:00"), at(2, "2026-12-06T09:00:00"), at(1, "2026-11-15T09:00:00")], "en-US");
    expect(months.map(([month, runs]) => [month, runs.map(r => r.id)])).toEqual([["December 2026", [3, 2]], ["November 2026", [1]]]);
  });

  it("shows the newest finished check, not the one being made", () => {
    expect(defaultRun([run(3, null), run(2, "2026-12-12T09:01:00")])?.id).toBe(2);
    expect(defaultRun([run(3, null)])?.id).toBe(3);
    expect(defaultRun([])).toBeNull();
  });
});

describe("checkedCount", () => {
  const ds = [{ money: true }, { money: false }, { money: false }];
  it("only the money ones when asked and there are any", () => {
    expect(checkedCount(ds, true)).toBe(1);
    expect(checkedCount(ds, false)).toBe(3);
    expect(checkedCount(ds.map(() => ({ money: false })), true)).toBe(3);
  });
});
