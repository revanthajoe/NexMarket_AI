"""Serial P2 ablation using the P1 service and resource sampler."""
from __future__ import annotations

import argparse
import asyncio
from copy import copy
import csv
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import sys
from time import perf_counter

from poster_baseline import ResourceSampler
from sdxl_p1 import write_json

BACKEND = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Brief:
    id: str
    product: str
    description: str
    subject: str
    format: str
    seed: int
    fixture: str | None = None


DATA = (
    ("software", (
        ("notes", "Meeting Notes App", "Software for organizing meeting notes", "an audio timeline with teal waveforms", "square", "screen"),
        ("inventory", "Inventory Dashboard", "Inventory software for retailers", "inventory cards and a stock level chart", "story", "screen"),
        ("calendar", "Booking App", "Appointment booking software", "large calendar blocks", "landscape", "screen"),
        ("crm", "CRM Platform", "Contact management software", "simple contact cards and activity chart", "square", "screen"),
        ("finance", "Analytics Dashboard", "Expense analytics software", "clean spending bars and summary cards", "landscape", "screen"),
    )),
    ("physical_product", (
        ("lamp", "Cordless Desk Lamp", "Matte terracotta mushroom lamp", "one terracotta mushroom lamp", "story", "lamp"),
        ("bottle", "Insulated Bottle", "Matte blue reusable water bottle", "one blue insulated bottle", "square", "bottle"),
        ("mug", "Ceramic Mug", "Matte orange ceramic mug", "one handled orange mug", "landscape", "mug"),
        ("candle", "Soy Candle", "Peach candle jar with a plain lid", "one round candle jar", "square", "candle"),
        ("bag", "Canvas Bag", "Olive canvas shopping tote", "one olive tote with handles", "story", "bag"),
    )),
    ("local_service", (
        ("cycle", "Bicycle Repair", "Tune-ups at a neighborhood bicycle workshop", "a commuter bicycle beside repair tools", "landscape", None),
        ("salon", "Hair Salon", "Neighborhood hair styling salon", "one salon chair and a mirror", "story", None),
        ("plumber", "Plumbing Service", "Local plumbing repair and maintenance", "a plumber's tools next to a sink", "square", None),
        ("laundry", "Laundry Service", "Neighborhood laundromat", "washing machines at a laundromat", "landscape", None),
        ("cleaning", "Home Cleaning Service", "Residential cleaning and maintenance", "a cleaning caddy in a tidy living room", "square", None),
    )),
    ("food", (
        ("coffee", "Filter Coffee", "Fresh South Indian coffee", "a cup of coffee on a dining table", "story", None),
        ("pizza", "Margherita Pizza", "Restaurant pizza with basil and mozzarella", "a pizza with basil on a dark plate", "square", None),
        ("biryani", "Vegetable Biryani", "Restaurant rice dish", "a plate of vegetable biryani", "landscape", None),
    )),
    ("education", (
        ("guitar", "Guitar Course", "A beginner music course", "an acoustic guitar in a learning studio", "story", None),
        ("language", "Language Course", "An introductory language course", "study materials on a classroom desk", "square", None),
        ("robotics", "Robotics Course", "An introductory electronics course", "a small educational robot on a workbench", "landscape", None),
    )),
)
BRIEFS = tuple(
    (category, Brief(id_, product, desc, subject, fmt, 7200 + group * 10 + i, fixture))
    for group, (category, specs) in enumerate(DATA)
    for i, (id_, product, desc, subject, fmt, fixture) in enumerate(specs)
)


def fixture_asset(brief, directory):
    """Deterministic diagrams stand in for authorized uploads in this benchmark."""
    from PIL import Image, ImageDraw

    if not brief.fixture:
        return None
    file = directory / f"{brief.id}.png"
    if file.is_file():
        return file
    if brief.fixture == "screen":
        im = Image.new("RGB", (640, 360), "#172c3d")
        draw = ImageDraw.Draw(im)
        draw.rectangle((0, 0, 639, 45), fill="#23485c")
        draw.text((20, 16), brief.product, fill="white")
        draw.rectangle((25, 66, 615, 315), fill="#203a4e")
        draw.text((44, 90), brief.subject, fill="white")
        values = [68, 103, 50, 120, 99, 150, 124, 176]
        for idx, value in enumerate(values):
            left = 57 + 62 * idx
            draw.rectangle((left, 286 - value, left + 41, 286), fill="#5be1d2")
    else:
        im = Image.new("RGBA", (400, 440))
        draw = ImageDraw.Draw(im)
        if brief.fixture == "lamp":
            draw.rounded_rectangle((174, 173, 228, 360), radius=25, fill="#bd734f")
            draw.ellipse((86, 330, 314, 394), fill="#9e5940")
            draw.pieslice((75, 58, 325, 310), 180, 360, fill="#c57f59")
        elif brief.fixture == "bottle":
            draw.rounded_rectangle((102, 94, 298, 391), radius=88, fill="#326a95")
            draw.rounded_rectangle((159, 55, 241, 131), radius=15, fill="#24475d")
        elif brief.fixture == "mug":
            draw.ellipse((236, 151, 349, 307), outline="#c36e3d", width=31)
            draw.rounded_rectangle((69, 104, 272, 340), radius=34, fill="#cb7546")
            draw.ellipse((73, 94, 268, 140), fill="#9c4d31")
        elif brief.fixture == "candle":
            draw.rounded_rectangle((102, 128, 298, 378), radius=30, fill="#e6a48a")
            draw.rounded_rectangle((93, 107, 307, 155), radius=10, fill="#764f3b")
        else:
            draw.rounded_rectangle((109, 50, 291, 237), radius=75, outline="#587252", width=22)
            draw.rounded_rectangle((64, 157, 336, 388), radius=24, fill="#78916c")
    im.save(file)
    return file


