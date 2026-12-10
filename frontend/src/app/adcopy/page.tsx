"use client";

import { useEffect, useState } from "react";
import toast from "react-hot-toast";
import { Loader2, Megaphone } from "lucide-react";
import { AdCopy, Campaign, api } from "@/lib/api";
import { HumanReviewNotice } from "@/components/ui/HumanReviewNotice";
import { humanReview } from "@/lib/humanReview";
import { AdCopyTab } from "@/components/campaign/CampaignTabs";

export default function AdCopyPage() {
  const [campaigns, setCampaigns] = useState<Campaign[]>([]);
  const [campaignId, setCampaignId] = useState("");
  const [copies, setCopies] = useState<AdCopy[]>([]);
  const [loadingCampaigns, setLoadingCampaigns] = useState(true);
  const [loadingCopies, setLoadingCopies] = useState(false);
  const [generating, setGenerating] = useState(false);
  const [campaignsError, setCampaignsError] = useState<string | null>(null);
  const [copiesError, setCopiesError] = useState<string | null>(null);
  const [kitLanguage, setKitLanguage] = useState("");

  useEffect(() => {
    api.campaigns.list().then((items) => {
      setCampaigns(items);
      if (items.length) setCampaignId(items[0].id);
    }).catch((err: unknown) => {
      setCampaignsError(err instanceof Error ? err.message : "Failed to load campaigns");
      toast.error("Failed to load campaigns");
    })
      .finally(() => setLoadingCampaigns(false));
  }, []);

  useEffect(() => {
    setKitLanguage("");
    if (!campaignId) return;
    api.brandKit.get(campaignId).then((kit) => setKitLanguage(kit.language ?? "")).catch(() => setKitLanguage(""));
  }, [campaignId]);

  useEffect(() => {
    if (!campaignId) {
      setCopies([]);
      return;
    }
    let cancelled = false;
    setLoadingCopies(true);
    setCopiesError(null);
    api.adcopy.getByCampaign(campaignId)
      .then((items) => { if (!cancelled) setCopies(items); })
      .catch((err: unknown) => {
        if (cancelled) return;
        // Do not keep showing the previous campaign's copy under this campaign's name.
        setCopies([]);
        setCopiesError(err instanceof Error ? err.message : "Failed to load ad copy");
        toast.error("Failed to load ad copy");
      })
      .finally(() => { if (!cancelled) setLoadingCopies(false); });
    return () => { cancelled = true; };
  }, [campaignId]);

  const generate = async (platforms: string[], tone: string, language: string) => {
    if (!campaignId) return;
    setGenerating(true);
    try {
      const generated = await api.adcopy.generate(campaignId, platforms, tone, language);
      setCopies((current) => [...current, ...generated]);
      toast.success("Ad copy generated");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "Failed to generate ad copy");
    } finally {
      setGenerating(false);
    }
  };

  // Copy rows carry their language only right after generation; otherwise fall back to the saved brand
  // kit language, and to script detection for any non-Latin text.
  const reviews = copies.map((c) =>
    humanReview({ language: c.language, needsReview: c.needs_human_review, texts: [c.headline, c.body] }));
  const kitReview = humanReview({ language: kitLanguage });
  const flagged = reviews.find((r) => r.needed);
  const reviewLanguage = flagged?.language || (kitReview.needed ? kitReview.language : "");
  const showReview = copies.length > 0 && (!!flagged || kitReview.needed);

  return (
    <div className="space-y-6">
      <header>
        <h1 className="flex items-center gap-3 text-2xl font-bold tracking-tight text-slate-900">
          <span className="flex h-9 w-9 items-center justify-center rounded-lg bg-blue-50">
            <Megaphone size={18} className="text-blue-600" />
          </span>
          Ad Copy Studio
        </h1>
        <p className="mt-1.5 text-sm text-slate-500">Create and manage campaign copy by platform.</p>
      </header>

      <section className="max-w-2xl space-y-2">
        <label htmlFor="adcopy-campaign" className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          Campaign
        </label>
        <select
          id="adcopy-campaign"
          name="adcopy-campaign"
          className="input-dark w-full"
          value={campaignId}
          onChange={(event) => setCampaignId(event.target.value)}
          disabled={!campaigns.length}
        >
          {campaigns.length === 0 && <option value="">{campaignsError ? "Could not load campaigns" : "No campaigns available"}</option>}
          {campaigns.map((campaign) => (
            <option key={campaign.id} value={campaign.id}>{campaign.name}</option>
          ))}
        </select>
      </section>

      {loadingCampaigns || (campaignId && loadingCopies) ? (
        <div className="flex min-h-48 items-center justify-center text-slate-500" role="status">
          <Loader2 size={18} className="animate-spin" />
        </div>
      ) : copiesError ? (
        <div role="alert" className="rounded-xl border border-rose-200 bg-rose-50 p-8 text-center text-sm text-rose-700">
          Could not load ad copy: {copiesError}
        </div>
      ) : campaignsError ? (
        <div role="alert" className="rounded-xl border border-rose-200 bg-rose-50 p-8 text-center text-sm text-rose-700">
          Could not load campaigns: {campaignsError}
        </div>
      ) : !campaignId ? (
        <div className="rounded-xl border-2 border-dashed border-slate-200 bg-panel p-12 text-center text-sm text-slate-500">
          Create a campaign to generate ad copy.
        </div>
      ) : (
        <>
        {showReview && <HumanReviewNotice language={reviewLanguage || undefined} needsReview />}
        <AdCopyTab
          copies={copies}
          campaignId={campaignId}
          onGenerate={generate}
          loading={generating}
        />
        </>
      )}
    </div>
  );
}