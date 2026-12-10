import { describe, expect, it } from "vitest";

import type { N8nStatus } from "./api";
import { applyLiveStep, describeRun, isRunLive, runState, stepLabel } from "./pipelineStatus";

const snap = (over: Partial<N8nStatus>): N8nStatus => ({
  campaign_id: "c", status: "generating", posts: [], ...over,
});

describe("pipeline run state", () => {
  it("uses the backend state, falling back to campaign status", () => {
    expect(runState(snap({ pipeline_state: "stalled" }))).toBe("stalled");
    expect(runState(snap({}))).toBe("running");
    expect(runState(snap({ status: "failed" }))).toBe("failed");
    expect(runState(snap({ status: "posted" }))).toBe("completed");
    expect(isRunLive("running") && isRunLive("stalled")).toBe(true);
    expect(isRunLive("failed") || isRunLive("completed")).toBe(false);
  });

  it("shows the real step and last activity while running", () => {
    const d = describeRun(snap({ pipeline_state: "running", current_step: "evaluate", seconds_since_heartbeat: 12 }));
    expect(d.headline).toBe("Evaluating poster…");
    expect(d.detail).toBe("Last activity 12s ago");
  });

  it("never invents a step when the backend has not reported one", () => {
    for (const step of [null, undefined, "queued"]) {
      expect(describeRun(snap({ pipeline_state: "running", current_step: step })).headline)
        .toBe("Starting… waiting for the first update");
    }
    expect(stepLabel("queued")).toBeNull();
  });

  it("warns on stalled and reports the failure reason", () => {
    const stalled = describeRun(snap({ pipeline_state: "stalled", seconds_since_heartbeat: 600 }));
    expect(stalled.headline).toBe("No progress seen recently");
    expect(stalled.detail).toContain("10 min");
    expect(describeRun(snap({ pipeline_state: "failed", failure_reason: "interrupted by a server restart" })).detail)
      .toBe("interrupted by a server restart");
  });
});

describe("applyLiveStep", () => {
  const stages = ["Create", "Generate", "Evaluate", "Publish", "Predict"].map((label) => ({
    label, state: "pending" as const,
  }));

  it("marks earlier stages complete and the current one active from real data", () => {
    const out = applyLiveStep(stages, "evaluate", true);
    expect(out.map((s) => s.state)).toEqual(["pending", "complete", "active", "pending", "pending"]);
  });

  it("changes nothing without a real step or when not live", () => {
    expect(applyLiveStep(stages, null, true)).toEqual(stages);
    expect(applyLiveStep(stages, "queued", true)).toEqual(stages);
    expect(applyLiveStep(stages, "post", false)).toEqual(stages);
  });
});
