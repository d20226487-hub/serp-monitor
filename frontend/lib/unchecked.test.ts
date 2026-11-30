import { describe, expect, it } from "vitest";
import { whyUnchecked } from "@/lib/unchecked";

const sent = (at: string, ok = true, status_code: number | null = 200) => ({ at, ok, status_code });

describe("whyUnchecked", () => {
  it("was answered, only not in the period: not that the answer says nothing", () => {
    expect(whyUnchecked({ sending: true, last_send: sent("2026-11-27T15:15:00"), last_check: "2026-11-27T15:16:00.5" }))
      .toEqual({ why: "otherTime", at: "2026-11-27T15:16:00.5" });
    expect(whyUnchecked({ sending: true, last_send: sent("2026-11-27T15:15:00"), last_check: "2026-11-27T15:15:00" }).why)
      .toBe("otherTime");
  });

  it("says it of one whose send is no longer among the latest", () => {
    expect(whyUnchecked({ sending: true, last_send: null, last_check: "2026-11-27T15:16:00" }).why).toBe("otherTime");
  });

  it("a newer send that brought nothing is what matters, whatever was answered before", () => {
    const last_check = "2026-11-20T10:00:00";
    expect(whyUnchecked({ sending: true, last_send: sent("2026-11-27T15:15:00"), last_check }))
      .toEqual({ why: "notRead", at: "2026-11-27T15:15:00" });
    expect(whyUnchecked({ sending: true, last_send: sent("2026-11-27T15:15:00", false, 403), last_check }))
      .toEqual({ why: "refused", at: "2026-11-27T15:15:00", code: 403 });
  });

  it("never sent, and a GEO that is off", () => {
    expect(whyUnchecked({ sending: true, last_send: null, last_check: null }).why).toBe("neverSent");
    expect(whyUnchecked({ sending: false, last_send: null, last_check: "2026-11-27T15:16:00" }).why).toBe("geoOff");
  });
});
