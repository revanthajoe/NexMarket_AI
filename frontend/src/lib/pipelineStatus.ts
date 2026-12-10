import type { N8nStatus } from "@/lib/api";
import type { PipelineStage } from "@/components/campaign/CampaignPipelineStatus";

export type PipelineRunState = "idle" | "running" | "stalled" | "failed" | "completed";

/** Execution order of the backend pipeline steps (matches run_pipeline). */
const STEP_ORDER = [
  "poster", "evaluate", "adcopy", "optimize", "post", "analytics",
  "sentiment", "lead_prediction", "forecast", "reward_sync", "finalise",
];

const STEP_LABELS: Record<string, string> = {
  poster: "Generating poster…",
  evaluate: "Evaluating poster…",
  adcopy: "Writing ad copy…",
  optimize: "Optimizing placement…",
  post: "Publishing to platforms…",
  analytics: "Collecting analytics…",
  sentiment: "Running sentiment analysis…",
  lead_prediction: "Scoring leads…",
  forecast: "Running LSTM forecast…",
  reward_sync: "Syncing rewards…",
  finalise: "Finalising…",
};

/** Label for a REAL backend step; null when the backend has not reported one yet. */
export function stepLabel(step: string | null | undefined): string | null {
  if (!step || step === "queued") return null;
  return STEP_LABELS[step] ?? `Running ${step.replace(/_/g, " ")}…`;
}

/** The state to show. Falls back to the campaign status for backends without run state. */
export function runState(snapshot: Pick<N8nStatus, "status" | "pipeline_state"> | null): PipelineRunState {
  if (!snapshot) return "idle";
  if (snapshot.pipeline_state) return snapshot.pipeline_state as PipelineRunState;
  if (snapshot.status === "generating") return "running";
  if (snapshot.status === "failed") return "failed";
  return "completed";
}

/** Polling continues only while the run is alive (running) or may recover (stalled). */
export function isRunLive(state: PipelineRunState): boolean {
  return state === "running" || state === "stalled";
}

export function formatAgo(seconds: number): string {
  if (seconds < 90) return `${Math.max(0, Math.round(seconds))}s`;
  return `${Math.round(seconds / 60)} min`;
}

export function describeRun(snapshot: N8nStatus | null): { state: PipelineRunState; headline: string; detail: string | null } {
  const state = runState(snapshot);
  const ago = snapshot?.seconds_since_heartbeat;
  if (state === "failed") {
    return { state, headline: "Pipeline failed", detail: snapshot?.failure_reason ?? "No reason was recorded." };
  }
  if (state === "stalled") {
    return {
      state,
      headline: "No progress seen recently",
      detail: ago != null
        ? `The pipeline has not reported progress for ${formatAgo(ago)}. It may still recover.`
        : "The pipeline has not reported progress. It may still recover.",
    };
  }
  if (state === "running") {
    const label = stepLabel(snapshot?.current_step);
    return {
      state,
      headline: label ?? "Starting… waiting for the first update",
      detail: ago != null ? `Last activity ${formatAgo(ago)} ago` : null,
    };
  }
  return { state, headline: state === "completed" ? "Pipeline complete" : "", detail: null };
}

/** Which backend steps each stepper stage waits on. */
const STAGE_STEPS: Record<string, string[]> = {
  Generate: ["poster"],
  Evaluate: ["evaluate"],
  Publish: ["post"],
  Observe: ["analytics"],
  Analyze: ["sentiment"],
  Predict: ["lead_prediction", "forecast"],
  Optimize: ["optimize"],
  Reward: ["reward_sync"],
};

/**
 * Overlay the live backend step on the record-derived stages: stages whose steps already ran are
 * complete, the stage of the current step is active. Never invents progress without a real step.
 */
export function applyLiveStep(stages: PipelineStage[], currentStep: string | null | undefined, live: boolean): PipelineStage[] {
  const current = currentStep ? STEP_ORDER.indexOf(currentStep) : -1;
  if (!live || current < 0) return stages;
  return stages.map((stage) => {
    const keys = STAGE_STEPS[stage.label];
    if (!keys) return stage;
    if (keys.includes(currentStep as string)) return { ...stage, state: "active" };
    if (keys.every((k) => STEP_ORDER.indexOf(k) < current) && stage.state !== "failed") {
      return { ...stage, state: "complete" };
    }
    return stage;
  });
}
