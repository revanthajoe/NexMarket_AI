"""Deterministic visual briefs and source selection for the local poster pipeline."""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import re

from pydantic import BaseModel, ConfigDict

PROMPT_VERSION = "p2-category-v1"


class Category(StrEnum):
    SOFTWARE = "software"
    PRODUCT = "physical_product"
    SERVICE = "local_service"
    FOOD = "food"
    EDUCATION = "education"
    HEALTH = "healthcare_wellness"
    EVENT = "event"
    PROPERTY = "real_estate"


class SourceStrategy(StrEnum):
    GENERATE = "generate"
    SCREENSHOT = "screenshot"
    PRODUCT = "product_environment"
    PRODUCT_ASSET = "product_asset"
    DRAFT = "text_only"
    APPROVED = "approved_photo"
    REUSE = "reuse_background"


@dataclass(frozen=True)
class Scene:
    cues: str
    scene: str
    environment: str
    lighting: str
    colors: str
    camera: str
    style: str
    negatives: str


SCENES = {
    Category.SOFTWARE: Scene(
        r"software|saas|app|platform|dashboard|analytics|operating system|os|crm|automation|cloud",
        "single open laptop displaying a modern application interface with relevant abstract UI panels",
        "minimal studio desk and quiet wall", "soft cool studio lighting", "neutral and teal",
        "front three-quarter product view", "software product photography",
        "stationery, paperwork, folders, pens, floating cards, readable interface text, extra devices"),
    Category.PRODUCT: Scene(
        r"lamp|bottle|bag|shoes|dress|headphones|serum|mug|watch|saree|drill|chair|scooter|product|packaging|candle",
        "one product hero", "minimal tabletop studio", "soft side lighting and natural contact shadow",
        "warm neutrals", "eye-level three-quarter product view", "studio product photography",
        "duplicate product, extra props, unrealistic packaging, distorted shape, competing objects"),
    Category.SERVICE: Scene(
        r"repair|salon|barber|workshop|cleaning|plumbing|gym|service|laundry|mechanic|bakery service",
        "recognizable service equipment in use or ready for work", "tidy service workspace",
        "natural window light", "warm neutrals", "eye-level editorial view",
        "local business photography", "generic office, unrelated merchandise, clutter, implausible equipment"),
    Category.FOOD: Scene(
        r"food|restaurant|cafe|coffee|menu|meal|pizza|bakery|burger|tea|dessert|biryani|bistro|chocolate",
        "one appetizing food or drink serving", "clean dining or kitchen surface",
        "soft natural side light", "warm food tones", "three-quarter culinary view",
        "natural food photography", "messy plating, excess utensils, duplicate plates, menu lettering"),
    Category.EDUCATION: Scene(
        r"education|course|school|learning|tutoring|classroom|lesson|training|study|academy|certification",
        "an activity or tool relevant to the course", "organized learning environment",
        "warm daylight", "calm neutrals and blue", "eye-level learning scene",
        "approachable education photography", "illegible lesson text, unrelated classroom decor, clutter"),
    Category.HEALTH: Scene(
        r"clinic|healthcare|medical|wellness|dentist|dental|physiotherapy|therapy|yoga|hospital|spa|health|fitness",
        "relevant neutral equipment or wellness environment", "clean professional setting",
        "diffused neutral daylight", "calm light neutrals", "balanced eye-level view",
        "documentary wellness photography", "before and after, injury, invasive procedure, endorsements, crowded scenes"),
    Category.EVENT: Scene(
        r"festival|conference|concert|event|expo|webinar|summit|workshop event|tournament|open day",
        "one event-specific stage, venue or activity", "organized event setting",
        "atmospheric directional lighting", "balanced accent colors", "wide event view",
        "event photography", "readable signs, dense crowd, competing decorations, invented schedules"),
    Category.PROPERTY: Scene(
        r"real estate|property|apartment|villa|house|condo|flat for rent|homes|listing|interior design",
        "one coherent property interior or exterior", "relevant architectural setting",
        "natural daylight", "neutral architectural tones", "straight verticals, natural perspective",
        "architecture photography", "warped walls, fisheye, impossible floor plan, multiple buildings as focal points"),
}

