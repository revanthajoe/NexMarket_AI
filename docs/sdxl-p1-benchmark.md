# P1 fresh SDXL artwork benchmark

Run date: 10 December 2026 (Asia/Kolkata). The benchmark uses cached local weights and the existing SDXL service. The output directory is %LOCALAPPDATA%/NexMarket/sdxl-p1-2026-12-10. Production settings, the protected LoRA and the P0 poster path are unchanged.

## Existing configuration

| Area | Observed configuration |
|---|---|
| Host | RTX 3050 6 GB Laptop GPU, Windows WDDM, driver 621.47, 16,013 MiB visible system RAM. Torch 2.1.2+cu121 and Diffusers 0.30.3. |
| Model | stabilityai/stable-diffusion-xl-base-1.0. Observed local cache snapshot 462165984030d82259a11f4367a4eed129e94a7b. Runtime retrieves the cached fp16 safetensors first, with a download fallback in normal application use. The benchmark forces offline mode. |
| Scheduler | EulerDiscreteScheduler, epsilon prediction, scaled-linear beta schedule, leading timestep spacing, Karras sigmas disabled. |
| Sampling | Default 28 steps, CFG 7.5, one image per call, CPU generator seeded per case. Positive prompt token count is logged and the service uses a chunked CLIP path above 77 tokens. |
| Production prompt | Qwen supplies the visual design spec. The prompt template combines product, subject, environment, lighting and negative-space directions. A separate negative prompt suppresses readable text, clutter and defects, with conditions for software screens, people and uploaded cutouts. The benchmark fixes these inputs to separate SDXL from Qwen variation. |
| Sizes | Square 768×768, portrait 576×1024 and landscape 1024×576 for diffusion in this benchmark. P0 export sizes and final compositor layout remain separately defined. The service rounds dimensions down to multiples of 8 and clamps each side to at least 512. |
| VAE | Loaded FP16, force_upcast true, slicing and tiling enabled. |
| Attention | SlicedAttnProcessor in the observed baseline. The runtime attempts xFormers and falls back to the available attention path. |
| GPU lifecycle | Accelerate model CPU offload, one service acquired through ModelManager. The normal production request also takes the GPU guard. On unload, the service frees model hooks, drops the pipeline and purges allocations. The harness issues one image call at a time and holds SDXL loaded for the timing sweep. |
| Adapter | The controlled baseline is base SDXL with runtime adapter path unset. The service can load an approved adapter before attaching offload hooks. The experiment option uses an explicit read-only adapter path and records its SHA-256. |

Source: [poster_generator.py](../backend/app/services/ai/poster_generator.py), [sdxl_service.py](../backend/ai/diffusion/sdxl_service.py), [platform_formats.py](../backend/app/services/ai/platform_formats.py), [model_manager.py](../backend/ai/model_manager.py), [memory_manager.py](../backend/ai/memory_manager.py), and the run's runtime JSON.

## Reproducing the sweep

From the project root in PowerShell:

```powershell
$out = Join-Path $env:LOCALAPPDATA 'NexMarket/sdxl-p1-2026-12-10'
backend/.venv/Scripts/python.exe -u backend/benchmarks/sdxl_p1.py --out $out
```

The harness writes the exact briefs, prompts, seeds, and negative prompt to dataset.json. It uses meeting-notes software (seed 5101), a cordless desk lamp (5102), and a bicycle repair service (5103). Each category has the same prompt, seed and settings at 16, 22 and 28 steps. Per-image JSON and PNGs persist as the run proceeds.

Generation time includes prompt encoding, diffusion, VAE decode and PNG save inside the SDXL service. The harness also measures output validation/rename. Cached load time is measured separately, then added to each image time as a cold-equivalent estimate. These timings exclude the Qwen copy, design and evaluation models and the poster compositor. The historical report timed the full pipeline on different briefs and resolutions, so its 488–695 s totals serve as context.

GPU peak is sampled whole-card memory from nvidia-smi under WDDM, including other processes. PyTorch allocated and reserved peaks are recorded separately to help identify allocator pressure. System RAM is reported as peak benchmark-process working set, not whole-host peak. Samples can miss brief peaks. The first image can include CUDA warmup.

## Visual review criteria

For each raw image, assess category and product correctness, subject placement and actual usable copy space, lighting and palette coherence, unwanted text, distortion, and how much of the product the existing compositor would cover. Screen readability and exact poster copy are compositor responsibilities. Judge generated fake UI labels, warped product geometry and edge crop as artwork defects. Use paired visual judgments on these fixed examples and avoid extrapolating one seed per category to production acceptance rates.

## Isolated experiments

