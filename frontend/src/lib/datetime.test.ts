import { describe, expect, it } from "vitest";

import { parseApiDate } from "./datetime";

describe("parseApiDate", () => {
  it("reads a zone-less API timestamp as UTC, whatever the machine's time zone", () => {
    expect(parseApiDate("2026-11-29T02:14:19").toISOString()).toBe("2026-11-29T02:14:19.000Z");
    expect(parseApiDate("2026-11-29T02:14:19.123456").getUTCHours()).toBe(2);
  });

  it("leaves timestamps that already carry a zone alone", () => {
    expect(parseApiDate("2026-11-29T02:14:19Z").toISOString()).toBe("2026-11-29T02:14:19.000Z");
    expect(parseApiDate("2026-11-29T07:44:19+05:30").toISOString()).toBe("2026-11-29T02:14:19.000Z");
  });

  it("returns an invalid date for empty input instead of throwing", () => {
    expect(Number.isNaN(parseApiDate(undefined).getTime())).toBe(true);
    expect(Number.isNaN(parseApiDate("").getTime())).toBe(true);
  });
});

import { greeting, localInputToUtcIso, postTimeLabel } from "./datetime";

describe("greeting", () => {
  it("follows the local hour instead of always saying morning", () => {
    expect(greeting(new Date(2026, 10, 29, 9, 0))).toBe("Good morning");
    expect(greeting(new Date(2026, 10, 29, 14, 0))).toBe("Good afternoon");
    expect(greeting(new Date(2026, 10, 29, 21, 0))).toBe("Good evening");
    expect(greeting(new Date(2026, 10, 29, 2, 0))).toBe("Good evening");
  });
});

describe("localInputToUtcIso", () => {
  it("turns a datetime-local value (local time) into the same instant in UTC", () => {
    const local = new Date(2026, 10, 29, 21, 0);
    expect(localInputToUtcIso("2026-11-29T21:00")).toBe(local.toISOString());
  });
  it("returns undefined for empty or invalid input", () => {
    expect(localInputToUtcIso("")).toBeUndefined();
    expect(localInputToUtcIso("not a date")).toBeUndefined();
  });
});

describe("postTimeLabel", () => {
  it("prefers posted, then scheduled, then created time", () => {
    expect(postTimeLabel({ status: "posted", posted_at: "2026-11-29T10:00:00", created_at: "2026-11-29T09:00:00" })).toMatch(/^Posted /);
    expect(postTimeLabel({ status: "pending", scheduled_at: "2026-11-30T10:00:00", created_at: "2026-11-29T09:00:00" })).toMatch(/^Scheduled for /);
    expect(postTimeLabel({ status: "failed", scheduled_at: "2026-11-30T10:00:00", created_at: "2026-11-29T09:00:00" })).toMatch(/^Created /);
  });
});
