"""
Guards in front of every LIVE social-media publish.

Posting to a real account is the one action in this app that is public and irreversible, so it
gets its own limits independent of the UI:

* Caption sanitising: control characters, zero-width characters and Unicode bidi overrides are
  removed (bidi overrides can make a link or a word display differently from what it is), and
  links to domains outside `POST_LINK_ALLOWLIST` are stripped when an allow-list is configured.
* Rate limit: at most one live post per platform every `LIVE_POST_MIN_INTERVAL_SECONDS`.
* Daily cap: at most `LIVE_POST_DAILY_CAP` live posts per platform in any rolling 24 hours, so a
  runaway automation (or a stolen app key) cannot flood the account.

Mock mode is not limited: nothing leaves the machine.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta
from typing import Optional
from urllib.parse import urlparse

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings

# Zero-width and bidirectional-control characters used for spoofing. ZWNJ/ZWJ (U+200C/U+200D)
# are kept: Indic scripts and emoji sequences need them to render correctly.
_INVISIBLE = re.compile("[​‎‏‪-‮⁠-⁤⁦-⁩﻿]")
_KEEP_FORMAT = {"‌", "‍"}
_URL = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_MANY_BLANK_LINES = re.compile(r"\n{3,}")


def _allowed_domains() -> list[str]:
    raw = getattr(settings, "POST_LINK_ALLOWLIST", "") or ""
    return [d.strip().lower().lstrip(".") for d in raw.split(",") if d.strip()]


def _link_allowed(url: str, allowed: list[str]) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return any(host == d or host.endswith("." + d) for d in allowed)


def sanitize_caption(text: Optional[str]) -> str:
    """Make post text safe to publish; the content itself is not rewritten."""
    text = _INVISIBLE.sub("", text or "")
    text = "".join(
        ch for ch in text
        if ch in "\n\t" or ch in _KEEP_FORMAT
        or unicodedata.category(ch) not in ("Cc", "Cf", "Cs", "Co")
    )
    allowed = _allowed_domains()
    if allowed:
        text = _URL.sub(lambda m: m.group(0) if _link_allowed(m.group(0), allowed) else "", text)
    text = _MANY_BLANK_LINES.sub("\n\n", text.replace("\r\n", "\n"))
    return text.strip()


async def live_publish_block_reason(db: AsyncSession, platform: str, exclude_post_id: Optional[str] = None) -> Optional[str]:
    """Why a live publish must not happen now, or None when it may."""
    from app.models.models import SocialPost

    now = datetime.utcnow()
    base = (
        select(func.count(SocialPost.id), func.max(SocialPost.posted_at))
        .where(SocialPost.platform == platform)
        .where(SocialPost.status == "posted")
        .where(SocialPost.is_mock.is_(False))
        .where(SocialPost.posted_at >= now - timedelta(days=1))
    )
    if exclude_post_id:
        base = base.where(SocialPost.id != exclude_post_id)
    count, last = (await db.execute(base)).one()

    cap = int(getattr(settings, "LIVE_POST_DAILY_CAP", 20))
    if cap >= 0 and (count or 0) >= cap:
        return (
            f"Blocked by safety limit: {count} live {platform} posts in the last 24 hours "
            f"(LIVE_POST_DAILY_CAP={cap})."
        )
    interval = int(getattr(settings, "LIVE_POST_MIN_INTERVAL_SECONDS", 60))
    if interval > 0 and last is not None and (now - last).total_seconds() < interval:
        wait = int(interval - (now - last).total_seconds())
        return (
            f"Blocked by safety limit: the last live {platform} post was under {interval}s ago; "
            f"try again in {wait}s."
        )
    return None
