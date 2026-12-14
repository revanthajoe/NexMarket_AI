import asyncio
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw
import pytest

from app.services.ai.brand_kit import BrandKit
from app.services.ai.brochure_composer import BrochureComposer, PosterCreativeSpec
from app.services.ai.poster_art_direction import Category, SourceStrategy, build_prompt, choose_source, classify_category, make_direction
from app.services.ai.poster_background import Verdict, available_subject_position, check_background


@pytest.mark.parametrize("brief,category", [
    ("CRM platform", Category.SOFTWARE), ("Ceramic mug", Category.PRODUCT),
    ("Automobile repair workshop", Category.SERVICE), ("Margherita pizza", Category.FOOD),
    ("Python course", Category.EDUCATION), ("Dental clinic", Category.HEALTH),
    ("Music festival", Category.EVENT), ("Apartment listing", Category.PROPERTY),
])
def test_each_category_has_distinct_scene_and_negative_strategy(brief, category):
    assert classify_category(brief, "") == category
    d = make_direction(brief, "", "brand awareness", "Local customers", "1:1", SourceStrategy.GENERATE)
    assert d.category == category and d.campaign_goal == "brand_awareness"
    assert d.target_audience == "Local customers"
    assert d.scene_description in build_prompt(d)
    assert d.scene_description and d.negative_prompt and d.camera_angle


@pytest.mark.parametrize("category,assets,reuse,replace_background,route", [
    (Category.SOFTWARE, {}, False, False, SourceStrategy.GENERATE),
    (Category.SOFTWARE, {"screenshot_path":"screen.png"}, False, False, SourceStrategy.SCREENSHOT),
    (Category.PRODUCT, {"product_image_path":"item.jpg"}, False, False, SourceStrategy.PRODUCT),
    (Category.FOOD, {"product_cutout_path":"item.png"}, False, False, SourceStrategy.PRODUCT),
    (Category.SERVICE, {"approved_background_path":"store.jpg"}, False, False, SourceStrategy.APPROVED),
    (Category.PROPERTY, {"approved_background_path":"home.jpg"}, False, True, SourceStrategy.GENERATE),
    (Category.SOFTWARE, {"screenshot_path":"screen.png"}, False, True, SourceStrategy.PRODUCT),
    (Category.PRODUCT, {"product_image_path":"item.png"}, True, False, SourceStrategy.REUSE),
])
def test_routes(category, assets, reuse, replace_background, route):
    assert choose_source(category, BrandKit("fixture", **assets), reuse=reuse,
                         replace_background=replace_background) == route


def image_bytes(size, color):
    out = BytesIO()
    Image.new("RGB", size, color).save(out, "PNG")
    return out.getvalue()


def test_measured_boxes_are_used_to_compose_and_reject_busy_background(tmp_path):
    spec = PosterCreativeSpec(
        campaign_objective="sales", product_name="Lamp", target_audience="Readers", brand_name="Aurora",
        headline="Look at the latest desk lamp", offer="See this week's collection", cta="Shop now",
        visual_subject="Desk lamp", visual_style="Photography", composition_strategy="hero_focused",
        color_direction="", platform="instagram", aspect_ratio="1:1", variation_index=0,
    )
    brand = BrandKit("fixture")
    composer = BrochureComposer()
    plan = composer.plan_dynamic(spec, brand, 600, 600)
    assert "upper copy area" in available_subject_position(plan)
    pane = plan.protected_regions[-1]
    background = Image.new("RGB", (600, 600), "gray")
    draw = ImageDraw.Draw(background)
    for x in range(pane[0], pane[2], 8):
        draw.rectangle((x, pane[1], min(x + 4, pane[2] - 1), pane[3] - 1), fill="white")
    busy = tmp_path / "busy.png"
    background.save(busy)
    result = check_background(busy, (600, 600), plan, generated=True)
    assert result.verdict == Verdict.REVIEW and result.regenerate
    assert result.dimensions["category_relevance"] is None
    assert result.dimensions["subject_relevance"] is None
    assert "busy_copy_region" in result.defects
    assert check_background(busy, (640, 360), plan, generated=True).verdict == Verdict.REJECTED

    for i in range(2):
        composer.compose_dynamic(spec, str(busy), brand, str(tmp_path / f"{i}.png"), 600, 600,
                                 layout=plan if i else None)
    assert (tmp_path / "0.png").read_bytes() == (tmp_path / "1.png").read_bytes()


@pytest.fixture
def local_runtime(monkeypatch, tmp_path):
    from app.services.ai import poster_generator as module
    from ai.device_manager import device_manager
    from ai.inference_manager import inference_manager

    upload = tmp_path / "renders"
    upload.mkdir()
    monkeypatch.setattr(module, "_UPLOAD", upload)
    monkeypatch.setattr(module.settings, "IMAGE_PROVIDER", "local")
    monkeypatch.setattr(module.settings, "POSTER_ART_DIRECTION_ENABLED", True)
    monkeypatch.setattr(module.settings, "POSTER_ART_DIRECTION_VISION", False)
    monkeypatch.setattr(module.settings, "POSTER_BACKGROUND_RETRIES", 1)
    monkeypatch.setattr(device_manager.info, "has_cuda", False)

    async def forbidden(*args, **kwargs):
        pytest.fail("CPU source route invoked a GPU model")
    monkeypatch.setattr(inference_manager, "generate_poster", forbidden)
    monkeypatch.setattr(module, "generate_brochure_spec", forbidden)
    monkeypatch.setattr(module, "generate_visual_design_spec", forbidden)
    return module, upload


def campaign(**overrides):
    return {
        "campaign_name": "Product launch", "product_name": "Booking App", "description": "Appointment software",
        "offer": "Free for 14 days", "target_audience": "Local businesses", "campaign_goal": "app_downloads",
        "format_preset": "story", "platform": "instagram", "campaign_id": "fixture", "seed": 44,
        **overrides,
    }


