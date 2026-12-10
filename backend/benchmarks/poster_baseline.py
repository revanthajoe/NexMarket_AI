"""Poster-pipeline baseline benchmark (Phase 0). Measures the CURRENT pipeline; changes no behaviour.

Run from the backend directory:
    python benchmarks/poster_baseline.py --out <empty dir outside the repo> [--only ID,ID] [--limit N]

Isolation, enforced before the app is imported:
  * POSTER_UPLOAD_DIR (and therefore brand_kits/) points inside --out, so no existing poster is touched.
  * The database is a throwaway SQLite file inside --out; the dev PostgreSQL database is never opened.
  * SOCIAL_MODE=mock and the generator is called directly, so nothing can be posted or scheduled.
Quality is NOT scored here. Every case gets a review checklist with all defects "pending"; the Qwen-VL
score is recorded as the model's own claim, not as ground truth.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]

# Fixed, documented dataset: 6 categories in English, plus Hindi and Tamil variants of three of them.
# Seeds are fixed. "requested" size is whatever the platform format gives, because the API has no
# custom width/height yet.
CASES = [
    dict(id="it_en", category="IT/software", language="en", platform="telegram", seed=1101,
         product_name="Nizho OS", campaign_name="Nizho OS launch", campaign_goal="brand_awareness",
         description="A fast, privacy-first desktop operating system for developers and small teams.",
         offer="Free 30-day trial", target_audience="Developers and IT teams"),
    dict(id="electronics_en", category="Consumer electronics", language="en", platform="instagram", seed=1102,
         product_name="Aurora Smart Lamp", campaign_name="Aurora lamp spring sale", campaign_goal="sales",
         description="A voice-controlled smart desk lamp with adjustable colour temperature and a wireless charging base.",
         offer="20% off this week", target_audience="Young professionals working from home"),
    dict(id="food_en", category="Food and beverages", language="en", platform="instagram", seed=1103,
         product_name="Kaveri Filter Coffee", campaign_name="Kaveri coffee festival", campaign_goal="sales",
         description="Freshly roasted South Indian filter coffee blend, sold as 500 g ground coffee packs.",
         offer="Buy 2 get 1 free", target_audience="Coffee lovers aged 25-45"),
    dict(id="hardware_en", category="Hardware and tools", language="en", platform="facebook", seed=1104,
         product_name="TorqueMax Cordless Drill", campaign_name="TorqueMax workshop offer", campaign_goal="sales",
         description="An 18V cordless drill with two lithium batteries, a fast charger and a carrying case.",
         offer="Free 50-piece bit set", target_audience="Homeowners and contractors"),
    dict(id="transport_en", category="Transport", language="en", platform="facebook", seed=1105,
         product_name="Volt City Electric Scooter", campaign_name="Volt scooter launch", campaign_goal="lead_generation",
         description="A foldable electric scooter with a 40 km range, built for daily city commuting.",
         offer="Book a free test ride", target_audience="Urban commuters aged 18-40"),
    dict(id="retail_en", category="Retail products", language="en", platform="whatsapp", seed=1106,
         product_name="Lakshmi Silk Sarees", campaign_name="Festive saree collection", campaign_goal="sales",
         description="Handwoven pure silk sarees in festive colours with traditional zari borders.",
         offer="Flat 15% off festive collection", target_audience="Women shopping for festivals and weddings"),
    dict(id="it_hi", category="IT/software", language="hi", platform="telegram", seed=2101,
         product_name="Nizho OS", campaign_name="Nizho OS launch", campaign_goal="brand_awareness",
         description="A fast, privacy-first desktop operating system for developers and small teams.",
         offer="Free 30-day trial", target_audience="Developers and IT teams"),
    dict(id="food_hi", category="Food and beverages", language="hi", platform="instagram", seed=2103,
         product_name="Kaveri Filter Coffee", campaign_name="Kaveri coffee festival", campaign_goal="sales",
         description="Freshly roasted South Indian filter coffee blend, sold as 500 g ground coffee packs.",
         offer="Buy 2 get 1 free", target_audience="Coffee lovers aged 25-45"),
    dict(id="retail_hi", category="Retail products", language="hi", platform="whatsapp", seed=2106,
         product_name="Lakshmi Silk Sarees", campaign_name="Festive saree collection", campaign_goal="sales",
         description="Handwoven pure silk sarees in festive colours with traditional zari borders.",
         offer="Flat 15% off festive collection", target_audience="Women shopping for festivals and weddings"),
    dict(id="it_ta", category="IT/software", language="ta", platform="telegram", seed=3101,
         product_name="Nizho OS", campaign_name="Nizho OS launch", campaign_goal="brand_awareness",
         description="A fast, privacy-first desktop operating system for developers and small teams.",
         offer="Free 30-day trial", target_audience="Developers and IT teams"),
    dict(id="electronics_ta", category="Consumer electronics", language="ta", platform="instagram", seed=3102,
         product_name="Aurora Smart Lamp", campaign_name="Aurora lamp spring sale", campaign_goal="sales",
         description="A voice-controlled smart desk lamp with adjustable colour temperature and a wireless charging base.",
         offer="20% off this week", target_audience="Young professionals working from home"),
    dict(id="transport_ta", category="Transport", language="ta", platform="facebook", seed=3105,
         product_name="Volt City Electric Scooter", campaign_name="Volt scooter launch", campaign_goal="lead_generation",
         description="A foldable electric scooter with a 40 km range, built for daily city commuting.",
         offer="Book a free test ride", target_audience="Urban commuters aged 18-40"),
    dict(id="it_te", category="IT/software", language="te", platform="telegram", seed=4101,
         product_name="CloudNotes Pro", campaign_name="CloudNotes Pro launch", campaign_goal="app_downloads",
         description="An AI note-taking app that organizes meeting notes and creates searchable summaries.",
         offer="Try it free for 14 days", target_audience="Students and working professionals in Telangana"),
]

DEFECTS = [
    "irrelevant_product_imagery", "incorrect_product_representation", "poor_composition", "text_collision",
    "text_overflow", "unreadable_cta", "missing_subheadline", "brand_name_loss", "incorrect_script",
    "mixed_language_output", "scrim_seam", "unnatural_object_appearance", "evaluation_false_positive",
    "evaluation_false_negative",
]

GPU_ABORT_MIB = 6100  # the card has 6144 MiB; stop rather than risk the desktop session


class ResourceSampler(threading.Thread):
    """Samples whole-GPU memory (nvidia-smi) and this process's RSS while a case runs."""

    def __init__(self, interval: float = 0.5) -> None:
        super().__init__(daemon=True)
        self.interval = interval
        self._stop_evt = threading.Event()
        self.peak_gpu_mib = 0
        self.peak_rss_mib = 0.0
        self.samples = 0
        import psutil

        self._proc = psutil.Process(os.getpid())

    @staticmethod
    def gpu_used_mib() -> int:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10,
        ).stdout.strip().splitlines()
        return int(out[0]) if out and out[0].strip().isdigit() else 0

    def run(self) -> None:
        while not self._stop_evt.is_set():
            try:
                self.peak_gpu_mib = max(self.peak_gpu_mib, self.gpu_used_mib())
                self.peak_rss_mib = max(self.peak_rss_mib, self._proc.memory_info().rss / 2**20)
                self.samples += 1
            except Exception:
                pass
            self._stop_evt.wait(self.interval)

    def stop(self) -> None:
        self._stop_evt.set()
        self.join(timeout=5)


