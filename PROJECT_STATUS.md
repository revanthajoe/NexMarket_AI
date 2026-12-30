# NexMarket AI — Project Status

## 9 Dec 2026 release follow-up

Campaign editing, scheduling, creative approval, run history, and measurement changes are described in
[the current project report](report.md). SQLite and PostgreSQL migrations are tested on disposable
databases. The production database needs migration `k7e9a1b3c5d7` before the updated API starts.
Live delivery remains a separate release check on designated accounts.

Status key: PASS / FAIL / BLOCKED / NOT TESTED. Nothing here is committed or pushed.

## Deployment (Docker Compose, project `nexmarket-verify`)
| Item | Status | Evidence |
|---|---|---|
| Docker Desktop 29.9.3 / Compose v5.7.0 | PASS | engine answers; NVIDIA runtime present |
| Build all images (CPU torch) | PASS | postgres, migrate, backend, worker, n8n 2.49.8, frontend built; all healthy |
| CUDA image build + GPU passthrough | PASS | `torch 2.1.2+cu121`, `cuda.is_available()=True`, RTX 3050 6 GB inside container |
| Models generating inside the Compose stack (SDXL/Qwen/Qwen-VL) | NOT TESTED | real-model E2E was run on the host (Edge) and passed; not repeated in-container (7.6 GB Docker VM is tight, 15 GB HF cache mount needed) |
| n8n: owner auth, credential import, public webhook vs protected editor, stable encryption key, repeat provisioning (5 workflows, no duplicates) | PASS | verified live, incl. down/up |
| Postgres persistence across restart and down/up | PASS | campaigns/posts retained, alembic at head |
| Worker restart recovers stuck posts; one poll-lease owner | PASS (lease tested in DB/unit tests; live Telegram polling NOT TESTED, no token) | |
| Scheduled post exactly once, digest, failure notice | PASS | mock mode, local notification sink |

## PostgreSQL migration (disposable container only)
PASS: fresh upgrade, upgrade from previous revision with data preserved, downgrade/re-upgrade, lease and auth-attempt tables, ORM parity, app on PG. Found and fixed: metrics sync raised 500 on PG (`date = varchar`); regression test is PG-gated.

## CI reproducibility
- Clean venv (fresh copy of the sources, CPU torch 2.1.2, `requirements-dev.txt -c constraints.txt`, Python 3.11): **353 passed, 13 skipped, 0 failed**; no yanked-package warning, `av 18.1.1` installed. The 13 skips are 11 artifact tests (reason lists the missing files) and 2 PostgreSQL-gated tests (no `TEST_POSTGRES_ADMIN_URL` locally).
- With the artifacts present, `pytest -m requires_artifacts`: 11 passed, 0 skipped.
- The `.gitignore` tests now run `git check-ignore` inside a temporary git repo seeded with the real `.gitignore` files (assertions unchanged).
- Artifact-dependent tests carry `@pytest.mark.requires_artifacts`; unit coverage with deterministic fixture models is in `tests/test_ml_fixture_models.py`.
- `test_n8n_workflows` route check now reads OpenAPI paths (pinned FastAPI 0.141 nests included routers). Yanked `av==18.1.0` bumped to `18.1.1`.
- GitHub Actions: **PASS**. Run `46242332590` on branch `ci-validation` (commit `5827d4b`): backend job PASS (CPU torch, PostgreSQL service), frontend job PASS. https://github.com/revanthajoe/NexMarket_AI/actions/runs/46242332590. The temporary `ci-validation` push trigger has been removed again. Heavy GPU tests stay under `-m heavy`.

## Reliability fixes
- Qwen-VL: output validated, one bounded sampled retry, otherwise explicit "unscored" (never approved). PASS (unit tests).
- Frontend 409 acknowledgement dialog for unconfirmed posts. PASS (vitest).
- Session/security limits documented in SETUP.md (stateless 7-day session, secret rotation, lockout, trusted proxy, n8n key, Secure cookie).

## Test totals (this machine, artifacts present)
Backend `pytest -m "not heavy"`: 364 passed, 2 skipped (PG-gated without `TEST_POSTGRES_ADMIN_URL`). Frontend vitest: 57 passed; `tsc --noEmit` clean. `next build`: PASS.

## Remaining risks
- In-container GPU model inference not yet verified (see the Docker GPU section when completed).
- Sessions cannot be revoked individually; single owner account.
- Real social platforms and live Telegram were never exercised (mock mode only, by design).
- Lead/forecast artifacts are git-ignored; deployments must supply them or those features report insufficient data.

## Next action
Finish the Docker GPU inference validation, then decide on merging `ci-validation` to main.
