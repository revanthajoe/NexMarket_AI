"""
app/services/ai/lstm_forecast.py
──────────────────────────────────
Adapter: routes forecasting to InferenceManager → LSTMService.
Handles history normalization from DB analytics records.
"""
from __future__ import annotations

import math
from datetime import datetime
from typing import List

import numpy as np

from app.core.logging import get_logger

logger = get_logger(__name__)


class LSTMForecastService:

    async def forecast(
        self,
        campaign_id: str,
        analytics_rows: List[dict],
        horizon_days: int = 7,
    ) -> dict:
        """
        analytics_rows: list of dicts with keys:
          likes, shares, comments, ctr, reach
        """
        logger.info("lstm_forecast campaign=%s horizon=%d rows=%d",
                    campaign_id, horizon_days, len(analytics_rows))

        eligible_rows = _daily_actual_history(analytics_rows)
        if len(eligible_rows) < 14:
            logger.warning(
                "lstm_forecast_insufficient_data campaign=%s actual_rows=%d horizon=%d",
                campaign_id,
                len(eligible_rows),
                horizon_days,
            )
            raise ValueError(
                "INSUFFICIENT_DATA: Insufficient ACTUAL history — 14 distinct days required."
            )
        _validate_history(eligible_rows)
        history = _rows_to_array(eligible_rows)

        try:
            from ai.inference_manager import inference_manager
            result = await inference_manager.forecast_engagement(history, horizon_days)
            result["campaign_id"] = campaign_id
            result.update({
                "source_type": "FORECAST",
                "history_source": "ACTUAL",
                "source_system": "lstm",
                "is_fallback": False,
            })
            return result
        except Exception as exc:
            logger.error("lstm_forecast_unavailable error=%s", exc, exc_info=True)
            raise ValueError("UNAVAILABLE: LSTM forecast model is unavailable") from exc


def _rows_to_array(rows: list) -> np.ndarray:
    """Convert list of analytics row dicts to (T, 5) ndarray."""
    if not rows:
        return np.empty((0, 5), dtype=np.float32)

    cols = ["likes", "shares", "comments", "ctr", "reach"]
    arr  = np.array(
        [[row[c] for c in cols] for row in rows],
        dtype=np.float32,
    )
    return arr


def _daily_actual_history(rows: list[dict]) -> list[dict]:
    days: dict = {}
    for row in rows:
        if row.get("source_type") != "ACTUAL":
            continue
        metrics = ("likes", "shares", "comments", "ctr", "reach")
        if any(metric not in row for metric in metrics):
            raise ValueError("INVALID_HISTORY: missing forecast metric")
        if any(row[metric] is None for metric in metrics):
            continue
        stamp = row.get("event_date")
        if stamp is None:
            raise ValueError("INVALID_HISTORY: forecast observations require a date")
        day = stamp.replace(hour=0, minute=0, second=0, microsecond=0) if isinstance(stamp, datetime) else stamp
        days.setdefault(day, []).append(row)

    result = []
    for day, events in sorted(days.items()):
        totals = {field: sum(event[field] for event in events) for field in ("likes", "shares", "comments", "reach")}
        weighted = [event for event in events if event.get("impressions") and event.get("clicks") is not None]
        if weighted:
            ctr = sum(event["clicks"] for event in weighted) / sum(event["impressions"] for event in weighted)
        else:
            ctr = sum(event["ctr"] for event in events) / len(events)
        result.append({**totals, "event_date": day, "ctr": ctr})
    return result


def _validate_history(rows: list[dict]) -> None:
    previous_timestamp = None
    for row in rows:
        timestamp = row.get("event_date")
        if timestamp is not None:
            if previous_timestamp is not None and timestamp <= previous_timestamp:
                raise ValueError("INVALID_HISTORY: analytics observations must be chronological and unique")
            previous_timestamp = timestamp
        for metric in ("likes", "shares", "comments", "ctr", "reach"):
            value = row.get(metric)
            if not isinstance(value, (int, float)) or not math.isfinite(float(value)):
                raise ValueError(f"INVALID_HISTORY: {metric} must be numeric")


lstm_forecast_service = LSTMForecastService()
