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
    (Category.FOOD, {"product_image_path":"dish.jpg"}, False, False, SourceStrategy.PRODUCT),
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
async def test_auto_uses_product_photo_without_gpu_and_reformats_it(local_runtime, monkeypatch, tmp_path):
    module, upload = local_runtime
    product = tmp_path / "product.png"
    product.write_bytes(image_bytes((380, 110), "#21799c"))
    monkeypatch.setattr(module, "get_brand_kit", lambda _: BrandKit("fixture", product_image_path=str(product)))

    first = await module.poster_generator.generate(**campaign(visual_source="auto"))
    meta = first["metadata_"]
    assert meta["source_image_strategy"] == "product_asset"
    assert meta["visual_source"] == "asset" and meta["attempts"] == 0
    assert meta["layout_regions"]["product"]
    changed = await module.poster_generator.generate(**campaign(
        format_preset="landscape", revision={"format": "landscape"},
        improvement_instruction="resize poster", source_metadata=meta,
    ))
    assert changed["metadata_"]["visual_url"] == meta["visual_url"]
    assert changed["metadata_"]["visual_source"] == "asset"
    with Image.open(upload / Path(changed["image_url"]).name) as result:
        assert result.size == (640, 360)


@pytest.mark.asyncio
async def test_missing_photo_on_small_gpu_is_labeled_as_draft(local_runtime, monkeypatch):
    from app.services.ai.brochure_composer import PosterLayoutError

    module, _ = local_runtime
    monkeypatch.setattr(module, "get_brand_kit", lambda _: BrandKit("fixture"))
    draft = await module.poster_generator.generate(**campaign(visual_source="auto"))
    assert draft["metadata_"]["visual_source"] == "text_only"
    assert draft["metadata_"]["background_evaluation"]["verdict"] == "needs_review"
    with pytest.raises(PosterLayoutError, match="Upload"):
        await module.poster_generator.generate(**campaign(visual_source="asset"))
    with pytest.raises(PosterLayoutError, match="CUDA"):
        await module.poster_generator.generate(**campaign(visual_source="generate"))


