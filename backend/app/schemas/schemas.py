"""Pydantic v2 schemas — request/response contracts for all endpoints."""
from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Dict, List, Literal, Optional

from pydantic import AfterValidator, BaseModel, Field, computed_field, field_validator, model_validator
from urllib.parse import urlsplit

from app.utils.timeutil import to_naive_utc

# Incoming timestamps: offset-aware values are converted to UTC, naive ones are already UTC.
UtcDateTime = Annotated[datetime, AfterValidator(to_naive_utc)]


# ─── Campaign ────────────────────────────────────────────────────────────────

class CampaignCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=255)
    product_name: str = Field(..., min_length=2, max_length=255)
    description: str = Field(..., min_length=10)
    offer: str = Field(..., min_length=5, max_length=500)
    target_audience: str = Field(..., min_length=5, max_length=500)
    campaign_goal: str = Field(..., max_length=255)
    preferred_platform: str = Field(..., pattern="^(instagram|facebook|telegram|whatsapp|all)$")
    brand_style: Optional[str] = Field(default=None, max_length=255)
    budget: Optional[float] = Field(None, ge=0)
    post_schedule: Optional[UtcDateTime] = None
    click_url: Optional[str] = Field(default=None, max_length=2048)

    @field_validator("click_url")
    @classmethod
    def validate_click_url(cls, value):
        if value is None:
            return None
        url = urlsplit(value)
        if (url.scheme != "https" or not url.hostname or url.username is not None
                or "\\" in value or any(c.isspace() or ord(c) < 32 for c in value)):
            raise ValueError("Campaign link must be an HTTPS URL without credentials")
        return value


class CampaignUpdate(CampaignCreate):
    name: Optional[str] = Field(default=None, min_length=2, max_length=255)
    product_name: Optional[str] = Field(default=None, min_length=2, max_length=255)
    description: Optional[str] = Field(default=None, min_length=10)
    offer: Optional[str] = Field(default=None, min_length=5, max_length=500)
    target_audience: Optional[str] = Field(default=None, min_length=5, max_length=500)
    campaign_goal: Optional[str] = Field(default=None, max_length=255)
    preferred_platform: Optional[str] = Field(default=None, pattern="^(instagram|facebook|telegram|whatsapp|all)$")

    @model_validator(mode="after")
    def prevent_clearing_required_fields(self):
        for field, value in self.model_dump(exclude_unset=True).items():
            if value is None and CampaignCreate.model_fields[field].is_required():
                raise ValueError(f"{field} cannot be null")
        return self


class CampaignRead(BaseModel):
    id: str
    name: str
    product_name: str
    description: str
    offer: str
    target_audience: str
    campaign_goal: str
    preferred_platform: str
    brand_style: Optional[str]
    budget: Optional[float]
    post_schedule: Optional[datetime] = None
    click_url: Optional[str] = None
    status: str
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class CampaignSummary(BaseModel):
    id: str
    name: str
    status: str
    preferred_platform: str
    product_name: str
    campaign_goal: str
    created_at: datetime

    model_config = {"from_attributes": True}


class CampaignPage(BaseModel):
    items: list[CampaignSummary]
    total: int


# ─── Poster ──────────────────────────────────────────────────────────────────

class PosterCopyChanges(BaseModel):
    headline: Optional[str] = Field(None, min_length=1, max_length=300)
    subheadline: Optional[str] = Field(None, max_length=300)
    supporting_message: Optional[str] = Field(None, max_length=300)
    offer: Optional[str] = Field(None, min_length=1, max_length=300)
    cta: Optional[str] = Field(None, min_length=1, max_length=120)

    @field_validator("headline", "offer", "cta")
    @classmethod
    def required_copy_cannot_be_blank(cls, value):
        if value is not None and not value.strip():
            raise ValueError("Headline, offer and CTA edits cannot be blank")
        return value


class PosterRevisionRequest(PosterCopyChanges):
    model_config = {"extra": "forbid"}

    use_latest_logo: Optional[Literal[True]] = None
    format: Optional[Literal["story", "square", "landscape"]] = None
    layout: Optional[Literal["hero_focused", "offer_focused", "lifestyle", "minimal", "split_visual"]] = None
    visual_style: Optional[str] = Field(None, min_length=1, max_length=200)
    background: Optional[str] = Field(None, min_length=1, max_length=300)

    @field_validator("visual_style", "background")
    @classmethod
    def art_direction_cannot_be_blank(cls, value):
        if value is not None and not value.strip():
            raise ValueError("Visual direction cannot be blank")
        return value


