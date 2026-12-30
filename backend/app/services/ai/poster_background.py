"""Local artwork checks and routing helpers. Semantics require human review."""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Optional

import numpy as np
from PIL import Image, ImageFilter, ImageOps, ImageStat, UnidentifiedImageError
from pydantic import BaseModel, Field

from app.services.ai.poster_art_direction import Category, SourceStrategy


class Verdict(StrEnum):
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    REVIEW = "needs_review"


class BackgroundEvaluation(BaseModel):
    verdict: Verdict
    score: float = Field(ge=0, le=100)
    dimensions: dict[str, Optional[float]]
    defects: list[str]
    recommended_correction: str = ""
    regenerate: bool = False


@dataclass(frozen=True)
class SourceAssets:
    foreground: Optional[str]
    background: Optional[str]


def resolve_assets(kit, category: Category, strategy: SourceStrategy, *, reuse_path=None) -> SourceAssets:
    foreground = getattr(kit, "product_cutout_path", None)
    foreground = foreground or getattr(kit, "product_image_path", None)
    screenshot = getattr(kit, "screenshot_path", None)
    if screenshot and (category == Category.SOFTWARE or strategy == SourceStrategy.SCREENSHOT or not foreground):
        foreground = screenshot
    background = None
    if strategy == SourceStrategy.APPROVED:
        background = kit.approved_background_path
    elif strategy == SourceStrategy.REUSE:
        background = reuse_path
    return SourceAssets(foreground, background)


