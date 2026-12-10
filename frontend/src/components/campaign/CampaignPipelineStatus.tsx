"use client";

import { Check, CircleAlert, Clock3, Loader2 } from "lucide-react";
import { clsx } from "clsx";

export type PipelineStageState = "complete" | "active" | "pending" | "failed" | "unavailable";

export type PipelineStage = {
  label: string;
  state: PipelineStageState;
  note?: string;
};

const STATE_STYLES = {
  complete:    { dot: "bg-success", text: "text-ink" },
  active:      { dot: "bg-primary", text: "text-primary-text font-semibold" },
  pending:     { dot: "bg-line", text: "text-ink-muted" },
  failed:      { dot: "bg-danger", text: "text-danger-text font-semibold" },
  unavailable: { dot: "bg-canvas-muted", text: "text-ink-muted/70" },
};

function StageIcon({ state }: { state: PipelineStageState }) {
  if (state === "complete") {
    return (
      <div className="w-5 h-5 rounded-full bg-success flex items-center justify-center relative z-10 ring-4 ring-panel">
        <Check size={10} className="text-white" strokeWidth={3} />
      </div>
    );
  }
  if (state === "active") {
    return (
      <div className="w-5 h-5 rounded-full bg-primary flex items-center justify-center relative z-10 ring-4 ring-panel">
        <div className="w-2 h-2 rounded-full bg-panel animate-pulse" />
      </div>
    );
  }
  if (state === "failed") {
    return (
      <div className="w-5 h-5 rounded-full bg-danger flex items-center justify-center relative z-10 ring-4 ring-panel">
        <CircleAlert size={10} className="text-white" />
      </div>
    );
  }
  return (
    <div className={clsx(
      "w-5 h-5 rounded-full flex items-center justify-center relative z-10 ring-4 ring-panel",
      state === "pending" ? "bg-line" : "bg-canvas-muted"
    )}>
      <div className="w-1.5 h-1.5 rounded-full bg-panel" />
    </div>
  );
}

export function CampaignPipelineStatus({ stages }: { stages: PipelineStage[] }) {
  return (
    <div className="card p-4 w-full overflow-x-auto">
      <div className="flex items-start min-w-max px-2 py-1">
        {stages.map((stage, idx) => {
          const isLast = idx === stages.length - 1;
          const s = STATE_STYLES[stage.state];
          
          return (
            <div key={stage.label} className="flex items-start">
              {/* Step indicator and label */}
              <div className="flex flex-col items-center w-16 sm:w-20">
                <div className="h-6 flex items-center justify-center">
                  <StageIcon state={stage.state} />
                </div>
                <div className="mt-2 text-center w-full px-0.5">
                  <span className={clsx(
                    "text-[11px] font-medium leading-tight block",
                    s.text
                  )}>
                    {stage.label}
                  </span>
                  {stage.note && (
                    <span className="block text-[9px] text-ink-muted mt-0.5 leading-tight">
                      {stage.note}
                    </span>
                  )}
                </div>
              </div>
              
              {/* Connector line */}
              {!isLast && (
                <div className="h-6 flex items-center w-6 sm:w-10 flex-shrink-0">
                  <div className={clsx(
                    "w-full h-0.5 rounded-full transition-colors",
                    stage.state === "complete" 
                      ? "bg-success" 
                      : "bg-line"
                  )} />
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
