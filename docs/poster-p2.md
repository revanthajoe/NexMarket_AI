# P2 poster art direction

The P0 compositor measures shaped copy, logos, and footers, but the generator used to request the image before those measurements existed. The Qwen design spec and generic SDXL template could add competing scene and placement cues. P1 established that more steps sharpen a wrong scene, that a prompt can improve square and fail in portrait, and that the current adapter does not repair missing copy space. The existing brand kit also had separate cutouts and photos, but the dynamic renderer used only cutouts.

P2 is an opt-in experiment. The existing production path, sampler, step count, and adapter selection remain the default. The P2 path uses deterministic category rules, the same compositor geometry for planning and rendering, and explicit source asset roles. No database migration is required.

## Compositor redesign audit

The existing implementation already provided shaped multilingual text, safe margins, source asset snapshots, and versioned revisions. Its copy panel treated the offer like ordinary copy and allocated a narrow product slot on square exports. A translucent backdrop made contrast depend on the generated image. The layout was measured before SDXL on the opt-in route, but the prompt reduced those measurements to broad thirds and did not communicate the computed bounds.

The redesigned dynamic compositor uses a common type scale and spacing grid, separate offer and CTA treatments, an opaque copy surface, a contained logo, and a reserved product region. Wide and tall exports calculate their layouts independently. The plan records each component's bounds and rejects overflow, overlap, mismatched dimensions, and missing required copy. CTA foreground is selected from the accent luminance. Automated checks measure geometry and contrast; they cannot determine creative quality, semantic product fidelity, or whether localized copy reads naturally.

The opt-in renderer now includes normalized copy and focal bounds in its existing category prompt. Background validation checks decode, dimensions, blank generations and edge activity in the copy panel. Edge activity is a proxy; generated artwork still requires semantic review. The route shares the generator used by the Poster page, campaign detail and n8n. The SDXL inference manager serializes generation. The production opt-in and P1 runtime settings stay as configured because a single fresh render cannot establish production quality across categories or memory conditions.

Copy and layout edits reuse the source background and snapshotted assets. The revision form can explicitly select the current brand kit logo while preserving the other saved assets. Writing a new visual style or background direction still requests new artwork.

## Benchmark outputs

The compositor benchmark uses five briefs and identical backgrounds, fixture screenshots, cutouts and logos across each pair. The SaaS, lamp and food cases reuse saved artwork. The bicycle and guitar cases use fixture gradients. The compact story export supplies the requested 540 × 960 portrait. The platform story format supplies 1080 × 1920. The comparison index records the before and after files and wall time for layout and PNG output. Human approval remains pending.

Run the benchmark with a copy of the original compositor as the baseline:

    python backend/benchmarks/poster_compositor_comparison.py --baseline temp/poster-redesign/baseline.py --out temp/poster-redesign

Run the single fresh artwork case separately, with the cached SDXL model:

    python backend/benchmarks/poster_p2.py --out temp/poster-redesign/fresh --only coffee --variants composition

The SDXL run measures fresh artwork independently of the compositor comparisons. It is a serial preview using the benchmark's 16-step setting.

## Modified files

| Area | Files |
|---|---|
| Compositor and asset routing | `brochure_composer.py`, `poster_art_direction.py`, `poster_background.py`, `art_directed_poster.py`, `poster_generator.py` |
| Revision API and form | `backend/app/schemas/schemas.py`, `frontend/src/lib/api.ts`, `frontend/src/app/poster/page.tsx` |
| Benchmarks | `backend/benchmarks/poster_compositor_comparison.py`, `backend/benchmarks/poster_p2.py` |
| Regressions | `test_poster_p0.py`, `test_poster_p2.py`, `test_indic_fonts.py` |
| Audit | `docs/poster-p2.md` |

## Validation

- The comparison directory contains 15 matched pairs and one overview image. Both arms compose independently at each output size.
- The focused backend suite passed 88 tests, including revision background reuse with copy, layout and logo edits, multilingual typography, and GPU request handling. The frontend passed all 100 tests and its TypeScript check.
- The first 16-step RTX 3050 preview produced an image and final poster. Cold load was 39.7 s. Generation took 540.2 s while other work also used GPU resources, so this is a contended run. Peak card usage was 5,937 MiB of 6,144 MiB, peak PyTorch allocation was 5,213.9 MiB, and peak benchmark process RSS was 5,595.5 MiB.
- The coffee artwork repeated the subject across the background and triggered the busy-copy-region check. The compositor kept the type readable, but the artwork is unsuitable for publication without review or replacement. It was flagged for review. The benchmark records one attempt so it can measure the preview without running retries.
- A repeat with the backend suite restricted to CPU used 7.4 s for model load and 39.0 s for generation (40.1 s including inspection and composition). Peak whole-card use was 5,799 MiB, peak PyTorch allocation was 5,213.9 MiB, and peak benchmark process RSS was 6,762.5 MiB. The repeat also flagged a busy copy region. These are single preview measurements, not a production latency estimate.
- The broader CPU backend run passed 617 tests and skipped 2. Three cases were deselected: two heavy integration tests and the live ad-copy generation case, which stalled in the earlier run. The separate fresh SDXL preview covered real GPU inference.
