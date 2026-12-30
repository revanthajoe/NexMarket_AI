
# P2.1 visual quality acceptance audit

## Comparison review

The five comparison sheets each show square (600 x 600), portrait (540 x 960), and story (1080 x 1920). Each matched pair uses the same source background and foreground. The local-service and education briefs use gradient fixtures and therefore validate typography and layout, not natural subject placement.

| Brief | Square pair | Portrait pair | Story pair |
|---|---|---|---|
| SaaS | Headline wraps in two lines instead of three. The screenshot has clearer separation above the copy. Residual lettering remains in the saved background near the footer. | Larger screenshot reads as the main visual. Solid copy panel blocks the artwork from showing through the offer. | Hierarchy and color carry over. The pre-audit logo read smaller relative to the canvas. The enlarged logo fixes that, within the source size cap. |
| Physical product | The cutout is smaller than in the old side-by-side layout. The stacked panel improves headline priority but makes the secondary lamp in the background more prominent. | The enlarged cutout improves identification. It also consumes considerably more of the artwork, and the background lamp and desk compete with it. | The cutout is fully visible. Its scale is close to the compact portrait. The corrected logo restores visual weight. The background still needs an asset review. |
| Local service | Heading and price offer separate clearly. Supporting copy wraps to two lines. The footer stays aligned with the main panel. | Footer and CTA remain separate. The gradient leaves a large empty upper region because the fixture has no subject. | Colors and hierarchy match portrait. The corrected logo has more presence. No subject-placement assessment is possible from the gradient. |
| Food | The opaque panel makes the CTA and price readable against patterned artwork. The support line takes more space. The busy background still competes with the copy. | Offer amount, timing and CTA are distinct. Background has no obvious hero subject. | Same identity and clean footer. The corrected logo is easier to locate at this scale. No publication acceptance for the patterned artwork. |
| Education | Headline, offer and action have distinct weights and aligned starts. | Contact stays within the safe area and the body reads well. The gradient yields excessive empty space without a hero. | The corrected logo improves recognition. Layout matches portrait while retaining independently computed sizes. An actual course hero remains untested. |

Across the 15 redesigned renders, there was no visible clipping, copy overlap, logo stretching, cutout distortion or unreadable CTA. Light panels make copy more robust on busy photographs but leave less uninterrupted artwork. Long footer addresses, highly detailed logos and native-language launch copy still need human review. Only the logo scaling changed in the compositor during this audit. The safe slot scales with output size and logo enlargement is capped at 2x to limit softness.

## Why the coffee image repeated cups

The repeated cups occur in the raw SDXL background, before the compositor adds anything. The original positive prompt already says “one appetizing food or drink serving,” and its negative prompt already includes “duplicate subject.” The brief still leaves the vessel and continuous scene implicit, and combines broad placement language with a large percent-encoded focal rectangle. SDXL predicts pixels from those cues and does not enforce subject count or treat coordinates as constraints. The repeated rows look like a product grid rather than an isolated serving. This is evidence of a generation defect under that prompt, not proof that any individual token caused it.

The experiment compares the original positive prompt with a concrete one-shot brief that specifies one stainless-steel tumbler, a continuous counter, a quiet wall and low framing. The negative prompt, model, dimensions, seeds, step count, scheduler and guidance are matched. The positive changes are tested as a bundle. Results cannot isolate the contribution of any one change.

## Background validation and human checklist

- [ ] Confirm exactly the intended count and type of subjects. Treat extra cups, duplicated product silhouettes, collages and unrelated props as artwork defects.
- [ ] Confirm the hero sits in the intended focal area and leaves the copy regions quiet. Check for false positives from deliberate textures, blinds or architecture.
- [ ] Read the brand, headline, supporting copy, price, CTA and footer at phone size. Confirm accents remain recognizable and text is accurate in the target language.
- [ ] Inspect the logo and product silhouette at full resolution. Confirm edges are intact, supplied product assets represent the correct SKU, and the product is visible in all three formats.
- [ ] Check that the CTA and footer are separate, the copy is within safe margins, and the background has no stray lettering. Approve each format separately.

Existing edge statistics flag global clutter and busy copy regions. The new periodicity check measures repeated luminance structure, and a focal edge-share check can flag unusually little detail in the planned focal region. Both are review hints. They cannot count irregularly repeated objects, distinguish blinds from repeated cups, or infer what a subject is. The retry gate stays tied to busy copy space and invalid images. Qwen-VL can optionally evaluate a composed poster on the art-directed route. It is not a calibrated detector for background subject count, and it was left off for this comparison so GPU use and checker timings reflect SDXL and lightweight checks only.

## Matched RTX 3050 trials

All four trials used SDXL Base, Euler, 16 steps, CFG 7.5, CPU offload, no adapter, and a 576 x 1024 source exported at 540 x 960. Peak GPU is sampled whole-card VRAM. Peak RAM is benchmark process RSS. Evaluation is the median of three CPU rechecks with the final checker. Each trial was intentionally limited to one generation to compare first attempts, so retry counts are zero even when runtime policy would retry. Timing is observed wall time under varying desktop load and fixed trial order, not a causal estimate of prompt overhead.

| Seed | Positive prompt | Generation | Peak GPU | Peak RAM | Evaluation | Retries | Acceptance |
|---|---|---:|---:|---:|---:|---:|---|
| 7230 | Original | 36.9 s | 5,945 MiB | 7,363 MiB | 27.5 ms | 0 | Reject for publication. Regular cup tiles, busy copy region and high clutter. |
| 7230 | Single scene | 81.6 s | 5,916 MiB | 7,452 MiB | 35.5 ms | 0 | Composition improved. One tumbler, but the drink is not identifiable and bright reflections remain. Hold for review. |
| 7231 | Original | 53.2 s | 5,843 MiB | 7,555 MiB | 36.6 ms | 0 | Reject for publication. Irregular collage, multiple vessels and stray lettering. Periodicity missed it, but copy clutter was flagged. |
| 7231 | Single scene | 78.0 s | 5,897 MiB | 7,555 MiB | 33.3 ms | 0 | Composition improved. One lidded takeaway cup and clean negative space, but the drink and requested vessel are not faithfully depicted. Hold for review. |

The explicit single-scene prompt improved composition in both seeds with identical negatives. It did not produce a publishable food image. For offers requiring faithful product appearance, use an authorized product photo or cutout. Keep the existing art direction opt-in and require human approval for publication. The experimental prompt is a benchmark option only. P1 production settings were preserved.

## Regression and artifacts

- 90 focused backend regressions passed, covering compositor geometry, multilingual typography, revision reuse, background rejection and retry behavior, the new periodicity and focal warnings, and GPU request handling.
- All 30 compositor exports (15 matched pairs) had the expected canvas dimensions. Five story crops document the logo correction. Results and raw/composed prompt comparisons are under temp/poster-acceptance.
- Remaining risks include irregular duplicates that evade periodicity, visually busy but semantically correct imagery, small logo source files, and limited model memory headroom. An approved photo can still require manual checks for background lettering, subject identity and competing props.
