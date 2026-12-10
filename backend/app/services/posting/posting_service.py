"""
Social Posting Service — orchestrates adapters, retry logic,
scheduling, and DB persistence.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from typing import Optional
from urllib.parse import urlsplit

from sqlalchemy import case, func, select, text as sql_text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import get_logger
from app.models.models import (
    AdCopy,
    AnalyticsEvent,
    Campaign,
    CreativeApproval,
    Poster,
    PostLog,
    SentimentResult,
    SocialComment,
    SocialPost,
)
from app.services.analytics_events import record_post_metrics
from app.services.posting.safety import live_publish_block_reason, sanitize_caption
from app.services.posting.meta import PUBLIC_URL_PLATFORMS, account_status, preflight_error, public_image_url
from app.services.posting.adapters import (
    FacebookAdapter,
    InstagramAdapter,
    MockAdapter,
    PostMetrics,
    PostPayload,
    PostResult,
    Reconciliation,
    SocialPlatformAdapter,
    TelegramAdapter,
    WhatsAppAdapter,
    redact_credentials,
)

logger = get_logger(__name__)

MAX_RETRIES = 3
BACKOFF_BASE = 2  # seconds

SUPPORTED_PLATFORMS = [
    "instagram", "facebook", "telegram", "whatsapp",
]


def _credentials_present(platform: str) -> bool:
    """True when every secret this platform's live adapter needs is configured."""
    if platform == "instagram":
        return bool(settings.META_ACCESS_TOKEN and settings.META_IG_USER_ID)
    if platform == "facebook":
        return bool(settings.META_ACCESS_TOKEN and settings.META_PAGE_ID)
    if platform == "telegram":
        return bool(settings.TELEGRAM_BOT_TOKEN and settings.TELEGRAM_CHAT_ID)
    if platform == "whatsapp":
        return bool(
            settings.WHATSAPP_ACCESS_TOKEN
            and settings.WHATSAPP_PHONE_NUMBER_ID
            and settings.WHATSAPP_RECIPIENT
        )
    return False


LIVE_DISABLED_MESSAGE = (
    "Live publishing is disabled on this server (LIVE_PUBLISHING_ENABLED=false), "
    "so nothing was sent. Enable it in the server configuration to publish for real."
)
AUTO_PUBLISH_DISABLED_MESSAGE = (
    "Unattended live publishing is disabled on this server (AUTO_PUBLISH_LIVE=false), "
    "so the pipeline did not publish. Publish manually, or enable it in the server configuration."
)


def live_publishing_blocked() -> Optional[str]:
    """Why a publish must not happen at all right now, or None.

    Only SOCIAL_MODE=live is gated; mock mode never sends anything real. This is the
    server-side control: callers (endpoints, worker, pipeline) must not rely on a UI dialog.
    """
    if settings.SOCIAL_MODE == "live" and not settings.LIVE_PUBLISHING_ENABLED:
        return LIVE_DISABLED_MESSAGE
    return None


def unattended_publishing_blocked() -> Optional[str]:
    """Same for the unattended n8n pipeline, which additionally needs AUTO_PUBLISH_LIVE."""
    blocked = live_publishing_blocked()
    if blocked:
        return blocked
    if settings.SOCIAL_MODE == "live" and not settings.AUTO_PUBLISH_LIVE:
        return AUTO_PUBLISH_DISABLED_MESSAGE
    return None


# A row in one of these states may be (re)claimed for sending. `posted` and `posting` rows are never
# re-sent, and a failed row whose delivery is unconfirmed needs an explicit, acknowledged retry.
CLAIMABLE_STATUSES = ("failed", "pending", "scheduled")


def available_platforms() -> list[str]:
    """Return publish targets usable in the current live or mock mode."""
    if settings.SOCIAL_MODE != "live":
        return list(SUPPORTED_PLATFORMS)
    return [platform for platform in SUPPORTED_PLATFORMS if _credentials_present(platform)]


def _get_adapter(platform: str) -> SocialPlatformAdapter:
    """Factory: returns live or mock adapter based on settings and credentials."""
    if settings.SOCIAL_MODE == "live":
        if not _credentials_present(platform):
            raise RuntimeError(f"LIVE mode enabled but credentials missing for platform '{platform}'. Silent fallback to mock is prohibited.")
        if platform == "instagram":
            return InstagramAdapter(settings.META_ACCESS_TOKEN, settings.META_IG_USER_ID)
        if platform == "facebook":
            return FacebookAdapter(settings.META_ACCESS_TOKEN, settings.META_PAGE_ID)
        if platform == "telegram":
            return TelegramAdapter(settings.TELEGRAM_BOT_TOKEN, settings.TELEGRAM_CHAT_ID)
        if platform == "whatsapp":
            return WhatsAppAdapter(
                settings.WHATSAPP_ACCESS_TOKEN,
                settings.WHATSAPP_PHONE_NUMBER_ID,
                settings.WHATSAPP_RECIPIENT,
            )
        raise RuntimeError(f"LIVE mode enabled but platform '{platform}' is unsupported.")

    # In mock mode, always use MockAdapter
    return MockAdapter(platform)


