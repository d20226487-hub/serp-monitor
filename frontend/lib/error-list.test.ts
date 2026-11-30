import { describe, expect, it } from "vitest";
import { asText, ErrorFilter, ErrorGroup, matches, matchesButSource, periods, plainCell, where } from "@/lib/error-list";

const group = (over: Partial<ErrorGroup> = {}): ErrorGroup => ({
  key: "run:1", source: "run", level: "error", message: "timeout", count: 5,
  first_at: "2026-11-28T06:00:00", last_at: "2026-11-30T06:00:00", dismissed_at: null, ...over,
});
const filter = (over: Partial<ErrorFilter> = {}): ErrorFilter =>
  ({ status: "open", warnings: false, source: "all", query: "", ...over });

describe("matches", () => {
  it("is open errors by default: no warnings, nothing dealt with", () => {
    expect(matches(group(), filter())).toBe(true);
    expect(matches(group({ level: "warning" }), filter())).toBe(false);
    expect(matches(group({ level: "warning" }), filter({ warnings: true }))).toBe(true);
    expect(matches(group({ dismissed_at: "2026-11-30T07:00:00" }), filter())).toBe(false);
  });

  it("by status", () => {
    const done = group({ dismissed_at: "2026-11-30T07:00:00" });
    expect([matches(done, filter({ status: "dismissed" })), matches(group(), filter({ status: "dismissed" }))]).toEqual([true, false]);
    expect([matches(done, filter({ status: "all" })), matches(group(), filter({ status: "all" }))]).toEqual([true, true]);
  });

  it("by source — and the chips' counts are of all sources", () => {
    expect(matches(group(), filter({ source: "send" }))).toBe(false);
    expect(matchesButSource(group(), filter({ source: "send" }))).toBe(true);
  });

  it("searches the text and where it happened", () => {
    const g = group({ project: "Acme", job: "Nightly", status_code: 403, geos: ["KZ"] });
    for (const q of ["TIMEOUT", "acm", "night", "403", "kz", " "]) expect(matches(g, filter({ query: q }))).toBe(true);
    expect(matches(g, filter({ query: "absent" }))).toBe(false);
    expect(matches(group(), filter({ query: "null" }))).toBe(false);
  });
});

describe("periods", () => {
  it("go as far back as errors are kept", () => {
    expect([7, 15, 30, 90].map(periods)).toEqual([[1, 7], [1, 7, 15], [1, 7, 15, 30], [1, 7, 15, 30, 90]]);
  });
});

describe("as text", () => {
  it("names where, how often and when, and the traceback", () => {
    const g = group({ project: "P", job: "J", run_id: 12 });
    const places = where(g, { run: id => `run ${id}` });
    expect(places).toEqual(["P", "J", "run 12"]);
    expect(asText(g, "timeout", places, iso => iso.slice(8, 10), { message: "", traceback: "Traceback …\n", recent: [] })).toBe(
      "[run] timeout\n×5 · 28 – 30 · P · J · run 12\n\nTraceback …");
  });

  it("says the message too when the headline is not it", () => {
    expect(asText(group({ source: "send", message: "<html>403" }), "Proxy Checker: HTTP 403", [], () => "x")).toContain("\n\n<html>403");
  });

  it("is never a formula in a spreadsheet", () => {
    expect(["=1+1", "+1", "-1", "@x", "ok", ""].map(plainCell)).toEqual(["'=1+1", "'+1", "'-1", "'@x", "ok", ""]);
  });
});
