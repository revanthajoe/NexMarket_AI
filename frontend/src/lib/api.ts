/**
 * NexMarket AI — API Client
 * Thin wrapper around fetch/axios for all backend calls.
 */

import { SESSION_EXPIRED_MESSAGE } from "@/lib/resilience";

const configuredApiUrl = process.env.NEXT_PUBLIC_API_URL;
let activeBase = (configuredApiUrl || "http://127.0.0.1:8000/api/v1")
  .replace(/^http:\/\/localhost(?=:)/, "http://127.0.0.1");
const FALLBACK_PORTS = [8000, 8001, 8003, 8004, 8005];

const REQUEST_TIMEOUT_MS = 30_000;
const MODEL_REQUEST_TIMEOUT_MS = 180_000;
// AI-heavy endpoints (SDXL poster generation, vision evaluation) need much longer
const AI_REQUEST_TIMEOUT_MS = 7_200_000; // 2 hours

/**
 * GET response cache. Every page fetches with a bare useEffect, so navigating
 * between pages refetched everything from scratch. Entries are short-lived and
 * the whole cache is dropped on any mutation, so a write is never masked by a
 * stale read. In-flight requests are shared, which also collapses the duplicate
 * fetches React strict mode fires on mount.
 */
const GET_CACHE_TTL_MS = 10_000;
const getCache = new Map<string, { at: number; promise: Promise<unknown> }>();

/** Drop all cached GETs. Called automatically on every mutation; call it
 *  manually when data changed server-side without a request from this client
 *  (e.g. after a background pipeline finishes). */
export function invalidateCache() {
  getCache.clear();
}

/** An HTTP error from the backend, keeping the status so callers can react (e.g. 409). */
export class ApiError extends Error {
  readonly status: number;
  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

export function getApiOrigin(): string {
  // Static media (/static/posters/...) is served unauthenticated by the backend
  // directly. When the API base is the same-origin proxy (a relative path such
  // as /api/backend), there is no backend origin to derive, so use the
  // dedicated media origin instead.
  const mediaOrigin = process.env.NEXT_PUBLIC_MEDIA_ORIGIN;
  if (activeBase.startsWith("/")) {
    return (mediaOrigin || "http://127.0.0.1:8000").replace(/\/$/, "");
  }
  try {
    return new URL(activeBase).origin;
  } catch {
    return mediaOrigin || "http://127.0.0.1:8000";
  }
}

async function req<T>(
  path: string,
  options: RequestInit = {},
  timeoutMs: number = REQUEST_TIMEOUT_MS,
): Promise<T> {
  const method = (options.method || "GET").toUpperCase();

  if (method === "GET") {
    const hit = getCache.get(path);
    if (hit && Date.now() - hit.at < GET_CACHE_TTL_MS) {
      return hit.promise as Promise<T>;
    }
    const promise = rawReq<T>(path, options, timeoutMs);
    getCache.set(path, { at: Date.now(), promise });
    // A failed request must not be served from cache on the next call.
    promise.catch(() => getCache.delete(path));
    return promise;
  }

  invalidateCache();
  return rawReq<T>(path, options, timeoutMs);
}

async function rawReq<T>(
  path: string,
  options: RequestInit = {},
  timeoutMs: number = REQUEST_TIMEOUT_MS,
): Promise<T> {
  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await rawReqWithController<T>(path, options, controller);
  } finally {
    clearTimeout(timeoutId);
  }
}

