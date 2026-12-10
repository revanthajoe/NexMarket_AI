import { describe, expect, it } from "vitest";

import {
  MAX_POLL_FAILURES,
  failedPublishMessage,
  hasInFlightPost,
  shouldGiveUpPolling,
} from "./resilience";

describe("resilience helpers", () => {
  it("gives up polling only after the failure limit", () => {
    expect(shouldGiveUpPolling(MAX_POLL_FAILURES - 1)).toBe(false);
    expect(shouldGiveUpPolling(MAX_POLL_FAILURES)).toBe(true);
  });

  it("detects a post still in flight", () => {
    expect(hasInFlightPost([{ status: "posted" }, { status: "posting" }])).toBe(true);
    expect(hasInFlightPost([{ status: "scheduled" }, { status: "failed" }])).toBe(false);
  });

  it("reports failed rows from a 200 publish response", () => {
    expect(failedPublishMessage([{ platform: "instagram", status: "posted", error_message: undefined }])).toBeNull();
    expect(
      failedPublishMessage([
        { platform: "instagram", status: "failed", error_message: "token expired" },
        { platform: "telegram", status: "posted", error_message: undefined },
      ]),
    ).toBe("instagram did not publish: token expired");
  });
});
