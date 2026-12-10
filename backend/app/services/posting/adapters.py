"""
Module 8: Social Media Posting System
Adapter pattern: each platform has its own adapter.
All adapters implement SocialPlatformAdapter interface.

Every adapter can do three things:
  * post()          — publish text (+ optional image) to the platform
  * fetch_metrics()  — read back engagement for a published post
  * health_check()   — verify the configured credentials still work
"""
from __future__ import annotations

import asyncio
import hashlib
import re
import uuid
from abc import ABC, abstractmethod
from datetime import datetime, timedelta, timezone
from typing import Optional

from app.core.config import settings
from app.core.logging import get_logger
from app.services.posting.meta import graph_base

logger = get_logger(__name__)

# Meta processes uploaded media asynchronously; publishing before the container
# reports FINISHED fails with "Media ID is not available".
IG_CONTAINER_POLL_ATTEMPTS = 15
IG_CONTAINER_POLL_INTERVAL = 2  # seconds
# Pause before asking Meta whether an ambiguous publish went through, so a
# publish still in flight on their side has time to show up.
IG_RECONCILE_SETTLE_SECONDS = 3
# Clock skew allowed when matching a Facebook post's created_time to our attempt.
FACEBOOK_RECONCILE_SKEW = timedelta(minutes=2)


# ─── Base Adapter Interface ───────────────────────────────────────────────────

class PostPayload:
    def __init__(
        self,
        text: str,
        image_url: Optional[str] = None,
        campaign_id: Optional[str] = None,
        platform: Optional[str] = None,
    ):
        self.text = text
        self.image_url = image_url
        self.campaign_id = campaign_id
        self.platform = platform
        # Scratch space an adapter can write progress into (e.g. an Instagram
        # container id) so a retry of the SAME post resumes instead of starting
        # over. Lives only for one publish() call.
        self.state: dict = {}


class PostResult:
    def __init__(
        self,
        success: bool,
        platform_post_id: Optional[str] = None,
        platform_url: Optional[str] = None,
        error: Optional[str] = None,
        raw_response: Optional[dict] = None,
        is_mock: bool = False,
        ambiguous: bool = False,
    ):
        self.success = success
        # True when the request may already have been accepted by the platform
        # even though we did not get a clean answer (timeout while reading the
        # response, 5xx, ...). An ambiguous failure must never be blindly retried.
        self.ambiguous = ambiguous
        self.platform_post_id = platform_post_id
        self.platform_url = platform_url
        self.error = error
        self.raw_response = raw_response or {}
        self.is_mock = is_mock
        self.posted_at = datetime.utcnow() if success else None


class Reconciliation:
    """Answer to "did the platform actually publish this?" after an ambiguous failure."""

    PUBLISHED = "published"
    NOT_PUBLISHED = "not_published"
    UNKNOWN = "unknown"

    def __init__(
        self,
        outcome: str,
        platform_post_id: Optional[str] = None,
        platform_url: Optional[str] = None,
        raw_response: Optional[dict] = None,
        detail: str = "",
    ):
        self.outcome = outcome
        self.platform_post_id = platform_post_id
        self.platform_url = platform_url
        self.raw_response = raw_response or {}
        self.detail = detail

    @classmethod
    def published(cls, platform_post_id=None, platform_url=None, raw_response=None, detail=""):
        return cls(cls.PUBLISHED, platform_post_id, platform_url, raw_response, detail)

    @classmethod
    def not_published(cls, detail=""):
        return cls(cls.NOT_PUBLISHED, detail=detail)

    @classmethod
    def unknown(cls, detail="this platform offers no way to look up a sent post"):
        return cls(cls.UNKNOWN, detail=detail)


def _not_sent_exceptions() -> tuple:
    """Errors raised before any request bytes could have reached the platform."""
    import httpx

    return (
        httpx.ConnectError,
        httpx.ConnectTimeout,
        httpx.PoolTimeout,
        httpx.InvalidURL,
        FileNotFoundError,
        PermissionError,
    )


def _parse_graph_time(value: Optional[str]) -> Optional[datetime]:
    """Graph API timestamps ("2026-11-29T10:00:00+0000") as naive UTC, or None."""
    if not value:
        return None
    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%S%z")
    except ValueError:
        return None
    return parsed.astimezone(timezone.utc).replace(tzinfo=None)


