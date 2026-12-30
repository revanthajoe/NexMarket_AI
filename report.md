# NexMarket AI — Project Report

## Private poster media and Docker GPU retest

Drafts and revisions are served through the owner-session proxy. The API and
the optional tunnel require a short-lived, file-specific delivery grant on
public media URLs. Live provider delivery still needs connected-account testing.

Two Docker cycles completed on the RTX 3050 6 GB with 16 GB host RAM. Both
generated Qwen copy and SDXL artwork, checked authenticated media access,
scored with Qwen-VL, revised the poster and completed a mock Telegram post.
Each model unloaded before the next one loaded, and both cycles ended with
zero loaded services. SDXL took 105.7 and 102.7 seconds for 600 × 600 output.
The sampled GPU peak was 5,808 MiB. Peak Python RSS was 7,219 MiB, and
available host memory fell to 460 MiB. This was a single-process run with
disposable SQLite on the existing CUDA image using mounted source and
cached models. A clean CUDA build stalled downloading the Torch wheel.

## 30 December 2026 stabilization

The product direction is poster-first. Campaigns supply the brief and brand assets. The poster studio is responsible for editable copy, protected product framing, export, and review. Publishing and analytics follow creative approval.

- Existing PostgreSQL data was backed up, restored to a disposable database, and migrated to `k7e9a1b3c5d7`. API and worker startup now verify the revision, and Compose checks API database readiness.
- Owner setup provisions local credentials without exposing them to the browser. The Next.js 16.5.3 backend route checks the session before using the API key. The browser regression covers login, multipart brand upload, campaign editing, mock delivery, and logout. The production npm audit reported zero findings.
- Brand assets now have atomic current-slot updates and a persistent Compose volume. The CPU poster path uses uploaded photos, screenshots, and cutouts without diffusion. Formats and copy revisions reuse the saved visual. The review status distinguishes text-only drafts and generated artwork that needs human review.
- A disposable Docker API retained a replaced logo, product photo and contact settings after recreation. A live n8n 2.49.8 test rejected an unauthenticated webhook and handed off one mock delivery. The standard ad-copy API regression uses fixture copy, while real Qwen inference is an explicit GPU check.
- A cancelled inference request keeps its model lease until its worker exits. SDXL reloads when the LoRA or model version changes. The first and second 600 × 600 exports took 38.3 and 23.4 seconds in the measured 16-step RTX 3050 run. Qwen and Qwen-VL used 4-bit loading. Sampled dedicated VRAM peaked at 5,870 MiB, process RSS at 8,464 MiB, and available host RAM dropped to 203 MiB while other checks were running. Those figures are a hardware smoke test. Use asset-based rendering when desktop memory is constrained, and keep model prewarming disabled on 16 GB systems.

Generated artwork still varies by seed and category. The two lamp samples kept the artwork separate from the copy, but depicted different lamps. Product-specific publication requires an approved photo or screenshot and human review of the offer and localized copy. Live social delivery, longer load tests, and model accuracy on representative outcome data remain open. The optimizer, lead scores, and forecasts remain secondary to a reliable creative workflow.

## Implementation follow-up (9 Dec 2026)

- Publishing binds the poster and platform caption to the post. Live automation requires an
  approval for that exact pair. Campaign scheduling and editing are available in the workspace.
- n8n dispatches the requested steps once. Completed or failed executions stay queryable by run ID
  while later runs proceed. All five workflows were exercised on disposable Compose with mock
  delivery and a local notification sink.
- Analytics ingest deduplicates stable event references, provider metrics are stored per post and
  UTC day, and the bandit consumes a reward event once. Forecasting requires 14 distinct complete
  days. The optional owned redirect reports tracked clicks separately from native platform metrics.
- The local data check found one labeled conversion and no campaigns with 14 complete days.
  Lead and forecast scores remain indicative. The model validation gates are in
  [Model validation](docs/model-validation.md).

### Verification run (9 Dec 2026)

