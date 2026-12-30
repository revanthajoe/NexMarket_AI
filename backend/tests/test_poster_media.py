from urllib.parse import urlsplit

import httpx
import pytest

from app.core.config import settings
from app.core.poster_media import media_signature
from app.main import app
from app.services.posting.meta import public_image_url


@pytest.mark.asyncio
async def test_private_media_and_expiring_delivery(monkeypatch, tmp_path):
    key = "media-test-key"
    monkeypatch.setattr(settings, "APP_API_KEY", key)
    monkeypatch.setattr(settings, "POSTER_UPLOAD_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "PUBLIC_MEDIA_BASE_URL", "https://media.example.com/static")
    (tmp_path / "draft.png").write_bytes(b"draft-image")
    (tmp_path / "delivery.png").write_bytes(b"approved-image")
    signed_url, error = public_image_url("http://legacy-origin.example.com/static/posters/delivery.png")
    assert error is None
    signed = urlsplit(signed_url)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        private = "/api/v1/poster-media/draft.png"
        assert (await client.get(private)).status_code == 401
        assert (await client.head("/static/posters/draft.png")).status_code == 404
        assert (await client.get(f"/static/posters/draft.png?{signed.query}")).status_code == 404
        assert (await client.get(private, headers={"X-App-Api-Key": key})).content == b"draft-image"
        delivery = await client.get(signed_url)
        assert delivery.content == b"approved-image"
        assert delivery.headers["cache-control"] == "private, no-store"
        assert (await client.head(signed_url)).status_code == 200
        grant = {"expires": 1, "signature": media_signature(key, "delivery.png", 1)}
        assert (await client.get("/static/posters/delivery.png", params=grant)).status_code == 404
