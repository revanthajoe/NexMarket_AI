"""needs_human_review is derived from the content language (non-English => True)."""
from datetime import datetime
from types import SimpleNamespace

import pytest

from app.schemas.schemas import AdCopyRead, PosterRead, language_needs_human_review


@pytest.mark.parametrize("lang,expected", [
    ("en", False), ("EN", False), ("en-IN", False), (None, False), ("", False),
    ("hi", True), ("ta", True), ("te", True), ("mr", True), ("es", True), ("fr", True),
])
def test_language_logic(lang, expected):
    assert language_needs_human_review(lang) is expected


def _poster(meta):
    return SimpleNamespace(
        id="p", campaign_id="c", parent_poster_id=None, image_url="/x.png", prompt_used=None,
        provider="sdxl", variation_index=0, version=1, generation_reason=None,
        improvement_instruction=None, model_version_id=None, created_at=datetime.utcnow(),
        metadata_=meta,
    )


def test_poster_read_flag_from_metadata():
    hi = PosterRead.model_validate(_poster({"language": "hi"})).model_dump()
    assert hi["language"] == "hi" and hi["needs_human_review"] is True
    assert "metadata_" not in hi
    en = PosterRead.model_validate(_poster({"language": "en"})).model_dump()
    assert en["needs_human_review"] is False
    assert PosterRead.model_validate(_poster(None)).needs_human_review is False


def test_adcopy_read_flag():
    base = dict(id="a", campaign_id="c", platform="instagram", headline="h", body="b",
                cta_variants=[], hashtags=[], tone=None, created_at=datetime.utcnow())
    assert AdCopyRead(**base, language="ta").needs_human_review is True
    assert AdCopyRead(**base, language="en").needs_human_review is False
    assert AdCopyRead(**base).needs_human_review is False