def is_ambiguous_status(status_code: int) -> bool:
    """5xx / 408: the platform may have processed the request before failing."""
    return status_code >= 500 or status_code == 408


class PostMetrics:
    """Engagement read back from a platform for one published post."""

    def __init__(
        self,
        impressions: Optional[int] = None,
        clicks: Optional[int] = None,
        likes: Optional[int] = None,
        shares: Optional[int] = None,
        comments: Optional[int] = None,
        reach: Optional[int] = None,
        spend: Optional[float] = None,
        is_mock: bool = False,
        error: Optional[str] = None,
        unavailable: bool = False,
    ):
        self.impressions = None if impressions is None else int(impressions)
        self.clicks = None if clicks is None else int(clicks)
        self.likes = None if likes is None else int(likes)
        self.shares = None if shares is None else int(shares)
        self.comments = None if comments is None else int(comments)
        self.reach = None if reach is None else int(reach)
        self.spend = None if spend is None else float(spend)
        self.is_mock = is_mock
        self.error = error
        self.unavailable = unavailable

    @property
    def ok(self) -> bool:
        return self.error is None

    @property
    def ctr(self) -> Optional[float]:
        return round(self.clicks / self.impressions, 6) if self.impressions and self.clicks is not None else None

    def as_dict(self) -> dict:
        return {
            "impressions": self.impressions,
            "clicks": self.clicks,
            "likes": self.likes,
            "shares": self.shares,
            "comments": self.comments,
            "reach": self.reach,
            "ctr": self.ctr,
            "spend": self.spend,
        }


class SocialPlatformAdapter(ABC):
    platform_name: str = "base"
    # False for MockAdapter — lets callers tell a real integration from a stub.
    is_live: bool = True

    @abstractmethod
    async def post(self, payload: PostPayload) -> PostResult:
        """Publish content. Must be idempotent."""
        ...

    @abstractmethod
    async def fetch_metrics(self, platform_post_id: str) -> PostMetrics:
        """Read engagement back for a previously published post."""
        ...

    @abstractmethod
    async def health_check(self) -> bool:
        """Returns True if credentials are valid."""
        ...

    def exception_is_ambiguous(self, exc: BaseException, state: dict) -> bool:
        """Could the platform have accepted the request that raised `exc`?

        Only errors that happen before the request is sent are definitely safe;
        anything else (read timeout, protocol error, a parsing error on a 200)
        is treated as ambiguous. Adapters with multi-step flows override this.
        """
        return not isinstance(exc, _not_sent_exceptions())

    async def reconcile(self, payload: PostPayload, since: datetime) -> Reconciliation:
        """Check the platform for a post whose outcome is ambiguous.

        Default: UNKNOWN. Telegram's Bot API and WhatsApp's Cloud API offer no
        lookup for sent messages, so those outcomes can only be confirmed by a
        person. No platform adapter here claims exactly-once publishing.
        """
        return Reconciliation.unknown()


def _resolve_local_media(image_url: Optional[str]):
    """
    Map a poster URL back to the file on disk, or None if it isn't ours.

    Lets Telegram upload the bytes directly instead of handing the platform a
    URL it has to fetch — which is what makes Telegram usable in live mode from
    a developer machine, where STATIC_BASE_URL is localhost and unreachable
    from the internet. Returns None (caller falls back to the URL form) rather
    than raising, since a non-local URL is a perfectly valid input.
    """
    if not image_url:
        return None
    try:
        from pathlib import Path

        from app.core.config import settings

        filename = image_url.split("/")[-1].split("?")[0]
        if not filename or filename in {".", ".."} or "\\" in filename:
            return None
        configured_dir = Path(settings.POSTER_UPLOAD_DIR)
        candidates = [configured_dir / filename]
        if not configured_dir.is_absolute():
            backend_root = Path(__file__).resolve().parents[3]
            candidates.append(backend_root / configured_dir / filename)
        return next((candidate for candidate in candidates if candidate.is_file()), None)
    except Exception:
        return None


