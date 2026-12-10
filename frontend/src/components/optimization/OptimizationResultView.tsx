"use client";

import { Optimization } from "@/lib/api";
import { ProvenanceBadge } from "@/components/ui/ProvenanceBadge";

/**
 * Optimizer output. Scores are estimated click-through rates (%), not raw Thompson samples; the
 * old view drew every ~50 "score" as a full bar, so all platforms looked identical and certain.
 */
export function OptimizationResultView({ result }: { result: Optimization }) {
  const exploring = result.status === "exploring";
  const scores = Object.entries(result.platform_scores || {}).sort((a, b) => b[1] - a[1]);
  const maxScore = Math.max(...scores.map(([, s]) => s), 0.0001);
  const evidence = result.evidence;

  return (
    <div className="space-y-5 animate-scale-up">
      <div className="flex flex-wrap items-center gap-2">
        <ProvenanceBadge value={result.source_type || "RECOMMENDATION"} />
        {result.status && (
          <span
            className={
              exploring
                ? "badge-pending text-[11px] font-semibold rounded-full px-2.5 py-0.5"
                : "badge-posted text-[11px] font-semibold rounded-full px-2.5 py-0.5"
            }
          >
            {exploring ? "Exploring: not enough data yet" : "Learned from real data"}
          </span>
        )}
        <span className="text-xs text-slate-500">{result.algorithm || "Thompson Sampling"}</span>
      </div>

      {evidence && (
        <p className="text-xs text-slate-600">
          Evidence: <b>{evidence.impressions.toLocaleString()}</b> impressions and{" "}
          <b>{evidence.clicks.toLocaleString()}</b> clicks of ACTUAL engagement.
        </p>
      )}

      <div className="grid grid-cols-2 gap-4">
        <div className="bg-blue-50 border border-blue-200 rounded-xl p-4">
          <div className="text-xs text-blue-700 uppercase tracking-wide mb-1.5 font-semibold">
            {exploring ? "Current leader" : "Best platform"}
          </div>
          <div className="text-xl font-bold text-slate-900 capitalize">{result.recommended_platform}</div>
          {result.recommended_time && <div className="text-xs text-slate-500 mt-1">{result.recommended_time}</div>}
        </div>
        <div className="bg-slate-50 border border-slate-200 rounded-xl p-4">
          <div className="text-xs text-slate-500 uppercase tracking-wide mb-1.5 font-semibold">Probability best</div>
          <div className="text-xl font-bold text-slate-900">{(result.confidence * 100).toFixed(0)}%</div>
          <div className="text-xs text-slate-500 mt-1">chance this platform truly has the highest CTR</div>
        </div>
      </div>

      {result.reasoning && (
        <div>
          <h3 className="text-xs font-semibold text-slate-500 uppercase tracking-wide mb-2">Reasoning</h3>
          <p className="text-sm text-slate-600 leading-relaxed bg-slate-50 p-3 rounded-lg border border-slate-200">
            {result.reasoning}
          </p>
        </div>
      )}

      {scores.length > 0 && (
        <div>
          <h3 className="text-xs font-semibold text-slate-500 uppercase tracking-wide mb-3">
            Estimated click-through rate (90% interval)
          </h3>
          <div className="space-y-3">
            {scores.map(([platform, score]) => {
              const interval = result.score_intervals?.[platform];
              const share = result.budget_split?.[platform];
              return (
                <div key={platform}>
                  <div className="flex justify-between text-sm mb-1.5 gap-3">
                    <span className="text-slate-700 capitalize font-medium">{platform}</span>
                    <span className="text-slate-600 font-mono text-xs text-right">
                      {score.toFixed(2)}%
                      {interval ? ` (${interval[0].toFixed(2)}–${interval[1].toFixed(2)}%)` : ""}
                      {share !== undefined ? ` · budget ${share.toLocaleString()}` : ""}
                    </span>
                  </div>
                  <div className="h-2 bg-slate-100 rounded-full overflow-hidden" aria-hidden="true">
                    <div className="h-full bg-primary rounded-full" style={{ width: `${(score / maxScore) * 100}%` }} />
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      <div className="text-[10px] text-slate-400 font-mono pt-1 border-t border-slate-100">
        Policy: {result.policy_version || "—"} · Algorithm: {result.algorithm || "Thompson Sampling"}
      </div>
    </div>
  );
}
