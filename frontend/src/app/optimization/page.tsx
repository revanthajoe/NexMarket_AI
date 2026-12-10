"use client";

import { useEffect, useState } from "react";
import toast from "react-hot-toast";
import { Loader2, Target, Zap } from "lucide-react";
import { api, Campaign, Optimization } from "@/lib/api";
import { OptimizationResultView } from "@/components/optimization/OptimizationResultView";

export default function OptimizationPage() {
  const [campaigns, setCampaigns] = useState<Campaign[]>([]);
  const [selectedCampaign, setSelectedCampaign] = useState<string>("");
  const [budget, setBudget] = useState<number>(1000);
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<Optimization | null>(null);
  const [campaignsError, setCampaignsError] = useState<string | null>(null);

  useEffect(() => {
    api.campaigns.list().then((res) => {
      setCampaigns(res);
      if (res.length > 0) setSelectedCampaign(res[0].id);
    }).catch((err: unknown) => {
      setCampaignsError(err instanceof Error ? err.message : "Failed to load campaigns");
      toast.error("Failed to load campaigns");
    });
  }, []);

  const handleOptimize = async () => {
    if (!selectedCampaign) return;
    setLoading(true);
    try {
      const opt = await api.optimize.run(selectedCampaign, budget);
      setResult(opt);
      toast.success("Strategy recommendation generated");
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to run optimization");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="space-y-8">
      <div>
        <h1 className="text-2xl font-bold text-slate-900 tracking-tight flex items-center gap-3">
          <div className="w-9 h-9 rounded-xl bg-blue-50 flex items-center justify-center">
            <Target size={18} className="text-blue-600" />
          </div>
          Strategy Optimizer
        </h1>
        <p className="text-slate-500 mt-1.5 text-sm">
          Multi-Armed Bandit (Thompson Sampling) budget and platform allocation
        </p>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <div className="bg-panel border border-slate-200 rounded-2xl p-6 animate-fade-in-up">
          <h2 className="text-base font-semibold text-slate-800 mb-4">Run Optimization</h2>
          <div className="space-y-4">
            <div className="space-y-1.5">
              <label htmlFor="opt-campaign" className="text-xs font-semibold text-slate-500 uppercase tracking-wide">
                Select Campaign
              </label>
              <select
                id="opt-campaign"
                name="opt-campaign"
                className="input-dark"
                value={selectedCampaign}
                onChange={(e) => setSelectedCampaign(e.target.value)}
              >
                {campaigns.length === 0 && <option value="">{campaignsError ? "Could not load campaigns" : "No campaigns available"}</option>}
                {campaigns.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
              </select>
            </div>
            <div className="space-y-1.5">
              <label htmlFor="opt-budget" className="text-xs font-semibold text-slate-500 uppercase tracking-wide">
                Allocated Budget
              </label>
              <input
                id="opt-budget"
                name="opt-budget"
                type="number"
                min={0}
                className="input-dark"
                value={budget}
                onChange={(e) => setBudget(Number(e.target.value))}
              />
            </div>
            <button
              onClick={handleOptimize}
              disabled={loading || !selectedCampaign}
              className="btn-ai w-full py-2.5 rounded-lg font-semibold flex items-center justify-center gap-2 mt-2"
            >
              {loading ? <Loader2 size={16} className="animate-spin" /> : <Zap size={16} />}
              Run Thompson Sampling
            </button>
          </div>
        </div>

        <div className="bg-panel border border-slate-200 rounded-2xl p-6 animate-fade-in-up delay-100">
          <h2 className="text-base font-semibold text-slate-800 mb-4">Optimization Results</h2>
          {!result ? (
            <div className="h-48 flex flex-col items-center justify-center text-slate-400 text-sm border-2 border-dashed border-slate-200 rounded-xl gap-2">
              <Target size={24} className="text-slate-300" />
              Run optimizer to view AI recommendations
            </div>
          ) : (
            <OptimizationResultView result={result} />
          )}
        </div>
      </div>
    </div>
  );
}