@pytest.mark.asyncio
async def test_screenshot_cpu_source_and_revision_preserve_pixels_and_copy(local_runtime, monkeypatch, tmp_path):
    module, upload = local_runtime
    screenshot = tmp_path / "screen.png"
    original = image_bytes((420, 60), "#08cf77")
    screenshot.write_bytes(original)
    kit = BrandKit("fixture", screenshot_path=str(screenshot))
    monkeypatch.setattr(module, "get_brand_kit", lambda _: kit)
    result = await module.poster_generator.generate(**campaign(copy_changes={"subheadline": "Book online"}))
    meta = result["metadata_"]
    assert meta["source_image_strategy"] == "screenshot" and meta["attempts"] == 0
    assert meta["background_evaluation"]["dimensions"]["product_fidelity"] == 100
    assert meta["creative_spec"]["offer"] == "Free for 14 days"
    assert screenshot.read_bytes() == original

    # The source path is changed after the render. Revisions keep the snapshotted pixels.
    screenshot.write_bytes(image_bytes((420, 60), "red"))
    revised = await module.poster_generator.generate(**campaign(
        revision={"cta": "Start now", "layout": "minimal"}, copy_changes={"cta": "Start now"},
        improvement_instruction="explicit edit", source_metadata=meta,
    ))
    revised_meta = revised["metadata_"]
    assert revised_meta["background_reused"] and revised_meta["visual_url"] == meta["visual_url"]
    assert revised_meta["creative_spec"]["subheadline"] == "Book online"
    assert revised_meta["creative_spec"]["cta"] == "Start now"
    with Image.open(upload / Path(revised["image_url"]).name) as poster:
        assert poster.size == (540, 960)
        x0, y0, x1, y1 = revised_meta["foreground_region"]
        assert (x1 - x0) / (y1 - y0) == pytest.approx(7)
        assert poster.getpixel(((x0 + x1) // 2, (y0 + y1) // 2)) == (8, 207, 119)


@pytest.mark.asyncio
async def test_approved_photo_and_cpu_fallback(local_runtime, monkeypatch, tmp_path):
    module, _ = local_runtime
    background = tmp_path / "photo.png"
    background.write_bytes(image_bytes((240, 100), "green"))
    kit = BrandKit("fixture", approved_background_path=str(background))
    monkeypatch.setattr(module, "get_brand_kit", lambda _: kit)
    data = campaign(product_name="Bicycle repair", description="Local workshop")
    approved = await module.poster_generator.generate(**data)
    assert approved["metadata_"]["source_image_strategy"] == "approved_photo"
    assert approved["metadata_"]["attempts"] == 0
    assert approved["metadata_"]["fallback_reason"] is None
    replacement = await module.poster_generator.generate(**data, revision={"background": "Workshop"},
                                                           improvement_instruction="replace")
    assert replacement["metadata_"]["source_image_strategy"] == "generate"
    assert replacement["metadata_"]["fallback_reason"] == "cuda_unavailable"
    assert replacement["metadata_"]["background_evaluation"]["verdict"] == "needs_review"


@pytest.mark.asyncio
async def test_retry_only_for_detected_defect_then_keep_candidate(local_runtime, monkeypatch):
    from ai.device_manager import device_manager
    from ai.inference_manager import inference_manager

    module, upload = local_runtime
    monkeypatch.setattr(device_manager.info, "has_cuda", True)
    monkeypatch.setattr(module, "get_brand_kit", lambda _: BrandKit("fixture"))
    calls = []

    async def generated(**kwargs):
        calls.append(kwargs)
        if len(calls) > 1:
            raise RuntimeError("generation failed")
        # Use actual geometry to create a dense pattern in the copy panel.
        image = Image.new("RGB", (kwargs["width"], kwargs["height"]), "#777777")
        draw = ImageDraw.Draw(image)
        for x in range(30, kwargs["width"] - 30, 8):
            draw.rectangle((x, 36, x + 4, 230), fill="white")
        image.save(upload / "busy.png")
        return {"image_url": "/static/posters/busy.png", "seed": kwargs["seed"], "lora_loaded": False}

    monkeypatch.setattr(inference_manager, "generate_poster", generated)
    result = await module.poster_generator.generate(**campaign(format_preset="square"))
    meta = result["metadata_"]
    assert len(calls) == 2
    assert calls[1]["seed"] == calls[0]["seed"] + 1
    assert "move the subject" in calls[1]["prompt"]
    assert meta["selected_attempt"] == 1
    assert meta["background_evaluation"]["verdict"] == "needs_review"


@pytest.mark.asyncio
async def test_generated_blurry_semantics_wait_for_review_without_score_retry(local_runtime, monkeypatch):
    from ai.device_manager import device_manager
    from ai.inference_manager import inference_manager

    module, upload = local_runtime
    monkeypatch.setattr(device_manager.info, "has_cuda", True)
    monkeypatch.setattr(module, "get_brand_kit", lambda _: BrandKit("fixture"))
    calls = []

    async def generated(**kwargs):
        calls.append(kwargs)
        image = Image.new("RGB", (kwargs["width"], kwargs["height"]), "#777777")
        ImageDraw.Draw(image).rectangle((100, 300, 450, 510), fill="#a0b5ad")
        image.save(upload / "simple.png")
        return {"image_url": "/static/posters/simple.png"}
    monkeypatch.setattr(inference_manager, "generate_poster", generated)
    result = await module.poster_generator.generate(**campaign(format_preset="square"))
    assert len(calls) == 1
    assert result["metadata_"]["background_evaluation"]["defects"] == ["semantic_review_required"]