def _is_local_media_url(image_url: Optional[str]) -> bool:
    """Whether an image URL points at this app's local static media."""
    if not image_url:
        return False
    from app.core.config import settings

    return image_url.startswith(settings.STATIC_BASE_URL) or image_url.startswith("/static/")


def redact_credentials(text: str, *secrets: str) -> str:
    """Strip access tokens from error text before it is logged, persisted or returned.

    Meta sends access_token as a URL query param, so httpx exception strings and
    platform error bodies can contain the live token.
    """
    text = re.sub(r"(access_token=)[^&\s\"']+", r"\1<redacted>", text)
    text = re.sub(r"(bot\d+:)[A-Za-z0-9_-]+", r"\1<redacted>", text)
    for secret in secrets:
        if secret:
            text = text.replace(secret, "<redacted>")
    return text


def _api_error(resp) -> str:
    """Human-readable message from a platform error response.

    Platform APIs put the useful part in the body; `raise_for_status()` throws it
    away and leaves only the status code, which is useless for debugging a
    rejected token or a malformed caption.
    """
    try:
        body = resp.json()
    except Exception:
        body = resp.text
    if isinstance(body, dict) and "error" in body:
        err = body["error"]
        if isinstance(err, dict):
            return redact_credentials(f"{resp.status_code}: {err.get('message', err)}")
    return redact_credentials(f"{resp.status_code}: {body}")


# ─── Mock Adapter (Demo / Fallback) ──────────────────────────────────────────

class MockAdapter(SocialPlatformAdapter):
    is_live = False

    def __init__(self, platform: str):
        self.platform_name = platform

    async def post(self, payload: PostPayload) -> PostResult:
        await asyncio.sleep(0.3)  # simulate network latency
        fake_id = f"mock_{self.platform_name}_{uuid.uuid4().hex[:12]}"
        fake_url = f"https://{self.platform_name}.example.com/posts/{fake_id}"
        logger.info("mock_post_published", platform=self.platform_name, post_id=fake_id)
        return PostResult(
            success=True,
            platform_post_id=fake_id,
            platform_url=fake_url,
            raw_response={"id": fake_id, "url": fake_url, "mode": "mock"},
            is_mock=True,
        )

    async def fetch_metrics(self, platform_post_id: str) -> PostMetrics:
        """Deterministic per post id, so repeated syncs don't make numbers jump.

        Always flagged `is_mock` — callers must label anything derived from it
        rather than presenting it as measured engagement.
        """
        h = hashlib.sha256(platform_post_id.encode()).digest()
        impressions = 500 + h[0] * 12
        reach = int(impressions * 0.7)
        clicks = int(impressions * (0.01 + h[1] / 255 * 0.04))
        return PostMetrics(
            impressions=impressions,
            reach=reach,
            clicks=clicks,
            likes=int(clicks * 1.8),
            shares=h[2] % 20,
            comments=h[3] % 15,
            is_mock=True,
        )

    async def health_check(self) -> bool:
        return True


# ─── Instagram Adapter (Meta Graph API) ──────────────────────────────────────