- Backend: `pytest -m "not heavy"` — **570 passed, 2 skipped, 1 deselected**. The run was repeated
  after the local poster benchmark released the GPU; an earlier concurrent run correctly reported
  GPU-memory failures for the model-backed sentiment and forecast cases.
- Frontend: TypeScript check, **98 Vitest tests**, production build, and browser campaign E2E all
  passed. The browser flow created and edited a campaign and published in mock mode.
- PostgreSQL: **150 integration tests passed**. Disposable Docker Compose exercised all five n8n
  workflows, including run history, error handling, analytics, reporting, and mock posting.
- Local SDXL/Qwen poster runs passed for English (75, 533 s), Tamil (65, 695 s), and Telugu (75,
  488 s), at roughly 5.9 GiB peak GPU memory. Qwen-VL scores are model self-scores, not human
  quality judgments. The Telugu and Tamil copy still needs fluent review. The final Tamil spacing
  adjustment has a raster-level regression test but has not had another full model-backed run.

### Remaining gaps

- The inspected local database has one labeled lead outcome and no campaign with 14 complete
  actual days. Lead scoring and forecasts remain indicative until representative data is collected
  and models are validated on a held-out set.
- Hindi has not had a fresh model-backed poster run. Tamil/Telugu require fluent copy review;
  generated language fluency and factual accuracy are not established by passing tests.
- Real Instagram/Facebook/WhatsApp integrations were not exercised. Publishing verification used
  mock mode; connected-account credentials and provider-side behavior remain unverified.
- Poster generation is slow on the RTX 3050: about 8–12 minutes per run, with roughly 6 GiB peak
  VRAM. Production latency and memory behavior need a larger-device or deployment benchmark.
- The GPU Docker image and model generation inside the container have not been rebuilt/retested
  after these changes. The verified Compose runs exercised n8n integration and mock delivery.

The sections below retain the 29–30 Nov review as historical context; where they conflict with
this 9 Dec verification, use this update.

Date: 30 Nov 2026 · Branch: `ui-identity` · Nothing in this report is committed or pushed (about 96 changed/new files in the working tree).

Written for: the project owner, to assess what the project does, what was fixed, and what is still open.

---

## 1. What the project is

NexMarket AI is a marketing-automation platform. A user describes a product and a campaign. The system then generates ad copy, posters and brochures with local AI models. It posts to social platforms, measures engagement, scores leads, forecasts engagement and recommends where to spend budget.

| Layer | Technology |
|---|---|
| Backend | FastAPI, async SQLAlchemy, Alembic; PostgreSQL (dev DB with real user data), SQLite for tests |
| Frontend | Next.js (App Router), TypeScript, vitest |
| Automation | n8n workflows (provisioned by script): publish pipeline, daily report, digest |
| Deployment | Docker Compose, with CPU and GPU overrides |
| Test hardware | RTX 3050 6 GB, so models run 4-bit or with CPU offload |

### AI models

| Model | Job |
|---|---|
| SDXL base 1.0 (fp16, CPU offload) | Poster background visuals |
| Qwen2.5-3B-Instruct (4-bit) | Ad copy, poster copy, design spec |
| Qwen2.5-VL-3B (4-bit) | Poster scoring 0–100 |
| XLM-RoBERTa twitter sentiment (multilingual, 3-class) | Comment sentiment |
| XGBoost | Lead hot/warm/cold scoring |
| PyTorch LSTM | 7-day engagement forecast |
| Thompson-sampling bandit (Beta posteriors, no ML model) | Platform and budget advice |

### How it works end to end

1. The user creates a campaign (product, goal, audience, budget, language).
2. Ad copy is generated per platform. The user picks a version.
3. A poster is generated in a loop. Qwen writes the copy and design spec, SDXL paints the background, and the text is composed on top with HarfBuzz shaping and vendored Noto fonts. Qwen-VL scores the result, and a retry runs only if it helps.
4. A post is published now or scheduled. Live-post guards apply, and the n8n pipeline can do the same unattended.
5. Engagement is synced into analytics. This feeds the optimizer, the lead model and the forecast.
6. Comments are scored for sentiment.

