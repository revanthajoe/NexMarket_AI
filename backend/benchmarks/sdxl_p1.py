"""Serial RTX 3050 SDXL artwork benchmark. No database, Qwen or posting calls.

From the repo root:
    backend/.venv/Scripts/python.exe backend/benchmarks/sdxl_p1.py --out <new directory>
    backend/.venv/Scripts/python.exe backend/benchmarks/sdxl_p1.py --out <same directory> --phase formats --steps 22

Each phase/dimension/setting is saved once. Results survive interruptions.
"""
from __future__ import annotations

import argparse
import asyncio
from dataclasses import asdict, dataclass
import hashlib
import json
import logging
import os
from pathlib import Path
import sys
from time import perf_counter
from unittest.mock import patch

from poster_baseline import ResourceSampler


@dataclass(frozen=True)
class Brief:
    id: str
    seed: int
    product: str
    prompt: str
    structured_prompt: str


BRIEFS = (
    Brief("saas", 5101, "Meeting notes app",
          "Advertising photograph for a meeting notes app, laptop and smartphone on the right half of a tidy modern desk, "
          "abstract note cards and waveform shapes on the screens, cool teal accents, soft daylight, "
          "dark uncluttered left half for a headline, no readable text",
          "One open laptop on the right, showing abstract teal note cards and an audio waveform on a dark screen. "
          "Modern desk, soft daylight, quiet charcoal background. Leave the left half empty. "
          "Clean software advertising photography, no lettering."),
    Brief("ecommerce", 5102, "Cordless desk lamp",
          "Advertising photograph for a matte terracotta cordless desk lamp, one compact mushroom-shaped lamp with a round base "
          "on the right side of a warm ivory tabletop, soft studio shadow, warm side lighting, "
          "uncluttered empty left half, no logo or readable text",
          "One matte terracotta mushroom lamp on the right, with a domed shade, round base and no cord. "
          "Ivory tabletop and background, warm side light, soft shadow. Leave the left half empty. "
          "Clean studio product photography, no lettering."),
    Brief("service", 5103, "Local bicycle repair",
          "Advertising photograph for a local bicycle repair workshop, one commuter bicycle on a repair stand on the right, "
          "small tool rack behind it, warm daylight and subdued colours, clear empty textured wall on the left half, "
          "no people, no signage or readable text",
          "One commuter bicycle on a repair stand on the right beside a small tool rack. "
          "Warm daylight in a tidy local bicycle workshop, muted colors. Leave the left half as a plain wall. "
          "Realistic service advertising photography, no people, no lettering."),
)
NEGATIVE = ("text, letters, logo, watermark, signage, clutter, duplicate subject, cropped product, "
            "distorted objects, low quality, blurry, oversaturated")
FORMATS = {"square": (768, 768), "portrait": (576, 1024), "landscape": (1024, 576)}


