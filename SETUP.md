# 🚀 NexMarket AI — Development Setup Guide

## Current Status

Local defaults are FastAPI at `http://127.0.0.1:8000` and the frontend at `http://localhost:3000`. Run `./scripts/setup-owner.ps1` from the repository root in PowerShell to set up owner login with a masked password prompt. The script writes ignored environment files and keeps the app key in sync. Use `-GeneratePassword` to store a generated password under your Windows account, and `-CopyGeneratedPassword` to retrieve it into the clipboard.

## What You Did ✨
1. ✅ Fixed `optimization_service` import issues
2. ✅ Fixed Pydantic v2 protected namespace warnings
3. ✅ Fixed structlog configuration  
4. ✅ Standardized the frontend/backend API URL to :8000
5. ✅ Added favicon.svg
6. ✅ Created .gitignore files for all folders

---

## Prerequisites for Full Operation

### 1. Database Setup (PostgreSQL)

The backend needs PostgreSQL 14+. Follow these steps:

#### On Windows:
```powershell
# Download PostgreSQL from https://www.postgresql.org/download/windows/
# During installation, set password for 'postgres' user

# Connect to PostgreSQL and create database:
psql -U postgres
```

```sql
CREATE USER nexmarket WITH PASSWORD 'nexmarket';
CREATE DATABASE nexmarket_db OWNER nexmarket;
GRANT ALL PRIVILEGES ON DATABASE nexmarket_db TO nexmarket;
```

#### Verify connection:
```bash
psql -U nexmarket -d nexmarket_db -h localhost
```

### 2. Run Database Migrations

```bash
cd backend
alembic upgrade head
```

### 3. Environment Variables

Backend `.env` (R:\Personal\Projects\DL\NexMarket\backend\.env):
```env
APP_ENV=development
DATABASE_URL=postgresql+asyncpg://nexmarket:nexmarket@localhost:5432/nexmarket_db
CORS_ORIGINS=http://localhost:3000
IMAGE_PROVIDER=mock
LLM_PROVIDER=openai
```

Frontend `.env.local` already created with:
```env
NEXT_PUBLIC_API_URL=/api/backend
BACKEND_API_URL=http://127.0.0.1:8000
```

For staging/production, set strong values for `SECRET_KEY`, `N8N_API_KEY`, and
`TELEGRAM_WEBHOOK_SECRET`. The backend rejects placeholder or missing values
outside development. Development may leave webhook keys empty; privileged
webhook requests are then intentionally available only on a local development
instance.

---

## Running the Full Stack

### Terminal 1 - Backend
```bash
cd backend
python -m uvicorn app.main:app --port 8000
```

### Terminal 2 - Frontend
```bash
cd frontend
npm run dev
```

### Access Points
- 🌐 **Frontend**: http://localhost:3000
- 📚 **API Docs**: http://localhost:8000/docs
- 💚 **API Health**: http://localhost:8000/health

---

## Troubleshooting

### "ERR_CONNECTION_REFUSED" when creating campaigns
**Solution**: Backend isn't running or database isn't connected
1. Ensure PostgreSQL is running
2. Run `alembic upgrade head` to create tables
3. Restart backend: `python -m uvicorn app.main:app --port 8000`

### "404 Not Found" on favicon
**Solution**: Already fixed! Frontend now has `/public/favicon.svg`
- Clear browser cache (Ctrl+Shift+Delete)
- Hard refresh (Ctrl+Shift+R)

### Hot reload not working
**Solution**: 
- Frontend: Changes auto-reload (Next.js dev mode)
- Backend: Restart server when code changes

### CORS errors
**Solution**: Ensure `CORS_ORIGINS=http://localhost:3000` in backend `.env`

---