# Only recognized factual goal variants become visual intent hints.
GOALS = {
    "sales": "sales", "lead_generation": "lead_generation", "brand_awareness": "brand_awareness",
    "app_downloads": "app_downloads", "engagement": "engagement",
}
GENERIC_NEGATIVE = "letters, logos, watermark, blurry, distorted subject, clutter, duplicate subject"
STYLE_HINTS = {
    "sales": "clear product emphasis", "lead_generation": "approachable presentation",
    "brand_awareness": "strong visual hierarchy", "app_downloads": "clear interface emphasis",
    "engagement": "inviting visual emphasis",
}


class ArtDirection(BaseModel):
    model_config = ConfigDict(frozen=True)
    category: Category
    campaign_goal: str
    target_audience: str
    visual_style: str
    primary_subject: str
    scene_description: str
    environment: str
    lighting: str
    color_direction: str
    camera_angle: str
    composition: str
    negative_space: str
    text_safe_region: tuple[tuple[int, int, int, int], ...] = ()
    aspect_ratio: str
    source_image_strategy: SourceStrategy
    negative_prompt: str
    prompt_version: str = PROMPT_VERSION


def classify_category(product: str, description: str) -> Category:
    """Give explicit product-name cues priority over descriptive context."""
    scores = {}
    for category, scene in SCENES.items():
        pattern = rf"\b(?:{scene.cues})\b"
        scores[category] = (3 * len(set(re.findall(pattern, product.lower())))
                            + len(set(re.findall(pattern, description.lower()))))
    return max(scores, key=scores.get) if any(scores.values()) else Category.PRODUCT


def choose_source(category: Category, kit, *, reuse=False, replace_background=False,
                  visual_source=None, gpu_available=True) -> SourceStrategy:
    if reuse:
        return SourceStrategy.REUSE
    screenshot = getattr(kit, "screenshot_path", None)
    product = getattr(kit, "product_cutout_path", None) or getattr(kit, "product_image_path", None)
    if visual_source is not None and not replace_background and visual_source != "generate":
        if screenshot and (category == Category.SOFTWARE or not product):
            return SourceStrategy.SCREENSHOT
        if getattr(kit, "approved_background_path", None):
            return SourceStrategy.APPROVED
        if product:
            return SourceStrategy.PRODUCT_ASSET
        if not gpu_available or visual_source == "asset":
            return SourceStrategy.DRAFT
    screenshot = screenshot and (category == Category.SOFTWARE or not product)
    replace_background = replace_background or visual_source == "generate"
    if screenshot and not replace_background:
        return SourceStrategy.SCREENSHOT
    if getattr(kit, "approved_background_path", None) and not replace_background:
        return SourceStrategy.APPROVED
    if screenshot or product:
        return SourceStrategy.PRODUCT
    return SourceStrategy.GENERATE


def make_direction(product, description, goal, audience, aspect_ratio, source, *,
                   boxes=(), subject_position="") -> ArtDirection:
    category = classify_category(product, description)
    scene = SCENES[category]
    intent = GOALS.get(goal.strip().lower().replace("-", "_").replace(" ", "_"), "brand_awareness")
    environment_only = source == SourceStrategy.PRODUCT
    negatives = f"{GENERIC_NEGATIVE}, {scene.negatives}"
    if environment_only:
        negatives += ", product, foreground object, competing hero"
    return ArtDirection(
        category=category, campaign_goal=intent, target_audience=audience,
        visual_style=scene.style, primary_subject=product,
        scene_description=scene.scene, environment=scene.environment, lighting=scene.lighting,
        color_direction=scene.colors, camera_angle=scene.camera,
        composition=subject_position,
        negative_space="quiet unobstructed copy area" if boxes else "",
        text_safe_region=tuple(boxes), aspect_ratio=aspect_ratio,
        source_image_strategy=source, negative_prompt=negatives,
    )


def build_prompt(direction: ArtDirection, *, revision="", correction="", trigger=False) -> str:
    d = direction
    if d.source_image_strategy == SourceStrategy.PRODUCT:
        subject = "empty environment and surface for a separately composited product"
    elif d.category == Category.SOFTWARE:
        # A product name such as "meeting notes" easily turns into paper props.
        subject = d.scene_description
    else:
        subject = f"{d.primary_subject}, {d.scene_description}"
    parts = (revision, subject, d.composition, correction, d.environment, d.lighting,
             d.color_direction, d.camera_angle, d.visual_style,
             STYLE_HINTS[d.campaign_goal], "no lettering")
    return ("nxmposter, " if trigger else "") + ", ".join(p for p in parts if p)
