"""Meta (Instagram / Facebook) helpers: Graph base URL, public media URLs, pre-flight checks, account status.

Everything here is read-only or pure. No function returns or logs an access token.
"""
from __future__ import annotations

import ipaddress
import re
import time
from pathlib import Path
from typing import Optional
from urllib.parse import urlencode, urlparse, urlsplit, urlunsplit

from app.core.config import settings
from app.core.logging import get_logger
from app.core.poster_media import GRANT_LIFETIME, media_signature, poster_file

logger = get_logger(__name__)

GRAPH_HOST = "https://graph.facebook.com"

# Platforms whose servers download the image from a URL we give them.
PUBLIC_URL_PLATFORMS = frozenset({"instagram", "facebook", "whatsapp"})

# Instagram feed images: caption and hashtag limits from Meta's publishing guide. The accepted aspect-ratio
# range is taken from third-party guides (4:5 to 1.91:1) because Meta's own page was not found, so it is
# confirmed against the real API in the live test and these constants are the one place to change it.
INSTAGRAM_MAX_CAPTION = 2200
INSTAGRAM_MAX_HASHTAGS = 30
INSTAGRAM_MIN_ASPECT = 0.8      # 4:5 portrait
INSTAGRAM_MAX_ASPECT = 1.91     # 1.91:1 landscape
INSTAGRAM_MIN_WIDTH = 320

_HASHTAG = re.compile(r"(?<!\w)#\w+", re.UNICODE)


def graph_base() -> str:
    """Graph API base URL for the configured version, e.g. https://graph.facebook.com/v26.0."""
    version = (settings.META_GRAPH_VERSION or "").strip().strip("/") or "v26.0"
    if not version.startswith("v"):
        version = f"v{version}"
    return f"{GRAPH_HOST}/{version}"


# ── public media URL ──────────────────────────────────────────────────────────

def _is_private_host(host: str) -> bool:
    host = (host or "").strip("[]").lower()
    if not host or host in {"localhost"} or host.endswith((".local", ".localhost", ".internal", ".lan")):
        return True
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False          # a normal DNS name
    return addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_unspecified or addr.is_reserved