---

## 2. Status at a glance

| Area | Status |
|---|---|
| Poster relevance (OS and software products) | Fixed, verified live |
| Poster languages | Fixed for English, Hindi and Tamil layout and fonts. Tamil copy quality is poor. Hindi is not re-verified live |
| Telegram post content | Fixed, verified live (real posts) |
| Dates and times | Fixed in all four areas, tested |
| Strategy optimizer | Rewritten (bandit-v2), honest "exploring" state |
| Sentiment | Replaced with a multilingual 3-class model, 10/10 on a labelled set |
| Lead scoring (XGBoost) | Not trustworthy. Labelled "indicative only", outcome capture added |
| Forecast (LSTM) | Not trustworthy. Refuses without 14 real days |
| KPI card links | Fixed |
| Social-media security | Added (cap, interval, sanitising, allow-list, confirmation) |
| Engagement data loop | **Open**: Telegram gives no views or clicks |
| n8n pipeline, GPU Docker image | Not re-run after these changes |

---

## 3. What was fixed

### 3.1 Poster generation produced the wrong visual
- **Symptom:** the Nizho OS "Introducing a product" campaign showed folders and stationery.
- **Cause:** the SDXL prompt template ignored the art director's scene and hard-coded "no screens", and the negative prompt banned "screen". Software products were forbidden their natural subject.
- **Fix:** the template now uses the concept, subjects, environment and lighting. Digital products (software, OS, app, SaaS) get laptops, phones or monitors with an abstract interface. Folders and stationery are negated for them only. The fallback spec derives a category from keywords.
- **Result (live):** the OS poster shows devices with an OS UI and scored 75.
- **Caveat:** SDXL cannot write, so any text drawn on screens is gibberish.

### 3.2 Non-English posters
- **Cause:** the local-language headline, subheadline and offer were generated and then discarded. Only the call to action was translated.
- **Fix:** local copy is passed into the poster spec and the brand name is kept verbatim.
- **Fonts:** Hindi showed tofu boxes, so Noto Devanagari and Telugu fonts are vendored and routed by script.
- **Scrim:** a hard edge on the text scrim was replaced by a separate RGBA layer composited with alpha.
- **Speed:** retries wasted time. The loop now breaks when the evaluator falls back, and stops early when a retry does not improve the score.

### 3.3 Telegram posted "Nizho OS - PROMOTION"
- **Cause:** with no `ad_copy_id`, the caption fell back to the product name and offer.
- **Fix:** `compose_post_caption` builds headline, body, call to action and hashtags within per-platform limits. `resolve_post_text` uses the chosen ad copy, then the latest real ad copy for the campaign, then a fallback.
- **Result (live):** message 50 had the photo plus the full caption. Message 52 was a scheduled post that went out on time.

### 3.4 Wrong dates and times (all four areas)
- **Greeting:** it was a literal "Good morning". It now follows the local hour.
- **Backend:** incoming datetimes are normalised to naive UTC. Aware values are converted, and naive values are treated as UTC. An aware `scheduled_at` used to raise an error, and a naive local value ran 5.5 hours late.
- **Frontend:** a schedule date-time picker was added, with local time converted to UTC. All API times are shown through `parseApiDate` in the browser's zone.
- **Human-facing text:** the n8n daily report and digest use a `__TIMEZONE__` placeholder that the provisioner fills from `NEXMARKET_TIMEZONE` or `GENERIC_TIMEZONE` (default Asia/Kolkata). *Correction (1 Dec 2026): an earlier version of this line said an `APP_TIMEZONE` backend setting was used. No such setting exists in the code, so the backend itself has no timezone setting; only the n8n workflows do.*