## Key Files Changed
- [api.ts](frontend/src/lib/api.ts) — Standardized API URL to :8000
- [layout.tsx](frontend/src/app/layout.tsx) — Added favicon config
- [logging.py](backend/app/core/logging.py) — Fixed structlog factory
- [optimizer.py](backend/app/services/optimization/optimizer.py) — Exported `campaign_optimizer`
- [schemas.py](backend/app/schemas/schemas.py) — Fixed Pydantic warnings
- [.gitignore](.gitignore) — Project-wide git excludes
- [.gitignore](backend/.gitignore) — Backend-specific excludes
- [.gitignore](frontend/.gitignore) — Frontend-specific excludes

---

## Next Steps

1. **Set up PostgreSQL** (required for campaigns to persist)
2. **Configure API keys** (optional, for AI features):
   - OpenAI: `OPENAI_API_KEY=sk-...`
   - For mock mode: leave empty (already set)
3. **Test campaign creation**:
   - Navigate to http://localhost:3000
   - Click "New Campaign"
   - Fill in details and submit

---

## Development Tips

### API Testing
```bash
# Test backend health
curl http://localhost:8000/health

# Create campaign (requires DB)
curl -X POST http://localhost:8000/api/v1/campaigns/ \
  -H "Content-Type: application/json" \
  -d '{
    "name": "Test",
    "product_name": "Test Product",
    "description": "Test",
    "offer": "Test",
    "target_audience": "Everyone",
    "campaign_goal": "brand_awareness",
    "preferred_platform": "instagram"
  }'
```

### Debug Frontend
- Open DevTools: F12
- Check Console tab for errors
- Use React DevTools browser extension: https://reactjs.org/link/react-devtools

### Monitor Logs
```bash
# Backend logs show in terminal
# Frontend logs in browser console (F12)
```

---

## Port Reference
| Service | Port | URL |
|---------|------|-----|
| Frontend | 3000 | http://localhost:3000 |
| Backend API | 8000 | http://localhost:8000 |
| PostgreSQL | 5432 | localhost:5432 |
| n8n (optional) | 5678 | http://localhost:5678 |

---

**Last Updated**: 2026-07-23  
**Status**: ✅ Ready for development (pending DB setup)

---

## Deploying with Docker Compose

```bash
cd docker
cp ../backend/.env.example ../backend/.env   # then edit: APP_ENV=production, real keys
```

Required environment (shell or `docker/.env`; compose refuses to start without them):

| Variable | Purpose |
|---|---|
| `POSTGRES_PASSWORD` | Database password (the DB is not published on a host port) |
| `APP_API_KEY` | Shared key; must equal the backend `APP_API_KEY` (32+ chars in production) |
| `N8N_API_KEY` | Sent by n8n to the backend; must equal the backend `N8N_API_KEY` |
| `N8N_VERSION` | **Pinned** n8n image tag (verified: `2.49.8`) |
| `N8N_ENCRYPTION_KEY` | Encrypts n8n credentials; keep it stable, losing it makes stored credentials unreadable |
| `N8N_OWNER_EMAIL`, `N8N_OWNER_PASSWORD` | Optional: creates the n8n owner account on first start (otherwise n8n shows its setup page). Password: 8+ chars, an uppercase letter and a digit |
| `ADMIN_USERNAME`, `ADMIN_PASSWORD_HASH`, `SESSION_SECRET` | Owner login (`echo 'pw' \| node frontend/scripts/hash-password.mjs`) |

All variables are listed in `docker/.env.example`. Never commit `docker/.env` or `backend/.env`.

```bash
docker compose up -d --build                                              # production-style, CPU torch
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d --build   # NVIDIA GPU (CUDA torch)
docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build  # dev: reload, Postgres on 127.0.0.1
```

Services: `postgres`, `migrate` (one-shot `alembic upgrade head`), `backend` (API), `worker` (scheduler, metrics
sync, Telegram polling; run exactly one), `n8n` (provisions the owner account, credential and workflows on start,
idempotently), `frontend`. The API runs with `WORKER_IN_PROCESS=false`; without Docker, run
`python -m app.worker` in a second terminal (or leave `WORKER_IN_PROCESS=true` for one-process dev).