async function rawReqWithController<T>(
  path: string,
  options: RequestInit,
  controller: AbortController,
): Promise<T> {
  let res: Response | null = null;
  let fetchError: unknown = null;

  // Fault tolerance: Automatically scan common ports if local backend shifts
  if (activeBase.match(/(localhost|127\.0\.0\.1):\d+/)) {
    const currentPortMatch = activeBase.match(/(?:localhost|127\.0\.0\.1):(\d+)/);
    const currentPort = currentPortMatch ? parseInt(currentPortMatch[1]) : 8000;
    
    // Always try the known active port first, then fallbacks
    const portsToTry = [...new Set([currentPort, ...FALLBACK_PORTS])];

    for (const port of portsToTry) {
      const testBase = activeBase.replace(/(localhost|127\.0\.0\.1):\d+/, `$1:${port}`);
      const isFormData = options.body && typeof (options.body as any).append === "function";
      
      // We must completely omit Content-Type for FormData so the browser sets the boundary
      const customHeaders: Record<string, string> = { ...(options.headers as Record<string, string>) };
      if (!isFormData) {
        customHeaders["Content-Type"] = "application/json";
      } else {
        delete customHeaders["Content-Type"];
      }

      const fetchOpts = {
        ...options,
        headers: customHeaders,
        signal: controller.signal,
      };

      try {
        res = await fetch(`${testBase}${path}`, fetchOpts);

        // Request connected! Update activeBase so future requests are fast
        activeBase = testBase;
        fetchError = null;
        break;
      } catch (err: unknown) {
        fetchError = err; // Connection refused, try next port
      }
    }
  } else {
    try {
      const isFormData = options.body && typeof (options.body as any).append === "function";
      
      const customHeaders: Record<string, string> = { ...(options.headers as Record<string, string>) };
      if (!isFormData) {
        customHeaders["Content-Type"] = "application/json";
      } else {
        delete customHeaders["Content-Type"];
      }

      const fetchOpts = {
        ...options,
        headers: customHeaders,
        signal: controller.signal,
      };

      res = await fetch(`${activeBase}${path}`, fetchOpts);
    } catch (err: unknown) {
      fetchError = err;
    }
  }

  if (fetchError || !res) {
    const isTimeout = fetchError instanceof DOMException && fetchError.name === "AbortError";
    throw new Error(isTimeout
      ? "Request timed out. Please ensure the backend is running."
      : "Failed to connect to the backend. Please ensure uvicorn is running."
    );
  }

  if (res.status === 401 && activeBase.startsWith("/") && typeof window !== "undefined") {
    // Through the same-origin proxy a 401 means the owner session expired: send the user to sign in
    // again instead of showing every view as empty or broken.
    if (!window.location.pathname.startsWith("/login")) {
      const next = encodeURIComponent(window.location.pathname + window.location.search);
      window.location.assign(`/login?next=${next}`);
    }
    throw new ApiError(401, SESSION_EXPIRED_MESSAGE);
  }

  if (!res.ok) {
    const contentType = res.headers.get("content-type") || "";
    if (contentType.includes("application/json")) {
      const data = await res.json();
      const detail = data?.detail;
      if (Array.isArray(detail)) {
        const message = detail
          .map((item: { loc?: Array<string | number>; msg?: string }) => {
            const field = item.loc?.slice(1).join(".") || "request";
            return `${field}: ${item.msg || "invalid value"}`;
          })
          .join("; ");
        throw new ApiError(res.status, message || `HTTP ${res.status}`);
      }
      if (typeof detail === "string") {
        throw new ApiError(res.status, detail);
      }
      throw new ApiError(res.status, JSON.stringify(data) || `HTTP ${res.status}`);
    }
    const err = await res.text();
    throw new ApiError(res.status, err || `HTTP ${res.status}`);
  }
  // 204 No Content (campaign delete) carries no body — res.json() would throw
  // "Unexpected end of JSON input" on an otherwise successful request.
  if (res.status === 204) return undefined as unknown as T;
  return res.json();
}

/** The one definition of "run the full pipeline" — shared by the new-campaign
 *  auto-run and the campaign detail page's Run Pipeline button. */
export const PIPELINE_STEPS = [
  "poster", "evaluate", "adcopy", "optimize", "post", "analytics",
  "sentiment", "lead_prediction", "forecast", "reward_sync",
];

/** Campaign statuses that mean the pipeline is still working. */
export const PIPELINE_ACTIVE_STATUSES = ["generating"];

/** Ad copy tones the backend accepts. */
export const AD_COPY_TONES = [
  "professional", "casual", "playful", "urgent", "luxury", "inspirational",
];

/** Platform body-text limits, used to warn before publishing. */
export const PLATFORM_CHAR_LIMITS: Record<string, number> = {
  instagram: 2200,
  facebook: 63206,
  telegram: 4096,
  whatsapp: 4096,
  email: 100000,
};

