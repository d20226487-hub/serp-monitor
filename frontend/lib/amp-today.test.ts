import { describe, expect, it } from "vitest";
import { AmpEndpoint, ProjectAmpDomains } from "@/lib/api";
import { ampCells, ampCheckCounts, endpointState, isToday, notSwitched } from "@/lib/amp-today";

// Noon local time, so a few hours either way stay on the same local day
// whatever time zone the tests run in.
const NOW = new Date(2026, 10, 29, 12, 0, 0);
const iso = (d: Date) => d.toISOString().replace("Z", ""); // naive UTC, as the server sends
const today = iso(new Date(2026, 10, 29, 9, 0, 0));
const yesterday = iso(new Date(2026, 10, 28, 9, 0, 0));

function endpoint(over: Partial<AmpEndpoint> = {}): AmpEndpoint {
  return {
    id: 1, project_id: 1, project_name: "P", url: "https://rotator.example/api/", time: "02:00",
    next_run: null, fetched_at: today, ok: true, status_code: 200, error: null, sent: 3,
    amp_count: 3, config: null, ...over,
  };
}

function row(domain: string, since: string, endpoint_id = 1) {
  return { domain, amp_domain: `amp-${domain}`, since, fetched_at: today, endpoint_id, rotator: null };
}

describe("isToday", () => {
  it("reads naive server timestamps as UTC, in the reader's day", () => {
    expect(isToday(today, NOW)).toBe(true);
    expect(isToday(yesterday, NOW)).toBe(false);
    expect(isToday(null, NOW)).toBe(false);
  });
});

describe("endpointState", () => {
  it("tells the four cases apart", () => {
    expect(endpointState(endpoint({ fetched_at: null, ok: null }), NOW)).toBe("never");
    expect(endpointState(endpoint({ ok: false, error: "ConnectError" }), NOW)).toBe("failed");
    expect(endpointState(endpoint({ fetched_at: yesterday }), NOW)).toBe("not_today");
    expect(endpointState(endpoint(), NOW)).toBe("today");
  });

  it("a failure reads as a failure even when it was yesterday", () => {
    expect(endpointState(endpoint({ fetched_at: yesterday, ok: false }), NOW)).toBe("failed");
  });
});

describe("notSwitched", () => {
  it("blames the rotator only for rows of an endpoint that answered today", () => {
    const data: ProjectAmpDomains = {
      endpoints: [endpoint({ id: 1 }), endpoint({ id: 2, ok: false }), endpoint({ id: 3, fetched_at: yesterday })],
      rows: [
        row("fresh.example", today, 1),
        row("same-as-before.example", yesterday, 1),
        row("from-a-failed-rotator.example", yesterday, 2),
        row("not-asked-today.example", yesterday, 3),
      ],
    };
    expect(notSwitched(data, NOW).map(r => r.domain)).toEqual(["same-as-before.example"]);
  });
});

describe("today's AMP domains at the Proxy Checker", () => {
  const at = "2026-12-15T04:00:00";
  const pass = { kind: "pass" as const, failing: [], proxies: 3, checked_at: at };
  const checks = {
    geos: ["KG", "KZ"],
    checks: {
      "amp-one.example": {
        KG: { google: { kind: "not_pass" as const, failing: ["KG - Provider A"], proxies: 3, checked_at: at } },
        KZ: { yandex: { ...pass, kind: "not_pass" as const }, google: pass },
      },
      "amp-two.example": { KZ: { google: pass } },
    },
  };

  it("gives every country, an unchecked one with no answers", () => {
    expect(ampCells(checks, "amp-two.example").map(c => [c.geo, c.checks.map(x => x.check.kind)]))
      .toEqual([["KG", []], ["KZ", ["pass"]]]);
    expect(ampCells(checks, "amp-three.example").every(c => c.checks.length === 0)).toBe(true);
  });

  it("gives one answer per user agent, Google's first", () => {
    expect(ampCells(checks, "amp-one.example")[1].checks.map(x => [x.ua, x.check.kind]))
      .toEqual([["google", "pass"], ["yandex", "not_pass"]]);
  });

  it("counts a domain once, however many sites, countries or user agents", () => {
    expect(ampCheckCounts(checks, ["amp-one.example", "amp-one.example", "amp-two.example", "amp-three.example"]))
      .toEqual({ notPass: 1, checked: 2 });
  });
});