# Per-platform caption ceilings. Telegram's photo caption limit (1024) is the binding one there; the
# adapters still truncate defensively, but composing within the limit keeps the CTA and hashtags.
_CAPTION_LIMITS = {"telegram": 1024, "whatsapp": 1024, "instagram": 2200, "facebook": 5000}


def compose_post_caption(ad: AdCopy, platform: Optional[str] = None) -> str:
    """The full post text for an ad copy: headline, body, call to action and hashtags.

    Sending only `ad.body` dropped the headline, CTA and hashtags the copywriter produced.
    The body is shortened first when the caption would exceed the platform limit, so the
    headline, CTA and hashtags survive.
    """
    headline = " ".join((ad.headline or "").split())
    body = (ad.body or "").strip()
    ctas = [c for c in (ad.cta_variants or []) if isinstance(c, str) and c.strip()]
    cta = ctas[0].strip() if ctas else ""
    tags = []
    for tag in ad.hashtags or []:
        if isinstance(tag, str) and tag.strip():
            tag = tag.strip().replace(" ", "")
            tags.append(tag if tag.startswith("#") else f"#{tag}")
    # The body often already ends with the hashtags; do not print them twice.
    tag_line = " ".join(t for t in tags if t not in body)
    tail = "\n\n".join(part for part in (cta, tag_line) if part)

    limit = _CAPTION_LIMITS.get(platform or "", 2200)
    head = f"{headline}\n\n" if headline and headline not in body else ""
    room = limit - len(head) - (len(tail) + 2 if tail else 0)
    if len(body) > room:
        body = body[: max(room - 1, 0)].rstrip() + "…"
    return "\n\n".join(part for part in (head.strip(), body, tail) if part)[:limit]


async def _select_ad_copy(db, campaign_id, platform, ad_copy_id=None):
    if ad_copy_id:
        ad = await db.get(AdCopy, ad_copy_id)
        if ad and ad.campaign_id == campaign_id:
            return ad
        raise ValueError("Ad copy must belong to this campaign")
    return await db.scalar(select(AdCopy).where(AdCopy.campaign_id == campaign_id).order_by(
        AdCopy.fallback.asc(), case((AdCopy.platform == platform, 0), else_=1),
        AdCopy.created_at.desc(), AdCopy.id.desc(),
    ).limit(1))


async def _select_poster(db, campaign_id, poster_id=None):
    if poster_id:
        poster = await db.get(Poster, poster_id)
        if poster and poster.campaign_id == campaign_id:
            return poster
        raise ValueError("Poster must belong to this campaign")
    return await db.scalar(select(Poster).where(
        Poster.campaign_id == campaign_id,
    ).order_by(Poster.created_at.desc(), Poster.version.desc(), Poster.id.desc()).limit(1))


async def select_post_creative(db, campaign_id, platform, ad_copy_id=None, poster_id=None):
    return (
        await _select_ad_copy(db, campaign_id, platform, ad_copy_id),
        await _select_poster(db, campaign_id, poster_id),
    )


async def creative_is_approved(db, platform, ad_copy_id, poster_id):
    if not ad_copy_id or not poster_id:
        return False
    return (await db.scalar(select(CreativeApproval.id).where(
        CreativeApproval.platform == platform,
        CreativeApproval.ad_copy_id == ad_copy_id,
        CreativeApproval.poster_id == poster_id,
    ))) is not None


async def resolve_post_text(
    db: AsyncSession,
    campaign_id: str,
    ad_copy_id: Optional[str] = None,
    platform: Optional[str] = None,
) -> str:
    """Prefer the stored caption, then the best available copy for the platform."""
    ad = await _select_ad_copy(db, campaign_id, platform, ad_copy_id)
    if ad:
        return compose_post_caption(ad, platform)

    campaign = await db.get(Campaign, campaign_id)
    if not campaign:
        return ""
    return f"{campaign.product_name} — {campaign.offer}"


async def resolve_post_image(
    db: AsyncSession, poster_id: Optional[str] = None, campaign_id: Optional[str] = None
) -> Optional[str]:
    """Use the stored poster, or choose the campaign's current poster for legacy rows."""
    if not campaign_id:
        poster = await db.get(Poster, poster_id) if poster_id else None
    else:
        poster = await _select_poster(db, campaign_id, poster_id)
    return poster.image_url if poster else None


# A platform timeout can leave a post delivered even when its acknowledgement was lost.
DELIVERY_UNCONFIRMED = "unconfirmed"
UNCONFIRMED_NOTE = (
    "Delivery unconfirmed: the platform may already have published this post. "
    "Check the platform before retrying; a retry can create a duplicate."
)


def is_delivery_unconfirmed(post: SocialPost) -> bool:
    return (post.response_payload or {}).get("delivery") == DELIVERY_UNCONFIRMED


