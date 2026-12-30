"""Render paired compositor comparisons from identical, offline fixtures."""
import argparse
from dataclasses import replace
import importlib.util
import json
from pathlib import Path
import sys
from time import perf_counter
from types import SimpleNamespace

from PIL import Image, ImageDraw, ImageOps

from poster_p2 import BACKEND, BRIEFS, fixture_asset

sys.path.insert(0, str(BACKEND))
from app.services.ai.brochure_composer import BrochureComposer, PosterCreativeSpec
from app.services.ai.platform_formats import get_format, resolve_export


CASES = {
    "notes": ("Clear notes. Better meetings.", "Turn conversations into decisions and share next steps.", "30 days free", "Start free trial", "#147568"),
    "lamp": ("A warmer way to work", "Cordless lighting for desks and reading corners.", "20% off this week", "Shop the lamp", "#ac4831"),
    "cycle": ("Ride smoothly again", "Neighborhood tune-ups for everyday bikes.", "Spring tune-up from £35", "Book a service", "#2b6590"),
    "coffee": ("Slow mornings start here", "Freshly brewed South Indian filter coffee.", "Two cups for £5 before noon", "Visit the cafe", "#8b4331"),
    "guitar": ("Play your first song", "A beginner course with guided practice.", "Early enrollment ends Friday", "Reserve a place", "#62459b"),
}


def run(out, baseline_file, backgrounds):
    module_spec = importlib.util.spec_from_file_location("poster_baseline_composer", baseline_file)
    baseline = importlib.util.module_from_spec(module_spec)
    sys.modules[module_spec.name] = baseline
    module_spec.loader.exec_module(baseline)
    fixtures = out / "fixtures"
    fixtures.mkdir(parents=True, exist_ok=True)
    formats = {
        "square": resolve_export("instagram", "square"),
        "portrait": resolve_export("instagram", "story"),
        "story": get_format("instagram", "story"),
    }
    records = []
    for _, brief in BRIEFS:
        if brief.id not in CASES:
            continue
        headline, subheadline, offer, cta, color = CASES[brief.id]
        folder = out / brief.id
        folder.mkdir(exist_ok=True)
        asset = fixture_asset(brief, fixtures)
        logo = fixtures / f"{brief.id}-logo.png"
        icon = Image.new("RGBA", (180, 56))
        draw = ImageDraw.Draw(icon)
        draw.rounded_rectangle((4, 5, 46, 47), radius=11, fill=color)
        draw.text((54, 18), brief.id.upper(), fill="#152638")
        icon.save(logo)
        kit = SimpleNamespace(logo_path=logo, product_cutout_path=asset, website=f"{brief.id}.example")
        creative = PosterCreativeSpec("sales", brief.product, "Customers", brief.product, headline,
                                      offer, cta, brief.subject, "", "offer_focused", "", "instagram",
                                      "1:1", 0, color, subheadline)
        background = folder / "background.png"
        # The same quiet, shaded fixture is shared by both arms and all formats.
        saved = backgrounds.get(brief.id)
        if saved:
            with Image.open(saved) as artwork:
                artwork.convert("RGB").save(background)
        else:
            matte = Image.linear_gradient("L").resize((1080, 1920))
            ImageOps.colorize(matte, color, "#122030").save(background)
        sheet = Image.new("RGB", (1020, 770), "#e8edf2")
        labels = ImageDraw.Draw(sheet)
        for column, (name, fmt) in enumerate(formats.items()):
            spec = replace(creative, aspect_ratio=fmt.aspect_ratio)
            for row, (arm, composer, copy) in enumerate((
                ("before", baseline.BrochureComposer(), baseline.PosterCreativeSpec(**vars(spec))),
                ("after", BrochureComposer(), spec),
            )):
                path = folder / f"{name}-{arm}.png"
                start = perf_counter()
                plan = composer.plan_dynamic(copy, kit, fmt.width, fmt.height, fmt.safe_margin_pct)
                composer.compose_dynamic(copy, background, kit, path, fmt.width, fmt.height,
                                         fmt.safe_margin_pct, layout=plan)
                elapsed = round((perf_counter() - start) * 1000)
                with Image.open(path) as result:
                    assert result.size == (fmt.width, fmt.height)
                    preview = ImageOps.contain(result, (320, 340))
                x, y = column * 340, row * 380
                labels.text((x + 12, y + 10), f"{name}  {fmt.width} x {fmt.height}  |  {arm}", fill="#152638")
                sheet.paste(preview, (x + (340 - preview.width) // 2, y + 28))
                records.append(dict(campaign=brief.id, format=name, arm=arm, render_ms=elapsed,
                                    review="pending", background=str(saved) if saved else "fixture gradient", file=str(path.relative_to(out))))
        sheet.save(folder / "comparison.png")
    sheets = sorted(out.glob("*/comparison.png"))
    overview = Image.new("RGB", (1020, ((len(sheets) + 1) // 2) * 385), "#e8edf2")
    for index, path in enumerate(sheets):
        with Image.open(path) as sheet:
            overview.paste(sheet.resize((510, 385)), (index % 2 * 510, index // 2 * 385))
    overview.save(out / "all-comparisons.jpg")
    (out / "comparisons.json").write_text(json.dumps(records, indent=2), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--background", nargs=2, action="append", default=[], metavar=("CASE", "IMAGE"))
    args = parser.parse_args()
    run(args.out, args.baseline, dict(args.background))