@pytest.mark.asyncio
async def test_cuda_allocation_failure_retries_at_smaller_size(local_runtime, monkeypatch):
    from ai.device_manager import device_manager
    from ai.inference_manager import inference_manager
    from torch.cuda import OutOfMemoryError

    module, upload = local_runtime
    monkeypatch.setattr(device_manager.info, "has_cuda", True)
    monkeypatch.setattr(device_manager.info, "vram_total_gb", 6.0)
    monkeypatch.setattr(module, "get_brand_kit", lambda _: BrandKit("fixture"))
    calls = []

    async def render(**kwargs):
        size = kwargs["width"], kwargs["height"]
        calls.append(size)
        if len(calls) == 1:
            raise OutOfMemoryError("fixture")
        image = Image.new("RGB", size, "#778895")
        draw = ImageDraw.Draw(image)
        draw.ellipse((size[0]//4, size[1]//2, size[0]*3//4, size[1]*3//4), fill="#f86522")
        image.save(upload / "reduced.png")
        return {"image_url": "/static/posters/reduced.png", "seed": kwargs["seed"]}

    monkeypatch.setattr(inference_manager, "generate_poster", render)
    result = await module.poster_generator.generate(**campaign(visual_source="generate"))
    assert calls == [(576, 1024), (432, 768)]
    assert result["metadata_"]["visual_source"] == "generate"
    assert result["metadata_"]["contain_visual"] is True


def test_latest_logo_wins_across_formats_and_legacy_remains_readable(monkeypatch, tmp_path):
    from app.services.ai import brand_kit

    monkeypatch.setattr(brand_kit, "_BRAND_DIR", tmp_path)
    directory = tmp_path / "fixture"
    directory.mkdir()
    legacy = directory / "logo.png"
    legacy.write_bytes(image_bytes((5, 5), "red"))
    assert brand_kit.get_brand_kit("fixture").logo_path == str(legacy)
    replacement = BytesIO()
    Image.new("RGB", (7, 5), "blue").save(replacement, format="JPEG")
    current = brand_kit.save_brand_asset("fixture", "logo", replacement.getvalue(), "new.jpg")
    assert brand_kit.get_brand_kit("fixture").logo_path == current
    assert legacy.is_file()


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
        assert abs((y1 - y0) - (x1 - x0) / 7) <= 1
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


@pytest.mark.parametrize("size", [(600, 600), (540, 960), (1080, 1920)])
@pytest.mark.parametrize("color", ["#fff34d", "#082844"])
def test_editorial_components_keep_geometry_and_contrast(tmp_path, size, color):
    logo = tmp_path / "logo.png"
    product = tmp_path / "product.png"
    Image.new("RGBA", (180, 60), "#167570").save(logo)
    Image.new("RGB", (360, 180), "#14707a").save(product)
    kit = BrandKit("fixture", logo_path=str(logo), product_cutout_path=str(product), website="shop.example")
    spec = PosterCreativeSpec(
        "sales", "Lamp", "Readers", "Aurora", "A warmer way to work",
        "20% off this week", "Shop now", "Lamp", "Studio", "offer_focused",
        "", "instagram", "1:1", 0, color, "Cordless lighting", "For desks and reading corners",
    )
    plan = BrochureComposer().plan_dynamic(spec, kit, *size)
    assert set(plan.regions) == {"headline", "subheadline", "supporting_message", "offer",
                                 "cta", "logo", "product", "footer"}
    assert plan.asset.width == 2 * plan.asset.height or abs(plan.asset.width - 2 * plan.asset.height) <= 1
    logo_box = plan.regions["logo"]
    mark = plan.overlay.crop(logo_box)
    mask = mark.convert("RGB")
    pixels = Image.new("1", mark.size)
    pixels.putdata([pixel == (22, 117, 112) for pixel in mask.getdata()])
    left, top, right, bottom = pixels.getbbox()
    assert abs((right - left) - 3 * (bottom - top)) <= 2
    assert plan.focal_region and plan.safe_margin == round(min(size) * .06)

    def luminance(rgb):
        channels = [value / 255 for value in rgb[:3]]
        return sum(weight * (value / 12.92 if value <= .04045 else ((value + .055) / 1.055) ** 2.4)
                   for value, weight in zip(channels, (.2126, .7152, .0722)))

    cta = plan.overlay.crop(plan.regions["cta"])
    expected_ink = (0, 0, 0, 255) if color == "#fff34d" else (255, 255, 255, 255)
    assert expected_ink in set(cta.getdata())
    background = cta.getpixel((cta.width // 2, 1))
    dark, light = sorted([luminance(expected_ink), luminance(background)])
    assert (light + .05) / (dark + .05) >= 4.5


def test_periodic_background_flags_structure_without_claiming_subject_count(tmp_path):
    spec = PosterCreativeSpec("sales", "Coffee", "Readers", "Cafe", "Fresh coffee",
                              "Two for five", "Visit", "Coffee", "Editorial",
                              "hero_focused", "", "instagram", "9:16", 0)
    plan = BrochureComposer().plan_dynamic(spec, BrandKit("fixture"), 540, 960)
    path = tmp_path / "tiled.png"
    visual = Image.new("RGB", (540, 960), "#b4a28e")
    draw = ImageDraw.Draw(visual)
    for y in range(28, 960, 96):
        for x in range(22, 540, 90):
            draw.ellipse((x, y, x + 56, y + 64), fill="#453020")
    visual.save(path)
    observed = check_background(path, visual.size, plan, generated=True)
    assert "periodic_structure" in observed.defects
    assert "semantic_review_required" in observed.defects
    assert observed.dimensions["subject_relevance"] is None
    assert "periodic_structure" not in check_background(path, visual.size, plan, generated=False).defects

    quiet = Image.new("RGB", visual.size, "#b4a28e")
    draw = ImageDraw.Draw(quiet)
    draw.ellipse((195, 560, 345, 720), fill="#453020")
    quiet.save(path)
    assert "periodic_structure" not in check_background(path, quiet.size, plan, generated=True).defects


def test_focal_edge_warning_distinguishes_top_and_bottom_detail(tmp_path):
    from random import Random

    spec = PosterCreativeSpec("sales", "Coffee", "Readers", "Cafe", "Fresh coffee",
                              "Two for five", "Visit", "Coffee", "Editorial",
                              "hero_focused", "", "instagram", "9:16", 0)
    plan = BrochureComposer().plan_dynamic(spec, BrandKit("fixture"), 540, 960)
    detail = Image.new("L", (90, 45))
    rng = Random(52)
    detail.putdata([rng.randrange(256) for _ in range(90 * 45)])
    detail = detail.resize((540, 270), Image.Resampling.NEAREST)
    path = tmp_path / "position.png"
    for y, misplaced in ((0, True), (590, False)):
        scene = Image.new("L", (540, 960), 128)
        scene.paste(detail, (0, y))
        scene.save(path)
        result = check_background(path, scene.size, plan, generated=True)
        assert ("low_focal_edge_share" in result.defects) is misplaced