def _install_load_probe(model_manager, loads: list) -> None:
    """Record every model load/unload duration without touching product code (instance-level wrap)."""
    orig_load, orig_unload = model_manager._load, model_manager._unload

    async def load(model_key, service):
        t0 = time.perf_counter()
        try:
            return await orig_load(model_key, service)
        finally:
            loads.append({"event": "load", "model": model_key, "seconds": round(time.perf_counter() - t0, 3)})

    async def unload(model_key):
        t0 = time.perf_counter()
        try:
            return await orig_unload(model_key)
        finally:
            loads.append({"event": "unload", "model": model_key, "seconds": round(time.perf_counter() - t0, 3)})

    model_manager._load, model_manager._unload = load, unload


def _image_size(path: Path):
    from PIL import Image

    with Image.open(path) as im:
        return f"{im.width}x{im.height}"


def _local_path_from_url(url: str, poster_dir: Path) -> Path:
    return poster_dir / url.split("/")[-1]


async def run_case(case: dict, out: Path, poster_dir: Path, loads: list) -> dict:
    from app.services.ai.platform_formats import get_format
    from app.services.ai.poster_generator import poster_generator

    fmt = get_format(case["platform"])
    record = {
        "id": case["id"], "input_brief": {k: case[k] for k in (
            "campaign_name", "product_name", "description", "offer", "target_audience", "campaign_goal")},
        "category": case["category"], "language": case["language"], "platform": case["platform"],
        "requested_dimensions": f"{fmt.width}x{fmt.height}", "seed": case["seed"],
        "sdxl_generation_dimensions": f"{fmt.sdxl_width}x{fmt.sdxl_height}",
        "status": "pending", "error": None,
    }
    loads_before = len(loads)
    sampler = ResourceSampler()
    gpu_before = sampler.gpu_used_mib()
    sampler.start()
    t0 = time.perf_counter()
    try:
        result = await poster_generator.generate(
            campaign_name=case["campaign_name"], product_name=case["product_name"],
            description=case["description"], offer=case["offer"], target_audience=case["target_audience"],
            campaign_goal=case["campaign_goal"], brand_style="", variation=0, platform=case["platform"],
            campaign_id=f"bench-{case['id']}", seed=case["seed"], language=case["language"],
        )
        record["status"] = "ok"
    except Exception as exc:  # recorded, never swallowed silently
        result = None
        record["status"] = "failed"
        record["error"] = f"{type(exc).__name__}: {exc}"
    record["total_seconds"] = round(time.perf_counter() - t0, 3)
    sampler.stop()
    record["gpu_mib_before"] = gpu_before
    record["peak_gpu_mib"] = sampler.peak_gpu_mib
    record["peak_process_rss_mib"] = round(sampler.peak_rss_mib, 1)
    record["resource_samples"] = sampler.samples
    record["model_events"] = loads[loads_before:]
    record["model_load_seconds"] = round(sum(e["seconds"] for e in record["model_events"] if e["event"] == "load"), 3)
    record["model_swap_loads"] = sum(1 for e in record["model_events"] if e["event"] == "load")

    if result:
        meta = result.get("metadata_", {})
        ev = meta.get("evaluation", {}) or {}
        final_path = _local_path_from_url(result["image_url"], poster_dir)
        record.update({
            "final_image": str(final_path),
            "final_dimensions": _image_size(final_path) if final_path.exists() else None,
            "attempts": meta.get("attempts"),
            "selected_attempt": meta.get("selected_attempt"),
            "retries": (meta.get("attempts") or 1) - 1,
            "timings": meta.get("timings"),
            "fallback_usage": {
                "copy_spec": bool((meta.get("brochure_spec") or {}).get("fallback")),
                "design_spec": bool((meta.get("visual_spec") or {}).get("fallback")),
                "evaluation": bool(ev.get("fallback")),
            },
            "sdxl_lora_loaded": meta.get("sdxl_lora_loaded"),
            "qwen_vl_self_reported": {"overall_score": ev.get("overall_score"), "verdict": ev.get("verdict"),
                                      "note": "model's own claim, not ground truth"},
            "headline_rendered": (meta.get("brochure_spec") or {}).get("headline_local")
            if case["language"] != "en" else (meta.get("brochure_spec") or {}).get("headline_en"),
            "prompt_used": result.get("prompt_used"),
        })
    record["review"] = {"status": "pending", "reviewer": None,
                        "defects": {d: "pending" for d in DEFECTS}, "notes": ""}
    (out / "cases").mkdir(exist_ok=True)
    (out / "cases" / f"{case['id']}.json").write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
    return record