/** Languages supported for poster CTA text and ad copy. Codes must match
 *  the backend's `_CTA_MAP` in app/services/ai/poster_generator.py. */
export const LANGUAGES = [
  { code: "en", label: "English" },
  { code: "hi", label: "हिन्दी (Hindi)" },
  { code: "ta", label: "தமிழ் (Tamil)" },
  { code: "te", label: "తెలుగు (Telugu)" },
  { code: "mr", label: "मराठी (Marathi)" },
  { code: "es", label: "Español" },
  { code: "fr", label: "Français" },
];

// ── Campaigns ────────────────────────────────────────────────────────────────
export const api = {
  campaigns: {
    list: ()                  => req<Campaign[]>("/campaigns/"),
    page: (offset: number, limit: number) =>
      req<{ items: Campaign[]; total: number }>(`/campaigns/page?offset=${offset}&limit=${limit}`),
    get:  (id: string)        => req<Campaign>(`/campaigns/${id}`),
    create: (data: CampaignCreate) =>
      req<Campaign>("/campaigns/", { method: "POST", body: JSON.stringify(data) }),
    edit: (id: string, data: Partial<Omit<CampaignCreate, "budget" | "brand_style">> & {
      budget?: number | null;
      brand_style?: string | null;
    }) =>
      req<Campaign>(`/campaigns/${id}`, { method: "PATCH", body: JSON.stringify(data) }),
    updateStatus: (id: string, status: string) =>
      req(`/campaigns/${id}/status?status_val=${status}`, { method: "PATCH" }),
    delete: (id: string) =>
      req(`/campaigns/${id}`, { method: "DELETE" }),
  },

  posters: {
    getByCampaign: (campaign_id: string) =>
      req<Poster[]>(`/posters/campaign/${campaign_id}`),
    getEvaluations: (poster_id: string) =>
      req<PosterEvaluation[]>(`/posters/${poster_id}/evaluations`),
    getFeedback: (poster_id: string) =>
      req<PosterFeedback[]>(`/posters/${poster_id}/feedback`),
    generate: (campaign_id: string, variations = 1, language?: string, format?: PosterFormatPreset, copy?: PosterCopyChanges, platform?: PosterPlatform) =>
      req<Poster[]>("/posters/generate", {
        method: "POST",
        body: JSON.stringify({ campaign_id, variations, language, format, copy, platform }),
      }, AI_REQUEST_TIMEOUT_MS),
    regenerate: (poster_id: string, changes?: PosterRevision) =>
      req<Poster>(`/posters/${poster_id}/regenerate`, {
        method: "POST",
        body: changes ? JSON.stringify(changes) : undefined,
      }, AI_REQUEST_TIMEOUT_MS),
    evaluate: (poster_id: string) =>
      req<PosterEvaluation>(`/posters/${poster_id}/evaluate`, { method: "POST" }, AI_REQUEST_TIMEOUT_MS),
  },

  adcopy: {
    // Calls the local Qwen model (loads from disk if not already resident) —
    // same class of slow GPU-bound call as poster generation/evaluation below,
    // so it needs the same long timeout instead of the 30s default.
    generate: (campaign_id: string, platforms: string[], tone = "professional", language?: string) =>
      req<AdCopy[]>("/adcopy/generate", {
        method: "POST",
        body: JSON.stringify({ campaign_id, platforms, tone, language }),
      }, AI_REQUEST_TIMEOUT_MS),
    getByCampaign: (campaign_id: string) =>
      req<AdCopy[]>(`/adcopy/${campaign_id}`),
  },

  posting: {
    publish: (data: PostRequest) =>
      req<SocialPost>("/posting/publish", { method: "POST", body: JSON.stringify(data) }),
    // Publishes to several platforms in one call, each on its own SocialPost
    // row — one platform failing never blocks or fails the others.
    publishCampaign: (campaign_id: string, data: CampaignPublishRequest) =>
      req<SocialPost[]>(`/posting/campaign/${campaign_id}/publish`, {
        method: "POST",
        body: JSON.stringify(data),
      }),
    getBycampaign: (campaign_id: string) =>
      req<SocialPost[]>(`/posting/campaign/${campaign_id}`),
    getStatus: (post_id: string) =>
      req<SocialPost>(`/posting/${post_id}`),
    // The backend answers 409 for a post whose delivery is unconfirmed (the platform may already have
    // it); only pass acknowledgeDuplicateRisk after the user has explicitly confirmed.
    retry: (post_id: string, acknowledgeDuplicateRisk = false) =>
      req<SocialPost>(
        `/posting/retry/${post_id}${acknowledgeDuplicateRisk ? "?acknowledge_duplicate_risk=true" : ""}`,
        { method: "POST" },
      ),
    approve: (campaignId: string, platform: string, posterId: string, adCopyId: string) =>
      req<{ approved: boolean; scheduled_post_ids: string[] }>(`/posting/campaign/${campaignId}/approve`, {
        method: "POST",
        body: JSON.stringify({ platform, poster_id: posterId, ad_copy_id: adCopyId }),
      }),
    healthCheck: () => req<Record<string, boolean>>("/posting/health/platforms"),
    integrationsStatus: () =>
      req<Record<string, IntegrationStatus>>("/posting/integrations/status"),
    /** Server-side live-publishing gate state (not a UI setting). */
    liveGate: () => req<LiveGateStatus>("/posting/health/live-gate"),
    syncMetrics: (campaign_id: string) =>
      req<MetricsSyncResult>(`/posting/metrics/sync/${campaign_id}`, { method: "POST" }),
    runScheduled: () =>
      req<{ status: string; published: number }>("/posting/scheduled/run", { method: "POST" }),
  },

  sentiment: {
    analyze: (texts: string[], campaign_id?: string, source_system = "intelligence_hub") =>
      req<SentimentBatchResponse>("/sentiment/analyze", {
        method: "POST",
        body: JSON.stringify({ texts, campaign_id, source_type: "ACTUAL", source_system }),
      }, MODEL_REQUEST_TIMEOUT_MS),
  },

  leads: {
    predict: (data: LeadScoreRequest) =>
      req<LeadScore>("/leads/predict", { method: "POST", body: JSON.stringify(data) }, MODEL_REQUEST_TIMEOUT_MS),
    getByCampaign: (campaign_id: string) =>
      req(`/leads/campaign/${campaign_id}`),
    recordOutcome: (lead_id: string, converted: boolean) =>
      req<LeadScore>(`/leads/${lead_id}/outcome`, { method: "POST", body: JSON.stringify({ converted }) }),
  },

  forecast: {
    create: (campaign_id: string, horizon_days = 7) =>
      req<Forecast>("/forecast/", {
        method: "POST",
        body: JSON.stringify({ campaign_id, horizon_days }),
      }),
    getByCampaign: (campaign_id: string) =>
      req(`/forecast/campaign/${campaign_id}`),
  },

  optimize: {
    run: (campaign_id: string, budget?: number) =>
      req<Optimization>("/optimize/", {
        method: "POST",
        body: JSON.stringify({ campaign_id, budget }),
      }),
  },

  analytics: {
    dashboard: () => req<DashboardSummary>("/analytics/dashboard"),
    getCampaign: (campaign_id: string) =>
      req<AnalyticsEvent[]>(`/analytics/campaign/${campaign_id}`),
    comments: (campaign_id: string) =>
      req<SocialComment[]>(`/analytics/campaign/${campaign_id}/comments`),
    timeseries: (days = 14, campaign_id?: string) =>
      req<EngagementPoint[]>(
        `/analytics/engagement/timeseries?days=${days}` +
        (campaign_id ? `&campaign_id=${encodeURIComponent(campaign_id)}` : "")
      ),
    platforms: (days = 14, campaign_id?: string) =>
      req<PlatformBreakdown[]>(
        `/analytics/engagement/platforms?days=${days}` +
        (campaign_id ? `&campaign_id=${encodeURIComponent(campaign_id)}` : "")
      ),
    trackingStatus: (campaign_id?: string) =>
      req<TrackingStatus>(
        `/analytics/tracking/status` +
        (campaign_id ? `?campaign_id=${encodeURIComponent(campaign_id)}` : "")
      ),
  },

  n8n: {
    trigger: (campaign_id: string, steps: string[] = PIPELINE_STEPS, forcePoster = false) =>
      req<N8nResponse>("/n8n/trigger/campaign", {
        method: "POST",
        body: JSON.stringify({ campaign_id, steps, force_poster: forcePoster }),
      }),
    // Polled on an interval — must bypass the GET cache to see live progress.
    status: (campaign_id: string, runId?: string) =>
      rawReq<N8nStatus>(`/n8n/status/${campaign_id}` + (runId ? `?run_id=${encodeURIComponent(runId)}` : "")),
  },

  brandKit: {
    get: (campaign_id: string) =>
      req<BrandKitInfo>(`/brand-kit/${campaign_id}`),
    // The backend merges rather than replaces, so omitting a field leaves the
    // stored value alone — callers can save just the language without wiping
    // the contact block.
    setMeta: (campaign_id: string, meta: BrandKitMeta) => {
      const form = new FormData();
      (Object.keys(meta) as (keyof BrandKitMeta)[]).forEach((k) => {
        const v = meta[k];
        if (v !== undefined && v !== null) form.append(k, v);
      });
      return req(`/brand-kit/${campaign_id}/meta`, { method: "POST", body: form });
    },
    uploadAsset: (campaign_id: string, asset_type: string, file: File) => {
      const form = new FormData();
      form.append("asset_type", asset_type);
      form.append("file", file);
      return req(`/brand-kit/${campaign_id}/upload`, { method: "POST", body: form });
    },
  },
};