### 3.5 Strategy optimizer was meaningless
- **Old behaviour:**
  - The Beta(2,2) prior meant a 50 % CTR, so every platform scored about 50.
  - Rewards were one Bernoulli trial per analytics event.
  - Context was the raw free-text audience, so nothing ever pooled.
  - Unconnected platforms were recommended.
  - The reasoning falsely claimed "prior campaign data".
- **New behaviour (bandit-v2):**
  - Weak prior Beta(1, 49), about 2 % CTR.
  - Binomial updates from clicks and impressions.
  - Learning is pooled per campaign goal.
  - Only connected platforms are considered.
  - Budget follows win probability. While exploring, every platform keeps a 10 % floor.
  - Below 1000 impressions the status is `exploring`, with honest reasoning and the real evidence counts.
  - Single-platform campaigns get a dedicated message instead of a contradictory ranking.

### 3.6 Sentiment
- **Old model:** DistilBERT SST-2 was English only, binary, and trained on movie reviews.
- **New model:** `cardiffnlp/twitter-xlm-roberta-base-sentiment`. It is multilingual and 3-class, with neutral as a real label.
- **Result (live):** 10/10 on a labelled English/Hindi/Tamil set, about 0.1 s per text.

### 3.7 Lead model and forecast honesty
- The UI and API now label the XGBoost and LSTM outputs as indicative, not validated on real data.
- Lead outcome capture was added: `POST /leads/{id}/outcome`, "Did this lead convert?" on the Leads page, and `GET /leads/training-records`. It adds columns `converted` and `outcome_recorded_at` via migration `i5c7e9a1b3d5`.

### 3.8 KPI cards
Each stat card is now a link: campaigns go to `/campaign`, posts to `/posting`, engagement to `/analytics`, and leads to `/leads`.

### 3.9 Social-media security
- Daily cap (`LIVE_POST_DAILY_CAP`) and minimum interval between live posts (`LIVE_POST_MIN_INTERVAL_SECONDS`).
- Caption sanitising: control characters, length, and a link allow-list (`POST_LINK_ALLOWLIST`).
- UI confirmation dialog for live posts.
- A new `safety.py` module with tests.

### 3.10 Other UI fixes
- The posting tab defaulted to an unconnected platform. It now preselects from platform health.
- The ad copy selector was added to the posting flow.

---

## 4. Live validation results (29–30 Nov 2026)

Run on the real dev stack: real models, PostgreSQL dev database, live Telegram.

| Model | Live result | Ready for real decisions? |
|---|---|---|
| SDXL | On-topic after the fix, about 90–100 s per image | Backgrounds only |
| Qwen2.5-3B | English copy good (26 s). Tamil and Hindi copy looks grammatical but is often meaningless (Tamil headline ≈ "join meet terminal") | English yes, Indic languages **no** |
| Qwen2.5-VL-3B | Scores cluster at 65–75. The same Tamil poster scored 65 three times | Coarse gate only |
| Sentiment | 10/10, about 0.1 s per text | Yes, validate on your own comments |
| XGBoost lead model | An ordinary lead (8 clicks, 40 views, 0 purchases) scored 97 "hot". About 90 % of importance sits on `prior_purchases` | **No** |
| LSTM | Correctly refuses without 14 real observations. Trained on synthetic data | **No** |
| Bandit | Honest "exploring" state at 0 data | Yes once data exists |

Full detail is in [docs/model-validation.md](docs/model-validation.md).

### Test totals
- **Backend:** 406 passed, 2 skipped (PostgreSQL-gated). This run was before the last font, scrim and fallback changes. The targeted tests for those changes pass, but the full suite has not been re-run since.
- **Frontend:** 64 vitest passed, `tsc` clean, `next build` OK.
- New tests: `test_post_caption`, `test_poster_scene_and_language`, `test_timezones`, `test_bandit_v2`, `test_lead_outcomes`, `test_live_publish_safety`, `test_indic_fonts`, plus updates to existing tests.

---

## 5. What still needs fixing (priority order)