class InstagramAdapter(SocialPlatformAdapter):
    platform_name = "instagram"

    def __init__(self, access_token: str, ig_user_id: str):
        self.access_token = access_token
        self.ig_user_id = ig_user_id
        self._base = graph_base()

    async def post(self, payload: PostPayload) -> PostResult:
        import httpx

        if not payload.image_url:
            return PostResult(success=False, error="Instagram requires an image_url")

        state = payload.state
        async with httpx.AsyncClient(timeout=30) as client:
            # Step 1: create media container. A container that was already made
            # for this post (a previous attempt) is reused, so retries never
            # pile up new containers and publish exactly the container we checked.
            container_id = state.get("container_id")
            if not container_id:
                container_params = {
                    "image_url": payload.image_url,
                    "caption": payload.text,
                    "access_token": self.access_token,
                }
                if settings.INSTAGRAM_AI_LABEL:
                    # NexMarket posters are AI-generated: ask Meta to show its "AI info" label.
                    container_params["is_ai_generated"] = "true"
                r1 = await client.post(
                    f"{self._base}/{self.ig_user_id}/media",
                    params=container_params,
                )
                if r1.status_code >= 400:
                    # Nothing can have been published yet: always safe to retry.
                    return PostResult(success=False, error=f"container: {_api_error(r1)}")
                container_id = r1.json()["id"]
                state["container_id"] = container_id

            # Step 2: wait for Meta to finish ingesting the image
            ready = await self._await_container(client, container_id)
            if not ready:
                return PostResult(
                    success=False,
                    error=f"container {container_id} not ready after "
                          f"{IG_CONTAINER_POLL_ATTEMPTS * IG_CONTAINER_POLL_INTERVAL}s",
                )

            # Step 3: publish container. From the moment this request is sent, a
            # failure to read the answer is ambiguous (see exception_is_ambiguous).
            state["stage"] = "publishing"
            r2 = await client.post(
                f"{self._base}/{self.ig_user_id}/media_publish",
                params={
                    "creation_id": container_id,
                    "access_token": self.access_token,
                },
            )
            if r2.status_code >= 400:
                return PostResult(
                    success=False,
                    error=f"publish: {_api_error(r2)}",
                    ambiguous=is_ambiguous_status(r2.status_code),
                )
            post_id = r2.json()["id"]
            state["stage"] = "published"

            # The shortcode (not the media id) is what appears in a public URL.
            # Cosmetic and optional: a failure here must NEVER turn a successful
            # publish into a failure (that used to trigger a duplicate post).
            permalink = None
            try:
                r3 = await client.get(
                    f"{self._base}/{post_id}",
                    params={"fields": "permalink", "access_token": self.access_token},
                )
                if r3.status_code < 400:
                    permalink = r3.json().get("permalink")
            except Exception as exc:
                logger.warning(
                    "instagram_permalink_lookup_failed",
                    error=redact_credentials(str(exc), self.access_token),
                )

        return PostResult(
            success=True,
            platform_post_id=post_id,
            platform_url=permalink or f"https://www.instagram.com/p/{post_id}/",
            raw_response={"id": post_id, "container_id": container_id},
        )

    def exception_is_ambiguous(self, exc: BaseException, state: dict) -> bool:
        # Before media_publish is sent nothing can have been published.
        if state.get("stage") != "publishing":
            return False
        return super().exception_is_ambiguous(exc, state)

    async def reconcile(self, payload: PostPayload, since: datetime) -> Reconciliation:
        """Ask Meta whether the container we tried to publish is now PUBLISHED."""
        import httpx

        state = payload.state
        container_id = state.get("container_id")
        if not container_id:
            return Reconciliation.not_published("no container was created")
        await asyncio.sleep(IG_RECONCILE_SETTLE_SECONDS)
        try:
            async with httpx.AsyncClient(timeout=20) as client:
                r = await client.get(
                    f"{self._base}/{container_id}",
                    params={"fields": "status_code", "access_token": self.access_token},
                )
                if r.status_code >= 400:
                    return Reconciliation.unknown(f"container status lookup failed: {_api_error(r)}")
                status = r.json().get("status_code")

                if status == "PUBLISHED":
                    media_id, permalink = container_id, None
                    try:
                        m = await client.get(
                            f"{self._base}/{self.ig_user_id}/media",
                            params={
                                "fields": "id,caption,permalink",
                                "limit": 10,
                                "access_token": self.access_token,
                            },
                        )
                        if m.status_code < 400:
                            for item in m.json().get("data", []):
                                if (item.get("caption") or "").strip() == payload.text.strip():
                                    media_id, permalink = item["id"], item.get("permalink")
                                    break
                    except Exception:
                        pass  # the container id still proves it was published
                    return Reconciliation.published(
                        platform_post_id=media_id,
                        platform_url=permalink or f"https://www.instagram.com/p/{media_id}/",
                        raw_response={"id": media_id, "container_id": container_id, "reconciled": True},
                    )
                if status in ("ERROR", "EXPIRED"):
                    state.pop("container_id", None)  # unusable: next attempt makes a new one
                    return Reconciliation.not_published(f"container status {status}")
                if status in ("FINISHED", "IN_PROGRESS"):
                    return Reconciliation.not_published(f"container status {status}")
                return Reconciliation.unknown(f"unexpected container status {status!r}")
        except Exception as exc:
            return Reconciliation.unknown(
                f"container status lookup failed: {redact_credentials(str(exc), self.access_token)}"
            )

    async def _await_container(self, client, container_id: str) -> bool:
        for _ in range(IG_CONTAINER_POLL_ATTEMPTS):
            r = await client.get(
                f"{self._base}/{container_id}",
                params={"fields": "status_code", "access_token": self.access_token},
            )
            if r.status_code >= 400:
                return False
            status = r.json().get("status_code")
            if status == "FINISHED":
                return True
            if status == "ERROR":
                return False
            await asyncio.sleep(IG_CONTAINER_POLL_INTERVAL)
        return False

    async def fetch_metrics(self, platform_post_id: str) -> PostMetrics:
        import httpx

        try:
            async with httpx.AsyncClient(timeout=20) as client:
                insights = await client.get(
                    f"{self._base}/{platform_post_id}/insights",
                    params={
                        "metric": "impressions,reach",
                        "access_token": self.access_token,
                    },
                )
                counts = await client.get(
                    f"{self._base}/{platform_post_id}",
                    params={
                        "fields": "like_count,comments_count",
                        "access_token": self.access_token,
                    },
                )
        except Exception as exc:
            return PostMetrics(error=redact_credentials(str(exc), self.access_token))

        if counts.status_code >= 400:
            return PostMetrics(error=_api_error(counts))

        values = {}
        if insights.status_code < 400:
            for row in insights.json().get("data", []):
                vals = row.get("values") or [{}]
                values[row.get("name")] = vals[0].get("value", 0)

        body = counts.json()
        return PostMetrics(
            impressions=values.get("impressions"),
            reach=values.get("reach"),
            likes=body.get("like_count"),
            comments=body.get("comments_count"),
        )

    async def health_check(self) -> bool:
        import httpx

        try:
            async with httpx.AsyncClient(timeout=10) as client:
                r = await client.get(
                    f"{self._base}/{self.ig_user_id}",
                    params={"access_token": self.access_token, "fields": "id,name"},
                )
                return r.status_code == 200
        except Exception:
            return False


