"use client";

import { useEffect, useRef, useState } from "react";
import toast from "react-hot-toast";
import { Loader2, Target, MessageSquare, Activity, Users } from "lucide-react";
import { api, Campaign, IntegrationStatus, LeadScore, SentimentBatchResponse, SocialComment } from "@/lib/api";
import { ProvenanceBadge } from "@/components/ui/ProvenanceBadge";

export default function LeadsAndSentimentPage() {
  const [tab, setTab] = useState<"leads" | "sentiment">("leads");

  return (
    <div className="space-y-8">
      <div>
        <h1 className="text-2xl font-bold text-slate-900 tracking-tight flex items-center gap-3">
          <div className="w-9 h-9 rounded-xl bg-violet-50 flex items-center justify-center">
            <Users size={18} className="text-violet-600" />
          </div>
          Intelligence Hub
        </h1>
        <p className="text-slate-500 mt-1.5 text-sm">
          Lead Scoring (XGBoost) and Multilingual Customer Sentiment (XLM-RoBERTa)
        </p>
      </div>

      {/* Tabs */}
      <div className="border-b border-slate-200">
        <div className="flex gap-1">
          {(["leads", "sentiment"] as const).map((t) => (
            <button
              key={t}
              onClick={() => setTab(t)}
              className={`px-4 py-2.5 text-sm font-medium whitespace-nowrap transition-colors border-b-2 ${
                tab === t
                  ? "text-blue-700 border-blue-600 bg-blue-50/50"
                  : "text-slate-500 border-transparent hover:text-slate-800"
              }`}
            >
              {t === "leads" ? "XGBoost Lead Scoring" : "Sentiment Analysis"}
            </button>
          ))}
        </div>
      </div>

      {tab === "leads" ? <LeadScoringSection /> : <SentimentSection />}
    </div>
  );
}