class SocialPostingService:
    """
    Manages the full lifecycle of a social post:
    immediate posting, scheduling, retries, and audit logging.
    """

    async def fail_unavailable_live_posts(self, db: AsyncSession) -> int:
        """Fail queued rows for live platforms that have no configured credentials."""
        if settings.SOCIAL_MODE != "live":
            return 0

        configured = set(available_platforms())
        unavailable = set(SUPPORTED_PLATFORMS) - configured
        if not unavailable:
            return 0

        rows = (await db.execute(
            select(SocialPost)
            .where(SocialPost.platform.in_(unavailable))
            .where(SocialPost.status.in_(("pending", "posting", "scheduled")))
        )).scalars().all()
        for row in rows:
            row.status = "failed"
            row.error_message = f"Skipped: {row.platform} is not configured for live posting."
            await self._log(db, row.id, "skipped_unconfigured_platform", {"platform": row.platform})
        if rows:
            await db.commit()
            logger.warning("unconfigured_live_posts_failed", count=len(rows), platforms=sorted(unavailable))
        return len(rows)

    async def fail_interrupted_posts(
        self, db: AsyncSession, stale_after_seconds: int = 600
    ) -> int:
        """Fail rows left in "posting" by a crash or restart.

        Without this, such rows stay "posting" forever: retry only accepts
        failed/pending and the idempotency lookup keeps returning the stuck row.
        Marking them failed makes them retryable. A post that reached the
        platform just before the crash may be re-sent if the user retries it.

        Only rows untouched for `stale_after_seconds` are failed. The API and the
        background worker are separate processes, so one restarting must not
        fail a post the other is publishing right now (a publish, including its
        retries and backoff, finishes well inside the default 10 minutes). The
        cutoff is computed in SQL so it uses the database clock that stamped
        `updated_at`, whatever the server time zone.
        """
        if db.get_bind().dialect.name == "sqlite":
            cutoff = func.datetime("now", f"-{int(stale_after_seconds)} seconds")
        else:
            cutoff = func.now() - timedelta(seconds=stale_after_seconds)
        rows = (await db.execute(
            select(SocialPost)
            .where(SocialPost.status == "posting")
            .where(SocialPost.updated_at < cutoff)
        )).scalars().all()
        for row in rows:
            row.status = "failed"
            # The interrupted attempt may have reached the platform.
            row.error_message = f"Interrupted by a server restart. {UNCONFIRMED_NOTE}"
            row.response_payload = {"delivery": DELIVERY_UNCONFIRMED, "reason": "interrupted_on_restart"}
            await self._log(db, row.id, "interrupted_on_restart", {"platform": row.platform})
        if rows:
            await db.commit()
            logger.warning("interrupted_posts_failed", count=len(rows))
        return len(rows)

    async def publish(
        self,
        db: AsyncSession,
        social_post: SocialPost,
        text: str,
        image_url: Optional[str] = None,
    ) -> SocialPost:
        """Post immediately with retry logic."""
        # Server-side live gate: the single choke point every real send passes through (publish and
        # retry endpoints, the scheduled worker, /posting/scheduled/run, the n8n pipeline). Checked
        # before the adapter is built, and nothing is sent, so this is a definite failure the owner
        # can retry once the gate is opened — not "delivery unconfirmed".
        disabled = live_publishing_blocked()
        if disabled:
            social_post.status = "failed"
            social_post.error_message = disabled
            await self._log(db, social_post.id, "blocked", {"reason": "live_publishing_disabled"})
            await db.commit()
            logger.warning("live_publish_disabled post_id=%s platform=%s", social_post.id, social_post.platform)
            return social_post
        if settings.SOCIAL_MODE == "live" and social_post.requires_approval and not await creative_is_approved(
            db, social_post.platform, social_post.ad_copy_id, social_post.poster_id,
        ):
            social_post.status = "failed"
            social_post.error_message = "Approve this poster and caption before automated publishing."
            await self._log(db, social_post.id, "blocked", {"reason": "creative_not_approved"})
            return social_post
        text = sanitize_caption(text)
        if settings.SOCIAL_MODE == "live":
            tracking = settings.TRACKING_BASE_URL.rstrip("/")
            base = urlsplit(tracking)
            if base.scheme == "https" and base.hostname and not (base.username or base.query or base.fragment):
                campaign = await db.get(Campaign, social_post.campaign_id)
                destination = social_post.tracking_destination or (campaign.click_url if campaign else None)
                link = f"{tracking}/r/{social_post.id}"
                if destination and sanitize_caption(destination) == destination and sanitize_caption(link) == link:
                    limit = 1024 if social_post.platform in ("telegram", "whatsapp") else 2200
                    if len(link) + 2 < limit:
                        text = f"{text[:limit - len(link) - 2].rstrip()}\n\n{link}".strip()
                        social_post.tracking_destination = destination
            # Pre-flight, before any adapter or network call. Instagram, Facebook and WhatsApp download
            # the image themselves, so a localhost URL can never work; Instagram also has its own caption
            # and image-shape limits. Nothing was sent, so this is a definite failure (retryable once fixed).
            problem = None
            if social_post.platform in PUBLIC_URL_PLATFORMS and image_url:
                image_url, problem = public_image_url(image_url)
            if not problem:
                problem = preflight_error(social_post.platform, text, image_url)
            if problem:
                social_post.status = "failed"
                social_post.error_message = problem
                await self._log(db, social_post.id, "blocked", {"reason": "preflight"})
                await db.commit()
                logger.warning("live_publish_preflight_failed post_id=%s platform=%s", social_post.id, social_post.platform)
                return social_post
        adapter = _get_adapter(social_post.platform)
        if settings.SOCIAL_MODE == "live":
            blocked = await live_publish_block_reason(db, social_post.platform, social_post.id)
            if blocked:
                # Nothing was sent, so this is a definite failure the owner can retry later.
                social_post.status = "failed"
                social_post.error_message = blocked
                await self._log(db, social_post.id, "blocked", {"reason": blocked})
                await db.commit()
                logger.warning("live_publish_blocked post_id=%s reason=%s", social_post.id, blocked)
                return social_post
        payload = PostPayload(
            text=text,
            image_url=image_url,
            campaign_id=social_post.campaign_id,
            platform=social_post.platform,
        )

        attempt = 0
        last_error = None

        while attempt <= MAX_RETRIES:
            attempt += 1
            attempt_started = datetime.utcnow()
            await self._log(db, social_post.id, "attempt_start", {"attempt": attempt})
            social_post.status = "posting"
            # Heartbeat: stamp updated_at with the DB clock and COMMIT it so other
            # processes can see this post is alive. Re-assigning an unchanged
            # status emits no UPDATE, so without this updated_at stayed at claim
            # time and fail_interrupted_posts could fail a publish that was still
            # retrying (one attempt is well under its stale window).
            await db.execute(
                update(SocialPost)
                .where(SocialPost.id == social_post.id)
                .values(status="posting", updated_at=func.now())
            )
            await db.commit()

            try:
                result: PostResult = await adapter.post(payload)
            except Exception as exc:
                result = PostResult(
                    success=False,
                    error=redact_credentials(str(exc)),
                    ambiguous=adapter.exception_is_ambiguous(exc, payload.state),
                )

            if result.success:
                await self._record_success(db, social_post, result, attempt)
                return social_post

            last_error = redact_credentials(result.error) if result.error else None
            social_post.error_message = last_error
            await self._log(
                db, social_post.id, "attempt_failed",
                {"error": last_error, "attempt": attempt, "ambiguous": result.ambiguous},
            )
            logger.warning(
                "social_post_attempt_failed",
                attempt=attempt, error=last_error, ambiguous=result.ambiguous,
            )

            if result.ambiguous:
                reconciliation = await self._reconcile(adapter, payload, attempt_started)
                await self._log(
                    db, social_post.id, "reconcile",
                    {"outcome": reconciliation.outcome, "detail": reconciliation.detail},
                )
                if reconciliation.outcome == Reconciliation.PUBLISHED:
                    await self._record_success(
                        db, social_post,
                        PostResult(
                            success=True,
                            platform_post_id=reconciliation.platform_post_id,
                            platform_url=reconciliation.platform_url,
                            raw_response=reconciliation.raw_response,
                        ),
                        attempt, reconciled=True,
                    )
                    return social_post
                if reconciliation.outcome == Reconciliation.UNKNOWN:
                    # Cannot prove it was NOT published, so never retry on our own.
                    social_post.status = "failed"
                    social_post.retry_count = attempt - 1
                    social_post.error_message = f"{UNCONFIRMED_NOTE} Last error: {last_error}"
                    social_post.response_payload = {
                        "delivery": DELIVERY_UNCONFIRMED,
                        "attempt": attempt,
                        "reconcile": reconciliation.detail,
                    }
                    await self._log(
                        db, social_post.id, "delivery_unconfirmed",
                        {"attempt": attempt, "detail": reconciliation.detail},
                    )
                    logger.error(
                        "social_post_delivery_unconfirmed",
                        platform=social_post.platform, attempt=attempt,
                    )
                    return social_post
                # NOT_PUBLISHED: the platform confirmed nothing went out; fall
                # through to the normal backoff and retry.

            if attempt <= MAX_RETRIES:
                wait = BACKOFF_BASE ** attempt
                await asyncio.sleep(wait)

        # All retries exhausted
        social_post.status = "failed"
        social_post.retry_count = attempt - 1
        await self._log(db, social_post.id, "failed", {"final_error": last_error})
        logger.error("social_post_failed", platform=social_post.platform, error=last_error)
        return social_post

    async def _reconcile(
        self, adapter: SocialPlatformAdapter, payload: PostPayload, since: datetime
    ) -> Reconciliation:
        """Never let a failing lookup raise: an unanswered question is UNKNOWN."""
        try:
            return await adapter.reconcile(payload, since)
        except Exception as exc:
            return Reconciliation.unknown(
                f"reconciliation failed: {redact_credentials(str(exc))}"
            )

    async def _record_success(
        self,
        db: AsyncSession,
        social_post: SocialPost,
        result: PostResult,
        attempt: int,
        reconciled: bool = False,
    ) -> None:
        social_post.status = "posted"
        social_post.platform_post_id = result.platform_post_id
        social_post.platform_url = result.platform_url
        social_post.posted_at = result.posted_at or datetime.utcnow()
        social_post.is_mock = result.is_mock
        social_post.source_type = "SIMULATED" if result.is_mock else "ACTUAL"
        social_post.source_system = social_post.platform.upper()
        social_post.response_payload = result.raw_response
        social_post.retry_count = attempt - 1
        await self._log(
            db, social_post.id, "posted",
            {"post_id": result.platform_post_id, "reconciled": reconciled},
        )
        logger.info(
            "social_post_published",
            platform=social_post.platform,
            post_id=result.platform_post_id,
            is_mock=result.is_mock,
            reconciled=reconciled,
        )

    async def _lock_campaign(self, db: AsyncSession, campaign_id: str) -> bool:
        """Serialise concurrent publishes of one campaign until this transaction commits.

        SQLite has no row locks, but this no-op UPDATE opens a write transaction that holds the single
        write lock until commit, which has the same effect. Other dialects use SELECT ... FOR UPDATE.
        Same technique as POST /posting/publish. Returns False when the campaign does not exist.
        """
        if db.get_bind().dialect.name == "sqlite":
            result = await db.execute(
                sql_text("UPDATE campaigns SET id = id WHERE id = :campaign_id"),
                {"campaign_id": campaign_id},
            )
            return bool(result.rowcount)
        found = (await db.execute(
            select(Campaign.id).where(Campaign.id == campaign_id).with_for_update()
        )).scalar_one_or_none()
        return found is not None

    async def claim_posts_for_platforms(
        self,
        db: AsyncSession,
        campaign_id: str,
        platforms: list[str],
        ad_copy_id: Optional[str] = None,
        poster_id: Optional[str] = None,
        scheduled_at: Optional[datetime] = None,
        requires_approval: bool = False,
    ) -> tuple[list[SocialPost], list[SocialPost]]:
        """
        Return `(rows, claimed)`: one `SocialPost` row per requested platform, and the subset THIS call
        claimed for sending (status set to `posting`, committed). Only claimed rows may be published.

        Idempotency, enforced here on the server:
          * the campaign is locked first, so concurrent requests queue and then see each other's rows;
          * `posted` rows are never touched or re-sent;
          * `posting` rows (in flight, possibly owned by another request or worker) are never re-claimed;
          * a failed row whose delivery is unconfirmed (it may already be live) is never re-claimed — it
            needs an explicit retry with `acknowledge_duplicate_risk=true`;
          * a failed / pending / scheduled row is claimed with a conditional UPDATE, so exactly one
            caller wins it even without the lock;
          * duplicate platforms in the request collapse to one row.

        This is at-most-once CLAIMING of a row inside this service. It is not exactly-once delivery:
        no platform here offers an idempotency key, and a crash between the platform call and the
        commit is handled by the "delivery unconfirmed" flow, not by a guarantee.

        Status is set before the commit on purpose: setting it after leaves the attribute dirty on the
        caller's session, and a later commit (e.g. get_db()'s post-yield commit) would then flush it
        over a background task's `posted`.
        """
        platforms = list(dict.fromkeys(platforms))
        await self._lock_campaign(db, campaign_id)

        existing_rows = (await db.execute(
            select(SocialPost).where(
                SocialPost.campaign_id == campaign_id,
                SocialPost.platform.in_(platforms),
            ).order_by(SocialPost.created_at.desc())
        )).scalars().all()
        by_platform: dict[str, list[SocialPost]] = {}
        for row in existing_rows:
            if row.scheduled_at == scheduled_at and row.status != "cancelled":
                by_platform.setdefault(row.platform, []).append(row)

        future = scheduled_at is not None and scheduled_at > datetime.utcnow()
        rows: list[SocialPost] = []
        to_claim: list[SocialPost] = []
        for platform in platforms:
            ad, poster = await select_post_creative(db, campaign_id, platform, ad_copy_id, poster_id)
            selected_ad = ad.id if ad else None
            selected_poster = poster.id if poster else None
            if requires_approval and settings.SOCIAL_MODE == "live" and not await creative_is_approved(
                db, platform, selected_ad, selected_poster,
            ):
                continue
            candidates = [
                row for row in by_platform.get(platform, [])
                if (row.poster_id, row.ad_copy_id) == (selected_poster, selected_ad)
                or ((row.poster_id, row.ad_copy_id) == (poster_id, ad_copy_id)
                    and row.status in ("posted", "posting"))
            ]
            if not candidates:
                row = SocialPost(
                    campaign_id=campaign_id, platform=platform, ad_copy_id=selected_ad,
                    poster_id=selected_poster, scheduled_at=scheduled_at,
                    requires_approval=requires_approval, status="scheduled" if future else "posting",
                )
                db.add(row)
                rows.append(row)
                if not future:
                    to_claim.append(row)
                continue
            if future:
                rows.append(candidates[0])
                continue
            # A row that was sent or is being sent wins over any retryable older row.
            protected = next((r for r in candidates if r.status in ("posted", "posting")), None)
            if protected is None:
                protected = next((r for r in candidates if is_delivery_unconfirmed(r)), None)
            if protected is not None:
                rows.append(protected)
                continue
            retryable = next((r for r in candidates if r.status in CLAIMABLE_STATUSES), None)
            if retryable is None:
                rows.append(candidates[0])
                continue
            rows.append(retryable)
            to_claim.append(retryable)

        claimed: list[SocialPost] = []
        for row in to_claim:
            if row.id is None:
                claimed.append(row)          # brand-new row, ours by construction
                continue
            result = await db.execute(
                update(SocialPost)
                .where(SocialPost.id == row.id)
                .where(SocialPost.status.in_(CLAIMABLE_STATUSES))
                .values(status="posting")
            )
            if result.rowcount == 1:
                claimed.append(row)
        await db.commit()
        for row in rows:
            await db.refresh(row)
        return rows, claimed

    async def create_posts_for_platforms(
        self,
        db: AsyncSession,
        campaign_id: str,
        platforms: list[str],
        ad_copy_id: Optional[str] = None,
        poster_id: Optional[str] = None,
    ) -> list[SocialPost]:
        """Compatibility wrapper: every row for the platforms. Use `claim_posts_for_platforms` to
        know which rows this call may actually publish."""
        rows, _claimed = await self.claim_posts_for_platforms(
            db, campaign_id, platforms, ad_copy_id, poster_id,
        )
        return rows

    async def publish_platforms(
        self,
        db: AsyncSession,
        posts: list[SocialPost],
    ) -> None:
        """
        Publish each already-created `SocialPost` row in turn, on the same
        session.

        This is the independence guarantee itself: one platform's exception —
        or `publish()` exhausting its own retries and returning a `failed`
        result — must never stop the rest from being attempted. Shared by the
        standalone `/posting/campaign/{id}/publish` endpoint and the
        n8n-triggered pipeline's `post` step, so a fix here (like this
        containment, or the status-ordering fix above) applies everywhere at
        once instead of needing to be reimplemented at each call site — which
        is exactly how the n8n pipeline ended up publishing to only one
        platform and failing the whole campaign when that one publish raised.
        """
        for sp in posts:
            try:
                if sp.status != "posting":
                    # Only rows a caller claimed (status "posting") are published. A posted, failed or
                    # unconfirmed row here means someone else owns it or it must not be re-sent.
                    logger.info(
                        "publish_skip_not_claimed post_id=%s platform=%s status=%s",
                        sp.id, sp.platform, sp.status,
                    )
                    continue
                await self.publish_stored_post(db, sp)
                await db.commit()
            except Exception:
                logger.exception(
                    "publish_platforms_failed post_id=%s platform=%s", sp.id, sp.platform,
                )

    async def publish_stored_post(self, db: AsyncSession, post: SocialPost) -> SocialPost:
        text = await resolve_post_text(db, post.campaign_id, post.ad_copy_id, post.platform)
        image_url = await resolve_post_image(db, post.poster_id, post.campaign_id)
        return await self.publish(db, post, text, image_url)

    async def schedule(
        self,
        db: AsyncSession,
        social_post: SocialPost,
    ) -> SocialPost:
        """Mark as scheduled — actual posting handled by worker/n8n."""
        social_post.status = "scheduled"
        await self._log(db, social_post.id, "scheduled", {"at": str(social_post.scheduled_at)})
        logger.info("social_post_scheduled", at=str(social_post.scheduled_at))
        return social_post

    async def publish_scheduled_due(self, db: AsyncSession, now: Optional[datetime] = None) -> int:
        """Publish every scheduled post whose time has arrived.

        `schedule()` only parks a post in the `scheduled` state; without this
        runner nothing ever picked those rows back up and they sat there forever.
        Returns the number of posts attempted.
        """
        now = now or datetime.utcnow()
        due_ids = (
            await db.execute(
                select(SocialPost.id)
                .where(SocialPost.status == "scheduled")
                .where(SocialPost.scheduled_at.isnot(None))
                .where(SocialPost.scheduled_at <= now)
                .order_by(SocialPost.scheduled_at.asc())
            )
        ).scalars().all()
        await db.rollback()  # end the read transaction before claiming rows

        claimed = 0
        for post_id in due_ids:
            # Atomic claim: only one caller (worker loop, n8n /scheduled/run, or
            # another process) can flip scheduled -> posting for a given row, so
            # a due post is never published twice.
            claim = await db.execute(
                update(SocialPost)
                .where(SocialPost.id == post_id)
                .where(SocialPost.status == "scheduled")
                .values(status="posting")
            )
            await db.commit()
            if claim.rowcount != 1:
                continue
            claimed += 1
            try:
                sp = await db.get(SocialPost, post_id, populate_existing=True)
                await self.publish_stored_post(db, sp)
                await db.commit()
            except Exception as exc:
                await db.rollback()
                error = redact_credentials(str(exc))
                logger.error("scheduled_post_failed", post_id=post_id, error=error)
                sp = await db.get(SocialPost, post_id, populate_existing=True)
                if sp is not None and sp.status != "posted":
                    sp.status = "failed"
                    sp.error_message = error
                    await db.commit()

        if claimed:
            logger.info("scheduled_posts_published", count=claimed)
        return claimed

    async def sync_metrics(self, db: AsyncSession, social_post: SocialPost) -> Optional[PostMetrics]:
        """Pull engagement for one published post and record it as an AnalyticsEvent.

        Upserts per published post and UTC day so re-syncing refreshes the day's
        numbers instead of stacking duplicate rows onto the chart.
        """
        if social_post.status != "posted" or not social_post.platform_post_id:
            return None
        if settings.SOCIAL_MODE == "live" and social_post.is_mock:
            return None

        adapter = _get_adapter(social_post.platform)
        metrics = await adapter.fetch_metrics(social_post.platform_post_id)
        if metrics.is_mock and social_post.source_type == "ACTUAL":
            return None
        if metrics.unavailable:
            logger.info(
                "metrics_unavailable",
                platform=social_post.platform,
                post_id=social_post.platform_post_id,
                reason=metrics.error,
            )
            await self._log(db, social_post.id, "metrics_unavailable", {"reason": metrics.error})
            return None
        if not metrics.ok:
            logger.warning(
                "metrics_fetch_failed",
                platform=social_post.platform,
                post_id=social_post.platform_post_id,
                error=metrics.error,
            )
            await self._log(db, social_post.id, "metrics_failed", {"error": metrics.error})
            return metrics

        # Serialize observations so a concurrent sync sees the committed snapshot.
        await self._lock_campaign(db, social_post.campaign_id)
        await record_post_metrics(db, social_post, metrics, datetime.utcnow())
        await self._log(db, social_post.id, "metrics_synced", metrics.as_dict())
        logger.info(
            "metrics_synced",
            platform=social_post.platform,
            impressions=metrics.impressions,
            is_mock=metrics.is_mock,
        )
        return metrics

    async def sync_campaign_metrics(self, db: AsyncSession, campaign_id: str) -> dict:
        """Refresh analytics for every published post of one campaign."""
        posts = (
            await db.execute(
                select(SocialPost)
                .where(SocialPost.campaign_id == campaign_id)
                .where(SocialPost.status == "posted")
            )
        ).scalars().all()

        synced, failed, mocked = 0, 0, 0
        for sp in posts:
            metrics = await self.sync_metrics(db, sp)
            await db.commit()
            if metrics is None:
                continue
            if metrics.ok:
                synced += 1
                mocked += 1 if metrics.is_mock else 0
            else:
                failed += 1

        await db.commit()
        return {
            "campaign_id": campaign_id,
            "posts_checked": len(posts),
            "synced": synced,
            "failed": failed,
            "mock_sourced": mocked,
        }

    async def ingest_telegram_update(self, db: AsyncSession, update: dict) -> dict:
        """Ingest an update delivered by Telegram's webhook/getUpdates API."""
        from app.services.posting.adapters import TelegramAdapter

        parsed = TelegramAdapter.parse_update(update)
        if parsed.get("kind") not in {"message", "comment", "reaction"}:
            return {"status": "ignored", "reason": "unsupported_update"}

        target_id = parsed.get("parent_message_id") or parsed.get("message_id")
        if not target_id:
            return {"status": "ignored", "reason": "missing_message_id"}

        posts = (await db.execute(
            select(SocialPost)
            .where(SocialPost.platform == "telegram")
            .where(SocialPost.status == "posted")
            .where(SocialPost.platform_post_id == target_id)
        )).scalars().all()
        post = next(
            (candidate for candidate in posts if self._telegram_chat_matches(candidate, parsed.get("chat_id"))),
            None,
        )
        if post is None:
            return {"status": "ignored", "reason": "telegram_post_not_found"}
        if post.is_mock or post.source_type != "ACTUAL":
            return {"status": "ignored", "reason": "simulated_post"}

        if parsed["kind"] == "comment":
            text = (parsed.get("text") or "").strip()
            if not text:
                return {"status": "ignored", "reason": "empty_comment"}
            existing = (await db.execute(
                select(SocialComment)
                .where(SocialComment.social_post_id == post.id)
                .where(SocialComment.platform_comment_id == parsed["message_id"])
            )).scalar_one_or_none()
            if existing is None:
                comment = SocialComment(
                    campaign_id=post.campaign_id,
                    social_post_id=post.id,
                    platform="telegram",
                    platform_comment_id=parsed["message_id"],
                    parent_platform_message_id=parsed["parent_message_id"],
                    text=text,
                    comment_date=parsed.get("event_date"),
                    source_type="ACTUAL",
                    source_system="telegram_bot_api",
                    source_reference=parsed["message_id"],
                    raw_payload=parsed.get("raw"),
                )
                db.add(comment)
                await db.flush()
                sentiment = await self._persist_telegram_sentiment(db, comment)
            else:
                sentiment = False
            await db.commit()
            return {"status": "ok", "comment_id": existing.id if existing else comment.id, "sentiment": sentiment}

        if parsed["kind"] == "message" and any(
            parsed.get(key) is not None for key in ("views", "reactions", "replies")
        ):
            event = (await db.execute(
                select(AnalyticsEvent)
                .where(AnalyticsEvent.social_post_id == post.id)
                .where(AnalyticsEvent.platform == "telegram")
                .order_by(AnalyticsEvent.event_date.desc())
                .limit(1)
            )).scalar_one_or_none()
            if event is None:
                event = AnalyticsEvent(
                    campaign_id=post.campaign_id,
                    social_post_id=post.id,
                    platform="telegram",
                    event_date=parsed.get("event_date") or datetime.utcnow(),
                    source_type="ACTUAL",
                    source_system="telegram_bot_api",
                    source_reference=post.platform_post_id,
                    is_mock=False,
                )
                db.add(event)
            if parsed.get("views") is not None:
                event.impressions = parsed["views"]
            if parsed.get("reactions") is not None:
                event.reactions = parsed["reactions"]
            if parsed.get("replies") is not None:
                event.comments = parsed["replies"]
            event.event_date = parsed.get("event_date") or event.event_date
            event.synced_at = datetime.utcnow()
            await db.commit()
            return {"status": "ok", "analytics": True, "source_type": "ACTUAL"}

        return {"status": "unavailable", "reason": "telegram_update_has_no_aggregate_metrics"}

    @staticmethod
    def _telegram_chat_matches(post: SocialPost, chat_id: Optional[str]) -> bool:
        if not chat_id:
            return True
        payload = post.response_payload or {}
        result = payload.get("result", payload)
        stored_chat_id = ((result.get("chat") or {}).get("id")) if isinstance(result, dict) else None
        return stored_chat_id is None or str(stored_chat_id) == str(chat_id)

    @staticmethod
    async def _persist_telegram_sentiment(db: AsyncSession, comment: SocialComment) -> bool:
        from app.services.ai.sentiment import sentiment_service

        try:
            analysis = await sentiment_service.analyze(
                [comment.text],
                comment.campaign_id,
                source_type="ACTUAL",
                source_system="telegram_comment",
                source_reference=comment.platform_comment_id,
            )
        except (RuntimeError, ValueError):
            return False
        result = analysis["results"][0]
        if result.get("source_type") != "PREDICTED" or result.get("is_fallback"):
            return False
        db.add(SentimentResult(
            campaign_id=comment.campaign_id,
            social_comment_id=comment.id,
            text=comment.text,
            label=result["label"],
            positive_score=result["positive_score"],
            negative_score=result["negative_score"],
            neutral_score=result.get("neutral_score", 0.0),
            confidence=result["confidence"],
            model_used=result["model_used"],
            source_type="PREDICTED",
            input_source_type="ACTUAL",
            source_system="telegram_comment",
            source_reference=comment.platform_comment_id,
            model_name=result.get("model_name"),
            model_version=result.get("model_version"),
        ))
        return True

    async def platform_status(self) -> dict[str, dict]:
        """Per-platform integration state.

        Reports `configured` separately from `healthy`: in mock mode every
        adapter answers True, and showing that as "Operational" told the user a
        platform with no credentials at all was connected.
        """
        results: dict[str, dict] = {}
        for p in SUPPORTED_PLATFORMS:
            configured = _credentials_present(p)
            if settings.SOCIAL_MODE == "live" and not configured:
                results[p] = {"configured": False, "healthy": False, "mode": "live"}
                continue
            adapter = _get_adapter(p)
            try:
                healthy = await adapter.health_check()
            except Exception:
                healthy = False
            results[p] = {
                "configured": configured,
                "healthy": healthy,
                "mode": "live" if adapter.is_live else "mock",
            }
            if adapter.is_live and configured and p in ("instagram", "facebook"):
                # Which account the token reaches, token validity/expiry/permissions, Instagram quota.
                # Public facts only; never the token. Cached, and never allowed to break the status call.
                try:
                    results[p]["details"] = await account_status(p)
                except Exception as exc:
                    results[p]["details"] = {"error": redact_credentials(f"{type(exc).__name__}: {exc}")}
        return results

    async def health_check_all(self) -> dict[str, bool]:
        """Back-compat boolean view of `platform_status()`."""
        status = await self.platform_status()
        return {p: s["healthy"] for p, s in status.items()}

    async def _log(
        self,
        db: AsyncSession,
        post_id: str,
        event: str,
        detail: Optional[dict] = None,
    ):
        log = PostLog(post_id=post_id, event=event, detail=detail)
        db.add(log)
        await db.flush()


social_posting_service = SocialPostingService()