# ─── Facebook Adapter (Meta Graph API) ───────────────────────────────────────

class FacebookAdapter(SocialPlatformAdapter):
    platform_name = "facebook"

    def __init__(self, access_token: str, page_id: str):
        self.access_token = access_token
        self.page_id = page_id
        self._base = graph_base()

    async def post(self, payload: PostPayload) -> PostResult:
        import httpx

        async with httpx.AsyncClient(timeout=30) as client:
            if payload.image_url:
                # /photos publishes the image itself. Passing it as `link` on
                # /feed only produces a link preview, which is not a poster post.
                r = await client.post(
                    f"{self._base}/{self.page_id}/photos",
                    params={
                        "url": payload.image_url,
                        "caption": payload.text,
                        "access_token": self.access_token,
                    },
                )
            else:
                r = await client.post(
                    f"{self._base}/{self.page_id}/feed",
                    params={"message": payload.text, "access_token": self.access_token},
                )

            if r.status_code >= 400:
                return PostResult(
                    success=False,
                    error=_api_error(r),
                    ambiguous=is_ambiguous_status(r.status_code),
                )
            body = r.json()

        # /photos returns {id, post_id}; /feed returns {id}.
        post_id = body.get("post_id") or body["id"]
        return PostResult(
            success=True,
            platform_post_id=post_id,
            platform_url=f"https://www.facebook.com/{post_id}",
            raw_response=body,
        )

    async def reconcile(self, payload: PostPayload, since: datetime) -> Reconciliation:
        """Best effort: look for a recent page post with the same text.

        Finding it proves the post exists. NOT finding it proves nothing (the
        feed can lag), so that case stays UNKNOWN rather than "safe to retry".
        """
        import httpx

        try:
            async with httpx.AsyncClient(timeout=20) as client:
                r = await client.get(
                    f"{self._base}/{self.page_id}/posts",
                    params={
                        "fields": "id,message,created_time",
                        "limit": 10,
                        "access_token": self.access_token,
                    },
                )
            if r.status_code >= 400:
                return Reconciliation.unknown(f"page post lookup failed: {_api_error(r)}")
            wanted = payload.text.strip()
            for item in r.json().get("data", []):
                created = _parse_graph_time(item.get("created_time"))
                if (item.get("message") or "").strip() == wanted and (
                    created is None or created >= since - FACEBOOK_RECONCILE_SKEW
                ):
                    post_id = item["id"]
                    return Reconciliation.published(
                        platform_post_id=post_id,
                        platform_url=f"https://www.facebook.com/{post_id}",
                        raw_response={"id": post_id, "reconciled": True},
                    )
            return Reconciliation.unknown("no matching page post found, but absence cannot be proven")
        except Exception as exc:
            return Reconciliation.unknown(
                f"page post lookup failed: {redact_credentials(str(exc), self.access_token)}"
            )

    async def fetch_metrics(self, platform_post_id: str) -> PostMetrics:
        import httpx

        try:
            async with httpx.AsyncClient(timeout=20) as client:
                insights = await client.get(
                    f"{self._base}/{platform_post_id}/insights",
                    params={
                        "metric": "post_impressions,post_impressions_unique,post_clicks",
                        "access_token": self.access_token,
                    },
                )
                counts = await client.get(
                    f"{self._base}/{platform_post_id}",
                    params={
                        "fields": "likes.summary(true),comments.summary(true),shares",
                        "access_token": self.access_token,
                    },
                )
        except Exception as exc:
            return PostMetrics(error=redact_credentials(str(exc), self.access_token))

        if counts.status_code >= 400:
            return PostMetrics(error=_api_error(counts))

        values = {}
        if insights.status_code < 400:
            for row in insights.json().get("data", []):
                vals = row.get("values") or [{}]
                values[row.get("name")] = vals[0].get("value", 0)

        body = counts.json()
        return PostMetrics(
            impressions=values.get("post_impressions"),
            reach=values.get("post_impressions_unique"),
            clicks=values.get("post_clicks"),
            likes=body.get("likes", {}).get("summary", {}).get("total_count"),
            comments=body.get("comments", {}).get("summary", {}).get("total_count"),
            shares=(body.get("shares") or {}).get("count"),
        )

    async def health_check(self) -> bool:
        import httpx

        try:
            async with httpx.AsyncClient(timeout=10) as client:
                r = await client.get(
                    f"{self._base}/{self.page_id}",
                    params={"access_token": self.access_token, "fields": "id,name"},
                )
                return r.status_code == 200
        except Exception:
            return False


