"""Short-lived delivery grants for individual poster files."""

import hashlib
import hmac
import re
import time
from pathlib import Path


GRANT_LIFETIME = 3600
_IMAGE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.(png|jpe?g|webp)", re.IGNORECASE)


def poster_file(directory: str | Path, name: str) -> Path | None:
    if not _IMAGE_NAME.fullmatch(name):
        return None
    root = Path(directory).resolve()
    path = (root / name).resolve()
    return path if path.parent == root and path.is_file() else None


def media_signature(key: str, name: str, expiry: int) -> str:
    message = f"poster-delivery-v1\n{expiry}\n{name}"
    return hmac.new(key.encode(), message.encode(), hashlib.sha256).hexdigest()


def valid_media_grant(key: str, name: str, expiry: str, signature: str) -> bool:
    if not key or not re.fullmatch(r"[0-9]{1,12}", expiry) or not re.fullmatch(r"[0-9a-f]{64}", signature):
        return False
    expires = int(expiry)
    return time.time() < expires and hmac.compare_digest(signature, media_signature(key, name, expires))