1. **No engagement data reaches the learning loop.**
   - The Telegram Bot API exposes no views or clicks for bot posts, so `metrics sync` returns 0.
   - Consequence: the analytics, bandit, LSTM and lead model cannot learn.
   - Fix: add owned click tracking, a short link `/r/{post_id}` that counts the click and redirects. This works on every platform.
2. **Indic-language copy quality.**
   - Qwen2.5-3B is too weak for Tamil and Hindi.
   - Options: Qwen3-4B-Instruct (already in the local cache, about 2.8 GB in 4-bit), or translate the English copy with IndicTrans2 or NLLB-200-distilled-600M. Keep the brand-name protection.
   - Switching needs your approval.
3. **Lead model is not trustworthy.**
   - Retrain once about 500 outcomes are labelled, with a held-out test set and calibration.
4. **Forecast.** Keep the LSTM out of decisions until there are months of real daily engagement. A seasonal baseline will likely beat it at first.
5. **Poster scoring.** Give the evaluator the poster language and a rubric that does not penalise correct local-script copy, or score Indic posters on the visual only.
6. **SDXL.** Train a poster LoRA on approved posters (pipeline exists in `sdxl_lora.py`). Keep abstract UIs for software products.
7. **Not verified after the latest changes:**
   - The Hindi poster live.
   - The full n8n pipeline live.
   - The Docker GPU image (not rebuilt) and in-container model generation.
   - The full backend suite (stale since the last changes).
8. **Architecture limits (from PROJECT_STATUS.md).**
   - Sessions are stateless and cannot be revoked individually.
   - There is a single owner account.
   - Lead and forecast artifacts are git-ignored, so deployments must supply them.
   - Real Instagram, Facebook and WhatsApp posting was never exercised. Only mock mode and Telegram have been.
   - GitHub Actions on `ci-validation` has no recorded result.

---

## 6. Risks and housekeeping

- **Uncommitted work:** about 96 files are modified or new on `ui-identity`. There is no commit and no backup branch, so commit soon, with your approval.
- **Dev database:** migrated to `i5c7e9a1b3d5`. It holds two `[TEST]` campaigns that you can delete. No real data was changed.
- **Dev auth:** the running backend uses a process-level `ALLOW_INSECURE_DEV_AUTH=true` because `.env` has no `APP_API_KEY`. Do not carry that into production.
- **Live posts:** the test messages 50 and 52 are in the Telegram chat. Real social accounts were not posted to.
- **Tamil and Hindi posters:** do not publish them without human review.
- **Services running:** backend on :8000 and frontend dev server on :3000. The GPU is idle.

---

## 7. Suggested next steps

1. Re-run `python -m pytest -m "not heavy"` for a clean backend result.
2. Approve the Qwen3-4B (or translator) switch for Indic copy.
3. Build the `/r/{post_id}` click-tracking redirect.
4. Run the Hindi live test and the n8n live test.
5. Commit the work in logical commits, then rebuild the GPU image.
6. Start collecting lead outcomes and real engagement so the models can be retrained.

---

## 8. Key files

- Posting: `backend/app/services/posting/posting_service.py`, `safety.py`, `endpoints/posting.py`
- Posters: `services/ai/poster_generator.py`, `sdxl_prompt_template.md`, `brochure_composer.py`, `poster_composer.py`, `text_shaper.py`, `backend/assets/fonts/`
- Time handling: `utils/timeutil.py`, `schemas.py` (`UtcDateTime`), `frontend/src/lib/datetime.ts`
- Optimizer: `ai/optimization/bandit_service.py`, `services/optimization/optimizer.py`
- Sentiment: `ai/model_registry.py`, `ai/sentiment/distilbert_service.py`
- Leads: `endpoints/leads.py`, `models.py`, migration `i5c7e9a1b3d5_lead_outcomes.py`
- Frontend: `DashboardStats.tsx`, `CampaignTabs.tsx`, `leads/page.tsx`, `OptimizationResultView.tsx`
- Docs: `docs/model-validation.md`, `docs/n8n-workflow.md`, `PROJECT_STATUS.md`