# ─── Telegram Adapter ─────────────────────────────────────────────────────────

class TelegramAdapter(SocialPlatformAdapter):
    """
    Official Telegram Bot API.

    Notably the ONE platform here that works in live mode without a publicly
    reachable server: `sendPhoto` accepts a multipart file upload, so the poster
    is pushed as bytes rather than as a URL Telegram has to fetch. Instagram,
    Facebook and WhatsApp all require a public URL (see PUBLIC_MEDIA_BASE_URL).
    The URL form is kept as a fallback for when the local file cannot be found.
    """

    platform_name = "telegram"

    def __init__(self, bot_token: str, chat_id: str):
        self.bot_token = bot_token.strip()
        self.chat_id = chat_id.strip()
        self._base = f"https://api.telegram.org/bot{self.bot_token}"

    @property
    def _safe_base(self) -> str:
        """Base URL with the token redacted — safe to put in an error message."""
        return "https://api.telegram.org/bot<redacted>"

    async def post(self, payload: PostPayload) -> PostResult:
        import httpx

        if not self.bot_token or not self.chat_id:
            return PostResult(
                success=False,
                error="Telegram requires TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID",
            )

        local_file = _resolve_local_media(payload.image_url) if payload.image_url else None

        async with httpx.AsyncClient(timeout=30) as client:
            if local_file is not None:
                # Preferred path: upload the bytes directly.
                with open(local_file, "rb") as fh:
                    r = await client.post(
                        f"{self._base}/sendPhoto",
                        data={"chat_id": self.chat_id, "caption": payload.text[:1024]},
                        files={"photo": (local_file.name, fh, "image/png")},
                    )
            elif payload.image_url and not _is_local_media_url(payload.image_url):
                r = await client.post(
                    f"{self._base}/sendPhoto",
                    data={
                        "chat_id": self.chat_id,
                        "photo": payload.image_url,
                        "caption": payload.text[:1024],
                    },
                )
            elif payload.image_url:
                return PostResult(
                    success=False,
                    error="Telegram could not find the local poster file to upload",
                )
            else:
                r = await client.post(
                    f"{self._base}/sendMessage",
                    data={"chat_id": self.chat_id, "text": payload.text},
                )

            if r.status_code >= 400:
                return PostResult(
                    success=False,
                    error=_telegram_error(r),
                    ambiguous=is_ambiguous_status(r.status_code),
                )

            body = r.json()

        if not body.get("ok"):
            # Telegram can return HTTP 200 with {"ok": false}.
            return PostResult(success=False, error=str(body.get("description", body)))

        result = body.get("result", {})
        message_id = str(result.get("message_id", ""))
        chat = result.get("chat", {}) or {}
        username = chat.get("username")
        url = f"https://t.me/{username}/{message_id}" if username else None

        return PostResult(
            success=True,
            platform_post_id=message_id,
            platform_url=url,
            raw_response=body,
        )

    async def fetch_metrics(self, platform_post_id: str) -> PostMetrics:
        """
        The Bot API exposes no per-message analytics for ordinary sends — view
        counts exist only for channel posts via a different surface, and there is
        no impressions/clicks concept at all.

        Returns an explicit error rather than zeros: zeros would be indexed by
        the analytics tab as real measurements and silently drag every average
        down, which is exactly the "fabricated statistics" failure this codebase
        already guards against elsewhere with `is_mock`/`fallback` flags.
        """
        return PostMetrics(
            error="Telegram Bot API exposes no per-message engagement metrics",
            unavailable=True,
        )

    async def get_updates(self, offset: int | None = None, timeout_seconds: int = 20) -> list[dict]:
        """Long-poll Telegram updates for replies to posts published by this bot."""
        import json
        import httpx

        params = {
            "timeout": timeout_seconds,
            "allowed_updates": json.dumps([
                "message", "edited_message", "channel_post", "edited_channel_post",
                "message_reaction", "message_reaction_count",
            ]),
        }
        if offset is not None:
            params["offset"] = offset

        async with httpx.AsyncClient(timeout=timeout_seconds + 5) as client:
            response = await client.get(f"{self._base}/getUpdates", params=params)
        try:
            body = response.json()
        except ValueError as exc:
            raise RuntimeError("Telegram getUpdates returned invalid JSON") from exc
        if response.status_code >= 400 or not body.get("ok"):
            raise RuntimeError(str(body.get("description", "Telegram getUpdates failed")))
        return body.get("result", [])

    async def enable_long_polling(self) -> None:
        """Disable webhook delivery without discarding queued updates."""
        import httpx

        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.post(
                f"{self._base}/deleteWebhook",
                data={"drop_pending_updates": "false"},
            )
        try:
            body = response.json()
        except ValueError as exc:
            raise RuntimeError("Telegram deleteWebhook returned invalid JSON") from exc
        if response.status_code >= 400 or not body.get("ok"):
            raise RuntimeError(str(body.get("description", "Telegram deleteWebhook failed")))

    @staticmethod
    def parse_update(update: dict) -> dict:
        """Extract only fields Telegram exposes in an incoming update.

        Telegram Bot API has no history endpoint for a bot to poll after the
        fact. Channel/message updates are therefore the source of truth for
        views, reactions, reply counts, and reply text.
        """
        message = (
            update.get("message")
            or update.get("channel_post")
            or update.get("edited_message")
            or update.get("edited_channel_post")
        )
        if message:
            replies = message.get("replies") or {}
            reactions = message.get("reactions") or {}
            reaction_count = sum(
                int(item.get("count", 0) or 0)
                for item in reactions.get("results", [])
            ) if reactions else None
            reply_to = message.get("reply_to_message") or {}
            return {
                "kind": "comment" if reply_to.get("message_id") is not None and (message.get("text") or message.get("caption")) else "message",
                "message_id": str(message.get("message_id")) if message.get("message_id") is not None else None,
                "parent_message_id": str(reply_to.get("message_id")) if reply_to.get("message_id") is not None else None,
                "chat_id": str((message.get("chat") or {}).get("id")) if (message.get("chat") or {}).get("id") is not None else None,
                "text": message.get("text") or message.get("caption"),
                "event_date": datetime.utcfromtimestamp(message["date"]) if message.get("date") else None,
                "views": message.get("views"),
                "reactions": reaction_count,
                "replies": replies.get("replies") if replies else None,
                "raw": update,
            }

        reaction_update = update.get("message_reaction") or update.get("message_reaction_count")
        if reaction_update:
            return {
                "kind": "reaction",
                "message_id": str(reaction_update.get("message_id")) if reaction_update.get("message_id") is not None else None,
                "parent_message_id": None,
                "chat_id": str((reaction_update.get("chat") or {}).get("id")) if (reaction_update.get("chat") or {}).get("id") is not None else None,
                "text": None,
                "event_date": None,
                "views": None,
                "reactions": None,
                "replies": None,
                "raw": update,
            }

        return {"kind": "unknown", "raw": update}

    async def health_check(self) -> bool:
        import httpx

        if not self.bot_token or not self.chat_id:
            return False
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                bot = await client.get(f"{self._base}/getMe")
                if bot.status_code != 200 or not bot.json().get("ok", False):
                    return False
                chat = await client.get(
                    f"{self._base}/getChat",
                    params={"chat_id": self.chat_id},
                )
                return chat.status_code == 200 and chat.json().get("ok", False)
        except Exception:
            return False


