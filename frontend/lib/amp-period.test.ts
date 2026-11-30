import { describe, expect, it } from "vitest";
import { ampDay, ampNotThatDays, ampOlderThanCheck, ampPeriodText } from "./amp-period";

const since = (day: string) => `since ${day}`;

describe("ampPeriodText", () => {
  it("says since when while the rotator still names it", () => {
    expect(ampPeriodText({ from: "2026-10-13T04:11:35", to: null }, since)).toBe(`since ${ampDay("2026-10-13T04:11:35")}`);
  });

  it("gives the days once the rotator has moved on", () => {
    const text = ampPeriodText({ from: "2026-10-12T02:00:05", to: "2026-10-13T02:00:05" }, since);
    expect(text).toBe(`${ampDay("2026-10-12T02:00:05")}–${ampDay("2026-10-13T02:00:05")}`);
  });

  it("gives one day once for a single day", () => {
    expect(ampPeriodText({ from: "2026-10-12T02:00:05", to: "2026-10-12T02:00:09" }, since)).toBe(
      ampDay("2026-10-12T02:00:05"),
    );
  });

  it("says before when for one known from an AMP config", () => {
    const before = (day: string) => `before ${day}`;
    const config = { from: "2026-10-13T02:00:00", to: "2026-10-13T02:00:00", source: "config" };
    expect(ampPeriodText(config, since, before)).toBe(`before ${ampDay("2026-10-13T02:00:00")}`);
  });

  it("says nothing when nothing is known", () => {
    expect(ampPeriodText(null, since)).toBeNull();
    expect(ampPeriodText(undefined, since)).toBeNull();
    expect(ampPeriodText({ from: null, to: null }, since)).toBeNull();
  });

  it("reads a server time as UTC", () => {
    // Stored naive UTC: the same moment with and without the Z.
    expect(ampDay("2026-10-13T23:30:00")).toBe(ampDay("2026-10-13T23:30:00Z"));
  });
});

describe("ampOlderThanCheck", () => {
  // Noon UTC, so the reader's day is the same calendar day in any time zone
  // from UTC-11 to UTC+11.
  const day = (d: number) => `2026-10-${String(d).padStart(2, "0")}T12:00:00`;

  it("is older when the rotator last named it on a day before the check", () => {
    expect(ampOlderThanCheck({ from: day(10), to: day(12) }, day(16))).toBe(true);
  });

  it("is not older on the last day it was named, nor while it still is", () => {
    expect(ampOlderThanCheck({ from: day(14), to: day(14) }, day(14))).toBe(false);
    expect(ampOlderThanCheck({ from: day(10), to: null }, day(16))).toBe(false);
  });

  it("from an AMP config — in use before a day — is older from that day on", () => {
    expect(ampOlderThanCheck({ from: day(12), to: day(12), source: "config" }, day(12))).toBe(true);
    expect(ampOlderThanCheck({ from: day(12), to: day(12), source: "config" }, day(11))).toBe(false);
  });

  it("says nothing without a period or a check time", () => {
    expect(ampOlderThanCheck(null, day(16))).toBe(false);
    expect(ampOlderThanCheck({ from: day(10), to: day(12) }, null)).toBe(false);
  });
});

describe("ampNotThatDays", () => {
  const day = (d: number) => `2026-10-${String(d).padStart(2, "0")}T12:00:00`;

  it("is that day's when it became the AMP domain on the day of the check", () => {
    expect(ampNotThatDays({ from: day(16), to: null }, day(16))).toBe(false);
    expect(ampNotThatDays({ from: day(16), to: day(18) }, day(16))).toBe(false);
  });

  it("is not when it became it earlier: moved on from, or not switched", () => {
    expect(ampNotThatDays({ from: day(10), to: day(12) }, day(16))).toBe(true);
    expect(ampNotThatDays({ from: day(15), to: null }, day(16))).toBe(true);
    expect(ampNotThatDays({ from: day(15), to: day(16) }, day(16))).toBe(true);
  });

  it("from a config as before, and nothing without a period or a check", () => {
    expect(ampNotThatDays({ from: day(12), to: day(12), source: "config" }, day(12))).toBe(true);
    expect(ampNotThatDays({ from: day(12), to: day(12), source: "config" }, day(11))).toBe(false);
    expect(ampNotThatDays(null, day(16))).toBe(false);
    expect(ampNotThatDays({ from: day(10), to: null }, null)).toBe(false);
  });
});
