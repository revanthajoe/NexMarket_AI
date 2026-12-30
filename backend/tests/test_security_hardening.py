"""Phase 1 security hardening regression tests.

Covers: filename path traversal, credential redaction in error strings,
generic 500 details, brand-kit path disclosure, docs/health gating,
gitignore env coverage and dockerignore secret exclusion.
"""
from __future__ import annotations

import asyncio
import re
import subprocess
from pathlib import Path
from io import BytesIO

import httpx
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from PIL import Image

from app.main import app
from app.utils.filenames import safe_slug

REPO_ROOT = Path(__file__).resolve().parents[2]

CAMPAIGN_PAYLOAD = {
    "name": "Security Hardening Test",
    "product_name": "CloudNotes Pro",
    "description": "Test campaign for security regression tests",
    "offer": "50% off",
    "target_audience": "testers",
    "campaign_goal": "brand_awareness",
    "preferred_platform": "instagram",
    "budget": 100.0,
}

FAKE_TOKEN = "FAKE-TEST-TOKEN-abc123"  # never a real credential


@pytest_asyncio.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


# ── safe_slug / path traversal ────────────────────────────────────────────────

@pytest.mark.parametrize(
    "name",
    ["../../evil", "..\\..\\evil", "a/b/c", "....//x", "C:\\Windows\\system32", ".."],
)
def test_safe_slug_strips_path_traversal(name):
    slug = safe_slug(name)
    assert re.fullmatch(r"[a-z0-9_-]*", slug)
    assert "." not in slug and "/" not in slug and "\\" not in slug


def test_safe_slug_preserves_ordinary_names():
    assert safe_slug("CloudNotes Pro") == "cloudnotes_pro"
    assert safe_slug("Crème Brûlée №5")  # unicode collapses but stays safe
    assert safe_slug("नमस्ते") == ""  # caller applies the 'campaign' fallback


@pytest.mark.asyncio
async def test_mock_poster_cannot_escape_upload_dir(tmp_path, monkeypatch):
    from app.services.ai import poster_generator as pg

    monkeypatch.setattr(pg, "_UPLOAD", tmp_path)
    result = await pg.poster_generator._generate_mock("../../escaped", 0)
    fname = result["image_url"].rsplit("/", 1)[-1]
    assert re.fullmatch(r"[a-z0-9_-]+_mock_v0_[0-9a-f]{8}\.png", fname)
    assert (tmp_path / fname).is_file()
    assert len(list(tmp_path.iterdir())) == 1
    assert not (tmp_path.parent / fname).exists()


@pytest.mark.asyncio
async def test_mock_poster_unicode_name_uses_fallback(tmp_path, monkeypatch):
    from app.services.ai import poster_generator as pg

    monkeypatch.setattr(pg, "_UPLOAD", tmp_path)
    result = await pg.poster_generator._generate_mock("नमस्ते", 0)
    fname = result["image_url"].rsplit("/", 1)[-1]
    assert fname.startswith("campaign_mock_v0_")
    assert (tmp_path / fname).is_file()


def test_resolve_local_media_rejects_backslash_traversal(tmp_path, monkeypatch):
    from app.core.config import settings
    from app.services.posting.adapters import _resolve_local_media

    monkeypatch.setattr(settings, "POSTER_UPLOAD_DIR", str(tmp_path))
    (tmp_path / "ok.png").write_bytes(b"png")

    resolved = _resolve_local_media("http://localhost:8000/static/posters/ok.png")
    assert resolved is not None and resolved.name == "ok.png"

    assert _resolve_local_media("http://localhost:8000/static/posters/..\\..\\ok.png") is None
    assert _resolve_local_media("http://localhost:8000/static/posters/..") is None
    assert _resolve_local_media("http://localhost:8000/static/posters/") is None


# ── Credential redaction ──────────────────────────────────────────────────────

def test_redact_credentials_masks_tokens():
    from app.services.posting.adapters import redact_credentials

    text = f"GET https://graph.facebook.com/v19.0/x?access_token={FAKE_TOKEN}&fields=id failed"
    out = redact_credentials(text)
    assert FAKE_TOKEN not in out
    assert "access_token=<redacted>" in out

    tg = "https://api.telegram.org/bot123456:ABC-DEF_token/sendMessage"
    assert "ABC-DEF_token" not in redact_credentials(tg)

    assert FAKE_TOKEN not in redact_credentials(f"error mentioning {FAKE_TOKEN}", FAKE_TOKEN)


def test_api_error_redacts_token_echo():
    from app.services.posting.adapters import _api_error

    class FakeResponse:
        status_code = 400
        text = ""

        def json(self):
            return {"error": {"message": f"Invalid access_token={FAKE_TOKEN}"}}

    out = _api_error(FakeResponse())
    assert FAKE_TOKEN not in out
    assert "<redacted>" in out