// ── Types ─────────────────────────────────────────────────────────────────────
export interface Campaign {
  click_url?: string | null;
  post_schedule?: string | null;
  id: string;
  name: string;
  product_name: string;
  description: string;
  offer: string;
  target_audience: string;
  campaign_goal: string;
  preferred_platform: string;
  brand_style?: string;
  budget?: number;
  status: string;
  created_at: string;
  updated_at: string;
}

export interface CampaignCreate {
  name: string;
  product_name: string;
  description: string;
  offer: string;
  target_audience: string;
  campaign_goal: string;
  preferred_platform: string;
  brand_style?: string;
  budget?: number;
  post_schedule?: string | null;
  click_url?: string | null;
}

export type PosterPlatform = "instagram" | "facebook" | "telegram" | "whatsapp";
export type PosterFormatPreset = "story" | "square" | "landscape";
export type PosterCopyChanges = Partial<Record<"headline" | "subheadline" | "offer" | "supporting_message" | "cta", string>>;
export type PosterRevision = PosterCopyChanges & {
  layout?: "hero_focused" | "offer_focused" | "lifestyle" | "minimal" | "split_visual";
  visual_style?: string;
  background?: string;
};

export interface Poster {
  id: string;
  campaign_id: string;
  parent_poster_id?: string;
  image_url: string;
  prompt_used?: string;
  provider: string;
  variation_index: number;
  version: number;
  generation_reason?: string;
  improvement_instruction?: string;
  /** Poster language code (from generation metadata) and whether a human should review the copy. */
  language?: string;
  needs_human_review?: boolean;
  background_review?: {
    verdict: "accepted" | "rejected" | "needs_review";
    defects: string[];
  } | null;
  creative_copy?: PosterCopyChanges | null;
  metadata_?: {
    visual_url?: string;
    [key: string]: any;
  };
  created_at: string;
}