Use --phase formats --steps N for the selected step count. For a follow-up, set --phase experiment --label UNIQUE --category CATEGORY --steps N and change one of --prompt structured, --scheduler dpm, --cfg, --negative, --attention unsliced, or --adapter. Keep the comparison case fixed. Compare DPM with Euler at identical steps before making a sampler claim. Compare unsliced attention with sliced attention while retaining the same CPU offload and VAE setup. A LoRA comparison must verify the loaded hash. [Diffusers scheduler reference](https://huggingface.co/docs/diffusers/v0.30.3/en/api/schedulers/multistep_dpm_solver) · [Diffusers memory guide](https://huggingface.co/docs/diffusers/v0.30.3/en/optimization/memory)

## Initial visual observations

| Category | Render | Artwork review |
|---|---|---|
| SaaS | 16 steps | Coordinated teal palette. The image is a stationery flat lay with a cropped laptop and blank-looking phone. Paper dominates the center and left, and the screen does not show the intended app. Reject as SaaS artwork. |
| SaaS | 22 steps | Stronger light and shadow, but still a stationery scene. A cropped keyboard, central papers and accessories leave no useful left column. Reject. |
| SaaS | 28 steps | Cleaner wood, lighting and prop edges, but still the same semantic failure. More steps sharpen the wrong scene. Reject. |
| E-commerce | 16 steps | Clear lamp silhouette, warm palette and clean space above the subject. The cord contradicts the cordless brief, a vase competes with the product, and the lamp is centered. Accept only as generic lamp inspiration. |
| E-commerce | 22 steps | Clean, symmetric lamp with good warm light and useful space above. A black cord and second prop remain prominent, so it misrepresents the advertised feature. |
| E-commerce | 28 steps | A cord is still visible and the shade shape becomes less faithful. Studio lighting is good, but this remains unsuitable as the product hero. |
| Service | 16 steps | Bicycle and repair equipment identify the category. There is warm light and some usable wall space, although the bike spans the image and its drivetrain is weak. Suitable for a draft with top text after review. |
| Service | 22 steps | More recognisable tools. The repair stand still dominates the left and portions of the spokes and drivetrain look malformed. Draft quality. |
| Service | 28 steps | Similar scene and lighting, with little compositional gain. The left-side stand remains in the copy region and the front wheel contains conspicuous geometry artifacts. Draft quality. |

The baseline does not support using additional denoising steps to recover faithful product identity or layout. Sixteen steps advance to format validation as a preview candidate. This is a selection for further testing, not a production default change.

## P0 regression checks

- Backend: 48 passed across poster API and format tests, Indic rendering, poster scene and language, and the LoRA lifecycle.
- Frontend: 4 passed in the poster gallery suite, including format switching, latest copy and revision payloads.
- No production source or SDXL artifacts changed in P1.

## Format validation at 16 steps

| Category | Portrait | Landscape |
|---|---|---|
| SaaS | Portrait shows a laptop and phone but the display is generic, and printed charts remain in the foreground. Top space can fit the compositor, with a bright diagonal shadow. | Laptop and waveform are clearly recognisable. The laptop is centered and the desk accessories occupy the sides. More on-brief than square, but an uploaded app screenshot would preserve brand and feature accuracy. |
| E-commerce | Clean single lamp, warm light, credible silhouette, and no visible cord. Good space above for copy. Strongest baseline marketing background of the three formats for this brief. | The product sits toward the right, with open wall at the upper left. No visible cable. The sculpted shade and base differ from the intended simple silhouette and the props take lower-left space. |
| Service | The mount and seat are implausibly tall, the drivetrain is distorted and the bike fills the available space. Reject for a mechanic's ad. | Recognisable bicycle, tools and workshop light. Clean wall above supports copy, with minor mechanical and stand artifacts. Suitable for a service draft after review. |

The harness generated six fresh portrait and landscape backgrounds without CUDA errors. I also composed previews with the P0 Pillow renderer at the requested 600×600, 540×960 and 640×360 exports. The portrait product preview leaves room for copy above the lamp. The landscape service preview has readable copy and a legible bicycle, with the panel covering the top of the handlebar and saddle. The square SaaS preview keeps its CTA readable but the background still communicates paper stationery. Composition can improve readability without fixing the artwork's meaning.

The three warmed square SaaS repeats were byte-identical to the initial PNGs. The warm timings were 21.450 s, 26.578 s, and 31.830 s at 16, 22, and 28 steps. The desktop driver's memory usage and GPU throughput varied markedly during the first sweep. The warmed, same-session repeat gives a more useful step comparison than treating the first two SaaS renders as steady-state.

## One-variable comparison findings

| Comparison at 16 steps | Result |
|---|---|
| Structured positive prompt, SaaS | Replaced the stationery flat lay with a laptop and waveform. A large opaque white shape obscured the display. Subject relevance improved, but the image still needs rejection or revision. |
| Structured positive prompt, e-commerce | Removed the visible cable and competing vase from the square render. Lighting remains coherent and the upper background is clean. The lamp is still centered, and a generated image cannot establish exact SKU fidelity. |
| Structured positive prompt, service | The workshop decor became clearer, but the bicycle still spans the frame and one front hub has a prominent distortion. The baseline landscape remains a better service draft. |
| DPM-Solver multistep, service | Same essential composition as Euler, with stronger highlights. It did not resolve the stand placement or mechanical artifacts. One paired image and variable desktop load do not justify switching schedulers. |
| CFG 5.5, e-commerce | Warmer and softer, with a less prominent cord or line, but a less faithful tilted shade and competing vase. No clear gain over the structured prompt at CFG 7.5. |
| Add cable exclusions to the negative prompt, e-commerce | No obvious cable in the square render. The vase remains. This is a useful category-specific control, but the structured positive prompt produced a cleaner background for this example. |
| Unsliced attention, SaaS | Kept the stationery composition with minor changes in details. Review the recorded allocator peaks and elapsed time rather than treating a single run as a throughput comparison. |

### Prompt changes across aspect ratios

The more explicit screen-first SaaS prompt removed the physical stationery in all three formats. Square and landscape show a front-facing laptop, a visible waveform, and a cleaner upper region. They still center the device and generate tiny UI artifacts. Portrait places the laptop low and to the right with excellent copy space, but clips its right edge and shows a generic desktop rather than the meeting feature.

The tighter e-commerce prompt won only in square for this seed. In portrait it generated a wall-side lamp with vases rather than the intended single desk lamp. In landscape it produced multiple mushroom-like objects. Keep the baseline portrait result for this brief and use a real cutout if the geometry or SKU matters. This reversal across formats argues against a blanket prompt-template change.

## Performance results

All 32 recorded generations produced valid PNGs at the requested diffusion size. There were no CUDA OOMs or CUDA inference errors. Whole-GPU sampled peaks ranged from 5,705 to 5,978 MiB. Benchmark process RAM peaked at 8,400 MiB. Cached model loading ranged from 2.07 to 34.01 s. Generation ranged from 20.85 to 312.33 s, with a median of 31.84 s across the mixed configurations. The render index and measurements CSV record the time, dimensions, configuration and both memory readings for every case.

| Square baseline brief | 16 steps | 22 steps | 28 steps |
|---|---:|---:|---:|
| SaaS, initial | 312.33 s | 148.37 s | 32.14 s |
| SaaS, warm repeat | 21.45 s | 26.58 s | 31.83 s |
| E-commerce | 21.76 s | 26.74 s | 31.64 s |
| Local service | 36.46 s | 153.35 s | 32.20 s |

The warm SaaS comparison puts 16 steps about 33% ahead of 28 on generation time. All three repetitions used the same sampled GPU peak of 5,837 MiB. Fewer steps reduce computation time and do not solve the activation memory limit. At 16 steps the three portrait cases took 20.97–33.31 s and the three landscape cases took 24.60–26.46 s. The historical full-poster runs took roughly 488–695 s and included Qwen stages and retries. Their settings and job boundaries differ from this benchmark.

The unsliced attention case peaked at 5,897 MiB device-wide and 5,664 MiB PyTorch reserved, versus 5,837 MiB and 5,592 MiB in its warm sliced reference. Its single trial took 29.30 s. Neither the memory nor timing evidence supports switching on this device.

## Existing LoRA comparison

The protected adapter loaded for the same triggered SaaS prompt, seed, dimensions, steps, scheduler and CFG as the base-model control. In the baseline with the trigger present the laptop competes with large floating charts and papers. The adapter shifted the laptop down and to the left, but the charts still compete, the generated screen text and graphics are garbled, and the copy space is poor. It changes style without resolving the failure measured by this brief.

The base trial took 30.66 s and peaked at 5,825 MiB sampled whole-card memory. The adapter trial took 58.27 s and peaked at 5,876 MiB. The starting system conditions differed, so the timing difference is not an isolated LoRA overhead estimate. PyTorch allocated peak rose from 5,250.9 to 5,295.2 MiB. The adapter SHA-256 remained 01c3d7d7063fb33d6c1fadf6a6d29e3fac6cbebff842a3d587d5db53fe870e21. The first offline attempt failed before generation because Diffusers required a weight filename. The harness now provides the explicit local filename for the experiment. No production loader or artifact changed.

## Recommendation

- **RTX 3050 preview:** SDXL Base, 16 steps, Euler, CFG 7.5, FP16, CPU model offload, sliced attention, and the current VAE settings. Keep GPU concurrency at one. Treat 16 steps as a preview setting. Use the screen-first prompt for the tested software brief and check subject placement by format. Start from the tighter lamp prompt for square only. Approve the artwork before publishing.
- **Quality preset:** Keep the existing 28-step production default pending a larger paired review. Extra steps improved finish in several examples, with little evidence of improved product fidelity. No step count passed all three categories and formats without review.
- **Lower-end fallback:** Use a supplied approved product photo, screenshot or saved background with the deterministic compositor. That keeps rendering local and avoids the measured SDXL VRAM requirement. Lower-resolution diffusion or more aggressive offload would need a separate hardware test. This run supplies no evidence for replacing SDXL with a smaller model.
- **Changes made:** Added the isolated benchmark harness and this report. No production inference setting, prompt template, P0 behavior or model artifact changed. One seed per category and one visual reviewer are sufficient to find failure modes, with limited evidence for a global release decision.
