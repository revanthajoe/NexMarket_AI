from __future__ import annotations

import secrets

from fastapi import Header, HTTPException, status

from app.core.config import settings


def _provided_key(api_key: str | None, authorization: str | None) -> str | None:
    if api_key:
        return api_key
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return None


def _dev_bypass_active(expected_key: str) -> bool:
    """True only when local development has explicitly opted out of API keys.

    Requires APP_ENV=development AND ALLOW_INSECURE_DEV_AUTH=true AND no key
    configured. A deployment that merely forgot its keys fails closed (401).
    """
    return (
        settings.APP_ENV == "development"
        and settings.ALLOW_INSECURE_DEV_AUTH
        and not expected_key
    )


async def require_n8n_access(
    x_n8n_api_key: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> None:
    """Authenticate privileged n8n calls without introducing a user model."""
    expected = settings.N8N_API_KEY
    supplied = _provided_key(x_n8n_api_key, authorization)
    if expected and supplied and secrets.compare_digest(supplied, expected):
        return
    if _dev_bypass_active(expected):
        return
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Valid n8n API credentials are required",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def require_app_api_key(
    x_app_api_key: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> None:
    """Authenticate frontend-facing calls to expensive/mutating routes.

    This is a shared perimeter secret, not per-user auth — there is no
    user/tenant model. It stops naive/automated abuse of a publicly
    reachable deployment, not a targeted attacker who inspects traffic,
    since the key also ships in the frontend's built JS bundle.
    """
    expected = settings.APP_API_KEY
    supplied = _provided_key(x_app_api_key, authorization)
    if expected and supplied and secrets.compare_digest(supplied, expected):
        return
    if _dev_bypass_active(expected):
        return
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Valid API credentials are required",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def require_app_or_n8n_access(
    x_app_api_key: str | None = Header(default=None),
    x_n8n_api_key: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> None:
    """Accept either the frontend (app) key or the n8n key.

    For read routes that both the dashboard and n8n workflows call.
    """
    bearer = _provided_key(None, authorization)
    candidates = (
        (settings.APP_API_KEY, x_app_api_key or bearer),
        (settings.N8N_API_KEY, x_n8n_api_key or bearer),
    )
    for expected, supplied in candidates:
        if expected and supplied and secrets.compare_digest(supplied, expected):
            return
    if _dev_bypass_active(settings.APP_API_KEY) and _dev_bypass_active(settings.N8N_API_KEY):
        return
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Valid API credentials are required",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def require_telegram_webhook_secret(
    x_telegram_secret_token: str | None = Header(
        default=None, alias="X-Telegram-Bot-Api-Secret-Token"
    ),
) -> None:
    """Authenticate Telegram webhook calls with the configured secret token.

    A configured secret must always match. With no secret configured, requests
    are accepted ONLY when APP_ENV=development AND ALLOW_INSECURE_WEBHOOKS=true
    (an explicit opt-in, separate from ALLOW_INSECURE_DEV_AUTH); anything else is
    rejected, so a deployment that forgot the secret fails closed.
    """
    expected = settings.TELEGRAM_WEBHOOK_SECRET
    if expected:
        if x_telegram_secret_token and secrets.compare_digest(x_telegram_secret_token, expected):
            return
    elif settings.APP_ENV == "development" and settings.ALLOW_INSECURE_WEBHOOKS:
        return
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Valid Telegram webhook credentials are required",
    )
