# Model validation (live run, 29–30 Nov 2026)

Tested on the live dev stack: RTX 3050 6 GB, real models, PostgreSQL dev database, live Telegram. Every
number below comes from that run. "Real-world ready" means the model's output can be trusted for a business
decision today.

| Model | Job | Live result | Real-world ready? |
|---|---|---|---|
| SDXL base 1.0 (fp16, CPU offload) | Poster visual | On-topic after the prompt fix (OS → laptops/monitors with an OS UI; no more folders). Physical product: see poster run in the report. ~90–100 s per image | Yes for backgrounds; UI text drawn on screens is gibberish (SDXL cannot write) |
| Qwen2.5-3B-Instruct (4-bit) | Ad copy, poster copy, design spec | English ad copy good (26 s). Tamil/Hindi poster copy grammatical-looking but often meaningless (Tamil headline "இணை சந்திக்க முனையம்" ≈ "join meet terminal") | English: yes. Indic languages: **no** |
| Qwen2.5-VL-3B (4-bit) | Poster scoring 0–100 | Scores cluster at 65–75; the same Tamil poster scored 65 three times | Coarse gate only; cannot judge Indic copy |
| XLM-RoBERTa twitter sentiment (new) | Comment sentiment | 10/10 on an English/Hindi/Tamil positive/neutral/negative set, ~0.1 s per text after load | Yes (validate on your own comments as they arrive) |
| XGBoost lead model | Lead hot/warm/cold | Scored an ordinary lead (8 clicks, 40 views, 0 purchases) 97 "hot"; ~90 % of importance on `prior_purchases`. No real training data on record | **No** – indicative only (now labelled in the UI) |
| PyTorch LSTM | 7-day engagement forecast | Correctly refuses without 14 ACTUAL observations. Trained on synthetic data | **No** – indicative only |
| Thompson-sampling optimizer (rewritten) | Platform/budget advice | Honest "exploring" state with 0 data; only connected platforms | Yes once engagement data exists |

## The biggest real-world gap: no engagement data reaches the learning loop

With only Telegram connected, `metrics sync` returns `synced: 0`: the Telegram Bot API exposes no views or
clicks for bot posts (the adapter correctly refuses to invent zeros). Consequence: the analytics totals, the
optimizer, the LSTM history and the lead model never receive real data, so none of them can learn.

## Recommended improvements, in priority order

1. **Click tracking you own.** Put a short tracked link in every post (`/r/{post_id}` on the backend that counts
   the click and redirects). That gives real clicks on every platform, including Telegram, and feeds the
   optimizer (binomial updates are already in place), lead scoring and forecasting.
2. **Better multilingual copy.** Replace Qwen2.5-3B for Indic copy with a stronger model, e.g. Qwen3-4B-Instruct
   (already in the local Hugging Face cache, ~2.8 GB in 4-bit), or translate the English copy with a dedicated
   translator (IndicTrans2 / NLLB-200-distilled-600M). Keep the brand-name protection.
3. **Retrain the lead model on real outcomes.** Outcomes can now be recorded (`POST /leads/{id}/outcome`,
   "Did this lead convert?" on the Leads page); `GET /leads/training-records` returns them. Retrain once there are
   ~500 labelled leads, with a held-out test set and calibration (the current model is badly over-confident).
4. **Forecasting.** Keep the LSTM disabled for decisions until there are a few months of ACTUAL daily engagement;
   a simple seasonal baseline will likely beat it at first.
5. **Poster scoring.** Give the evaluator the poster language and a rubric that does not penalise correct
   local-script copy, or score Indic posters on the visual only; retries now stop when a retry does not improve
   the score, which removed the wasted third cycle.
6. **SDXL.** Train the poster LoRA on approved posters (pipeline exists in `sdxl_lora.py`), and keep generating
   devices with abstract UIs for software products (no legible UI text).
## Release validation gates

- **Lead scoring.** Enter a stable lead reference and record the observed conversion outcome. The
  authenticated `GET /api/v1/leads/training-records` export keeps the latest labelled record per
  campaign and lead. Collect both outcomes and use the recommended 500 labelled leads as an initial
  target. Hold out later campaigns and report calibration, Brier score, and precision at the intended
  follow-up volume alongside a prevalence baseline before treating scores as probabilities.
- **Forecasting.** Use 14 distinct complete UTC days to enable inference. For release evaluation,
  reserve later observed weeks, compare each metric against the previous week's same weekday using
  rolling origins, and report mean absolute error over the same dates for both predictors. Owned
  click events do not provide an impression denominator and do not enter CTR or bandit updates.
- **Creative.** Use the four-case benchmark in [Testing](testing.md) and a fluent reviewer for
  non-English fixtures. Check the poster subject, exact offer, CTA and visual layout before selecting
  an image and caption for live automation.