The default image uses CPU torch. For the real models set the GPU override and `HF_CACHE_HOST` (host Hugging Face
cache, mounted read-only so nothing is downloaded again). The trained lead/forecast artifacts are git-ignored; mount
them through the `ml_data` volume or `backend/ml`, otherwise those endpoints answer with an honest
"insufficient data" error rather than a fabricated result.

### Schema management
Alembic is the only schema authority. On SQLite the API runs the migrations at startup; on PostgreSQL run
`alembic upgrade head` from `backend/`. A legacy SQLite file created before this change is stamped if its
schema matches the models, otherwise startup stops with instructions (delete the file to recreate it).

### Brand kit storage

Before recreating an existing Compose API container, copy its `/app/assets/brand_kits` directory to protected storage. The current Compose configuration shares a persistent `brand_kits` volume between the API and worker. Copy the saved directory contents into the new container's `/app/assets/brand_kits` and verify a logo and contact settings before removing the old backup.

### Login

The browser talks only to the frontend (`/api/backend/*` proxy). The proxy requires the owner session and adds
`APP_API_KEY` server-side, so the key is not in the JS bundle. For local development without a login set
`ALLOW_INSECURE_DEV_AUTH=true` in `frontend/.env` (and in `backend/.env` for keyless backend calls).

- **Lockout:** 8 failed attempts lock the account for 5 minutes (60 failures lock everything). The counters live in
  the backend database, so they are shared by every frontend instance and survive restarts; if the backend is down,
  sign-in returns 503 rather than skipping the lockout. Someone who keeps failing the owner's login can lock the
  owner out for 5-minute stretches; that is the deliberate cost of an account-based lock.
- **Client address:** `X-Forwarded-For` is ignored unless `TRUSTED_PROXY_COUNT` says how many reverse proxies sit
  in front of the app; only the address those proxies appended is used.
- **Sessions are stateless.** Signing out clears the cookie; a copied cookie stays valid until it expires
  (`SESSION_TTL_SECONDS`, default 7 days). To invalidate every session at once, change `SESSION_SECRET`. Server-side
  revocation was considered and not added: it needs a store lookup on every request for a single-owner app.
- **Secure cookie:** on in production. `http://localhost` works in Chrome/Firefox, not Safari; a plain-HTTP LAN
  address does not accept Secure cookies. Terminate TLS in front, or set `SESSION_COOKIE_SECURE=false` knowingly.

- **Secret rotation:** `SESSION_SECRET` rotation signs everyone out (acceptable here). `APP_API_KEY` and `N8N_API_KEY`
  are shared secrets: rotate them in `backend/.env` and `docker/.env` together and restart. The n8n webhooks are
  protected by the `N8N_API_KEY` header credential; anyone holding that key can trigger the pipeline jobs.
- **Known limits (accepted, not hidden):** no per-session revocation; lockout is per account and per client address
  (so it depends on a correct `TRUSTED_PROXY_COUNT`); a single owner account; HTTP behind a proxy needs the proxy to
  terminate TLS for Secure cookies.

### Telegram
Only one process may poll Telegram. The loop takes a database lease (`telegram-poller`), so the API's in-process
loop and `python -m app.worker` can both be started safely: only the lease holder polls, the other waits and takes
over within `TELEGRAM_LEASE_TTL_SECONDS` if the owner dies. The webhook always requires `TELEGRAM_WEBHOOK_SECRET`
when it is set; with no secret it is rejected unless `APP_ENV=development` and `ALLOW_INSECURE_WEBHOOKS=true`.

### Publishing guarantees
Not exactly-once: see [docs/posting-delivery.md](docs/posting-delivery.md).

### Tests
`pytest -m "not heavy"` works from the repo root or `backend/`. GPU tests: `pytest -m heavy` (alone, 6 GB GPU).
More: [docs/dependencies.md](docs/dependencies.md), [docs/model-layer.md](docs/model-layer.md).