class _RaisingClient:
    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def get(self, *args, **kwargs):
        raise httpx.ConnectError(
            f"connection failed for https://graph.facebook.com/v19.0/1/insights?access_token={FAKE_TOKEN}"
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("adapter_name", ["InstagramAdapter", "FacebookAdapter"])
async def test_meta_fetch_metrics_redacts_httpx_exception(monkeypatch, adapter_name):
    from app.services.posting import adapters

    monkeypatch.setattr(httpx, "AsyncClient", _RaisingClient)
    adapter_cls = getattr(adapters, adapter_name)
    adapter = adapter_cls(FAKE_TOKEN, "fake-id")
    metrics = await adapter.fetch_metrics("1")
    assert metrics.error
    assert FAKE_TOKEN not in metrics.error
    assert "<redacted>" in metrics.error


async def _publish_with_failing_instagram(client, monkeypatch, adapter_cls):
    from app.db.session import AsyncSessionLocal
    from app.models.models import SocialPost
    from app.services.posting import posting_service as ps

    real_get_adapter = ps._get_adapter

    def fake_get_adapter(platform):
        if platform == "instagram":
            return adapter_cls(platform)
        return real_get_adapter(platform)

    monkeypatch.setattr(ps, "_get_adapter", fake_get_adapter)

    real_sleep = asyncio.sleep

    async def no_backoff(_seconds):
        await real_sleep(0)

    monkeypatch.setattr(ps.asyncio, "sleep", no_backoff)

    cr = await client.post("/api/v1/campaigns/", json=CAMPAIGN_PAYLOAD)
    cid = cr.json()["id"]
    r = await client.post(
        f"/api/v1/posting/campaign/{cid}/publish", json={"platforms": ["instagram"]}
    )
    assert r.status_code == 200
    post_id = r.json()[0]["id"]

    async with AsyncSessionLocal() as db:
        row = await db.get(SocialPost, post_id)
        assert row.status == "failed"
        assert row.error_message
        assert FAKE_TOKEN not in row.error_message

    status = await client.get(f"/api/v1/posting/{post_id}")
    assert status.status_code == 200
    assert FAKE_TOKEN not in (status.json().get("error_message") or "")
    return post_id


@pytest.mark.asyncio
async def test_publish_persists_redacted_error_from_result(client, monkeypatch):
    from app.services.posting.adapters import MockAdapter, PostResult

    class FailingAdapter(MockAdapter):
        async def post(self, payload):
            return PostResult(
                success=False,
                error=f"failed url https://graph.facebook.com/v19.0/x?access_token={FAKE_TOKEN}",
            )

    await _publish_with_failing_instagram(client, monkeypatch, FailingAdapter)


@pytest.mark.asyncio
async def test_publish_persists_redacted_error_from_exception(client, monkeypatch):
    from app.services.posting.adapters import MockAdapter

    class RaisingAdapter(MockAdapter):
        async def post(self, payload):
            raise httpx.ConnectError(
                f"timeout posting to https://graph.facebook.com/v19.0/x?access_token={FAKE_TOKEN}"
            )

    await _publish_with_failing_instagram(client, monkeypatch, RaisingAdapter)


# ── Generic 500 details ───────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_poster_generate_500_hides_exception_text(client, monkeypatch):
    from app.api.v1.endpoints import posters as posters_endpoint

    async def boom(*args, **kwargs):
        raise RuntimeError("C:/Users/dev/.env SECRET_KEY=supersecretvalue")

    monkeypatch.setattr(posters_endpoint.poster_generator, "generate", boom)

    cr = await client.post("/api/v1/campaigns/", json=CAMPAIGN_PAYLOAD)
    cid = cr.json()["id"]
    r = await client.post(
        "/api/v1/posters/generate", json={"campaign_id": cid, "variations": 1}
    )
    assert r.status_code == 500
    detail = r.json()["detail"]
    assert "supersecretvalue" not in detail
    assert "C:/Users" not in detail


@pytest.mark.asyncio
async def test_poster_evaluate_500_hides_exception_text(client, monkeypatch):
    from app.api.v1.endpoints import posters as posters_endpoint
    from app.db.session import AsyncSessionLocal
    from app.models.models import Poster

    cr = await client.post("/api/v1/campaigns/", json=CAMPAIGN_PAYLOAD)
    cid = cr.json()["id"]
    async with AsyncSessionLocal() as db:
        poster = Poster(campaign_id=cid, image_url="http://localhost:8000/static/posters/x.png")
        db.add(poster)
        await db.commit()
        await db.refresh(poster)
        poster_id = poster.id

    async def boom(*args, **kwargs):
        raise RuntimeError("C:/Users/dev/.env SECRET_KEY=supersecretvalue")

    monkeypatch.setattr(posters_endpoint.poster_evaluator, "evaluate", boom)
    r = await client.post(f"/api/v1/posters/{poster_id}/evaluate")
    assert r.status_code == 500
    detail = r.json()["detail"]
    assert "supersecretvalue" not in detail
    assert "C:/Users" not in detail


@pytest.mark.asyncio
async def test_curated_service_errors_still_surface(client, monkeypatch):
    from app.api.v1.endpoints import leads as leads_endpoint

    async def unavailable(*args, **kwargs):
        raise RuntimeError("UNAVAILABLE: trained XGBoost lead model is unavailable")

    monkeypatch.setattr(leads_endpoint.lead_prediction_service, "predict", unavailable)

    cr = await client.post("/api/v1/campaigns/", json=CAMPAIGN_PAYLOAD)
    cid = cr.json()["id"]
    r = await client.post(
        "/api/v1/leads/predict",
        json={
            "campaign_id": cid,
            "lead_identifier": "curated-error-test",
            "clicks": 12,
            "views": 45,
            "time_spent_seconds": 120,
            "source_platform": "instagram",
            "prior_purchases": 0,
            "device": "mobile",
            "age_group": "25-34",
            "location_tier": 1,
        },
    )
    assert r.status_code == 503
    assert r.json()["detail"] == "UNAVAILABLE: trained XGBoost lead model is unavailable"


# ── Brand-kit path disclosure ─────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_brand_kit_responses_hide_absolute_paths(client):
    png = BytesIO()
    Image.new("RGB", (4, 4), "blue").save(png, "PNG")
    cr = await client.post("/api/v1/campaigns/", json=CAMPAIGN_PAYLOAD)
    cid = cr.json()["id"]

    up = await client.post(
        f"/api/v1/brand-kit/{cid}/upload",
        data={"asset_type": "logo"},
        files={"file": ("logo.png", png.getvalue(), "image/png")},
    )
    assert up.status_code == 200
    upload_path = up.json()["path"]
    assert upload_path
    assert not Path(upload_path).is_absolute()
    assert "\\" not in upload_path

    r = await client.get(f"/api/v1/brand-kit/{cid}")
    assert r.status_code == 200
    kit = r.json()
    for field in ("logo", "partner_logo", "product", "product_cutout", "map_image", "font_regular", "font_bold"):
        value = kit[field]
        if value is None:
            continue
        assert not Path(value).is_absolute(), f"{field} leaked an absolute path"
        assert "\\" not in value, f"{field} leaked a Windows path"
        assert ":" not in value, f"{field} leaked a drive letter"
    assert kit["logo"]
    assert kit["font_regular"]  # fallback stays truthy for the UI badge


# ── Docs / health gating ──────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_docs_and_health_gating(monkeypatch, client):
    import app.main as main_module

    monkeypatch.setattr(main_module.settings, "APP_ENV", "development")
    assert main_module._docs_enabled() is True
    dev_health = await main_module.health()
    assert dev_health["status"] == "healthy"
    assert "image_provider" in dev_health
    assert (await client.get("/docs")).status_code == 200

    for env in ("staging", "production"):
        monkeypatch.setattr(main_module.settings, "APP_ENV", env)
        assert main_module._docs_enabled() is False
        assert await main_module.health() == {"status": "healthy"}


# ── Repo hygiene: gitignore / dockerignore ────────────────────────────────────

@pytest.fixture(scope="module")
def ignore_repo(tmp_path_factory):
    """A throwaway git repository holding copies of the project's real .gitignore files.

    `git check-ignore` needs a repository; using a temp one keeps these tests independent of how the tree was
    obtained (git checkout, source archive, copied directory) while still testing the real ignore rules.
    """
    repo = tmp_path_factory.mktemp("ignore_repo")
    try:
        subprocess.run(["git", "init", "-q", str(repo)], check=True, capture_output=True)
    except FileNotFoundError:
        pytest.skip("git not available")
    for relative in (".gitignore", "backend/.gitignore", "frontend/.gitignore"):
        source = REPO_ROOT / relative
        assert source.is_file(), f"{relative} is missing"
        target = repo / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(source.read_bytes())
    return repo


def _check_ignore(repo, path):
    return subprocess.run(["git", "check-ignore", "-q", path], cwd=repo, capture_output=True).returncode


@pytest.mark.parametrize(
    "path",
    ["backend/.env.staging", "backend/.env.production", "frontend/.env.production", ".env"],
)
def test_gitignore_covers_env_variants(ignore_repo, path):
    assert _check_ignore(ignore_repo, path) == 0, f"{path} should be git-ignored"


@pytest.mark.parametrize("path", ["backend/.env.example", "frontend/.env.example"])
def test_gitignore_keeps_env_examples_trackable(ignore_repo, path):
    assert _check_ignore(ignore_repo, path) == 1, f"{path} must remain trackable"


@pytest.mark.parametrize("subdir", ["backend", "frontend"])
def test_dockerignore_excludes_env_files(subdir):
    content = (REPO_ROOT / subdir / ".dockerignore").read_text(encoding="utf-8")
    lines = [line.strip() for line in content.splitlines()]
    assert ".env" in lines
    assert ".env.*" in lines
    assert "!.env.example" in lines