def public_image_url(image_url: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """Return `(url, error)` for a platform that must fetch the image itself.

    The poster's stored URL is `<STATIC_BASE_URL>/posters/<file>`, normally http://localhost:8000/..., which
    Instagram, Facebook and WhatsApp cannot reach. The same file is re-addressed under
    PUBLIC_MEDIA_BASE_URL (a tunnel or real hosting). If the result is still not publicly reachable the
    caller must not send anything.
    """
    if not image_url:
        return None, None
    parsed = urlparse(image_url)
    filename = Path(parsed.path).name
    local_base = urlparse(settings.STATIC_BASE_URL)
    local_paths = {f"{local_base.path.rstrip('/')}/posters/{filename}", f"/static/posters/{filename}"}
    managed = parsed.path in local_paths and (
        not parsed.netloc or parsed.netloc == local_base.netloc or poster_file(settings.POSTER_UPLOAD_DIR, filename) is not None
    )
    public_base = (settings.PUBLIC_MEDIA_BASE_URL or "").strip().rstrip("/")
    if public_base and not managed:
        return None, "The poster does not belong to the configured media origin. Nothing was sent."
    delivery_base = public_base or settings.STATIC_BASE_URL.rstrip("/")
    candidate = f"{delivery_base}/posters/{filename}" if managed else image_url
    host = urlparse(candidate).hostname or ""
    if _is_private_host(host):
        return None, (
            "The poster image is not publicly reachable (host "
            f"'{host or 'unknown'}'), and Instagram/Facebook download images themselves. "
            "Set PUBLIC_MEDIA_BASE_URL to a public URL or tunnel that serves /posters/. Nothing was sent."
        )
    if urlparse(candidate).scheme != "https":
        return None, "The public image URL must use https. Nothing was sent."
    if not managed:
        return candidate, None
    if not settings.APP_API_KEY:
        return None, "Poster delivery requires a configured APP_API_KEY. Nothing was sent."
    expires = int(time.time()) + GRANT_LIFETIME
    query = urlencode({"expires": expires, "signature": media_signature(settings.APP_API_KEY, filename, expires)})
    target = urlsplit(candidate)
    return urlunsplit(target._replace(query=query, fragment="")), None


def _local_poster_path(image_url: Optional[str]) -> Optional[Path]:
    """The poster file on this server for a stored image URL, if it exists."""
    if not image_url:
        return None
    name = Path(urlparse(image_url).path).name
    if not name:
        return None
    path = Path(settings.POSTER_UPLOAD_DIR) / name
    return path if path.is_file() else None


# ── pre-flight checks ─────────────────────────────────────────────────────────

def preflight_error(platform: str, text: Optional[str], image_url: Optional[str]) -> Optional[str]:
    """A reason this post would be rejected by the platform, found before anything is sent."""
    if platform != "instagram":
        return None
    caption = text or ""
    if not image_url:
        return "Instagram requires an image. Nothing was sent."
    if len(caption) > INSTAGRAM_MAX_CAPTION:
        return (f"Instagram captions are limited to {INSTAGRAM_MAX_CAPTION} characters "
                f"(this one has {len(caption)}). Nothing was sent.")
    tags = len(_HASHTAG.findall(caption))
    if tags > INSTAGRAM_MAX_HASHTAGS:
        return (f"Instagram allows at most {INSTAGRAM_MAX_HASHTAGS} hashtags (this caption has {tags}). "
                "Nothing was sent.")
    path = _local_poster_path(image_url)
    if path is None:
        logger.info("instagram_preflight_image_not_local url_host=%s", urlparse(image_url).hostname)
        return None           # cannot measure a remote file here; Meta will validate it
    try:
        from PIL import Image

        with Image.open(path) as im:
            width, height = im.size
    except Exception as exc:  # unreadable file: let Meta report it rather than guess
        logger.warning("instagram_preflight_unreadable_image error=%s", type(exc).__name__)
        return None
    if width < INSTAGRAM_MIN_WIDTH:
        return f"The image is {width}px wide; Instagram needs at least {INSTAGRAM_MIN_WIDTH}px. Nothing was sent."
    ratio = width / height if height else 0
    if not (INSTAGRAM_MIN_ASPECT <= ratio <= INSTAGRAM_MAX_ASPECT):
        return (f"The image is {width}x{height} (ratio {ratio:.2f}); Instagram feed posts need a ratio between "
                f"{INSTAGRAM_MIN_ASPECT} (4:5) and {INSTAGRAM_MAX_ASPECT} (1.91:1). Generate the poster for a "
                "square, portrait or 1.91:1 format. Nothing was sent.")
    return None


# ── connected-account status ──────────────────────────────────────────────────

_STATUS_TTL_SECONDS = 300
_status_cache: dict[str, tuple[float, dict]] = {}


def clear_status_cache() -> None:
    _status_cache.clear()


def _redact(message: str) -> str:
    from app.services.posting.adapters import redact_credentials

    return redact_credentials(message, settings.META_ACCESS_TOKEN, settings.META_APP_SECRET)


async def _get_json(client, url: str, params: dict) -> tuple[Optional[dict], Optional[str]]:
    try:
        r = await client.get(url, params=params)
    except Exception as exc:
        return None, _redact(f"{type(exc).__name__}: {exc}")
    try:
        body = r.json()
    except Exception:
        body = {}
    if r.status_code >= 400:
        message = (body.get("error") or {}).get("message") if isinstance(body, dict) else None
        return None, _redact(message or f"HTTP {r.status_code}")
    return body, None


async def account_status(platform: str, *, force: bool = False) -> dict:
    """Which account the configured token reaches, and whether the token is healthy. Cached for 5 minutes.

    Returns only public, non-secret facts (account name/username, token validity, expiry, granted permissions,
    Instagram's remaining publishing quota). Never raises: failures are reported in `error`.
    """
    if platform not in ("instagram", "facebook"):
        return {}
    now = time.monotonic()
    cached = _status_cache.get(platform)
    if cached and not force and now - cached[0] < _STATUS_TTL_SECONDS:
        return cached[1]

    import httpx

    token = settings.META_ACCESS_TOKEN
    base = graph_base()
    result: dict = {"graph_version": settings.META_GRAPH_VERSION}
    async with httpx.AsyncClient(timeout=10) as client:
        if platform == "facebook":
            body, err = await _get_json(client, f"{base}/{settings.META_PAGE_ID}",
                                        {"fields": "id,name", "access_token": token})
            if err:
                result["error"] = f"page lookup: {err}"
            else:
                result["account"] = {"id": body.get("id"), "name": body.get("name")}
        else:
            body, err = await _get_json(client, f"{base}/{settings.META_IG_USER_ID}",
                                        {"fields": "id,username", "access_token": token})
            if err:
                result["error"] = f"account lookup: {err}"
            else:
                result["account"] = {"id": body.get("id"), "username": body.get("username")}
            quota, qerr = await _get_json(
                client, f"{base}/{settings.META_IG_USER_ID}/content_publishing_limit",
                {"fields": "quota_usage,config", "access_token": token},
            )
            if qerr:
                result["quota_error"] = qerr
            else:
                data = (quota.get("data") or [{}])[0]
                result["publishing_quota"] = {
                    "used": data.get("quota_usage"),
                    "total": (data.get("config") or {}).get("quota_total"),
                }

        if settings.META_APP_ID and settings.META_APP_SECRET:
            dbg, derr = await _get_json(
                client, f"{base}/debug_token",
                {"input_token": token, "access_token": f"{settings.META_APP_ID}|{settings.META_APP_SECRET}"},
            )
            if derr:
                result["token_error"] = derr
            else:
                d = dbg.get("data") or {}
                expires = d.get("expires_at") or 0
                result["token"] = {
                    "valid": bool(d.get("is_valid")),
                    "expires_at": expires or None,          # 0 means it does not expire
                    "never_expires": expires == 0,
                    "scopes": sorted(d.get("scopes") or []),
                }
        else:
            result["token_note"] = "Set META_APP_ID and META_APP_SECRET to see token expiry and permissions."

    _status_cache[platform] = (now, result)
    return result
