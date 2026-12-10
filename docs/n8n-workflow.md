# n8n automation

n8n is the orchestrator only: every AI and posting decision stays in the FastAPI backend, and the workflows
call authenticated backend endpoints. Five workflows are provisioned automatically (imported, given their
credential and published) every time the n8n container starts.

| | Workflow | Triggers | What it does |
|---|---|---|---|
| **A** | `campaign_pipeline.json` | webhook `POST /webhook/nexmarket-campaign` | Dispatch the requested steps to FastAPI once and poll the accepted run ID until completion or failure. |
| **B** | `automatic_posting.json` | every minute; webhook `nexmarket-posting-run` | `POST /posting/scheduled/run` publishes posts whose time has come |
| **C** | `analytics_processing.json` | every 15 min; webhook `nexmarket-analytics-run` | for every `posted` campaign: sync platform metrics, then run `analytics, sentiment, lead_prediction, forecast, reward_sync` |
| **D** | `reporting.json` | daily 08:00 local time (`NEXMARKET_TIMEZONE`, default Asia/Kolkata; the digest date is in that zone too); webhook `nexmarket-report-run` | for every `posted` campaign: fetch `/analytics/{id}/report`, build a digest, send it to the notification webhook if one is configured |
| **E** | `error_handler.json` | n8n Error Trigger | A–D name it as their error workflow; formats the failure and sends it to the notification webhook if configured |

The backend and the worker already run a scheduler and a metrics loop. B and C drive the same idempotent
endpoints (the scheduler claims each due post atomically and metrics are upserted per post and UTC day), so
running both is harmless. Use either, or both.

## How it is wired

* **One credential.** `provision.mjs` creates a single *Header Auth* credential, `X-N8N-API-Key = N8N_API_KEY`.
  The webhook triggers (so only the backend or an operator holding the key can start a run) and every backend
  HTTP node use it. No workflow file contains the key.
* **No `$env` in workflows.** n8n 2.x blocks `$env` in expressions. The backend URL and the notification URL are
  substituted into the templates when they are imported (`__BACKEND_URL__`, `__NOTIFY_WEBHOOK_URL__`).
* **The webhook answers immediately** (202). The pipeline runs for minutes, and the backend's hand-off call gives
  up after 5 s; a webhook that answered only at the end made it time out and then start a *second*, local run.
  Outcomes now show as n8n executions: a stalled stage ends in a red "… Timed Out" / "… Failed" node, which also
  fires workflow E.
* **Hand-off.** `POST /api/v1/n8n/trigger/campaign` reserves a run ID and forwards the exact steps to n8n.
  If the hand-off fails, the local worker may start the same reservation. Only one dispatcher can claim it.
  Poll `GET /api/v1/n8n/status/{campaign_id}?run_id=…` to see the run state. Finished runs remain
  available by ID after a later run starts. An unknown or superseded unfinished run returns 409.
* Live automation matches a stored approval to the exact poster, caption, and platform.
  Use **Approve for automation** in the campaign Posting tab. Approval queues the selected creative if
  the campaign has a future schedule.
* Re-running analytics/learning steps never un-publishes a campaign (`posted` stays `posted`).

## Configuration

| Variable | Where | Purpose |
|---|---|---|
| `N8N_API_KEY` | backend **and** n8n | shared key; must be identical |
| `N8N_ENCRYPTION_KEY` | n8n | encrypts stored credentials; required and must never change |
| `NEXMARKET_BACKEND_URL` | n8n | default `http://backend:8000` |
| `NEXMARKET_NOTIFY_WEBHOOK_URL` | n8n | optional Slack/Discord/Teams-style incoming webhook for failures and the daily digest |
| `N8N_VERSION` | compose | pinned image tag (verified: `2.49.8`) |

## Provisioning (`n8n/provision/provision.mjs`)

`render` → `n8n import:credentials` → `n8n import:workflow` → `n8n publish:workflow` (each id) → `n8n start`.
`--activeState=fromJson` is not used: n8n only supports it in queue mode. `node provision.mjs --render-only DIR`
renders without n8n (used by the tests). After a first start, webhooks can take up to about a minute to become
reachable while n8n finishes activating the published workflows.

## Owner account

n8n ≥ 1.0 ignores `N8N_BASIC_AUTH_*`. The editor is protected only by the owner account created at first visit,
so the compose file publishes n8n on `127.0.0.1` only. Create the owner account immediately after the first start.

## Tests

* `backend/tests/test_n8n_workflows.py` (CI): valid graphs, credential use, no `$env`/keys, webhook auth, every
  URL maps to a real backend route, placeholders rendered, the key never printed.
* End to end (manual, needs Node 24): `npm i n8n@2.49.8`, run the backend, run `provision.mjs` with
  `N8N_BIN="node …/n8n/bin/n8n"`, then fire the webhooks with and without the key.
