import { describe, expect, it } from "vitest";
import { daysLeft, sameName, saysInTrash, serverMessage } from "@/lib/project-trash";

describe("sameName", () => {
  it("is the same name whatever the case and the spacing", () => {
    expect(sameName("  демо:  AMP И блокировки ", "ДЕМО: AMP и блокировки")).toBe(true);
    expect(sameName("Acme", "Acme")).toBe(true);
  });

  it("is not a part of it, nor nothing", () => {
    expect(sameName("ДЕМО", "ДЕМО: AMP и блокировки")).toBe(false);
    expect(sameName("", "Acme")).toBe(false);
    expect(sameName("   ", "   ")).toBe(false);
  });
});

describe("daysLeft", () => {
  it("counts whole days up, from naive server time, down to nothing", () => {
    const now = new Date("2026-11-30T06:00:00Z");
    expect(daysLeft("2026-12-30T06:00:00", now)).toBe(30);
    expect(daysLeft("2026-12-01T05:00:00", now)).toBe(1);
    expect(daysLeft("2026-11-30T06:00:01", now)).toBe(1);
    expect(daysLeft("2026-11-30T05:00:00", now)).toBe(0);
  });
});

describe("serverMessage", () => {
  it("is the server's own words when there are any", () => {
    expect(serverMessage(new Error('409: {"detail":"taken"}'))).toBe("taken");
    expect(serverMessage(new Error("502: <html>"))).toBe("502: <html>");
    expect(serverMessage(new Error('422: {"detail":[{"loc":["body"]}]}'))).toBe('422: {"detail":[{"loc":["body"]}]}');
    expect(serverMessage("plain")).toBe("plain");
  });

  it("tells a project in the trash from any other failure", () => {
    const e = new Error('404: {"detail":"This project is in the trash. Restore it on the Projects page first."}');
    expect(saysInTrash(serverMessage(e))).toBe(true);
    expect(saysInTrash(serverMessage(new Error('404: {"detail":"Not Found"}')))).toBe(false);
  });
});