export interface PosterEvaluation {
  id: string;
  poster_id: string;
  overall_score: number;
  readability_score: number;
  layout_score: number;
  branding_score: number;
  contrast_score: number;
  cta_score: number;
  visual_appeal_score: number;
  strengths: string[];
  weaknesses: string[];
  suggestions: string[];
  source_type: string;
  source_system?: string;
  model_name?: string;
  model_version?: string;
  is_fallback?: boolean;
  created_at: string;
}

export interface PosterFeedback {
  id: string;
  poster_id: string;
  feedback_type: string;
  feedback_text: string;
  source: string;
  score?: number;
  source_type: string;
  source_system?: string;
  created_at: string;
}

export interface AdCopy {
  id: string;
  campaign_id: string;
  platform: string;
  headline?: string;
  body: string;
  cta_variants: string[];
  hashtags: string[];
  tone?: string;
  /** Set on generate responses only; derived flag: non-English copy needs human review. */
  language?: string;
  needs_human_review?: boolean;
  // True when generation failed (twice) and this is hardcoded English
  // placeholder copy, not a real result in the requested language.
  fallback?: boolean;
  source_type?: string;
  source_system?: string;
  model_name?: string;
  model_version?: string;
  created_at: string;
}

export interface SocialPost {
  id: string;
  campaign_id: string;
  platform: string;
  status: string;
  platform_post_id?: string;
  platform_url?: string;
  scheduled_at?: string;
  posted_at?: string;
  retry_count: number;
  error_message?: string;
  is_mock: boolean;
  created_at: string;
}

