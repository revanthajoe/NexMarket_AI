"""Filename-safe slugs for user-supplied names used in generated file paths."""
from __future__ import annotations

import re


def safe_slug(name: str, max_length: int = 20) -> str:
    """Lowercase alphanumeric slug; strips path separators, dots and traversal sequences."""
    slug = name.lower().replace(" ", "_")
    slug = re.sub(r"[^a-z0-9_-]", "", slug)
    return slug[:max_length]