def available_subject_position(layout) -> str:
    """Pick the least covered third using the compositor's actual protected rectangles."""
    width, height = layout.overlay.size
    cells = (
        ("upper third", (0, 0, width, height // 3)),
        ("lower third", (0, height * 2 // 3, width, height)),
        ("right third", (width * 2 // 3, 0, width, height)),
        ("left third", (0, 0, width // 3, height)),
        ("center", (width // 4, height // 4, width * 3 // 4, height * 3 // 4)),
    )
    if layout.asset_region:
        left, top, right, bottom = layout.asset_region
        x, y = (left + right) / 2 / width, (top + bottom) / 2 / height
        place = "right third" if x > .66 else "upper third" if y < .33 else "lower third" if y > .66 else "center"
        return f"leave the {place} available for the supplied asset, keep copy areas quiet"

    def occupied(cell):
        x0, y0, x1, y1 = cell[1]
        overlap = sum(max(0, min(x1, r) - max(x0, l)) * max(0, min(y1, b) - max(y0, t))
                      for l, t, r, b in layout.protected_regions)
        return overlap / max(1, (x1 - x0) * (y1 - y0))

    slot = min(cells, key=occupied)[0]
    text_box = layout.protected_regions[-1]
    x0, y0, x1, y1 = text_box
    if x1 - x0 < width * .75 and (x0 + x1) / 2 < width * .45:
        quiet = "left"
    elif (y0 + y1) / 2 < height * .45:
        quiet = "upper"
    elif (y0 + y1) / 2 > height * .55:
        quiet = "lower"
    else:
        quiet = "middle"
    return f"subject in the {slot}, quiet {quiet} copy area"


def layout_prompt(layout) -> str:
    """Describe export geometry in normalized coordinates independent of SDXL size."""
    width, height = layout.overlay.size

    def percent(rect):
        return "/".join(f"{round(value * 100 / (width if i % 2 == 0 else height))}%"
                        for i, value in enumerate(rect))

    focal = layout.asset_region or layout.focal_region
    quiet = "; ".join(percent(rect) for rect in layout.protected_regions)
    subject = "reserve supplied product slot" if layout.asset_region else "place focal subject within"
    return f"{subject} {percent(focal)}; quiet regions {quiet} (left/top/right/bottom)"



def save_local_background(path: Path, size: tuple[int, int], color: str, source: Optional[str] = None) -> None:
    """Use a quiet matte, or contain the authorized photo without cropping or stretching."""
    canvas = Image.new("RGB", size, color)
    if source:
        with Image.open(source) as raw:
            photo = ImageOps.contain(ImageOps.exif_transpose(raw).convert("RGBA"), size)
        canvas.paste(photo, ((size[0] - photo.width) // 2, (size[1] - photo.height) // 2), photo)
    canvas.save(path, format="PNG")


def _periodic_structure_score(edges: np.ndarray) -> float:
    """Detect repeated image structure on either axis, without counting objects."""
    score = 0.0
    for plane in (edges, edges.T):
        height = plane.shape[0]
        if plane.std() < 8:
            continue
        for lag in range(max(4, round(height * .07)), height // 3 + 1):
            correlations = []
            for offset in (lag, 2 * lag):
                a = plane[:-offset].ravel()
                b = plane[offset:].ravel()
                a, b = a - a.mean(), b - b.mean()
                scale = np.linalg.norm(a) * np.linalg.norm(b)
                correlations.append(float(np.dot(a, b) / scale) if scale else 0.)
            score = max(score, min(correlations))
    return score



def check_background(path, expected_size, layout, *, generated: bool, authoritative_asset=False) -> BackgroundEvaluation:
    """Evaluate pixel geometry and clutter proxies, without inventing semantic scores."""
    dims = dict.fromkeys(("category_relevance", "subject_relevance", "composition",
                          "negative_space", "visual_clutter", "aspect_ratio",
                          "image_integrity", "product_fidelity"))
    try:
        with Image.open(path) as raw:
            raw.load()
            solid = all(a == b for a, b in raw.convert("RGB").getextrema())
            if raw.size != expected_size or (generated and solid):
                defects = ["invalid_dimensions" if raw.size != expected_size else "blank_generated_image"]
                dims.update(image_integrity=0, aspect_ratio=100 if raw.size == expected_size else 0)
                return BackgroundEvaluation(verdict=Verdict.REJECTED, score=0, dimensions=dims,
                                            defects=defects, recommended_correction="render a valid background",
                                            regenerate=generated)
            grey = raw.convert("L")
    except (OSError, ValueError, UnidentifiedImageError):
        dims["image_integrity"] = 0
        return BackgroundEvaluation(verdict=Verdict.REJECTED, score=0, dimensions=dims,
                                    defects=["unreadable_image"], recommended_correction="use a readable source",
                                    regenerate=generated)

    # Use a thumbnail with the render's proportions before translating exact boxes.
    w, h = layout.overlay.size
    ratio_size = (160, max(1, round(h * 160 / w))) if w >= h else (max(1, round(w * 160 / h)), 160)
    thumb = ImageOps.fit(grey, ratio_size)
    edges = thumb.filter(ImageFilter.FIND_EDGES)
    # FIND_EDGES retains a one-pixel frame which is unrelated to visual clutter.
    edges.paste(0, (0, 0, edges.width, 1))
    edges.paste(0, (0, edges.height - 1, edges.width, edges.height))
    edges.paste(0, (0, 0, 1, edges.height))
    edges.paste(0, (edges.width - 1, 0, edges.width, edges.height))
    whole = ImageStat.Stat(edges).mean[0]
    # The last protected rectangle is the full headline/offer/CTA panel.
    box = layout.protected_regions[-1]
    rect = tuple(round(v * (edges.width / w if i % 2 == 0 else edges.height / h)) for i, v in enumerate(box))
    patch = edges.crop(rect)
    text_edges = ImageStat.Stat(patch).mean[0] if patch.width * patch.height else 0
    copy_space = max(0, 100 - text_edges * 4)
    clutter = max(0, 100 - whole * 3)
    # Edge activity is only a visual-composition proxy, not object localization.
    placement = max(0, 100 - max(0, text_edges - whole) * 5)
    dims.update(image_integrity=100, aspect_ratio=100, negative_space=round(copy_space, 1),
                visual_clutter=round(clutter, 1), composition=round(placement, 1),
                product_fidelity=100 if authoritative_asset and layout.asset is not None else None)
    defects = []
    if generated:
        edge_array = np.asarray(edges, dtype=np.float32)
        luminance_detail = np.asarray(thumb, dtype=np.float32) - np.asarray(
            thumb.filter(ImageFilter.GaussianBlur(6)), dtype=np.float32,
        )
        periodicity = _periodic_structure_score(luminance_detail)
        if periodicity >= .48:
            defects.append("periodic_structure")
        focal = getattr(layout, "focal_region", None)
        if focal and not authoritative_asset and whole > 6:
            focal_rect = tuple(round(v * (edges.width / w if i % 2 == 0 else edges.height / h))
                               for i, v in enumerate(focal))
            focal_edges = ImageStat.Stat(edges.crop(focal_rect)).sum[0]
            if focal_edges / max(1, float(edge_array.sum())) < .20:
                defects.append("low_focal_edge_share")
    if text_edges > 16 and text_edges > whole * 1.20:
        defects.append("busy_copy_region")
    if whole > 23:
        defects.append("visual_clutter")
    if generated:
        defects.append("semantic_review_required")
    values = [v for v in dims.values() if v is not None]
    return BackgroundEvaluation(
        verdict=Verdict.REVIEW if defects else Verdict.ACCEPTED,
        score=round(sum(values) / len(values), 1), dimensions=dims, defects=defects,
        recommended_correction=("move the subject away from the copy panel and leave a plain surface"
                                + ("; use one continuous scene with one focal subject"
                                   if "periodic_structure" in defects else "")
                                if "busy_copy_region" in defects else "review artwork against the brief" if defects else ""),
        regenerate=generated and "busy_copy_region" in defects,
    )