export interface PostRequest {
  campaign_id: string;
  platform: string;
  ad_copy_id?: string;
  poster_id?: string;
  scheduled_at?: string;
}

export interface CampaignPublishRequest {
  platforms: string[];
  ad_copy_id?: string;
  poster_id?: string;
  scheduled_at?: string;
}

export interface SentimentBatchResponse {
  results: SentimentResult[];
  summary: { positive: number; negative: number; neutral: number };
}

export interface SentimentResult {
  text: string;
  label: string;
  positive_score: number;
  negative_score: number;
  neutral_score: number;
  confidence: number;
  model_used: string;
  source_type?: string;
  input_source_type?: string;
  model_name?: string;
}

export interface LeadScoreRequest {
  campaign_id: string;
  lead_identifier: string;
  clicks: number;
  views: number;
  time_spent_seconds: number;
  source_platform: string;
  prior_purchases: number;
  device: string;
  age_group: string;
  location_tier: number;
}

export interface LeadScore {
  id?: string;
  /** False: the shipped lead model was not trained on real outcomes; treat scores as indicative. */
  validated_on_real_data?: boolean;
  converted?: boolean | null;
  score: number;
  purchase_probability: number;
  category: string;
  feature_importance?: Record<string, number>;
  source_type?: string;
  source_system?: string;
  model_name?: string;
  model_version?: string;
  is_fallback?: boolean;
}

export interface Forecast {
  campaign_id: string;
  forecast_horizon_days: number;
  predicted_likes: number[];
  predicted_shares: number[];
  predicted_comments: number[];
  predicted_ctr: number[];
  predicted_reach: number[];
  confidence_intervals?: Record<string, { lower: number[]; upper: number[] }>;
  model_version: string;
  source_type?: string;
  history_source?: string;
  source_reference?: string;
  is_fallback?: boolean;
  created_at: string;
}

export interface Optimization {
  recommended_platform: string;
  recommended_time?: string;
  recommended_budget?: number;
  confidence: number;
  reasoning?: string;
  platform_scores?: Record<string, number>;
  source_type?: string;
  algorithm?: string;
  policy_version?: string;
  reward_source?: string;
  analytics_reference?: string;
  created_at: string;
  /** "exploring" until enough ACTUAL impressions exist, then "learned". */
  status?: "exploring" | "learned";
  score_intervals?: Record<string, [number, number]>;
  win_probabilities?: Record<string, number>;
  budget_split?: Record<string, number> | null;
  evidence?: { impressions: number; clicks: number; per_platform?: Record<string, unknown> };
}

export interface DashboardSummary {
  total_campaigns: number;
  active_campaigns: number;
  total_posts: number;
  successful_posts: number;
  avg_engagement_rate: number;
  total_leads: number;
  hot_leads: number;
  /** Analysed-comment sentiment split, counted from stored labels. */
  sentiment_positive: number;
  sentiment_neutral: number;
  sentiment_negative: number;
  sentiment_total: number;
}

export interface AnalyticsEvent {
  date: string;
  platform: string;
  social_post_id?: string | null;
  impressions: number | null;
  clicks: number | null;
  likes: number | null;
  shares: number | null;
  comments: number | null;
  reactions: number | null;
  reach: number | null;
  ctr: number | null;
  spend: number | null;
  is_mock: boolean;
  source_type: string;
}

export interface SocialComment {
  id: string;
  campaign_id: string;
  social_post_id: string;
  text: string;
  timestamp: string | null;
  source_type: string;
  source_system?: string | null;
  sentiment: {
    label: string;
    source_type: string;
    model_name?: string | null;
  } | null;
}

