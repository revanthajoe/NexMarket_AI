"use client";

import { HumanReviewNotice } from "@/components/ui/HumanReviewNotice";
import Link from "next/link";
import { humanReview, languageLabel } from "@/lib/humanReview";
import { parseApiDate } from "@/lib/datetime";
import { useEffect, useState } from "react";
import toast from "react-hot-toast";
import { Loader2, Image as ImageIcon, Zap, Star } from "lucide-react";
import { api, Campaign, Poster, PosterEvaluation } from "@/lib/api";
import type { PosterCopyChanges, PosterFormatPreset, PosterPlatform, PosterRevision, PosterVisualSource } from "@/lib/api";
import { getPosterImageUrl, isMockPoster } from "@/lib/poster";
import { LANGUAGES } from "@/lib/api";

// Mock/error image fallback (same pattern as campaign detail)
function PosterImage({
  src, provider, alt, onClick,
}: {
  src: string; provider: string; alt: string; onClick: () => void;
}) {
  const [errored, setErrored] = useState(false);
  const resolvedSrc = getPosterImageUrl(src);
  const isMock = isMockPoster(provider);

  if (isMock) {
    return (
      <div
        className="aspect-[3/4] bg-slate-50 border-2 border-dashed border-slate-200 rounded-t-lg
                   flex flex-col items-center justify-center gap-2"
      >
        <ImageIcon size={24} className="text-slate-300" />
        <p className="text-xs text-slate-400 font-medium">Mock Provider</p>
        <p className="text-[10px] text-slate-300 font-mono px-4 text-center">No real image generated.</p>
      </div>
    );
  }

  if (errored) {
    return (
      <div
        className="aspect-[3/4] bg-slate-50 border-2 border-dashed border-slate-200 rounded-t-lg
                   flex flex-col items-center justify-center gap-2"
        title="Image unavailable"
      >
        <ImageIcon size={24} className="text-slate-300" />
        <p className="text-xs text-slate-400 font-medium">Unavailable</p>
        <p className="text-[10px] text-slate-300 font-mono">provider: {provider}</p>
      </div>
    );
  }

  return (
    <div
      className="min-h-[180px] bg-slate-100 overflow-hidden relative group cursor-pointer flex items-center justify-center"
      onClick={onClick}
    >
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img
        src={resolvedSrc}
        alt={alt}
        className="w-full h-auto object-contain transition-transform duration-500 group-hover:scale-105"
        onError={() => setErrored(true)}
      />
      <div className="absolute inset-0 bg-ink/50 opacity-0
                      group-hover:opacity-100 transition-opacity duration-300 flex flex-col justify-end p-4">
        <p className="text-xs text-white line-clamp-2">{alt}</p>
      </div>
    </div>
  );
}

const COPY_FIELDS = [
  ["headline", "Headline", 300],
  ["subheadline", "Subheadline", 300],
  ["offer", "Offer", 300],
  ["supporting_message", "Supporting message", 300],
  ["cta", "CTA", 120],
] as const;

function PosterCopyInputs({ values, onChange }: {
  values: PosterCopyChanges;
  onChange: (changes: PosterCopyChanges) => void;
}) {
  return COPY_FIELDS.map(([key, label, maxLength]) => (
    <label key={key} className="block text-sm">
      {label}
      <input className="input-dark w-full" value={values[key] ?? ""}
        maxLength={maxLength} onChange={(event) => onChange({ ...values, [key]: event.target.value })} />
    </label>
  ));
}

