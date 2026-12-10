"use client";

import { clsx } from "clsx";

export type Provenance =
  | "ACTUAL"
  | "SIMULATED"
  | "PREDICTED"
  | "FORECAST"
  | "RECOMMENDATION"
  | "FALLBACK"
  | "UNKNOWN"
  | "PENDING"
  | "WAITING"
  | "UNAVAILABLE";

const styles: Record<Provenance, string> = {
  ACTUAL: "badge-posted",
  SIMULATED: "badge-mock",
  PREDICTED: "badge-ai",
  FORECAST: "badge-ai",
  RECOMMENDATION: "badge-ai",
  FALLBACK: "badge-failed",
  UNKNOWN: "bg-canvas-muted text-ink-muted border-line",
  PENDING: "badge-pending",
  WAITING: "badge-pending",
  UNAVAILABLE: "bg-canvas-muted text-ink-muted border-line",
};

export function ProvenanceBadge({
  value,
  className,
}: {
  value?: string | null;
  className?: string;
}) {
  const normalized = (value || "UNKNOWN").toUpperCase() as Provenance;
  const label = styles[normalized] ? normalized : "UNKNOWN";

  return (
    <span
      className={clsx(
        "inline-flex items-center rounded-full border px-2 py-0.5 text-[10px] font-bold tracking-[0.12em]",
        styles[label],
        className,
      )}
    >
      {label}
    </span>
  );
}
