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
