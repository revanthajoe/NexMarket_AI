# Model layer: registry vs governance tables

Two things describe "the models", and they answer different questions.

| | Runtime registry | Governance tables |
|---|---|---|
| Where | `backend/ai/model_registry.py` (`REGISTRY`) | `model_metadata`, `model_versions`, `training_datasets`, `training_runs`, `model_validations` |
| Question | *What do we load and how?* (HF id or local path, 4-bit, priority) | *What produced this output, and how was it trained?* (provenance, versions, validations) |
| Source of truth for | loading behaviour | the `model_version_id` stamped on posters, ad copy, sentiment, leads, forecasts |
| Changed by | editing code | `register_runtime_models` (startup / first use) and the training pipelines |

`ModelManager` and every service read **only** the registry; no service hard-codes a model id.
Outputs are tagged with a `model_version_id` from the governance tables.

## How they are kept in sync

`app/services/model_metadata.py::register_runtime_models` runs at API startup (and lazily from
`active_model_version_id`). For each registry key it:

1. finds or creates one `ModelMetadata` row, named via `_MODEL_NAMES` (one display name per key);
2. finds or creates one registry-managed `ModelVersion` (`"configured"` for Hugging Face models,
   `"artifact"` for `local://` files), `ACTIVE`;
3. **refreshes that version in place if the registry drifted**: a changed `model_id`/`model_type`/
   `use_4bit`, or a local artifact whose SHA-256 changed (e.g. the lead model was retrained).
   Before this check the row kept claiming the old model and hash. `status` is never touched.

Versions created by training (e.g. SDXL LoRA runs) are separate rows owned by the training
pipeline; registration does not modify or retire them.

## Rules when changing models

- New model: add a `REGISTRY` entry **and** a `_MODEL_NAMES` entry
  (`tests/test_model_registry_parity.py` fails otherwise).
- Swapping the model behind a key: edit the registry; the next startup refreshes the version row.
- Do not edit governance rows by hand to "fix" provenance; fix the registry or the training run.

## GPU admission

Heavy models (SDXL, Qwen-VL, Qwen LLM) go through `ai/gpu_guard.py`: at most
`AI_MAX_CONCURRENT_GPU_JOBS` run at once, and a request that waits longer than
`AI_GPU_QUEUE_TIMEOUT_SECONDS` gets HTTP 503 with `Retry-After` instead of hanging. `ModelManager`
still owns loading, swapping and per-model locking.

The resident SDXL identity includes the requested adapter and registered model version. A configuration change reloads SDXL, including switching back to the base model. Cancellation leaves blocking work attached to its model lease until the worker thread exits. A timed-out vision request may return an unscored result while its worker retains the GPU slot. Lead scoring, sentiment and forecasting use CPU models without evicting the resident GPU model.

Use a single API inference process per GPU. The RTX 3050 profile uses FP16 SDXL with CPU offload, 16 default preview steps and 4-bit Qwen. The poster editor can render from uploaded assets without a CUDA device. SDXL generation uses one reduced-size retry after a CUDA allocation failure and model cleanup.

## Docker poster lifecycle check

Build the backend image with the Compose GPU override and populate the host Hugging
Face cache with the registered Qwen, SDXL and Qwen-VL weights. Set
`$env:HF_CACHE_HOST` to that cache directory. With the default image tag, run
this PowerShell command from the project directory.

```powershell
docker run --rm --gpus all --network none `
  --mount "type=bind,source=$env:HF_CACHE_HOST,target=/root/.cache/huggingface,readonly" `
  -e HF_HUB_OFFLINE=1 -e PYTHONPATH=/app -e APP_ENV=development `
  -e APP_API_KEY=isolated-poster-validation -e USE_SQLITE_FALLBACK=true `
  -e SQLITE_DB_PATH=/tmp/poster-check.db -e POSTER_UPLOAD_DIR=/tmp/posters `
  -e IMAGE_PROVIDER=local -e SOCIAL_MODE=mock `
  -e WORKER_IN_PROCESS=false -e SCHEDULER_ENABLED=false `
  nexmarket-backend:local python benchmarks/poster_gpu_lifecycle.py
```

Each of two cycles generates copy and artwork, checks authenticated image access,
scores the image, revises the poster, waits for mock posting, and verifies that
the model manager has unloaded every service. The benchmark uses disposable SQLite
and reports per-stage runtime, peak Torch CUDA reservations and peak process RSS.
