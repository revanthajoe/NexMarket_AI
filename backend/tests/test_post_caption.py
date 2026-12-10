"""A post carries the campaign's real ad copy (headline, body, CTA, hashtags), not "<product> — <offer>"."""
from __future__ import annotations

import pytest

from app.models.models import AdCopy, Campaign, Poster
from app.services.posting.posting_service import (
    compose_post_caption,
    resolve_post_image,
    resolve_post_text,
)


def _ad(**kw):
    base = dict(
        campaign_id="c", platform="telegram", headline="Your OS, finally fast",
        body="Nizho OS boots in seconds and keeps your files safe.",
        cta_variants=["Download free", "Learn more"], hashtags=["NizhoOS", "#Students"],
        tone="professional", fallback=False,
    )
    base.update(kw)
    return AdCopy(**base)


def test_caption_has_headline_body_cta_and_hashtags():
    text = compose_post_caption(_ad(), "telegram")
    assert text.splitlines()[0] == "Your OS, finally fast"
    assert "boots in seconds" in text
    assert "Download free" in text
    assert "#NizhoOS #Students" in text


def test_caption_fits_telegram_limit_and_keeps_cta_and_tags():
    text = compose_post_caption(_ad(body="word " * 600), "telegram")
    assert len(text) <= 1024
    assert text.rstrip().endswith("#NizhoOS #Students")
    assert "Download free" in text


def test_hashtags_already_in_body_are_not_repeated():
    text = compose_post_caption(_ad(body="Fast and safe. #NizhoOS #Students"), "telegram")
    assert text.count("#NizhoOS") == 1


async def _campaign(db):
    c = Campaign(
        name="Introducing a product", product_name="Nizho OS", description="An immutable OS for students",
        offer="PROMOTION", target_audience="Students and Developers", campaign_goal="brand awareness",
        preferred_platform="telegram",
    )
    db.add(c)
    await db.flush()
    return c


@pytest.mark.asyncio
async def test_without_ad_copy_id_the_newest_real_copy_is_used_not_the_promotion_line():
    from app.db.session import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        c = await _campaign(db)
        db.add(_ad(campaign_id=c.id, platform="instagram", headline="Instagram one"))
        db.add(_ad(campaign_id=c.id, platform="telegram", headline="Telegram one"))
        db.add(_ad(campaign_id=c.id, platform="telegram", headline="Template", fallback=True))
        await db.flush()

        text = await resolve_post_text(db, c.id, None, "telegram")
        assert text.startswith("Telegram one")
        assert "PROMOTION" not in text.splitlines()[0]
        # Another platform without its own copy still gets real copy, not the campaign line.
        assert not (await resolve_post_text(db, c.id, None, "whatsapp")).startswith("Nizho OS —")
        await db.rollback()


@pytest.mark.asyncio
async def test_campaign_line_only_when_no_ad_copy_exists():
    from app.db.session import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        c = await _campaign(db)
        assert await resolve_post_text(db, c.id, None, "telegram") == "Nizho OS — PROMOTION"
        await db.rollback()


@pytest.mark.asyncio
async def test_post_without_poster_id_uses_the_campaigns_newest_poster():
    from app.db.session import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        c = await _campaign(db)
        db.add(Poster(campaign_id=c.id, image_url="http://x/static/posters/a.png", prompt_used="p", provider="local"))
        await db.flush()
        assert await resolve_post_image(db, None, c.id) == "http://x/static/posters/a.png"
        assert await resolve_post_image(db, None, None) is None
        await db.rollback()
