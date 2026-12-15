import { describe, expect, it } from "vitest";
import { daySpan, hoursUntilCheck, inBestUnit, operatorsOf, type AmpStatEvent } from "./amp-stats";

describe("daySpan", () => {
  it("one number when the uploads went day by day, a range across a gap", () => {
    expect(daySpan(4, 4)).toEqual([4]);
    expect(daySpan(2, 4)).toEqual([2, 4]);
    expect(daySpan(2.04, 2.01)).toEqual([2]);
    expect(daySpan(3.25, 4.66)).toEqual([3.3, 4.7]);
    expect(daySpan(5, null)).toEqual([5]);
  });
});

describe("inBestUnit", () => {
  it("hours under two days, then days", () => {
    expect(inBestUnit(25.4)).toEqual({ n: 25, unit: "hours" });
    expect(inBestUnit(48)).toEqual({ n: 2, unit: "days" });
    expect(inBestUnit(78)).toEqual({ n: 3.3, unit: "days" });
  });
});

describe("hoursUntilCheck", () => {
  it("is the wait from the rotator's answer to the check", () => {
    expect(hoursUntilCheck("04:30", ["03:00"], 24)).toBe(1.5);
  });
  it("is nearly a day when the check comes just before", () => {
    expect(hoursUntilCheck("02:00", ["03:00"], 24)).toBe(23);
    expect(hoursUntilCheck("02:00", ["03:00"], 168)).toBe(23);
  });
  it("counts the other checks of the day too", () => {
    expect(hoursUntilCheck("02:00", ["03:00"], 12)).toBe(11);
  });
  it("takes the longest of several rotators", () => {
    expect(hoursUntilCheck("05:00", ["03:00", "04:00"], 24)).toBe(2);
  });
  it("is unknown without a rotator or with a half-typed time", () => {
    expect(hoursUntilCheck("05:00", [], 24)).toBeNull();
    expect(hoursUntilCheck("", ["03:00"], 24)).toBeNull();
  });
});

it("operatorsOf lists every operator once", () => {
  const e = (statuses: Record<string, string>) => ({ statuses }) as AmpStatEvent;
  expect(operatorsOf([e({ B: "PASS", A: "FAIL" }), e({}), e({ A: "PASS", C: "PASS" })])).toEqual(["A", "B", "C"]);
});
