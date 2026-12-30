from dataclasses import replace
from io import BytesIO
from types import SimpleNamespace

import pytest
import pytest_asyncio
from PIL import Image

from app.services.ai.brochure_composer import BrochureComposer, PosterCreativeSpec, PosterLayoutError
from app.services.ai.platform_formats import resolve_export


FORMATS = {"story": (540, 960), "square": (600, 600), "landscape": (640, 360)}
LONG_HEADLINES = {
    "en": "A brighter desk with adjustable colour temperature and a wireless charging base for every kind of working day",
    "ta": "ஒவ்வொரு வேலை நாளுக்கும் ஏற்ற ஒளியையும் வசதியையும் வழங்கும் மேசை விளக்கத்தை இன்றே அறிந்து கொள்ளுங்கள்",
    "te": "ప్రతి పని రోజుకూ సరిపోయే కాంతిని అందించే కొత్త టేబుల్ ల్యాంప్ గురించి ఈ రోజే మరింత తెలుసుకోండి",
}


def creative(**changes):
    return replace(PosterCreativeSpec(
        "sales", "Aurora", "Designers", "Aurora", "Light your desk",
        "20% off this week", "Shop now", "Desk lamp", "Studio", "offer_focused",
        "Warm", "instagram", "1:1", 1,
    ), **changes)


def render(spec, size, kit=None):
    background, output = BytesIO(), BytesIO()
    Image.new("RGB", (160, 160), (235, 235, 235)).save(background, format="PNG")
    background.seek(0)
    BrochureComposer().compose_dynamic(spec, background, kit, output, *size)
    return Image.open(output).convert("RGB")


@pytest.mark.parametrize("size", FORMATS.values())
@pytest.mark.parametrize("language", LONG_HEADLINES)
def test_long_copy_and_cutout_keep_cta_in_canvas(tmp_path, size, language):
    wide = size[0] >= size[1]
    cutout = tmp_path / "cutout.png"
    Image.new("RGBA", (900, 60) if wide else (60, 900), (0, 255, 0, 255)).save(cutout)
    kit = SimpleNamespace(product_cutout_path=cutout, website="aurora.example")
    image = render(creative(
        headline=LONG_HEADLINES[language],
        subheadline="Fine tune the colour temperature for your workspace throughout the day.",
        supporting_message="Includes a charging base and a two year warranty with every purchase.",
        offer="Save 20% on the stand and charging bundle through the end of this week",
        cta="Shop the new charging bundle today",
    ), size, kit)
    assert image.size == size
    red = Image.new("1", size)
    green = Image.new("1", size)
    pixels = list(zip(*[iter(image.tobytes())] * 3))
    red.putdata([r > 160 and r > 2*g and r > 2*b for r, g, b in pixels])
    green.putdata([g > 180 and g > 2*r and g > 2*b for r, g, b in pixels])
    c, a = red.getbbox(), green.getbbox()
    assert c and a
    margin = round(min(size) * .06)
    for box in (c, a):
        assert box[0] >= margin and box[1] >= margin
        assert box[2] <= size[0] - margin and box[3] <= size[1] - margin
    assert a[0] >= c[2] or a[3] <= c[1]


@pytest.mark.parametrize("change", [
    {"headline": "Light for every task"}, {"subheadline": "Voice control"},
    {"supporting_message": "Two year warranty"}, {"offer": "30% off today"},
    {"cta": "See the collection"},
    {"headline": "New headline", "subheadline": "New subhead", "supporting_message": "New support",
     "offer": "New offer", "cta": "New CTA"},
])
def test_independent_copy_fields_change_render(change):
    base = creative()
    assert render(base, (640, 360)).tobytes() != render(replace(base, **change), (640, 360)).tobytes()


def test_unrenderable_word_raises():
    with pytest.raises(PosterLayoutError, match="does not fit"):
        render(creative(headline="W" * 300), (640, 360))


def test_required_copy_and_canvas_dimensions_are_validated():
    composer = BrochureComposer()
    with pytest.raises(PosterLayoutError, match="required"):
        composer.plan_dynamic(creative(cta=" "), None, 600, 600)
    with pytest.raises(PosterLayoutError, match="dimensions"):
        composer.plan_dynamic(creative(), None, 0, 600)


@pytest.mark.parametrize("preset,size", FORMATS.items())
def test_explicit_format_and_legacy_default(preset, size):
    for platform in ("instagram", "facebook", "telegram", "whatsapp"):
        fmt = resolve_export(platform, preset)
        assert (fmt.width, fmt.height) == size
    assert resolve_export("telegram", None).width == 1280
    assert resolve_export("instagram", None, "1080x1920").height == 1920
    with pytest.raises(ValueError):
        resolve_export("instagram", "invalid")

@pytest_asyncio.fixture
async def client():
    from httpx import ASGITransport, AsyncClient
    from app.main import app

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


