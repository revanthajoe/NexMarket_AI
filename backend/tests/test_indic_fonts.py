"""Every poster language renders with a font that has its glyphs (Hindi/Marathi/Telugu used to be tofu)."""
from __future__ import annotations

from pathlib import Path

import pytest

from app.services.ai import text_shaper


@pytest.mark.parametrize("text, family", [
    ("दिन भर की रोशनी", "NotoSansDevanagari"),     # Hindi
    ("आजच खरेदी करा", "NotoSansDevanagari"),       # Marathi
    ("இன்றே பெறுங்கள்", "NotoSansTamil"),
    ("ఈ రోజే కొనండి", "NotoSansTelugu"),
])
def test_each_indic_script_gets_its_own_vendored_font(text, family):
    path = Path(text_shaper.font_for_text(text, bold=True))
    assert path.name == f"{family}-Bold.ttf"
    assert path.exists()


def test_latin_text_keeps_the_latin_font():
    assert Path(text_shaper.font_for_text("25% off this week")).name == "NotoSans-Regular.ttf"


@pytest.mark.skipif(not text_shaper.shaping_available(), reason="HarfBuzz/FreeType not installed")
@pytest.mark.parametrize("text", ["दिन भर की रोशनी", "ఈ రోజే కొనండి", "இன்றே பெறுங்கள்"])
def test_glyphs_exist_for_every_character(text):
    font = text_shaper.font_for_text(text)
    missing = [ch for ch in text if not ch.isspace() and not text_shaper._font_has_char(font, ch)]
    assert missing == []


@pytest.mark.skipif(not text_shaper.shaping_available(), reason="HarfBuzz/FreeType not installed")
def test_mixed_hindi_line_with_latin_brand_renders_without_tofu():
    image = text_shaper.render_text("Aurora Smart Lamp पर 25% छूट", text_shaper.font_for_text("पर"), 40, (255, 255, 255, 255))
    assert image.width > 100 and image.getbbox() is not None


def test_wide_poster_leaves_space_between_brand_and_tamil_headline(tmp_path, monkeypatch):
    from PIL import Image
    from app.services.ai import text_shaper
    from app.services.ai.brochure_composer import BrochureComposer, PosterCreativeSpec

    background = tmp_path / "background.png"
    final = tmp_path / "final.png"
    Image.new("RGB", (1280, 720), "black").save(background)
    # Tag only the brand in magenta so the final raster can distinguish the
    # brand's actual ink from the headline's actual ink, including shaped marks.
    render_text = text_shaper.render_text

    def render_tagged(text, font_path, size, color=(255, 255, 255, 255)):
        image = render_text(text, font_path, size, color)
        if text == "Nizho OS":
            alpha = image.getchannel("A")
            image = Image.new("RGBA", image.size, (255, 0, 255, 0))
            image.putalpha(alpha)
        return image

    monkeypatch.setattr(text_shaper, "render_text", render_tagged)
    spec = PosterCreativeSpec(
        campaign_objective="sales", product_name="Fixture", target_audience="Teams",
        brand_name="Nizho OS", headline="பாதுகாப்பான கணினி அனுபவம்", subheadline="",
        supporting_message="", offer="Free 30-day trial", cta="மேலும் அறி",
        visual_subject="Desktop software", visual_style="Minimal", composition_strategy="hero_focused",
        color_direction="Dark", platform="telegram", aspect_ratio="16:9", variation_index=0,
    )
    BrochureComposer().compose_dynamic(spec, str(background), None, str(final), 1280, 720)
    with Image.open(final) as image:
        pixels = image.convert("RGB").load()
        brand_rows = [
            y for y in range(60, 180)
            if any(
                pixels[x, y][0] > 180 and pixels[x, y][1] < 100 and pixels[x, y][2] > 180
                for x in range(60, 300)
            )
        ]
        headline_rows = [
            y for y in range(60, 300)
            if any(
                min(pixels[x, y]) > 220
                for x in range(60, 900)
            )
        ]
    assert brand_rows and headline_rows
    assert min(headline_rows) - max(brand_rows) >= 16