def write_json(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(path)


async def run(args):
    out = args.out.resolve()
    images = out / "images"
    images.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    os.environ["POSTER_UPLOAD_DIR"] = str(images)
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["SOCIAL_MODE"] = "mock"
    import psutil
    import torch
    from PIL import Image
    from ai.diffusion import sdxl_service
    from ai.model_manager import model_manager
    from huggingface_hub import try_to_load_from_cache

    if not torch.cuda.is_available():
        raise RuntimeError("CUDA GPU required for this benchmark")
    if "RTX 3050" not in torch.cuda.get_device_name():
        raise RuntimeError(f"Expected an RTX 3050, got {torch.cuda.get_device_name()}")
    ram_total = round(psutil.virtual_memory().total / 2**20)
    model_id = sdxl_service._SPEC.model_id
    index = try_to_load_from_cache(model_id, "model_index.json")
    revision = Path(index).parent.name if isinstance(index, str) else None
    adapter = args.adapter.resolve() if args.adapter else None
    adapter_hash = None
    if adapter:
        with adapter.open("rb") as handle:
            adapter_hash = hashlib.file_digest(handle, "sha256").hexdigest()

    dataset = {"briefs": [asdict(x) for x in BRIEFS], "negative_prompt": NEGATIVE,
               "formats": FORMATS, "square_steps": [16, 22, 28]}
    if (out / "dataset.json").exists():
        dataset = json.loads(json.dumps(dataset))
        if json.loads((out / "dataset.json").read_text(encoding="utf-8")) != dataset:
            raise RuntimeError("Benchmark dataset differs from the existing output directory")
    write_json(out / "dataset.json", dataset)
    label = args.label or args.phase
    cases = [(brief, "square", steps) for brief in BRIEFS for steps in (16, 22, 28)] if args.phase == "baseline" else [
        (brief, fmt, args.steps) for brief in BRIEFS
        for fmt in (("portrait", "landscape") if args.phase == "formats" else (args.format,))
        if not args.category or brief.id == args.category
    ]

    if args.repeat_saas_steps:
        cases.extend((BRIEFS[0], "square", steps) for steps in (16, 22, 28))
    # Diffusers 0.30.3 in offline mode needs an explicit filename even when
    # the production service supplies an existing local adapter file.
    from diffusers import StableDiffusionXLPipeline
    original_adapter_loader = StableDiffusionXLPipeline.load_lora_weights

    def load_local_adapter(pipe, path, **kwargs):
        return original_adapter_loader(pipe, path, **{"weight_name": adapter.name, **kwargs})

    adapter_loader = (
        patch.object(StableDiffusionXLPipeline, "load_lora_weights", load_local_adapter)
        if adapter else None
    )
    original_steps, original_cfg = sdxl_service._STEPS, sdxl_service._GUIDANCE
    load_probe = ResourceSampler()
    load_probe.start()
    load_started = perf_counter()
    if adapter_loader:
        adapter_loader.start()
    try:
        async with model_manager.session("sdxl", runtime_config={
            "lora_path": str(adapter) if adapter else None, "model_version_id": None,
        }) as service:
            load_seconds = perf_counter() - load_started
            load_probe.stop()
            pipe = service._pipeline
            if adapter and not service._loaded_lora_path:
                raise RuntimeError("Benchmark adapter did not load")
            if args.scheduler == "dpm":
                from diffusers import DPMSolverMultistepScheduler
                pipe.scheduler = DPMSolverMultistepScheduler.from_config(pipe.scheduler.config)
            if args.attention == "unsliced":
                pipe.disable_attention_slicing()
            sdxl_service._GUIDANCE = args.cfg
            runtime = {
                "model": model_id, "cache_revision": revision,
                "gpu": torch.cuda.get_device_name(), "torch": torch.__version__,
                "cuda": torch.version.cuda, "gpu_total_mib": torch.cuda.get_device_properties(0).total_memory // 2**20,
                "system_ram_total_mib": ram_total, "scheduler": type(pipe.scheduler).__name__,
                "scheduler_config": dict(pipe.scheduler.config),
                "unet_dtype": str(pipe.unet.dtype), "vae_dtype_before_inference": str(pipe.vae.dtype),
                "vae_force_upcast": pipe.vae.config.force_upcast,
                "vae_slicing": pipe.vae.use_slicing, "vae_tiling": pipe.vae.use_tiling,
                "attention_processors": sorted({type(v).__name__ for v in pipe.unet.attn_processors.values()}),
                "cpu_offload": getattr(pipe.unet, "_hf_hook", None) is not None,
                "saved_lora_loaded": bool(service._loaded_lora_path), "lora_sha256": adapter_hash,
                "cached_model_load_seconds": round(load_seconds, 3),
                "load_peak_gpu_mib_sampled": load_probe.peak_gpu_mib,
                "load_peak_process_rss_mib": round(load_probe.peak_rss_mib, 1),
            }
            print(json.dumps(runtime), flush=True)
            write_json(out / f"runtime-{label}.json", runtime)
            generated_in_session = 0
            for brief, fmt, steps in cases:
                key = f"{label}-{brief.id}-{fmt}-{steps}"
                record_file = out / f"{key}.json"
                if record_file.exists():
                    print(f"Skipping recorded case {key}", flush=True)
                    continue
                w, h = FORMATS[fmt]
                prompt = args.positive or (
                    brief.structured_prompt if args.prompt == "structured" else brief.prompt
                )
                if args.trigger:
                    prompt = f"nxmposter, {prompt}"
                record = {**runtime, "case": key, "category": brief.id, "format": fmt,
                          "width": w, "height": h, "seed": brief.seed, "steps": steps,
                          "cfg": args.cfg, "prompt": prompt, "negative_prompt": args.negative or NEGATIVE,
                          "case_index_in_session": generated_in_session + 1,
                          "initial_gpu_mib": ResourceSampler.gpu_used_mib()}
                generated_in_session += 1
                print(f"Starting {key}", flush=True)
                sdxl_service._STEPS = steps
                torch.cuda.reset_peak_memory_stats()
                probe = ResourceSampler()
                probe.start()
                started = perf_counter()
                try:
                    # The production inference method includes encoding, denoising, VAE and PNG save.
                    result = await asyncio.to_thread(
                        service.generate, prompt, brief.product, 0, record["negative_prompt"], w, h, brief.seed,
                    )
                    source = images / result["image_url"].rsplit("/", 1)[-1]
                    target = images / f"{key}.png"
                    source.replace(target)
                    with Image.open(target) as image:
                        if image.size != (w, h):
                            raise ValueError(f"Unexpected rendered size {image.size}")
                    record.update(status="ok", image=str(target.relative_to(out)), error=None)
                except Exception as exc:
                    record.update(status="error", error=f"{type(exc).__name__}: {exc}")
                    logging.exception("Benchmark case %s", key)
                    if "out of memory" in str(exc).lower() or isinstance(exc, torch.cuda.OutOfMemoryError):
                        record["status"] = "oom"
                    # A failed CUDA inference can leave offload hooks or allocations in a bad state.
                    # End this process and let a fresh run pick up the remaining cases.
                finally:
                    generation_seconds = perf_counter() - started
                    probe.stop()
                    record.update(
                        generation_seconds=round(generation_seconds, 3),
                        cold_equivalent_seconds=round(load_seconds + generation_seconds, 3),
                        generation_peak_gpu_mib_sampled=probe.peak_gpu_mib,
                        generation_peak_process_rss_mib=round(probe.peak_rss_mib, 1),
                        peak_torch_allocated_mib=round(torch.cuda.max_memory_allocated() / 2**20, 1),
                        peak_torch_reserved_mib=round(torch.cuda.max_memory_reserved() / 2**20, 1),
                        resource_samples=probe.samples,
                    )
                    write_json(record_file, record)
                    print(f"{key}: {record['status']} {generation_seconds:.1f}s GPU={probe.peak_gpu_mib} MiB", flush=True)
                if record["status"] != "ok":
                    return 1
    except Exception as exc:
        write_json(out / f"session-error-{label}.json", {
            "status": "error", "error": f"{type(exc).__name__}: {exc}",
            "elapsed_seconds": round(perf_counter() - load_started, 3),
            "lora_sha256": adapter_hash,
        })
        raise
    finally:
        if adapter_loader:
            adapter_loader.stop()
        if load_probe.is_alive():
            load_probe.stop()
        sdxl_service._STEPS, sdxl_service._GUIDANCE = original_steps, original_cfg
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--phase", choices=("baseline", "formats", "experiment"), default="baseline")
    parser.add_argument("--label")
    parser.add_argument("--steps", choices=(16, 22, 28), type=int, default=22)
    parser.add_argument("--format", choices=tuple(FORMATS), default="square")
    parser.add_argument("--category", choices=tuple(b.id for b in BRIEFS))
    parser.add_argument("--prompt", choices=("baseline", "structured"), default="baseline")
    parser.add_argument("--scheduler", choices=("default", "dpm"), default="default")
    parser.add_argument("--cfg", type=float, default=7.5)
    parser.add_argument("--positive", help="Explicit positive prompt for one category")
    parser.add_argument("--negative")
    parser.add_argument("--attention", choices=("default", "unsliced"), default="default")
    parser.add_argument("--adapter", type=Path)
    parser.add_argument("--repeat-saas-steps", action="store_true",
                        help="Repeat the original square SaaS step sweep after the format cases")
    parser.add_argument("--trigger", action="store_true",
                        help="Prefix both arms of the paired LoRA test with nxmposter")
    args = parser.parse_args()
    if args.label and (not args.label.replace("-", "").isalnum()):
        parser.error("--label must contain letters, numbers or hyphens")
    if args.phase != "experiment" and (
        args.prompt != "baseline" or args.scheduler != "default" or args.cfg != 7.5
        or args.positive or args.negative or args.attention != "default" or args.adapter or args.trigger or args.format != "square"
    ):
        parser.error("Use --phase experiment to vary settings other than step count or format")
    if args.repeat_saas_steps and args.phase != "formats":
        parser.error("--repeat-saas-steps is available only in the formats phase")
    if args.positive and (not args.category or args.prompt != "baseline"):
        parser.error("--positive requires exactly one category and cannot be combined with --prompt structured")
    if args.adapter and not args.trigger:
        parser.error("Use --trigger for the adapter and for its matched base-model control")
    if args.phase == "experiment" and not args.label:
        parser.error("Provide a unique --label for experimental settings")
    logging.basicConfig(level=logging.INFO)
    return asyncio.run(run(args))


if __name__ == "__main__":
    sys.exit(main())
