"""
Central configuration — reads from environment / .env file.
All services import Settings from here; never read os.environ directly.
"""
from __future__ import annotations


from functools import lru_cache
from pathlib import Path
from typing import List, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


_BACKEND_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[2] / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ── App ──────────────────────────────────────────────────────
    APP_ENV: Literal["development", "staging", "production"] = "development"
    LOG_LEVEL: str = "INFO"
    CORS_ORIGINS: str = (
        "http://localhost:3000,http://127.0.0.1:3000,"
        "http://localhost:3010,http://127.0.0.1:3010"
    )

    @property
    def cors_origins_list(self) -> List[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",")]

    # ── Security ──────────────────────────────────────────────────
    SECRET_KEY: str = "insecure-dev-key-change-me"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60

    # ── Database ──────────────────────────────────────────────────
    DATABASE_URL: str = "postgresql+asyncpg://nexmarket:nexmarket@localhost:5432/nexmarket_db"
    SYNC_DATABASE_URL: str = "postgresql://nexmarket:nexmarket@localhost:5432/nexmarket_db"
    # PostgreSQL is never silently replaced by SQLite. Opt in explicitly for
    # local SQLite-only development or tests.
    USE_SQLITE_FALLBACK: bool = False
    SQLITE_DB_PATH: str = "./nexmarket.db"

    def _sqlite_path(self) -> str:
        return Path(self.SQLITE_DB_PATH).expanduser().resolve().as_posix()

    @property
    def effective_database_url(self) -> str:
        if self.APP_ENV == "development" and self.USE_SQLITE_FALLBACK:
            if self.DATABASE_URL.startswith(("postgresql://", "postgresql+asyncpg://")):
                return f"sqlite+aiosqlite:///{self._sqlite_path()}"
        return self.DATABASE_URL

    @property
    def effective_sync_database_url(self) -> str:
        if self.APP_ENV == "development" and self.USE_SQLITE_FALLBACK:
            if self.SYNC_DATABASE_URL.startswith(("postgresql://", "postgresql+asyncpg://")):
                return f"sqlite:///{self._sqlite_path()}"
        return self.SYNC_DATABASE_URL

    @property
    def is_sqlite(self) -> bool:
        return self.effective_database_url.startswith("sqlite+")

    # ── LLM ───────────────────────────────────────────────────────
    LLM_PROVIDER: Literal["openai", "local"] = "openai"
    LLM_MODEL: str = "gpt-4o"
    OPENAI_API_KEY: str = ""
    LOCAL_LLM_BASE_URL: str = "http://localhost:11434/v1"

    # ── Image Generation ──────────────────────────────────────────
    # "local"  → SDXL background art + deterministic composer typesetting
    IMAGE_PROVIDER: Literal["openai", "stability", "mock", "local"] = "mock"
    STABILITY_API_KEY: str = ""

    # ── Generative text/vision provider ───────────────────────────
    # Which models write marketing COPY and score posters: poster brochure copy,
    # the SDXL scene spec, poster evaluation, and ad copy.
    #
    # Deliberately separate from LLM_PROVIDER / VISION_PROVIDER: those still
    # govern sentiment, lead scoring, forecasting and anything else, so flipping
    # this does not drag the whole system onto a cloud provider.
    #
    AI_TEXT_PROVIDER: Literal["local"] = "local"

    # ── Vision LLM ────────────────────────────────────────────────
    VISION_PROVIDER: Literal["openai", "local"] = "openai"
    VISION_MODEL: str = "gpt-4o"
    LOCAL_VISION_BASE_URL: str = "http://localhost:11434/v1"

    # ── Social Media ──────────────────────────────────────────────
    SOCIAL_MODE: Literal["live", "mock"] = "mock"
    # Server-side live-publishing gate (see SocialPostingService.publish). With SOCIAL_MODE=live
    # NOTHING is sent unless LIVE_PUBLISHING_ENABLED is true, whichever path asks (publish, retry,
    # scheduled worker, n8n). The frontend confirmation dialog is not a control. Default: off.
    LIVE_PUBLISHING_ENABLED: bool = False
    # The unattended n8n pipeline `post` step publishes live only when this is ALSO true.
    AUTO_PUBLISH_LIVE: bool = False
    # Live-publish safety limits (see app/services/posting/safety.py).
    LIVE_POST_DAILY_CAP: int = 20                 # per platform, rolling 24 h; -1 disables
    LIVE_POST_MIN_INTERVAL_SECONDS: int = 60      # per platform; 0 disables
    POST_LINK_ALLOWLIST: str = ""                 # comma-separated domains; empty = links unchanged
    META_APP_ID: str = ""
    META_APP_SECRET: str = ""
    META_ACCESS_TOKEN: str = ""
    META_IG_USER_ID: str = ""
    META_PAGE_ID: str = ""
    # Telegram Bot API. The one live platform that needs no public media URL —
    # its adapter uploads the poster bytes directly (see _resolve_local_media).
    TELEGRAM_BOT_TOKEN: str = ""
    TELEGRAM_CHAT_ID: str = ""
    TELEGRAM_POLL_TIMEOUT_SECONDS: int = 20
    # Only the process holding the "telegram-poller" lease polls getUpdates; it
    # renews every poll cycle (~25s), so a dead owner is replaced within this TTL.
    TELEGRAM_LEASE_TTL_SECONDS: int = Field(default=60, ge=10)

    # WhatsApp Business Cloud API. Business message distribution, not broadcast
    # publishing: every send targets one recipient number.
    WHATSAPP_ACCESS_TOKEN: str = ""
    WHATSAPP_PHONE_NUMBER_ID: str = ""
    WHATSAPP_BUSINESS_ACCOUNT_ID: str = ""
    WHATSAPP_RECIPIENT: str = ""

    # Base URL social platforms fetch generated posters from. Falls back to
    # STATIC_BASE_URL when unset.
    #
    # Instagram, Facebook and WhatsApp all fetch the image server-side, so in
    # SOCIAL_MODE=live this MUST be publicly reachable — a localhost URL will
    # fail. Point it at a tunnel (ngrok/cloudflared) or real hosting. Telegram
    # is exempt: it uploads bytes directly. Mock mode is unaffected.
    PUBLIC_MEDIA_BASE_URL: str = ""
    TRACKING_BASE_URL: str = ""

    @property
    def effective_media_base_url(self) -> str:
        return self.PUBLIC_MEDIA_BASE_URL or self.STATIC_BASE_URL

    # Meta Graph API version used for Instagram, Facebook and WhatsApp calls. Was hard-coded to v19.0
    # in three adapters. Change it here when Meta retires a version; confirm with a read-only live check.
    META_GRAPH_VERSION: str = "v26.0"
    # Mark Instagram posts as AI-generated (Meta's `is_ai_generated` container option). NexMarket posters
    # are AI-generated, so this is on by default; set false if Meta rejects the parameter.
    INSTAGRAM_AI_LABEL: bool = True

    # ── Posting worker ────────────────────────────────────────────
    # Publishes scheduled posts once they're due and pulls engagement back from
    # the platforms. Both loops are no-ops when there's nothing due to do.
    SCHEDULER_ENABLED: bool = True
    # Run the scheduler / metrics / Telegram loops inside the API process. True
    # keeps one-command local dev working; deployments set it False on the API
    # and run `python -m app.worker` as a separate single-replica process.
    WORKER_IN_PROCESS: bool = True
    SCHEDULER_INTERVAL_SECONDS: int = 60
    METRICS_SYNC_INTERVAL_SECONDS: int = 900

    # Campaign pipeline liveness. A running pipeline beats every HEARTBEAT interval;
    # no beat for STALLED seconds shows "stalled" (a warning, never a failure);
    # no beat for RECOVERY seconds from a run owned by a previous process lets
    # the recovery sweep declare it failed.
    PIPELINE_HEARTBEAT_INTERVAL_SECONDS: int = 20
    PIPELINE_STALLED_SECONDS: int = 180
    PIPELINE_RECOVERY_SECONDS: int = 360
    PIPELINE_RECOVERY_INTERVAL_SECONDS: int = 60

    # ── n8n ───────────────────────────────────────────────────────
    N8N_WEBHOOK_BASE: str = "http://localhost:5678/webhook"
    N8N_API_KEY: str = ""
    TELEGRAM_WEBHOOK_SECRET: str = ""
    # Dev-only: accept Telegram webhook calls with no secret configured. Enforced in
    # core/security.require_telegram_webhook_secret; rejected at startup elsewhere.
    ALLOW_INSECURE_WEBHOOKS: bool = False
    # Local-development escape hatch: with no APP_API_KEY / N8N_API_KEY set, the
    # key checks are skipped ONLY when this is true (and APP_ENV=development).
    # Default is off, so a container that forgot its keys fails closed.
    ALLOW_INSECURE_DEV_AUTH: bool = False

    # ── Public API perimeter ─────────────────────────────────────
    # Shared secret the frontend attaches to expensive/mutating calls
    # (poster generation, publishing, campaign writes, ...). This is a
    # perimeter control, not per-user auth: there is no user/tenant model,
    # and anyone who can reach the frontend can use its server-side proxy
    # (which injects this key), so it stops naive/automated abuse of a publicly
    # reachable backend, not a user who can reach the frontend. The key must
    # stay server-side (frontend APP_API_KEY), never in a NEXT_PUBLIC_* var.
    APP_API_KEY: str = ""

    # ── Storage ───────────────────────────────────────────────────
    STORAGE_BACKEND: Literal["local", "s3"] = "local"
    POSTER_UPLOAD_DIR: str = "./assets/posters"
    STATIC_BASE_URL: str = "http://localhost:8000/static"
    POSTER_ART_DIRECTION_ENABLED: bool = False
    POSTER_ART_DIRECTION_VISION: bool = False
    POSTER_BACKGROUND_RETRIES: int = Field(default=1, ge=0, le=2)
    SDXL_INFERENCE_STEPS: int = 28
    SDXL_LORA_PATH: str = "./ml/lora/sdxl_poster_lora.safetensors"
    SDXL_LORA_MIN_EXAMPLES: int = 8

    # ── ML ────────────────────────────────────────────────────────
    AI_VRAM_RESERVE_GB: float = Field(
        default=1.0,
        ge=0,
        description="Minimum free GPU memory to preserve before loading an AI model.",
    )
    # Heavy GPU jobs (SDXL / Qwen-VL / Qwen LLM) allowed at once, and how long a
    # request waits for a slot before the API answers 503 (0 = wait forever).
    AI_MAX_CONCURRENT_GPU_JOBS: int = Field(default=1, ge=1)
    AI_GPU_QUEUE_TIMEOUT_SECONDS: int = Field(default=900, ge=0)
    # Qwen-VL poster evaluation is bounded: a degenerate run (NaN logits, a repeated token) must end in
    # seconds, never minutes. Attempt = one generate() call; total = across the single allowed retry.
    QWEN_VL_MAX_NEW_TOKENS: int = Field(default=512, ge=64)
    QWEN_VL_ATTEMPT_TIMEOUT_SECONDS: int = Field(default=150, ge=5)
    QWEN_VL_TOTAL_TIMEOUT_SECONDS: int = Field(default=260, ge=5)
    # bfloat16 compute avoids the fp16 overflow that produced NaN logits (see qwen_vl_service). Set
    # to "float16" to restore the old behaviour.
    QWEN_VL_COMPUTE_DTYPE: Literal["bfloat16", "float16"] = "bfloat16"
    # Load the small sentiment/lead models at API startup. The large models
    # always load on first use.
    AI_PREWARM_ON_STARTUP: bool = True
    LSTM_MODEL_PATH: str = "./ml/lstm/engagement_lstm.pt"
    XGBOOST_MODEL_PATH: str = "./ml/xgboost_model/lead_model.json"
    SENTIMENT_MODEL: str = "cardiffnlp/twitter-xlm-roberta-base-sentiment"

    @field_validator(
        "SQLITE_DB_PATH",
        "POSTER_UPLOAD_DIR",
        "SDXL_LORA_PATH",
        "LSTM_MODEL_PATH",
        "XGBOOST_MODEL_PATH",
    )
    @classmethod
    def _anchor_relative_paths_to_backend(cls, value: str) -> str:
        """Resolve relative file paths against backend/, not the process cwd.

        With "./ml/..." resolved against the cwd, the same code found the trained
        models when started from backend/ and silently lost them (or wrote
        uploads/DB files in the wrong place) when started from anywhere else,
        such as `pytest` from the repo root or a service manager.
        """
        path = Path(value).expanduser()
        return str(path if path.is_absolute() else (_BACKEND_ROOT / path).resolve())

    @model_validator(mode="after")
    def validate_deployment_security(self) -> "Settings":
        # allow_credentials=True is unconditional in main.py; a wildcard origin
        # would let any site make credentialed cross-origin requests.
        if "*" in self.cors_origins_list:
            raise ValueError("CORS_ORIGINS must not contain '*' when credentials are enabled")
        if self.APP_ENV in {"staging", "production"}:
            placeholders = {
                "",
                "insecure-dev-key-change-me",
                "your-secret-key-change-me-in-production",
                "change-me",
            }
            if self.SECRET_KEY in placeholders or len(self.SECRET_KEY) < 32:
                raise ValueError("SECRET_KEY must be a strong configured secret outside development")
            if not self.N8N_API_KEY or len(self.N8N_API_KEY) < 32:
                raise ValueError("N8N_API_KEY must be configured outside development")
            if not self.TELEGRAM_WEBHOOK_SECRET or len(self.TELEGRAM_WEBHOOK_SECRET) < 16:
                raise ValueError("TELEGRAM_WEBHOOK_SECRET must be configured outside development")
            if not self.APP_API_KEY or len(self.APP_API_KEY) < 32:
                raise ValueError("APP_API_KEY must be configured outside development")
            if self.ALLOW_INSECURE_WEBHOOKS:
                raise ValueError("ALLOW_INSECURE_WEBHOOKS cannot be enabled outside development")
            if self.ALLOW_INSECURE_DEV_AUTH:
                raise ValueError("ALLOW_INSECURE_DEV_AUTH cannot be enabled outside development")
            if self.USE_SQLITE_FALLBACK:
                raise ValueError("USE_SQLITE_FALLBACK must be disabled outside development")
        return self

    @property
    def is_demo(self) -> bool:
        return self.APP_ENV == "development" and not self.OPENAI_API_KEY


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