export default function PosterGalleryPage() {
  const [campaigns, setCampaigns] = useState<Campaign[]>([]);
  const [platform, setPlatform] = useState<PosterPlatform | "">("");
  const [format, setFormat] = useState<PosterFormatPreset | "">("");
  const [visualSource, setVisualSource] = useState<PosterVisualSource>("auto");
  const [draftCopy, setDraftCopy] = useState<PosterCopyChanges>({});
  const [editingPoster, setEditingPoster] = useState<string | null>(null);
  const [revision, setRevision] = useState<PosterRevision>({});
  const [revising, setRevising] = useState(false);
  const [selectedCampaign, setSelectedCampaign] = useState<string>("");
  const [posters, setPosters] = useState<Poster[]>([]);
  const [loading, setLoading] = useState(false);
  const [generating, setGenerating] = useState(false);
  const [evaluations, setEvaluations] = useState<Record<string, PosterEvaluation>>({});
  const [lightbox, setLightbox] = useState<string | null>(null);
  const [language, setLanguage] = useState("en");
  const [campaignsError, setCampaignsError] = useState<string | null>(null);
  const [postersError, setPostersError] = useState<string | null>(null);

  useEffect(() => {
    if (!lightbox) return;
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") setLightbox(null); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [lightbox]);

  useEffect(() => {
    api.campaigns.list().then((res) => {
      setCampaigns(res);
      if (res.length > 0) setSelectedCampaign(res[0].id);
    }).catch((err: unknown) => {
      setCampaignsError(err instanceof Error ? err.message : "Failed to load campaigns");
      toast.error("Failed to load campaigns");
    });
  }, []);

  useEffect(() => {
    if (!selectedCampaign) return;
    api.brandKit.get(selectedCampaign)
      .then((kit) => { if (kit.language) setLanguage(kit.language); })
      .catch(() => {});
  }, [selectedCampaign]);

  useEffect(() => {
    if (!selectedCampaign) return;
    setLoading(true);
    setPostersError(null);
    let cancelled = false;
    api.posters.getByCampaign(selectedCampaign)
      .then(async (items) => {
        const real = items.filter((poster) => !isMockPoster(poster.provider));
        if (cancelled) return;
        setPosters(real);
        // Scores are stored server-side; without this every reload showed "Run Vision AI
        // Evaluation" again for posters that had already been evaluated.
        const found = await Promise.all(
          real.map((poster) => api.posters.getEvaluations(poster.id).then((list) => [poster.id, list] as const).catch(() => null)),
        );
        if (cancelled) return;
        const stored: Record<string, PosterEvaluation> = {};
        for (const entry of found) {
          if (entry && entry[1].length) stored[entry[0]] = entry[1][entry[1].length - 1];
        }
        setEvaluations((prev) => ({ ...stored, ...prev }));
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        // Do not keep showing the previous campaign's posters under this campaign's name.
        setPosters([]);
        setPostersError(err instanceof Error ? err.message : "Failed to load posters");
        toast.error("Failed to load posters");
      })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [selectedCampaign]);

  const handleGenerate = async () => {
    if (!selectedCampaign) return;
    setGenerating(true);
    try {
      const copy = Object.fromEntries(Object.entries(draftCopy).filter(([, value]) => value.trim()));
      const options = [format || undefined, copy, platform || undefined] as const;
      const newPosters = visualSource !== "auto"
        ? await api.posters.generate(selectedCampaign, 1, language, ...options, visualSource)
        : format || platform || Object.keys(copy).length
          ? await api.posters.generate(selectedCampaign, 1, language, ...options)
          : await api.posters.generate(selectedCampaign, 1, language);
      setPosters((prev) => [...newPosters, ...prev]);
      toast.success("Poster generated successfully");
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to generate poster");
    } finally {
      setGenerating(false);
    }
  };

  const handleEvaluate = async (posterId: string) => {
    try {
      const evaluation = await api.posters.evaluate(posterId);
      setEvaluations((prev) => ({ ...prev, [posterId]: evaluation }));
      toast.success("Vision evaluation complete");
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to evaluate poster");
    }
  };

  return (
    <div className="space-y-8">
      {/* Header */}
      <div className="flex items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-slate-900 tracking-tight flex items-center gap-3">
            <div className="w-9 h-9 rounded-xl bg-blue-50 flex items-center justify-center">
              <ImageIcon size={18} className="text-blue-600" />
            </div>
            Creative Poster Studio
          </h1>
          <p className="text-slate-500 mt-1.5 text-sm">
            Create and revise campaign posters with brand assets or SDXL artwork.
          </p>
        </div>
      </div>

      {/* Controls */}
      <div className="bg-panel border border-slate-200 rounded-2xl p-5 animate-fade-in-up">
        <div className="grid grid-cols-1 md:grid-cols-[minmax(220px,1fr)_auto_minmax(180px,1fr)] gap-4 items-end">
          <div className="min-w-0 space-y-1.5">
            <label htmlFor="poster-campaign" className="text-xs font-semibold text-slate-500 uppercase tracking-wide">
              Campaign
            </label>
            <select
              id="poster-campaign"
              name="poster-campaign"
              className="input-dark w-full min-w-0"
              value={selectedCampaign}
              onChange={(e) => {
                setSelectedCampaign(e.target.value);
                setEditingPoster(null);
                setDraftCopy({});
              }}
            >
              {campaigns.length === 0 && <option value="">{campaignsError ? "Could not load campaigns" : "No campaigns available"}</option>}
              {campaigns.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
            </select>
          </div>
          <button
            onClick={handleGenerate}
            disabled={generating || !selectedCampaign}
            className="btn-ai px-6 py-2.5 rounded-lg font-semibold flex items-center justify-center gap-2 w-full md:w-auto whitespace-nowrap"
          >
            {generating ? <Loader2 size={15} className="animate-spin" /> : <Zap size={15} />}
            Generate New Visual
          </button>
          <select
            id="poster-gallery-language"
            name="poster-gallery-language"
            value={language}
            onChange={(e) => setLanguage(e.target.value)}
            className="input-dark w-full min-w-0 px-3 py-2.5 rounded-xl text-sm"
            aria-label="Poster language"
          >
            {LANGUAGES.map((item) => <option key={item.code} value={item.code}>{item.label}</option>)}
          </select>
        </div>
        <label className="block text-sm mt-3">
          Poster platform
          <select className="input-dark w-full" value={platform}
            onChange={(event) => setPlatform(event.target.value as PosterPlatform | "")}>
            <option value="">Campaign platform</option>
            <option value="instagram">Instagram</option>
            <option value="facebook">Facebook</option>
            <option value="telegram">Telegram</option>
            <option value="whatsapp">WhatsApp</option>
          </select>
        </label>
        <label className="block text-sm mt-3">
          Poster format
          <select className="input-dark w-full" value={format}
            onChange={(event) => setFormat(event.target.value as PosterFormatPreset | "")}>
            <option value="">Platform default</option>
            <option value="story">Portrait story (540 ? 960)</option>
            <option value="square">Square feed (600 ? 600)</option>
            <option value="landscape">Landscape (640 ? 360)</option>
          </select>
        </label>
        <label className="block text-sm mt-3">
          Visual source
          <select className="input-dark w-full" value={visualSource}
            onChange={(event) => setVisualSource(event.target.value as PosterVisualSource)}>
            <option value="auto">Prefer brand assets</option>
            <option value="asset">Use brand assets only</option>
            <option value="generate">Generate artwork with SDXL</option>
          </select>
        </label>
        {selectedCampaign && <Link className="text-sm underline" href={`/campaign/${selectedCampaign}`}>Manage campaign brand assets</Link>}
        <details className="mt-3">
          <summary>Customize poster copy</summary>
          <PosterCopyInputs values={draftCopy} onChange={setDraftCopy} />
        </details>
      </div>

      {(() => {
        const flagged = posters.map((p) => humanReview({ language: p.language ?? p.metadata_?.language, needsReview: p.needs_human_review })).find((r) => r.needed);
        return flagged ? <HumanReviewNotice language={flagged.language} needsReview /> : null;
      })()}

      {/* Gallery */}
      {loading ? (
        <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-4 gap-5">
          {Array.from({ length: 4 }).map((_, i) => (
            <div key={i} className="bg-panel border border-slate-200 rounded-xl overflow-hidden">
              <div className="aspect-[3/4] shimmer" />
              <div className="p-4 space-y-2">
                <div className="h-3 w-24 rounded shimmer" />
                <div className="h-8 rounded shimmer" />
              </div>
            </div>
          ))}
        </div>
      ) : campaignsError || postersError ? (
        <div role="alert" className="bg-rose-50 border border-rose-200 rounded-xl p-8 text-center text-sm text-rose-700">
          {campaignsError ? "Could not load campaigns" : "Could not load posters"}: {campaignsError || postersError}
        </div>
      ) : posters.length === 0 ? (
        <div className="bg-panel border-2 border-dashed border-slate-200 rounded-xl p-16 text-center animate-fade-in-up">
          <ImageIcon size={36} className="text-slate-300 mx-auto mb-4" />
          <p className="text-slate-500 font-medium">No posters generated for this campaign yet.</p>
          <p className="text-slate-400 text-xs mt-1">Use &quot;Generate New Visual&quot; to create AI marketing posters.</p>
        </div>
      ) : (
        <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-4 gap-5">
          {posters.map((p, i) => {
            const ev = evaluations[p.id] || p.metadata_?.evaluation;
            return (
              <div
                key={p.id}
                className="bg-panel border border-slate-200 rounded-xl overflow-hidden
                           hover:shadow-card-hover hover:-translate-y-0.5 transition-all duration-150 animate-fade-in-up"
                style={{ animationDelay: `${i * 60}ms` }}
              >
                <PosterImage
                  src={p.image_url}
                  provider={p.provider}
                  alt={p.prompt_used || "AI Poster"}
                  onClick={() => setLightbox(getPosterImageUrl(p.image_url))}
                />
                <div className="p-4 space-y-3">
                  <div className="flex items-center justify-between">
                    <span className="text-xs text-slate-400 font-mono">provider: {p.provider}</span>
                    <span className="text-xs text-slate-400">{parseApiDate(p.created_at).toLocaleDateString()}</span>
                  </div>
                  {(() => {
                    const r = humanReview({ language: p.language ?? p.metadata_?.language, needsReview: p.needs_human_review });
                    return r.needed ? (
                      <span className="inline-block text-[10px] font-semibold text-amber-800 bg-amber-50 border border-amber-300 rounded px-1.5 py-0.5">
                        Needs human review{r.language ? ` (${languageLabel(r.language)})` : ""}
                      </span>
                    ) : null;
                  })()}

                  {(p.provider.startsWith("local-sdxl") || p.provider === "local-composed-art-directed") && (
                    editingPoster === p.id ? (
                      <form className="space-y-2" onSubmit={async (event) => {
                        event.preventDefault();
                        setRevising(true);
                        try {
                          const original = p.creative_copy ?? {};
                          const changes = Object.fromEntries(Object.entries(revision).filter(([key, value]) =>
                            value !== undefined && value !== original[key as keyof PosterCopyChanges] && (value !== "" || key === "subheadline" || key === "supporting_message"),
                          )) as PosterRevision;
                          const revised = await api.posters.regenerate(p.id, changes);
                          setPosters((items) => items.some((item) => item.id === p.id) ? [revised, ...items] : items);
                          setEditingPoster(null);
                        } catch (error) {
                          toast.error(error instanceof Error ? error.message : "Failed to revise poster");
                        } finally {
                          setRevising(false);
                        }
                      }}>
                        <PosterCopyInputs values={revision} onChange={setRevision} />
                        <label className="block text-sm">
                          Layout
                          <select className="input-dark w-full" value={revision.layout ?? ""}
                            onChange={(event) => setRevision({ ...revision, layout: (event.target.value || undefined) as PosterRevision["layout"] })}>
                            <option value="">Keep current layout</option>
                            <option value="hero_focused">Text above visual</option>
                            <option value="offer_focused">Text below visual</option>
                            <option value="lifestyle">Centered text</option>
                          </select>
                        </label>
                        <label className="flex items-center gap-2 text-sm">
                          <input type="checkbox" checked={revision.use_latest_logo ?? false}
                            onChange={(event) => setRevision({ ...revision, use_latest_logo: event.target.checked ? true : undefined })} />
                          Use current brand kit logo
                        </label>
                        <label className="block text-sm">
                          Export format
                          <select className="input-dark w-full" value={revision.format ?? ""}
                            onChange={(event) => setRevision({ ...revision, format: (event.target.value || undefined) as PosterFormatPreset | undefined })}>
                            <option value="">Keep current format</option>
                            <option value="story">Portrait story</option>
                            <option value="square">Square feed</option>
                            <option value="landscape">Landscape</option>
                          </select>
                        </label>
                        <label className="block text-sm">
                          New visual style
                          <input className="input-dark w-full" maxLength={200} value={revision.visual_style ?? ""}
                            onChange={(event) => setRevision({ ...revision, visual_style: event.target.value })} />
                        </label>
                        <label className="block text-sm">
                          New background direction
                          <input className="input-dark w-full" maxLength={300} value={revision.background ?? ""}
                            onChange={(event) => setRevision({ ...revision, background: event.target.value })} />
                        </label>
                        <button type="submit" disabled={revising}>Save revision</button>
                        <button type="button" disabled={revising} onClick={() => setEditingPoster(null)}>Cancel</button>
                      </form>
                    ) : (
                      <button type="button" onClick={() => {
                        const copy = p.creative_copy ?? {};
                        setRevision(Object.fromEntries(COPY_FIELDS.flatMap(([key]) =>
                          typeof copy[key] === "string" ? [[key, copy[key]]] : [],
                        )));
                        setEditingPoster(p.id);
                      }}>Revise poster</button>
                    )
                  )}

                  {p.background_review?.verdict === "needs_review" && (
                    <p className="text-xs text-amber-700">Background needs review</p>
                  )}
                  {p.visual_source === "text_only" && (
                    <p className="text-xs text-amber-700">Text-only draft. Add a visual for the final export.</p>
                  )}
                  {!ev ? (
                    <button
                      onClick={() => handleEvaluate(p.id)}
                      className="w-full py-2 rounded-lg text-xs font-medium bg-blue-50 text-blue-700
                                 hover:bg-blue-100 border border-blue-200 transition-colors flex items-center justify-center gap-1.5"
                    >
                      <Star size={11} />
                      Run Vision AI Evaluation
                    </button>
                  ) : (
                    <div className="bg-slate-50 rounded-lg p-3 border border-slate-200">
                      <div className="flex justify-between items-center mb-1.5">
                        <span className="text-xs text-slate-500 font-medium">Vision Score</span>
                        <span className={`text-sm font-bold ${
                          ev.overall_score >= 80 ? "text-emerald-600" :
                          ev.overall_score >= 60 ? "text-amber-600" : "text-rose-600"
                        }`}>
                          {ev.is_fallback ? "Unscored" : `${ev.overall_score}/100`}
                        </span>
                      </div>
                      <div className="text-[10px] uppercase tracking-wide text-slate-400 mb-2">
                        {ev.source_type || "UNKNOWN"}{ev.is_fallback ? " · FALLBACK" : ""}
                      </div>
                      {ev.is_fallback && (
                        <p className="text-[11px] text-amber-700 mb-2">
                          This poster is unscored.{" "}
                          <button type="button" onClick={() => handleEvaluate(p.id)}>Run vision evaluation</button>
                        </p>
                      )}
                      <div className="h-1.5 bg-slate-200 rounded-full overflow-hidden">
                        <div
                          className={`h-full rounded-full ${
                            ev.overall_score >= 80 ? "bg-emerald-500" :
                            ev.overall_score >= 60 ? "bg-amber-500" : "bg-rose-500"
                          }`}
                          style={{ width: `${ev.overall_score}%` }}
                        />
                      </div>
                    </div>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Lightbox */}
      {lightbox && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Poster preview"
          className="fixed inset-0 z-[100] flex items-center justify-center bg-black/75 backdrop-blur-sm"
          onClick={() => setLightbox(null)}
        >
          <div
            className="relative max-w-4xl max-h-[90vh] w-full mx-4 animate-scale-up"
            onClick={(e) => e.stopPropagation()}
          >
            <button
              onClick={() => setLightbox(null)}
              className="absolute -top-10 right-0 text-white/80 hover:text-white text-sm flex items-center gap-1.5"
            >
              <span className="text-xl leading-none">✕</span> Close
            </button>
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src={lightbox}
              alt="Full resolution"
              className="w-full h-auto max-h-[85vh] object-contain rounded-xl shadow-2xl"
            />
          </div>
        </div>
      )}
    </div>
  );
}
