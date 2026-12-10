"""Poster scene selection (an OS ad must show a device, not folders) and poster-language copy."""
from __future__ import annotations

from pathlib import Path

import pytest

from app.prompts.templates import normalize_visual_design_spec
from app.services.ai.poster_generator import (
    _localized,
    build_product_scene,
    is_digital_product,
)


@pytest.mark.parametrize("texts", [
    ("Nizho OS", "It is an immutable os"),
    ("CloudNotes Pro", "A note-taking app for teams"),
    ("Shopify", "SaaS platform for online stores"),
])
def test_software_is_digital(texts):
    assert is_digital_product(*texts)


@pytest.mark.parametrize("texts", [
    ("Aurora Smart Lamp", "A minimalist desk lamp with warm light"),
    ("Birla Opus Paints", "Premium wall paint in 1500 shades"),
    ("Urban Apparel", "Cotton t-shirts"),  # "apparel" must not match "app"
])
def test_physical_products_are_not_digital(texts):
    assert not is_digital_product(*texts)


def test_digital_scene_puts_the_product_on_a_device():
    scene = build_product_scene("Nizho OS", "Nizho OS", digital=True)
    assert "laptop" in scene and "interface" in scene
    assert "no readable text" in scene


def test_physical_scene_is_product_photography():
    scene = build_product_scene("Aurora Lamp", "a brass desk lamp", digital=False)
    assert scene.startswith("a brass desk lamp as the hero product")


def test_template_uses_the_art_directors_scene_and_no_longer_forbids_screens():
    template = (Path(__file__).parents[1] / "app/services/ai/sdxl_prompt_template.md").read_text(encoding="utf-8")
    for placeholder in ("{product_scene}", "{concept}", "{env}", "{lighting}"):
        assert placeholder in template
    assert "no screens" not in template
    assert "studio backdrop" not in template.lower()


def test_fallback_design_spec_names_a_real_category():
    spec = normalize_visual_design_spec(None, {"product_name": "Nizho OS", "description": "It is an immutable os"})
    assert spec["product_category"] == "software product"
    assert spec["fallback"] is True


BROCHURE = {
    "headline_en": "Efficient & secure OS", "headline_local": "திறமையான பாதுகாப்பான OS",
    "offer_en": "Get it today", "offer_local": "இன்றே பெறுங்கள்",
    "why_title_en": "Why Nizho OS?",
}


def test_non_english_poster_uses_local_copy():
    assert _localized(BROCHURE, "headline", "ta") == "திறமையான பாதுகாப்பான OS"
    assert _localized(BROCHURE, "offer", "ta") == "இன்றே பெறுங்கள்"


def test_english_poster_and_missing_local_fall_back_to_english():
    assert _localized(BROCHURE, "headline", "en") == "Efficient & secure OS"
    assert _localized(BROCHURE, "why_title", "ta") == "Why Nizho OS?"
    assert _localized({}, "subheadline", "hi") == ""


def test_wrong_script_uses_readable_copy_and_preserves_offer():
    from app.prompts.templates import normalize_brochure_spec

    spec = normalize_brochure_spec({
        "headline_en": "Fast and secure",
        "headline_local": "تیز اور محفوظ",
        "offer_en": "Free 3-day trial",
        "offer_local": "3 दिन का मुफ़्त ट्रायल",
    }, {"language": "hi", "offer": "Free 30-day trial"})
    assert spec["headline_local"] == "Fast and secure"
    assert "30" in spec["offer_local"]
    assert spec["fallback"]


def test_valid_hindi_offer_keeps_its_original_script():
    from app.prompts.templates import normalize_brochure_spec

    spec = normalize_brochure_spec({
        "headline_en": "Fast and secure",
        "headline_local": "तेज़ और सुरक्षित",
        "offer_en": "Free 30-day trial",
        "offer_local": "३० दिन का मुफ़्त ट्रायल",
    }, {"language": "hi", "offer": "Free 30-day trial"})
    assert spec["headline_local"] == "तेज़ और सुरक्षित"
    assert spec["offer_local"] == "३० दिन का मुफ़्त ट्रायल"


def test_people_concepts_are_detected_for_removal():
    from app.services.ai.poster_generator import _mentions_people

    assert _mentions_people("A student using Nizho OS on a laptop")
    assert not _mentions_people("Laptop showing a calm desktop with glowing windows")
    assert not _mentions_people("superuser terminal glow")  # word boundaries, not substrings


def test_scenes_keep_the_left_side_free_for_the_typeset_copy():
    assert "empty uncluttered left side" in build_product_scene("Nizho OS", "Nizho OS", True)
    assert "empty uncluttered left side" in build_product_scene("Lamp", "a lamp", False)
