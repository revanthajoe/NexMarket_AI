// @vitest-environment node
import { describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api";
import { retryWithAcknowledgement } from "@/lib/retryFlow";

const unconfirmed = () => new ApiError(409, "Delivery unconfirmed: the platform may already have published this post.");

describe("retryWithAcknowledgement", () => {
  it("retries once, without the acknowledgement, when the backend accepts it", async () => {
    const retry = vi.fn().mockResolvedValue({});
    const ask = vi.fn();
    expect(await retryWithAcknowledgement(retry, "p1", ask)).toBe("retried");
    expect(retry.mock.calls).toEqual([["p1", false]]);
    expect(ask).not.toHaveBeenCalled();
  });

  it("asks the user on 409 and sends the acknowledgement only after an explicit yes", async () => {
    const retry = vi.fn().mockRejectedValueOnce(unconfirmed()).mockResolvedValueOnce({});
    const ask = vi.fn().mockResolvedValue(true);
    expect(await retryWithAcknowledgement(retry, "p1", ask)).toBe("retried");
    expect(ask).toHaveBeenCalledWith(expect.stringContaining("unconfirmed"));
    expect(retry.mock.calls).toEqual([["p1", false], ["p1", true]]);
  });

  it("never sends the acknowledgement when the user cancels", async () => {
    const retry = vi.fn().mockRejectedValue(unconfirmed());
    expect(await retryWithAcknowledgement(retry, "p1", async () => false)).toBe("cancelled");
    expect(retry).toHaveBeenCalledTimes(1);
    expect(retry).not.toHaveBeenCalledWith("p1", true);
  });

  it("passes every other error through without asking", async () => {
    for (const error of [new ApiError(500, "boom"), new ApiError(400, "bad"), new Error("network down")]) {
      const retry = vi.fn().mockRejectedValue(error);
      const ask = vi.fn();
      await expect(retryWithAcknowledgement(retry, "p1", ask)).rejects.toBe(error);
      expect(ask).not.toHaveBeenCalled();
    }
  });

  it("surfaces a failure of the acknowledged retry", async () => {
    const failure = new ApiError(500, "platform down");
    const retry = vi.fn().mockRejectedValueOnce(unconfirmed()).mockRejectedValueOnce(failure);
    await expect(retryWithAcknowledgement(retry, "p1", async () => true)).rejects.toBe(failure);
  });
});