export interface N8nResponse {
  status: string;
  message: string;
  data?: Record<string, unknown>;
}

export interface EngagementPoint {
  date: string;
  impressions: number;
  clicks: number;
  likes: number;
  reach: number;
  is_mock: boolean;
  source_type?: string;
}

export interface PlatformBreakdown {
  platform: string;
  impressions: number | null;
  clicks: number | null;
  tracked_clicks?: number;
  likes: number;
  shares: number;
  comments: number;
  reach: number | null;
  spend: number;
  ctr: number | null;
  engagement_rate: number | null;
  is_mock: boolean;
  source_type?: string;
  last_synced_at: string | null;
}

export interface TrackingStatus {
  campaign_id: string | null;
  event_count: number;
  actual_event_count: number;
  forecast_days?: number;
  published_posts: number;
  mock_event_count: number;
  has_real_data: boolean;
  last_synced_at: string | null;
  last_event_at: string | null;
}

/** Public facts about the account a Meta token reaches. Never contains the token itself. */
export interface IntegrationDetails {
  graph_version?: string;
  account?: { id?: string | null; name?: string | null; username?: string | null };
  token?: { valid: boolean; expires_at: number | null; never_expires: boolean; scopes: string[] };
  token_note?: string;
  token_error?: string;
  publishing_quota?: { used: number | null; total: number | null };
  quota_error?: string;
  error?: string;
}

export interface IntegrationStatus {
  configured: boolean;
  healthy: boolean;
  mode: "live" | "mock";
  details?: IntegrationDetails;
}

export interface LiveGateStatus {
  social_mode: "live" | "mock";
  live_publishing_enabled: boolean;
  auto_publish_live: boolean;
  publishing_blocked: string | null;
}

export interface MetricsSyncResult {
  campaign_id: string;
  posts_checked: number;
  synced: number;
  failed: number;
  mock_sourced: number;
}

export interface N8nStatus {
  run_id?: string | null;
  campaign_id: string;
  status: string;
  /** Derived from the persisted heartbeat, not from elapsed time. Absent on older backends. */
  pipeline_state?: "idle" | "running" | "stalled" | "failed" | "completed";
  current_step?: string | null;
  last_heartbeat_at?: string | null;
  seconds_since_heartbeat?: number | null;
  elapsed_seconds?: number | null;
  failure_reason?: string | null;
  stalled_after_seconds?: number;
  posts: { platform: string; status: string; is_mock: boolean }[];
}

/** Fields accepted by POST /brand-kit/{id}/meta. All optional — merged, not replaced. */
export interface BrandKitMeta {
  language?: string;
  brand_color_hex?: string;
  phone?: string;
  website?: string;
  address_en?: string;
  address_ta?: string;
}

export interface BrandKitInfo {
  campaign_id: string;
  logo?: string;
  partner_logo?: string;
  product?: string;
  product_cutout?: string;
  screenshot?: string;
  approved_background?: string;
  map_image?: string;
  font_regular?: string;
  font_bold?: string;
  language: string;
  brand_color_hex?: string;
  phone?: string;
  website?: string;
  address_en?: string;
  address_ta?: string;
  /** Which poster layout this kit qualifies for. Both are designed layouts. */
  layout: "designed" | "brochure";
  has_contact_details: boolean;
  has_brochure_assets: boolean;
}

/** Asset slots the upload endpoint accepts. */
export const BRAND_ASSET_SLOTS = [
  { key: "logo",           label: "Brand logo",     hint: "Shown in the header band" },
  { key: "partner_logo",   label: "Partner logo",   hint: "Optional second logo, header right" },
  { key: "screenshot", label: "Software screenshot", hint: "Use the actual interface in art-directed posters" },
  { key: "approved_background", label: "Approved background", hint: "A ready-to-use business or property photo" },
  { key: "product_cutout", label: "Product cutout", hint: "Transparent PNG — unlocks the brochure layout" },
  { key: "product",        label: "Product photo",  hint: "Used as the hero if no cutout is set" },
  { key: "map_image",      label: "Map / location", hint: "Thumbnail in the contact footer" },
] as const;