class PosterGenerateRequest(BaseModel):
    format: Optional[Literal["story", "square", "landscape"]] = None
    visual_source: Literal["auto", "asset", "generate"] = "auto"
    platform: Optional[Literal["instagram", "facebook", "telegram", "whatsapp"]] = None
    copy_overrides: Optional[PosterCopyChanges] = Field(None, alias="copy")
    campaign_id: str
    variations: int = Field(1, ge=1, le=4)
    style_override: Optional[str] = None
    seed: Optional[int] = Field(
        None,
        description="Pin the SDXL seed to exactly reproduce a prior poster. Omit for a fresh deterministic-per-variation seed.",
    )
    language: Optional[str] = Field(
        None,
        description="Poster language code (en/hi/ta/te/mr/es/fr). Overrides the saved brand kit language for this request.",
    )


def language_needs_human_review(language: Optional[str]) -> bool:
    """AI-written copy in any language other than English should be read by a fluent human
    before publishing (the local LLM is documented as unreliable for hi/ta/te).
    An unknown language is not flagged here; the UI falls back to script detection."""
    code = (language or "").strip().lower().replace("_", "-").split("-")[0]
    return bool(code) and code != "en"


class PosterRead(BaseModel):
    id: str
    campaign_id: str
    parent_poster_id: Optional[str] = None
    image_url: str
    prompt_used: Optional[str]
    provider: str
    variation_index: int
    version: int = 1
    generation_reason: Optional[str] = None
    improvement_instruction: Optional[str] = None
    model_version_id: Optional[str] = None
    created_at: datetime
    # Read from the ORM `metadata_` JSON only to derive the fields below; never serialised.
    metadata_: Optional[dict] = Field(None, exclude=True)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def language(self) -> Optional[str]:
        return (self.metadata_ or {}).get("language")

    @computed_field
    @property
    def creative_copy(self) -> Optional[dict[str, str]]:
        spec = (self.metadata_ or {}).get("creative_spec")
        if not spec:
            return None
        return {key: spec[key] for key in ("headline", "subheadline", "supporting_message", "offer", "cta")
                if key in spec}

    @computed_field
    @property
    def visual_source(self) -> Optional[str]:
        return (self.metadata_ or {}).get("visual_source")

    @computed_field  # type: ignore[prop-decorator]
    @property
    def background_review(self) -> Optional[dict[str, Any]]:
        value = (self.metadata_ or {}).get("background_evaluation")
        if not value:
            return None
        return {"verdict": value["verdict"], "defects": value["defects"]}

    @computed_field  # type: ignore[prop-decorator]
    @property
    def needs_human_review(self) -> bool:
        return language_needs_human_review(self.language)

    model_config = {"from_attributes": True, "protected_namespaces": ()}


class PosterFeedbackCreate(BaseModel):
    feedback_type: str = Field(default="QUALITY", max_length=50)
    feedback_text: str = Field(..., min_length=1)
    source: str = Field(default="SYSTEM", max_length=50)
    score: Optional[float] = Field(None, ge=0, le=100)
    source_type: str = Field(default="UNKNOWN", max_length=20)
    source_system: Optional[str] = None
    model_name: Optional[str] = None
    model_version: Optional[str] = None
    model_version_id: Optional[str] = None
    is_fallback: Optional[bool] = None

    model_config = {"protected_namespaces": ()}


class PosterFeedbackRead(BaseModel):
    id: str
    poster_id: str
    feedback_type: str
    feedback_text: str
    source: str
    score: Optional[float]
    source_type: str
    source_system: Optional[str]
    model_name: Optional[str]
    model_version: Optional[str]
    is_fallback: Optional[bool]
    created_at: datetime

    model_config = {"from_attributes": True, "protected_namespaces": ()}


# ─── Poster Evaluation ───────────────────────────────────────────────────────