@pytest.mark.asyncio
async def test_poster_api_renders_formats_and_applies_revisions(client, monkeypatch, tmp_path):
    from uuid import uuid4

    from ai.inference_manager import inference_manager
    from ai.device_manager import device_manager
    from app.api.v1.endpoints import posters
    from app.db.session import AsyncSessionLocal
    from app.models.models import Poster
    from app.services.ai import poster_generator as gen

    monkeypatch.setattr(gen, "_UPLOAD", tmp_path / "posters")
    gen._UPLOAD.mkdir()
    monkeypatch.setattr(gen.settings, "IMAGE_PROVIDER", "local")
    monkeypatch.setattr(gen.settings, "STATIC_BASE_URL", "http://localhost/static")
    monkeypatch.setattr(gen.settings, "POSTER_BACKGROUND_RETRIES", 0)
    monkeypatch.setattr(device_manager.info, "has_cuda", True)
    monkeypatch.setattr(device_manager.info, "vram_total_gb", 6.0)
    logo = tmp_path / "logo.png"
    Image.new("RGBA", (70, 30), "green").save(logo)
    kit = gen.get_brand_kit("poster-p0-missing-kit")
    kit.logo_path = str(logo)
    monkeypatch.setattr(gen, "get_brand_kit", lambda _: kit)

    visuals, directions = [], []

    async def visual(**kwargs):
        visuals.append(kwargs)
        filename = f"{uuid4().hex}.png"
        Image.new("RGB", (kwargs["width"], kwargs["height"]), "gray").save(gen._UPLOAD / filename)
        return {"image_url": f"http://localhost/static/posters/{filename}", "seed": 7}

    async def copy_spec(**kwargs):
        return {"headline_en": "Light your desk", "cta": "Shop now"}

    async def design(**kwargs):
        directions.append(kwargs["feedback"])
        return {}

    async def evaluate(*args, **kwargs):
        from ai.vision.evaluation_schema import unscored_evaluation

        return posters.poster_evaluator.normalize(unscored_evaluation())

    monkeypatch.setattr(inference_manager, "generate_poster", visual)
    monkeypatch.setattr(gen, "generate_brochure_spec", copy_spec)
    monkeypatch.setattr(gen, "generate_visual_design_spec", design)
    monkeypatch.setattr(posters.poster_evaluator, "evaluate", evaluate)
    campaign = await client.post("/api/v1/campaigns/", json={
        "name": "Lamp campaign", "product_name": "Aurora", "description": "Smart desk lamp",
        "offer": "20% off this week", "target_audience": "Designers",
        "campaign_goal": "sales", "preferred_platform": "instagram",
    })
    assert campaign.status_code in (200, 201), campaign.text
    cid = campaign.json()["id"]
    payload = {"campaign_id": cid, "platform": "telegram", "language": "en"}

    async def metadata(poster):
        async with AsyncSessionLocal() as db:
            return (await db.get(Poster, poster["id"])).metadata_

    def png(poster):
        return Image.open(gen._UPLOAD / poster["image_url"].rsplit("/", 1)[-1])

    for preset, size in FORMATS.items():
        response = await client.post("/api/v1/posters/generate", json={
            **payload, "format": preset, "copy": {"subheadline": "Control the light by voice"},
        })
        assert response.status_code == 200, response.text
        original = response.json()[0]
        with png(original) as image:
            assert image.size == size
        assert original["creative_copy"]["subheadline"] == "Control the light by voice"
        assert (await metadata(original))["platform"] == "telegram"
        width, height = visuals[-1]["width"], visuals[-1]["height"]
        assert width / height == pytest.approx(size[0] / size[1])
    assert (await client.post("/api/v1/posters/generate", json={**payload, "format": "bad"})).status_code == 422
    legacy = await client.post("/api/v1/posters/generate", json=payload)
    with png(legacy.json()[0]) as image:
        assert image.size == (1280, 720)

    original_meta = await metadata(original)
    root = f"/api/v1/posters/{original['id']}/regenerate"
    assert (await client.post(root)).status_code == 400
    assert (await client.post(root, json={})).status_code == 422
    assert (await client.post(root, json={"headline": "   "})).status_code == 422
    assert (await client.post(root, json={"layout": "invalid"})).status_code == 422

    # New uploads must not change the source poster's brand assets.
    Image.new("RGBA", (70, 30), "red").save(logo)
    actual_calls = len(visuals)
    for edit in ({"headline": "A better light"}, {"cta": "See it now"}, {"layout": "minimal"},
                 {"subheadline": "", "supporting_message": "Includes a charger", "cta": "Buy today"}):
        response = await client.post(root, json=edit)
        assert response.status_code == 200, response.text
        revised = response.json()
        meta = await metadata(revised)
        assert meta["background_reused"]
        assert meta["visual_url"] == original_meta["visual_url"]
        assert meta["brand_snapshot"] == original_meta["brand_snapshot"]
        assert meta["format_preset"] == "landscape"
        assert revised["improvement_instruction"] == meta["improvement_instruction"]
        assert len(visuals) == actual_calls
        assert meta["creative_spec"]["offer"] == original_meta["creative_spec"]["offer"]
        with png(revised) as image, png(original) as prior:
            assert image.size == prior.size
            assert image.getpixel((40, 30)) == prior.getpixel((40, 30))
            assert image.tobytes() != prior.tobytes()

    logo_revision = await client.post(root, json={"use_latest_logo": True})
    assert logo_revision.status_code == 200, logo_revision.text
    refreshed = await metadata(logo_revision.json())
    assert refreshed["background_reused"]
    assert refreshed["visual_url"] == original_meta["visual_url"]
    assert len(visuals) == actual_calls
    assert {key for key, value in refreshed["brand_snapshot"].items()
            if value != original_meta["brand_snapshot"][key]} == {"logo_path"}

    for edit, expected in (
        ({"visual_style": "Editorial studio portrait"}, "Editorial studio portrait"),
        ({"background": "A quiet blue studio"}, "A quiet blue studio"),
        ({"background": "Brushed metal wall", "headline": "A new headline"}, "Brushed metal wall"),
    ):
        response = await client.post(root, json=edit)
        assert response.status_code == 200, response.text
        revised = response.json()
        assert not (await metadata(revised))["background_reused"]
        assert expected in visuals[-1]["prompt"]
        assert directions == []
        assert revised["creative_copy"]["headline"] == edit.get("headline", original["creative_copy"]["headline"])
        with png(revised) as image:
            assert image.size == (640, 360)
    assert len(visuals) == actual_calls + 3