function LeadScoringSection() {
  const [campaigns, setCampaigns] = useState<Campaign[]>([]);
  const [sourcePlatforms, setSourcePlatforms] = useState<string[]>(["telegram"]);
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<LeadScore | null>(null);
  const [unavailable, setUnavailable] = useState(false);
  const [campaignsError, setCampaignsError] = useState<string | null>(null);

  const [form, setForm] = useState({
    campaign_id: "",
    lead_identifier: "",
    clicks: 12,
    views: 45,
    time_spent_seconds: 120,
    source_platform: "instagram",
    prior_purchases: 0,
    device: "mobile",
    age_group: "25-34",
    location_tier: 1,
  });

  useEffect(() => {
    api.campaigns.list().then(setCampaigns).catch((err: unknown) => {
      setCampaignsError(err instanceof Error ? err.message : "Failed to load campaigns");
      toast.error("Failed to load campaigns");
    });
    api.posting.integrationsStatus().then((integrations) => {
      const available = Object.entries(integrations as Record<string, IntegrationStatus>)
        .filter(([, integration]) => integration.mode === "mock" || integration.configured)
        .map(([platform]) => platform);
      if (available.length === 0) return;
      setSourcePlatforms(available);
      setForm((current) => ({
        ...current,
        source_platform: available.includes(current.source_platform) ? current.source_platform : available[0],
      }));
    }).catch(() => setSourcePlatforms(["other"]));
  }, []);

  useEffect(() => {
    if (campaigns.length > 0 && !form.campaign_id) {
      setForm((f) => ({ ...f, campaign_id: campaigns[0].id }));
    }
  }, [campaigns, form.campaign_id]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!form.campaign_id) { toast.error("Please select a campaign"); return; }
    if (!form.lead_identifier.trim()) { toast.error("Enter a lead reference"); return; }
    setLoading(true);
    setUnavailable(false);
    try {
      const res = await api.leads.predict({ ...form, lead_identifier: form.lead_identifier.trim() });
      setResult(res);
      toast.success("Lead scored successfully");
    } catch (err: unknown) {
      setResult(null);
      setUnavailable(true);
      toast.error(err instanceof Error ? err.message : "Failed to score lead");
    } finally {
      setLoading(false);
    }
  };

  const set = (k: string, v: unknown) => setForm((f) => ({ ...f, [k]: v }));

  const unvalidated = result ? result.validated_on_real_data !== true : false;
  const CATEGORY_STYLES: Record<string, string> = {
    hot:  "text-rose-700 bg-rose-50 border-rose-200",
    warm: "text-amber-700 bg-amber-50 border-amber-200",
    cold: "text-blue-700 bg-blue-50 border-blue-200",
  };
  const featureWeights = Object.entries(result?.feature_importance || {})
    .map(([feature, value]) => [feature, Math.max(0, value)] as const)
    .sort(([, first], [, second]) => second - first)
    .slice(0, 5);
  const totalFeatureWeight = featureWeights.reduce((total, [, value]) => total + value, 0);

  return (
    <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
      <div className="bg-panel border border-slate-200 rounded-2xl p-6">
        <h2 className="text-base font-semibold text-slate-800 mb-4">Input Lead Metrics</h2>
        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="space-y-1.5">
            <label htmlFor="lead-campaign" className="text-xs font-semibold text-slate-500 uppercase tracking-wide">Campaign</label>
            <select id="lead-campaign" name="lead-campaign" className="input-dark" value={form.campaign_id} onChange={(e) => set("campaign_id", e.target.value)}>
              {campaigns.length === 0 && <option value="">{campaignsError ? "Could not load campaigns" : "No campaigns available"}</option>}
              {campaigns.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
            </select>
          </div>

          <label className="block text-xs font-semibold text-slate-500 uppercase tracking-wide">
            Lead reference
            <input name="lead-reference" className="input-dark mt-1.5" required maxLength={255}
              placeholder="CRM lead ID" value={form.lead_identifier} onChange={(e) => set("lead_identifier", e.target.value)} />
          </label>
          <div className="grid grid-cols-2 gap-3">
            {[
              { id: "lead-clicks", key: "clicks", label: "Clicks", type: "number" },
              { id: "lead-views", key: "views", label: "Views", type: "number" },
              { id: "lead-time", key: "time_spent_seconds", label: "Time Spent (sec)", type: "number" },
              { id: "lead-purchases", key: "prior_purchases", label: "Prior Purchases", type: "number" },
            ].map(({ id, key, label, type }) => (
              <div key={key} className="space-y-1">
                <label htmlFor={id} className="text-xs font-semibold text-slate-500 uppercase tracking-wide">{label}</label>
                <input
                  id={id} name={id} type={type} min={0} className="input-dark text-sm"
                  value={form[key as keyof typeof form] as number}
                  onChange={(e) => set(key, Number(e.target.value))}
                />
              </div>
            ))}

            {[
              { id: "lead-device", key: "device", label: "Device", opts: ["mobile", "desktop", "tablet"] },
              { id: "lead-age", key: "age_group", label: "Age Group", opts: ["18-24", "25-34", "35-44", "45-54", "55+"] },
            ].map(({ id, key, label, opts }) => (
              <div key={key} className="space-y-1">
                <label htmlFor={id} className="text-xs font-semibold text-slate-500 uppercase tracking-wide">{label}</label>
                <select id={id} name={id} className="input-dark text-sm" value={form[key as keyof typeof form] as string} onChange={(e) => set(key, e.target.value)}>
                  {opts.map((o) => <option key={o} value={o}>{o}</option>)}
                </select>
              </div>
            ))}

            <div className="space-y-1">
              <label htmlFor="lead-source" className="text-xs font-semibold text-slate-500 uppercase tracking-wide">Source</label>
              <select id="lead-source" name="lead-source" className="input-dark text-sm" value={form.source_platform} onChange={(e) => set("source_platform", e.target.value)}>
                {sourcePlatforms.map((platform) => <option key={platform} value={platform}>{platform}</option>)}
              </select>
            </div>

            <div className="space-y-1">
              <label htmlFor="lead-location" className="text-xs font-semibold text-slate-500 uppercase tracking-wide">Location Tier</label>
              <select id="lead-location" name="lead-location" className="input-dark text-sm" value={form.location_tier} onChange={(e) => set("location_tier", Number(e.target.value))}>
                {[1, 2, 3].map((p) => <option key={p} value={p}>Tier {p}</option>)}
              </select>
            </div>
          </div>

          <button type="submit" disabled={loading || !form.campaign_id}
            className="btn-ai w-full py-2.5 rounded-lg font-semibold flex justify-center items-center gap-2 mt-2">
            {loading ? <Loader2 size={16} className="animate-spin" /> : <Activity size={16} />}
            Predict Lead Score
          </button>
        </form>
      </div>

      <div className="bg-panel border border-slate-200 rounded-2xl p-6">
        <h2 className="text-base font-semibold text-slate-800 mb-4">XGBoost Prediction</h2>
        {!result ? (
          <div className="h-48 flex flex-col items-center justify-center text-slate-400 text-sm border-2 border-dashed border-slate-200 rounded-xl gap-2">
            <Target size={24} className="text-slate-300" />
            {unavailable ? "UNAVAILABLE: trained XGBoost model or eligible data is unavailable" : "Submit metrics to view AI prediction"}
          </div>
        ) : (
          <div className="space-y-5 animate-scale-up">
            <div className="text-xs uppercase tracking-wide text-amber-700 bg-amber-50 border border-amber-200 px-2.5 py-1 rounded-full inline-block font-semibold">
              <ProvenanceBadge value={result.source_type} />
            </div>
            {unvalidated && (
              <p role="note" className="text-sm text-amber-900 bg-amber-50 border border-amber-300 rounded-lg px-3 py-2">
                <strong>Indicative only, not a reliable score.</strong> This model was not trained on your real
                conversions and ignores device, age, source and location. Do not act on the category or
                percentage. Record the outcome below; once enough real outcomes exist the model can be retrained.
              </p>
            )}

            <div className="flex items-center gap-6">
              <div className="text-center">
                <div className={`text-5xl font-bold ${
                  unvalidated ? "text-slate-400" :
                  result.category === "hot" ? "text-rose-600" :
                  result.category === "warm" ? "text-amber-600" : "text-blue-600"
                }`}>
                  {Math.round(result.score)}
                </div>
                <div className="text-xs text-slate-400 mt-1 uppercase tracking-wider font-medium">{unvalidated ? "Indicative score" : "Lead Score"}</div>
              </div>
              <div className="flex-1">
                <div className="flex justify-between items-center mb-2">
                  <span className={`text-sm font-semibold px-3 py-1 rounded-full border ${unvalidated ? "text-slate-500 bg-slate-50 border-slate-200 border-dashed" : (CATEGORY_STYLES[result.category] || CATEGORY_STYLES.cold)} capitalize`}>
                    {unvalidated ? `Indicative: ${result.category}` : `${result.category} Lead`}
                  </span>
                  <span className={`text-sm font-semibold ${unvalidated ? "text-slate-500" : "text-blue-600"}`}>
                    {(result.purchase_probability * 100).toFixed(1)}% {unvalidated ? "model output (uncalibrated)" : "probability"}
                  </span>
                </div>
                <div className="h-3 bg-slate-100 rounded-full overflow-hidden">
                  <div
                    className={`h-full rounded-full transition-all duration-1000 ${
                      unvalidated ? "bg-slate-400" :
                      result.category === "hot" ? "bg-rose-500" :
                      result.category === "warm" ? "bg-amber-500" : "bg-blue-500"
                    }`}
                    style={{ width: `${result.purchase_probability * 100}%` }}
                  />
                </div>
              </div>
            </div>

            {result.id && (
              <LeadOutcome leadId={result.id} converted={result.converted ?? null}
                onRecorded={(converted) => setResult({ ...result, converted })} />
            )}

            {result.feature_importance && (
              <div className="pt-4 border-t border-slate-100">
                <h3 className="text-xs font-semibold text-slate-500 uppercase tracking-wide mb-3">Feature Importance</h3>
                <div className="space-y-2.5">
                  {featureWeights.map(([feature, imp]) => {
                    const percentage = totalFeatureWeight ? (imp / totalFeatureWeight) * 100 : 0;
                    return (
                      <div key={feature}>
                        <div className="flex justify-between text-sm mb-1.5">
                          <span className="text-slate-600 capitalize font-medium">{feature.replace(/_/g, " ")}</span>
                          <span className="text-slate-400 font-mono text-xs">{percentage.toFixed(1)}%</span>
                        </div>
                        <div className="h-2 bg-slate-100 rounded-full overflow-hidden">
                          <div className="h-full bg-primary rounded-full" style={{ width: `${percentage}%` }} />
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

function SentimentSection() {
  const [campaigns, setCampaigns] = useState<Campaign[]>([]);
  const [campaignId, setCampaignId] = useState("");
  const [comments, setComments] = useState<SocialComment[]>([]);
  const [manualText, setManualText] = useState("");
  const manualEdited = useRef(false);
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<SentimentBatchResponse | null>(null);
  const [unavailable, setUnavailable] = useState(false);
  const [campaignsError, setCampaignsError] = useState<string | null>(null);

  useEffect(() => {
    api.campaigns.list().then((items) => {
      setCampaigns(items);
      if (items.length > 0) setCampaignId(items[0].id);
    }).catch((err: unknown) => {
      setCampaignsError(err instanceof Error ? err.message : "Failed to load campaigns");
      toast.error("Failed to load campaigns");
    });
  }, []);

  useEffect(() => {
    setResult(null);
    setComments([]);
    setManualText("");
    manualEdited.current = false;
    if (!campaignId) return;
    let cancelled = false;
    const loadComments = async () => {
      try {
        const fetched = await api.analytics.comments(campaignId);
        if (!cancelled) {
          const actualComments = fetched.filter((comment) => comment.source_type === "ACTUAL");
          setComments(actualComments);
          if (!manualEdited.current) setManualText(actualComments.map((comment) => comment.text).join("\n"));
        }
      } catch {
        if (!cancelled) setComments([]);
      }
    };
    void loadComments();
    const interval = window.setInterval(loadComments, 30_000);
    return () => {
      cancelled = true;
      window.clearInterval(interval);
    };
  }, [campaignId]);

  const handleAnalyze = async () => {
    const inputTexts = Array.from(new Set(manualText.split(/\r?\n/).map((text) => text.trim()).filter(Boolean)));
    if (!inputTexts.length) { toast.error("Please enter at least one sentence"); return; }
    setLoading(true);
    setUnavailable(false);
    try {
      const sourceSystem = manualEdited.current
        ? comments.length ? "telegram_and_manual" : "manual_entry"
        : "telegram_auto_sync";
      const res = await api.sentiment.analyze(inputTexts, campaignId, sourceSystem);
      setResult(res);
      toast.success("Sentiment analyzed!");
    } catch (err: unknown) {
      setResult(null);
      setUnavailable(true);
      toast.error(err instanceof Error ? err.message : "Failed to analyze sentiment");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
      <div className="bg-panel border border-slate-200 rounded-2xl p-6">
        <h2 className="text-base font-semibold text-slate-800 mb-4">Analyze Customer Feedback</h2>
        <div className="space-y-4">
          <select className="input-dark" value={campaignId} onChange={(e) => setCampaignId(e.target.value)} aria-label="Campaign">
            {campaigns.length === 0 && <option value="">{campaignsError ? "Could not load campaigns" : "No campaigns available"}</option>}
            {campaigns.map((campaign) => <option key={campaign.id} value={campaign.id}>{campaign.name}</option>)}
          </select>
          <div className="space-y-1.5">
            <label htmlFor="sentiment-texts" className="text-xs font-semibold text-slate-500 uppercase tracking-wide">
              Customer Comments
            </label>
            <textarea
              id="sentiment-texts"
              name="sentiment-texts"
              className="input-dark h-48 resize-none font-mono text-sm leading-relaxed"
              value={manualText}
              onChange={(event) => {
                manualEdited.current = true;
                setManualText(event.target.value);
              }}
              placeholder="Telegram replies are fetched automatically. Add or edit comments here, one per line."
            />
            <p className="text-xs text-slate-500" role="status">
              {comments.length} actual Telegram {comments.length === 1 ? "reply" : "replies"} synced for this campaign
            </p>
          </div>
          <button onClick={handleAnalyze} disabled={loading}
            className="btn-ai w-full py-2.5 rounded-lg font-semibold flex justify-center items-center gap-2">
            {loading ? <Loader2 size={16} className="animate-spin" /> : <MessageSquare size={16} />}
            Analyze Sentiment
          </button>
        </div>
      </div>

      <div className="bg-panel border border-slate-200 rounded-2xl p-6">
        <h2 className="text-base font-semibold text-slate-800 mb-4">Sentiment Results</h2>
        {!result ? (
          <div className="h-48 flex flex-col items-center justify-center text-slate-400 text-sm border-2 border-dashed border-slate-200 rounded-xl gap-2">
            <MessageSquare size={24} className="text-slate-300" />
            {unavailable
              ? "UNAVAILABLE: sentiment model is unavailable"
              : comments.length ? "Run analysis to see model output" : "WAITING: no eligible ACTUAL comments"}
          </div>
        ) : (
          <div className="space-y-5 animate-scale-up">
            <div className="grid grid-cols-3 gap-3">
              <div className="bg-emerald-50 border border-emerald-200 rounded-xl p-3 text-center">
                <div className="text-2xl font-bold text-emerald-700">{result.summary.positive}</div>
                <div className="text-xs text-emerald-600 uppercase mt-0.5 font-medium">Positive</div>
              </div>
              <div className="bg-amber-50 border border-amber-200 rounded-xl p-3 text-center">
                <div className="text-2xl font-bold text-amber-700">{result.summary.neutral}</div>
                <div className="text-xs text-amber-600 uppercase mt-0.5 font-medium">Neutral</div>
              </div>
              <div className="bg-rose-50 border border-rose-200 rounded-xl p-3 text-center">
                <div className="text-2xl font-bold text-rose-700">{result.summary.negative}</div>
                <div className="text-xs text-rose-600 uppercase mt-0.5 font-medium">Negative</div>
              </div>
            </div>

            <div className="space-y-3 max-h-[300px] overflow-y-auto pr-1">
              {result.results.map((r, i) => (
                <div key={i} className="p-3 bg-slate-50 border border-slate-200 rounded-xl space-y-2">
                  <p className="text-sm text-slate-700 italic">&quot;{r.text}&quot;</p>
                  <div className="flex items-center gap-3">
                    <span className={`text-xs px-2 py-0.5 rounded-full font-medium border ${
                      r.label === "positive" ? "bg-emerald-50 text-emerald-700 border-emerald-200" :
                      r.label === "negative" ? "bg-rose-50 text-rose-700 border-rose-200" :
                      "bg-amber-50 text-amber-700 border-amber-200"
                    }`}>
                      {r.label} ({(r.confidence * 100).toFixed(1)}%)
                    </span>
                    <ProvenanceBadge value={r.source_type} />
                    <span className="text-[10px] text-slate-400 font-mono hidden sm:inline">
                      Pos: {r.positive_score.toFixed(2)} | Neg: {r.negative_score.toFixed(2)}
                    </span>
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}


/** Real outcome capture: these ACTUAL labels are what the lead model should be retrained on. */
function LeadOutcome({ leadId, converted, onRecorded }: {
  leadId: string; converted: boolean | null; onRecorded: (converted: boolean) => void;
}) {
  const [saving, setSaving] = useState(false);
  async function record(value: boolean) {
    setSaving(true);
    try {
      await api.leads.recordOutcome(leadId, value);
      onRecorded(value);
      toast.success("Outcome recorded");
    } catch {
      toast.error("Could not record the outcome");
    } finally {
      setSaving(false);
    }
  }
  return (
    <div className="flex flex-wrap items-center gap-2 pt-1">
      <span className="text-xs font-semibold text-slate-500 uppercase tracking-wide">Did this lead convert?</span>
      <button className="btn-secondary px-3 py-1.5 text-xs" disabled={saving} aria-pressed={converted === true}
        onClick={() => record(true)}>Yes, converted</button>
      <button className="btn-secondary px-3 py-1.5 text-xs" disabled={saving} aria-pressed={converted === false}
        onClick={() => record(false)}>No</button>
      {converted !== null && (
        <span className="text-xs text-slate-600">Recorded: {converted ? "converted" : "not converted"}</span>
      )}
    </div>
  );
}