class PosterEvaluationRead(BaseModel):
    id: str
    poster_id: str
    overall_score: float
    readability_score: float
    layout_score: float
    branding_score: float
    contrast_score: float
    cta_score: float
    visual_appeal_score: float
    strengths: Optional[List[str]]
    weaknesses: Optional[List[str]]
    suggestions: Optional[List[str]]
    source_type: str
    source_system: Optional[str]
    model_name: Optional[str]
    model_version: Optional[str]
    is_fallback: Optional[bool]
    model_version_id: Optional[str]
    created_at: datetime

    model_config = {"from_attributes": True, "protected_namespaces": ()}


# ─── Ad Copy ─────────────────────────────────────────────────────────────────

class AdCopyGenerateRequest(BaseModel):
    campaign_id: str
    platforms: List[str] = Field(
        default=["instagram", "facebook", "telegram", "whatsapp", "email"],
        min_length=1,
    )
    tone: Optional[str] = "professional"
    language: Optional[str] = Field(
        None,
        max_length=32,
        description="Ad copy language code (en/hi/ta/te/mr/es/fr). Falls back to the campaign's brand kit language.",
    )

    @field_validator("platforms")
    @classmethod
    def validate_platforms(cls, platforms: List[str]) -> List[str]:
        allowed = {"instagram", "facebook", "telegram", "whatsapp", "email"}
        invalid = sorted(set(platforms) - allowed)
        if invalid:
            raise ValueError(f"Unsupported ad-copy platform(s): {', '.join(invalid)}")
        return platforms


class AdCopyRead(BaseModel):
    id: str
    campaign_id: str
    platform: str
    headline: Optional[str]
    body: str
    cta_variants: Optional[List[str]]
    hashtags: Optional[List[str]]
    tone: Optional[str]
    # True when Qwen's output failed to parse as JSON and this row is the
    # hardcoded English placeholder rather than a real generation result.
    fallback: bool = False
    source_type: str = "UNKNOWN"
    source_system: Optional[str] = None
    model_name: Optional[str] = None
    model_version: Optional[str] = None
    model_version_id: Optional[str] = None
    created_at: datetime
    language: Optional[str] = None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def needs_human_review(self) -> bool:
        return language_needs_human_review(self.language)

    model_config = {"from_attributes": True, "protected_namespaces": ()}


# ─── Sentiment ───────────────────────────────────────────────────────────────

class SentimentRequest(BaseModel):
    texts: List[str] = Field(..., min_length=1)
    campaign_id: Optional[str] = None
    source_type: str = Field(default="UNKNOWN", max_length=20)
    source_system: Optional[str] = None
    source_reference: Optional[str] = None


class SentimentResultRead(BaseModel):
    text: str
    label: str
    positive_score: float
    negative_score: float
    neutral_score: float
    confidence: float
    model_used: str
    source_type: str = "UNKNOWN"
    input_source_type: str = "UNKNOWN"
    source_system: Optional[str] = None
    model_name: Optional[str] = None
    model_version: Optional[str] = None

    model_config = {"protected_namespaces": ()}


class SentimentBatchResponse(BaseModel):
    results: List[SentimentResultRead]
    summary: Dict[str, int]


# ─── Lead Score ──────────────────────────────────────────────────────────────

class LeadScoreRequest(BaseModel):
    campaign_id: str
    lead_identifier: str = Field(..., min_length=1, max_length=255)
    clicks: int = Field(0, ge=0)
    views: int = Field(0, ge=0)
    time_spent_seconds: float = Field(0.0, ge=0)
    source_platform: str = "unknown"
    prior_purchases: int = Field(0, ge=0)
    device: str = "desktop"
    age_group: str = "25-34"
    location_tier: int = Field(1, ge=1, le=3)  # 1=metro, 2=city, 3=rural


class LeadScoreRead(BaseModel):
    id: Optional[str] = None
    score: float
    purchase_probability: float
    category: str
    feature_importance: Optional[Dict[str, float]]
    source_type: str = "UNKNOWN"
    source_system: Optional[str] = None
    model_name: Optional[str] = None
    model_version: Optional[str] = None
    is_fallback: Optional[bool] = None
    model_version_id: Optional[str] = None
    # The shipped lead model has no real training data behind it; the UI says so.
    validated_on_real_data: bool = False
    converted: Optional[bool] = None

    model_config = {"from_attributes": True, "protected_namespaces": ()}