def _telegram_error(resp) -> str:
    """
    Telegram error text, with the bot token stripped.

    `_api_error()` can echo a request URL, and Telegram puts the bot token in
    the PATH — so the generic helper would leak the credential straight into a
    log line and a stored `error_message` DB column.
    """
    try:
        body = resp.json()
        detail = body.get("description", body)
    except Exception:
        detail = resp.text
    return f"{resp.status_code}: {detail}"


# ─── WhatsApp Business Adapter ────────────────────────────────────────────────

class WhatsAppAdapter(SocialPlatformAdapter):
    """
    Official WhatsApp Business Cloud API.

    Unlike the other adapters this is business MESSAGE DISTRIBUTION, not
    broadcast publishing: there is no public feed, each send targets a specific
    recipient number, and outside a 24-hour customer-service window Meta only
    permits pre-approved message templates.
    """

    platform_name = "whatsapp"

    def __init__(self, access_token: str, phone_number_id: str, recipient: str):
        self.access_token = access_token
        self.phone_number_id = phone_number_id
        self.recipient = recipient
        self._base = graph_base()

    async def post(self, payload: PostPayload) -> PostResult:
        import httpx

        if payload.image_url:
            body = {
                "messaging_product": "whatsapp",
                "to": self.recipient,
                "type": "image",
                "image": {"link": payload.image_url, "caption": payload.text[:1024]},
            }
        else:
            body = {
                "messaging_product": "whatsapp",
                "to": self.recipient,
                "type": "text",
                "text": {"body": payload.text},
            }

        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.post(
                f"{self._base}/{self.phone_number_id}/messages",
                headers={"Authorization": f"Bearer {self.access_token}"},
                json=body,
            )
            if r.status_code >= 400:
                return PostResult(
                    success=False,
                    error=_api_error(r),
                    ambiguous=is_ambiguous_status(r.status_code),
                )
            data = r.json()

        messages = data.get("messages") or []
        if not messages:
            return PostResult(success=False, error=f"no message id in response: {data}")

        return PostResult(
            success=True,
            platform_post_id=messages[0].get("id"),
            platform_url=None,          # WhatsApp messages have no public URL
            raw_response=data,
        )

    async def fetch_metrics(self, platform_post_id: str) -> PostMetrics:
        """
        Delivery/read receipts arrive by webhook callback, not by polling — there
        is no "fetch status for message id" endpoint. Same reasoning as Telegram:
        an explicit error beats zeros that look like real measurements.
        """
        return PostMetrics(
            error="WhatsApp delivery status arrives via webhook, not a metrics read",
        )

    async def health_check(self) -> bool:
        import httpx

        try:
            async with httpx.AsyncClient(timeout=10) as client:
                r = await client.get(
                    f"{self._base}/{self.phone_number_id}",
                    headers={"Authorization": f"Bearer {self.access_token}"},
                )
                return r.status_code == 200
        except Exception:
            return False
