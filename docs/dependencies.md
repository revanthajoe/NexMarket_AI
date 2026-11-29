# Dependencies

## Backend (Python 3.11)

- `backend/requirements.txt` says what the app needs (with the few bounds that are load-bearing).
- `backend/constraints.txt` freezes the exact versions verified working together.
- `backend/requirements-dev.txt` adds test tooling.

```bash
pip install -r requirements-dev.txt -c constraints.txt
```

For a GPU machine install torch from the CUDA index first
(`pip install torch==2.1.2 torchvision==0.16.2 --index-url https://download.pytorch.org/whl/cu121`);
CI uses the CPU wheels. `constraints.txt` carries no `+cuXXX` tags so one file serves both.

### Why the ML stack is pinned so tightly

These versions break each other silently, and `pip check` does not catch it:

- `bitsandbytes < 0.49` — 0.49 needs `torch.library.impl_abstract` (torch ≥ 2.2); against torch 2.1.2 it fails at
  first quantised load with an unrelated-looking transformers import error.
- `numpy < 2` — torch 2.1.2 predates numpy 2. A numpy-2 chain installs "consistently" and then dies deep inside an
  SDXL scheduler load (`Numpy is not available`). `test_numpy_torch_abi_compatible` guards this.
- `transformers 4.49`, `diffusers 0.30.3`, `peft 0.13.2`, `accelerate`/`huggingface_hub` upper bounds — the verified
  LoRA / quantisation combination.

### Upgrading

1. Change `requirements.txt`, install into a clean venv, run `pytest -m "not heavy"` **and** `pytest -m heavy`
   (GPU) from `backend/`.
2. Regenerate `constraints.txt`: `pip freeze`, drop dev-only packages, strip `+cuXXX` local tags.
3. Dependabot opens weekly PRs for everything except the coupled ML packages, which are upgraded by hand
   (see `.github/dependabot.yml`).

## Frontend (Node 20)

`package-lock.json` is authoritative. Install with `npm ci --legacy-peer-deps` (the Dockerfile and CI do);
`npm install` can silently change the lock.