class LeadOutcomeRequest(BaseModel):
    converted: bool


# ─── Engagement Forecast ─────────────────────────────────────────────────────

class ForecastRequest(BaseModel):
    campaign_id: str
    horizon_days: int = Field(7, ge=1, le=30)


class ForecastRead(BaseModel):
    # The LSTM artifact has no real training data behind it; the UI labels forecasts as indicative.
    validated_on_real_data: bool = False
    campaign_id: str
    forecast_horizon_days: int
    predicted_likes: List[float]
    predicted_shares: List[float]
    predicted_comments: List[float]
    predicted_ctr: List[float]
    predicted_reach: List[float]
    confidence_intervals: Optional[Dict[str, Any]]
    model_version: str
    source_type: str = "UNKNOWN"
    history_source: str = "UNKNOWN"
    source_reference: Optional[str] = None
    is_fallback: Optional[bool] = None
    model_version_id: Optional[str] = None
    created_at: datetime

    model_config = {
        "protected_namespaces": (),
        "from_attributes": True
    }


# ─── Optimization ────────────────────────────────────────────────────────────

class OptimizationRequest(BaseModel):
    campaign_id: str
    budget: Optional[float] = None


class OptimizationRead(BaseModel):
    id: Optional[str] = None
    campaign_id: Optional[str] = None
    recommended_platform: str
    recommended_time: Optional[str]
    recommended_budget: Optional[float]
    confidence: float
    reasoning: Optional[str]
    platform_scores: Optional[Dict[str, float]]
    source_type: str = "UNKNOWN"
    algorithm: Optional[str] = None
    policy_version: Optional[str] = None
    reward_source: Optional[str] = None
    analytics_reference: Optional[str] = None
    reward: Optional[float] = None
    bandit_updated: bool = False
    created_at: datetime
    # Computed per request (not stored): how much real data backs the recommendation.
    status: Optional[str] = None
    score_intervals: Optional[Dict[str, List[float]]] = None
    win_probabilities: Optional[Dict[str, float]] = None
    budget_split: Optional[Dict[str, float]] = None
    evidence: Optional[Dict[str, Any]] = None

    model_config = {"from_attributes": True}


# ─── Social Posting ──────────────────────────────────────────────────────────

# Kept in sync with posting_service.SUPPORTED_PLATFORMS. Telegram and WhatsApp
# were added here too — without it the pattern silently 422s a platform the
# adapter layer fully supports.
_PLATFORM_PATTERN = "^(instagram|facebook|telegram|whatsapp)$"


class PostRequest(BaseModel):
    campaign_id: str
    platform: str = Field(..., pattern=_PLATFORM_PATTERN)
    ad_copy_id: Optional[str] = None
    poster_id: Optional[str] = None
    scheduled_at: Optional[UtcDateTime] = None


class CreativeApprovalRequest(BaseModel):
    platform: str = Field(..., pattern=_PLATFORM_PATTERN)
    poster_id: str
    ad_copy_id: str


def _dedupe_platforms(platforms):
    """Collapse repeated platforms (keeping order): ["telegram"] * 40 must not mean 40 posts."""
    if platforms is None:
        return None
    return list(dict.fromkeys(platforms))


class CampaignPublishRequest(BaseModel):
    """Publish one campaign to several platforms in a single call."""

    platforms: List[str] = Field(..., min_length=1, max_length=16)
    ad_copy_id: Optional[str] = None
    poster_id: Optional[str] = None
    scheduled_at: Optional[UtcDateTime] = None

    @field_validator("platforms")
    @classmethod
    def _unique_platforms(cls, value: List[str]) -> List[str]:
        return _dedupe_platforms(value)


class PostStatusRead(BaseModel):
    id: str
    campaign_id: str
    platform: str
    status: str
    platform_post_id: Optional[str]
    platform_url: Optional[str]
    scheduled_at: Optional[datetime]
    posted_at: Optional[datetime]
    retry_count: int
    error_message: Optional[str]
    is_mock: bool
    source_type: str
    source_system: Optional[str]
    created_at: datetime

    model_config = {"from_attributes": True}