async def main_async(args) -> int:
    out = Path(args.out).resolve()
    if out.exists() and any(out.iterdir()):
        print(f"refusing to use a non-empty output dir: {out}", file=sys.stderr)
        return 2
    poster_dir = out / "assets" / "posters"
    poster_dir.mkdir(parents=True)

    # Isolation: must be set before the app imports its settings.
    os.environ["POSTER_UPLOAD_DIR"] = str(poster_dir)
    os.environ["SOCIAL_MODE"] = "mock"
    os.environ["IMAGE_PROVIDER"] = "local"
    os.environ["USE_SQLITE_FALLBACK"] = "true"
    os.environ["SQLITE_DB_PATH"] = str(out / "bench_throwaway.db")
    sys.path.insert(0, str(BACKEND))
    os.chdir(BACKEND)

    from ai.model_manager import model_manager

    loads: list = []
    _install_load_probe(model_manager, loads)

    cases = CASES
    if args.only:
        wanted = set(args.only.split(","))
        cases = [c for c in cases if c["id"] in wanted]
    if args.limit:
        cases = cases[: args.limit]

    (out / "dataset.json").write_text(json.dumps(cases, indent=2, ensure_ascii=False), encoding="utf-8")
    env = {"started": datetime.now().isoformat(timespec="seconds"), "gpu": subprocess.run(
        ["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"],
        capture_output=True, text=True).stdout.strip(), "python": sys.version.split()[0]}
    try:
        import torch

        env.update(torch=torch.__version__, cuda=torch.version.cuda, cuda_available=torch.cuda.is_available())
    except Exception as exc:
        env["torch_error"] = str(exc)
    (out / "environment.json").write_text(json.dumps(env, indent=2), encoding="utf-8")

    records, aborted = [], None
    for case in cases:
        print(f"[{datetime.now():%H:%M:%S}] running {case['id']} ({case['language']}, {case['platform']})", flush=True)
        rec = await run_case(case, out, poster_dir, loads)
        records.append(rec)
        print(f"    -> {rec['status']} in {rec['total_seconds']}s peak_gpu={rec['peak_gpu_mib']}MiB "
              f"attempts={rec.get('attempts')} err={rec['error']}", flush=True)
        if rec["peak_gpu_mib"] >= GPU_ABORT_MIB or (rec["error"] and "out of memory" in rec["error"].lower()):
            aborted = f"GPU memory pressure after {case['id']} (peak {rec['peak_gpu_mib']} MiB); stopped safely"
            print("ABORT:", aborted, flush=True)
            break

    (out / "results.json").write_text(json.dumps({"environment": env, "aborted": aborted, "cases": records},
                                                 indent=2, ensure_ascii=False), encoding="utf-8")
    with (out / "timings.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["id", "language", "status", "total_s", "copy_spec_s", "design_spec_s", "sdxl_s", "compose_s",
                    "vl_eval_s", "model_load_s", "attempts", "peak_gpu_mib", "peak_rss_mib", "vl_score_self_reported"])
        for r in records:
            st = ((r.get("timings") or {}).get("stages_s")) or {}
            w.writerow([r["id"], r["language"], r["status"], r["total_seconds"], st.get("copy_spec"),
                        st.get("design_spec"), st.get("sdxl"), st.get("compose"), st.get("vl_eval"),
                        r["model_load_seconds"], r.get("attempts"), r["peak_gpu_mib"], r["peak_process_rss_mib"],
                        (r.get("qwen_vl_self_reported") or {}).get("overall_score")])
    (out / "REVIEW_CHECKLIST.md").write_text(
        "# Visual review (pending)\n\nNo scores are invented. For each case open `cases/<id>.json`, view the "
        "`final_image`, and set each defect to `present` or `absent`. Do not use the Qwen-VL score as the answer.\n\n"
        + "\n".join(f"- {d}" for d in DEFECTS) + "\n", encoding="utf-8")
    print(f"done: {len(records)} cases -> {out}")
    return 0 if not aborted and all(r["status"] == "ok" for r in records) else 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--only", default="")
    ap.add_argument("--limit", type=int, default=0)
    sys.exit(asyncio.run(main_async(ap.parse_args())))
