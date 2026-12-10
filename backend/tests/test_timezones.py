"""Incoming timestamps are normalised to naive UTC (aware converted, naive kept as UTC)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.schemas.schemas import CampaignPublishRequest, PostRequest
from app.utils.timeutil import to_naive_utc


def test_offset_aware_local_time_is_converted_to_utc():
    ist = timezone(timedelta(hours=5, minutes=30))
    assert to_naive_utc(datetime(2026, 11, 29, 21, 0, tzinfo=ist)) == datetime(2026, 11, 29, 15, 30)


def test_naive_time_is_kept_as_utc_and_none_passes_through():
    assert to_naive_utc(datetime(2026, 11, 29, 15, 30)) == datetime(2026, 11, 29, 15, 30)
    assert to_naive_utc(None) is None


def test_schedule_from_a_browser_iso_string_is_stored_as_utc():
    req = PostRequest(campaign_id="c", platform="telegram", scheduled_at="2026-11-29T21:00:00+05:30")
    assert req.scheduled_at == datetime(2026, 11, 29, 15, 30)
    assert req.scheduled_at.tzinfo is None
    req = CampaignPublishRequest(platforms=["telegram"], scheduled_at="2026-11-29T15:30:00Z")
    assert req.scheduled_at == datetime(2026, 11, 29, 15, 30)


def test_aware_schedule_compares_with_utcnow_without_type_error():
    req = PostRequest(campaign_id="c", platform="telegram",
                      scheduled_at=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat())
    assert req.scheduled_at > datetime.utcnow()  # used to raise TypeError (aware vs naive)