async def run(args):
    root = args.out.resolve()
    images, posters, fixtures, records = (root / part for part in ("images", "posters", "fixtures", "records"))
    for path in (images, posters, fixtures, records):
        path.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(BACKEND))
    os.environ.update(POSTER_UPLOAD_DIR=str(images), HF_HUB_OFFLINE="1", SOCIAL_MODE="mock")

    from PIL import Image
    import torch
    from app.services.ai.brand_kit import BrandKit
    from app.services.ai.brochure_composer import BrochureComposer, PosterCreativeSpec
    from app.services.ai.platform_formats import resolve_export
    from app.services.ai.poster_art_direction import SourceStrategy, build_prompt, choose_source, classify_category, make_direction
    from app.services.ai.poster_background import available_subject_position, check_background, layout_prompt, resolve_assets, save_local_background
    from ai.diffusion import sdxl_service
    from ai.model_manager import model_manager

    if not args.cpu_only and (not torch.cuda.is_available() or "RTX 3050" not in torch.cuda.get_device_name()):
        raise RuntimeError("Expected the RTX 3050 for the fresh P2 comparison")
    sdxl_service._STEPS = args.steps
    sdxl_service._GUIDANCE = 7.5
    legacy_template = (BACKEND / "app/services/ai/sdxl_prompt_template.md").read_text(encoding="utf-8")
    generic_negative = ("low quality, blurry, pixelated, oversaturated, watermark, text overlay, signage, "
                        "labels, logos, letters, words, collage, distorted, duplicate, bad composition")
    # Freeze the legacy director's visual brief to keep Qwen randomness out of the comparison.
    def legacy_prompt(brief):
        values = dict(product_name=brief.product, concept=f"{brief.subject}, commercial marketing scene",
                      subject=brief.subject, env="professional setting", mood="inviting",
                      style="professional advertising photography", comp="a balanced composition",
                      colors="neutral", lighting="soft natural light", goal_visual_hint="sales",
                      category_hint="marketing", brand_style="", product_scene=brief.subject)
        return "nxmposter, " + " ".join(legacy_template.format(**values).split())

    write_json(root / "dataset.json", {
        "briefs": [{"expected_category": category, **asdict(brief)} for category, brief in BRIEFS],
        "steps": args.steps, "cfg": sdxl_service._GUIDANCE, "model": sdxl_service._SPEC.model_id,
        "asset_provenance": "synthetic local artwork fixtures; no campaign assets or external services",
    })

    async def cases(service):
        composer = BrochureComposer()
        for expected_category, brief in BRIEFS:
            if args.only and brief.id not in args.only:
                continue
            category = classify_category(brief.product, brief.description)
            fmt = resolve_export("instagram", brief.format)
            kit = BrandKit(brief.id)
            source = fixture_asset(brief, fixtures)
            if brief.fixture == "screen":
                kit.screenshot_path = str(source)
            elif source:
                kit.product_image_path = str(source)
            creative = PosterCreativeSpec(
                campaign_objective="sales", product_name=brief.product, target_audience="Customers",
                brand_name=brief.product, headline=f"Explore {brief.product}", offer="Discover more",
                cta="Learn more", visual_subject=brief.subject, visual_style="Photography",
                composition_strategy="hero_focused", color_direction="", platform="instagram",
                aspect_ratio=fmt.aspect_ratio, variation_index=0,
            )
            for variant in args.variants:
                name = f"{brief.id}-{variant}"
                record_file = records / f"{name}.json"
                if record_file.exists():
                    continue
                if variant == "source" and source is None:
                    write_json(record_file, {"case": name, "variant": variant, "status": "not_applicable",
                                             "category": category.value, "campaign": brief.id})
                    continue
                render_kit = copy(kit)
                route = choose_source(category, kit) if variant == "source" else SourceStrategy.GENERATE
                assets = resolve_assets(kit, category, route) if variant == "source" else None
                if assets:
                    render_kit.product_cutout_path = assets.foreground
                plan = composer.plan_dynamic(creative, render_kit, fmt.width, fmt.height, fmt.safe_margin_pct)
                aware = variant in {"composition", "source", "single_scene"}
                direction = make_direction(
                    brief.product, brief.description, "sales", "Customers", fmt.aspect_ratio, route,
                    boxes=plan.protected_regions if aware else (),
                    subject_position=f"{available_subject_position(plan)}; {layout_prompt(plan)}" if aware else "",
                )
                prompt = legacy_prompt(brief) if variant == "generic" else build_prompt(direction)
                negative = generic_negative if variant == "generic" else direction.negative_prompt
                if variant == "single_scene":
                    if brief.id != "coffee":
                        raise ValueError("The single-scene trial is defined for the coffee brief only.")
                    prompt = ("One editorial photograph of a single stainless-steel tumbler of South Indian filter "
                              "coffee. The entire tumbler stands low in the frame on a continuous dark walnut "
                              "counter. The upper half is an uninterrupted matte wall. Warm window light, "
                              "three-quarter view, simple cafe setting, no lettering.")
                seed = args.seed if args.seed is not None else brief.seed
                generate = service is not None and route in {SourceStrategy.GENERATE, SourceStrategy.PRODUCT}
                if args.cpu_only and not assets:
                    continue
                w, h = fmt.sdxl_width, fmt.sdxl_height
                path = images / f"{name}.png"
                record = {
                    "case": name, "variant": variant, "campaign": brief.id, "category": category.value,
                    "expected_category": expected_category, "format": brief.format, "seed": seed,
                    "route": route.value, "prompt": prompt if generate else None, "negative": negative if generate else None,
                    "art_direction": direction.model_dump(mode="json"),
                    "steps": args.steps if generate else 0, "cpu_offload": generate,
                    "image_size": [w, h], "poster_size": [fmt.width, fmt.height], "retry_count": 0,
                    "first_attempt_human": None,
                }
                if generate:
                    torch.cuda.reset_peak_memory_stats()
                ticks = ResourceSampler()
                ticks.start()
                start = perf_counter()
                try:
                    if generate:
                        generated = await asyncio.to_thread(
                            service.generate, prompt, brief.product, 0, negative, w, h, seed,
                        )
                        (images / generated["image_url"].rsplit("/", 1)[-1]).replace(path)
                    else:
                        save_local_background(path, (w, h), "#263944")
                    record["generation_s"] = round(perf_counter() - start, 3)
                    check_start = perf_counter()
                    evaluation = check_background(path, (w, h), plan, generated=generate,
                                                  authoritative_asset=bool(assets and assets.foreground))
                    record["evaluation_s"] = round(perf_counter() - check_start, 6)
                    final = posters / f"{name}.png"
                    composer.compose_dynamic(creative, str(path), render_kit, str(final), fmt.width,
                                             fmt.height, fmt.safe_margin_pct, layout=plan)
                    with Image.open(final) as out:
                        assert out.size == (fmt.width, fmt.height)
                    record.update(status="ok", image=str(path.relative_to(root)), poster=str(final.relative_to(root)),
                                  evaluation=evaluation.model_dump(mode="json"))
                except Exception as exc:
                    record.update(status="error", error=f"{type(exc).__name__}: {exc}")
                finally:
                    ticks.stop()
                    record.update(total_s=round(perf_counter() - start, 3),
                                  peak_gpu_mib=ticks.peak_gpu_mib if generate else None,
                                  peak_ram_mib=round(ticks.peak_rss_mib, 1),
                                  peak_torch_allocated_mib=round(torch.cuda.max_memory_allocated() / 2**20, 1)
                                  if generate else None)
                    write_json(record_file, record)
                    print(name, record["status"], record["total_s"], record["peak_gpu_mib"], flush=True)
                if record["status"] == "error" and generate:
                    raise RuntimeError(record["error"])

    if args.cpu_only:
        await cases(None)
    else:
        time = perf_counter()
        async with model_manager.session("sdxl", runtime_config={"lora_path": None}) as service:
            write_json(root / "runtime.json", {
                "load_s": round(perf_counter() - time, 3), "gpu": torch.cuda.get_device_name(),
                "scheduler": type(service._pipeline.scheduler).__name__, "cfg": 7.5, "steps": args.steps,
                "torch": torch.__version__, "offload": True, "adapter_loaded": bool(service._loaded_lora_path),
            })
            await cases(service)

    results = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(records.glob("*.json"))]
    columns = ("case", "category", "format", "variant", "status", "steps", "generation_s", "total_s",
               "peak_gpu_mib", "peak_ram_mib", "peak_torch_allocated_mib", "retry_count",
               "first_attempt_human", "evaluation_s", "image", "poster", "error")
    with (root / "performance.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--steps", type=int, choices=(16, 22, 28), default=16)
    parser.add_argument("--only", nargs="*")
    parser.add_argument("--variants", nargs="+", choices=("generic", "category", "composition", "source", "single_scene"),
                        default=("generic", "category", "composition", "source"))
    parser.add_argument("--seed", type=int)
    parser.add_argument("--cpu-only", action="store_true")
    asyncio.run(run(parser.parse_args()))