# ─── n8n Webhook ─────────────────────────────────────────────────────────────

class N8nTriggerCampaign(BaseModel):
    campaign_id: str
    execution_id: Optional[str] = None
    run_id: Optional[str] = Field(default=None, max_length=36)
    force_poster: bool = False
    steps: List[str] = Field(
        # Full pipeline order — each step only runs when its name is present.
        # Logical dependency order:
        #   poster  → evaluate (needs a poster to score)
        #   adcopy  → sentiment (analyses the generated ad text)
        #   lead_prediction → forecast → optimize → post
        default=[
            "poster",
            "evaluate",
            "adcopy",
            "sentiment",
            "lead_prediction",
            "forecast",
            "optimize",
            "post",
            "analytics",
            "reward_sync",
        ]
    )
    # Which platforms the "post" step publishes to. None (the default) falls
    # back to the campaign's own preferred_platform — existing callers,
    # including n8n/workflows/campaign_pipeline.json, send no `platforms` at
    # all and keep working exactly as before.
    platforms: Optional[List[str]] = Field(default=None, max_length=16)

    @field_validator("platforms")
    @classmethod
    def _unique_platforms(cls, value: Optional[List[str]]) -> Optional[List[str]]:
        return _dedupe_platforms(value)

    @field_validator("steps")
    @classmethod
    def _known_steps(cls, steps: List[str]) -> List[str]:
        allowed = {"poster", "evaluate", "adcopy", "sentiment", "lead_prediction",
                   "forecast", "optimize", "post", "analytics", "reward_sync"}
        if set(steps) - allowed:
            raise ValueError("Unknown campaign pipeline step")
        return list(dict.fromkeys(steps))


class N8nWebhookResponse(BaseModel):
    status: str
    message: str
    data: Optional[Dict[str, Any]] = None


class AnalyticsIngestRequest(BaseModel):
    campaign_id: str = Field(..., min_length=1)
    platform: str = Field(default="unknown", min_length=1)
    # UtcDateTime: an aware value is converted to naive UTC (the column is naive). A raw aware datetime
    # was rejected by PostgreSQL at commit time, after the response had already said ok.
    event_date: UtcDateTime = Field(default_factory=datetime.utcnow)
    impressions: Optional[int] = Field(default=None, ge=0)
    clicks: Optional[int] = Field(default=None, ge=0)
    likes: Optional[int] = Field(default=None, ge=0)
    shares: Optional[int] = Field(default=None, ge=0)
    comments: Optional[int] = Field(default=None, ge=0)
    reach: Optional[int] = Field(default=None, ge=0)
    reactions: Optional[int] = Field(default=None, ge=0)
    ctr: Optional[float] = Field(default=None, ge=0, le=1)
    spend: Optional[float] = Field(default=None, ge=0)
    # Lengths match the AnalyticsEvent columns (String(20) / String(100) / String(500)); PostgreSQL
    # enforces them, SQLite does not, so an over-long value must be refused here with a 422.
    source_type: str = Field(default="UNKNOWN", max_length=20)
    source_system: Optional[str] = Field(default=None, max_length=100)
    source_reference: Optional[str] = Field(default=None, max_length=500)

    @field_validator("platform")
    @classmethod
    def validate_platform(cls, value: str) -> str:
        allowed = {"instagram", "facebook", "telegram", "whatsapp", "unknown"}
        normalized = value.strip().lower()
        if normalized not in allowed:
            raise ValueError("Unsupported analytics platform")
        return normalized

    @field_validator("source_type")
    @classmethod
    def validate_source_type(cls, value: str) -> str:
        if value not in {"ACTUAL", "SIMULATED", "UNKNOWN"}:
            raise ValueError("source_type must be ACTUAL, SIMULATED, or UNKNOWN")
        return value


# ─── Analytics Dashboard ─────────────────────────────────────────────────────

class DashboardSummary(BaseModel):
    total_campaigns: int
    active_campaigns: int
    total_posts: int
    successful_posts: int
    avg_engagement_rate: float
    total_leads: int
    hot_leads: int
    # Analysed-comment sentiment split (stored DistilBERT labels).
    sentiment_positive: int
    sentiment_neutral: int
    sentiment_negative: int
    sentiment_total: int
