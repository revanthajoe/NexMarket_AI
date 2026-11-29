"""Unit tests for the XGBoost and LSTM services using deterministic FIXTURE models.

The real trained artifacts are git-ignored, so a fresh checkout (CI) does not have them. These tests build tiny
models in a temp directory from fixed seeds. They are fixtures for exercising the code (loading, prediction
interface, validation, error handling): they are never registered, shipped or used for real predictions, and the
production code path that forbids synthetic training is untouched. Tests that need the REAL artifacts live in
test_main.py behind the `requires_artifacts` marker.
"""
from __future__ import annotations

import numpy as np
import pytest
import torch
import xgboost as xgb

from ai.forecasting import lstm_service
from ai.lead import xgboost_service


# ── XGBoost ──────────────────────────────────────────────────────────────────

@pytest.fixture
def xgb_service(tmp_path, monkeypatch):
    rng = np.random.RandomState(0)
    features = rng.rand(300, len(xgboost_service._FEATURE_NAMES))
    labels = (features[:, 0] + features[:, 1] * 0.5 + rng.normal(0, 0.1, 300) > 0.8).astype(int)
    booster = xgb.train(
        {"objective": "binary:logistic", "max_depth": 3, "seed": 0, "nthread": 1},
        xgb.DMatrix(features, label=labels, feature_names=xgboost_service._FEATURE_NAMES),
        num_boost_round=20,
    )
    path = tmp_path / "fixture_lead_model.json"
    booster.save_model(str(path))

    monkeypatch.setattr(xgboost_service, "_MODEL_PATH", path)
    service = xgboost_service.XGBoostService()
    service._do_load()
    return service


LEAD = dict(
    clicks=12, views=200, time_spent_seconds=180, prior_purchases=1,
    source_platform="instagram", device="mobile", age_group="25-34", location_tier=1,
)


def test_xgboost_prediction_interface(xgb_service):
    result = xgb_service.predict(**LEAD)
    assert set(result) == {"score", "purchase_probability", "category", "feature_importance"}
    assert 0 <= result["score"] <= 100
    assert 0 <= result["purchase_probability"] <= 1
    assert result["score"] == round(result["purchase_probability"] * 100, 1) or abs(
        result["score"] - result["purchase_probability"] * 100) < 0.1
    assert isinstance(result["feature_importance"], dict)


def test_xgboost_prediction_is_deterministic(xgb_service):
    assert xgb_service.predict(**LEAD) == xgb_service.predict(**LEAD)


def test_xgboost_category_follows_the_score_thresholds(xgb_service):
    seen = set()
    for clicks in (0, 5, 40, 150, 400):
        r = xgb_service.predict(**{**LEAD, "clicks": clicks, "views": 400, "time_spent_seconds": clicks * 20})
        expected = "hot" if r["score"] >= 70 else "warm" if r["score"] >= 40 else "cold"
        assert r["category"] == expected
        seen.add(r["category"])
    assert seen <= {"hot", "warm", "cold"}


@pytest.mark.parametrize("override", [
    {"source_platform": "myspace"}, {"device": "toaster"}, {"age_group": "99+"}, {"views": 0}, {"clicks": 0, "views": 0},
])
def test_xgboost_unknown_categories_and_zero_views_do_not_crash(xgb_service, override):
    result = xgb_service.predict(**{**LEAD, **override})
    assert 0 <= result["score"] <= 100


def test_xgboost_missing_artifact_fails_loudly_not_with_a_fake_model(tmp_path, monkeypatch):
    monkeypatch.setattr(xgboost_service, "_MODEL_PATH", tmp_path / "absent.json")
    with pytest.raises(RuntimeError, match="INSUFFICIENT_DATA"):
        xgboost_service.XGBoostService()._do_load()


# ── LSTM ─────────────────────────────────────────────────────────────────────

@pytest.fixture
def lstm(tmp_path, monkeypatch):
    torch.manual_seed(0)
    model = lstm_service._EngagementLSTM()
    weights = tmp_path / "fixture_lstm.pt"
    torch.save(model.state_dict(), weights)
    rng = np.random.RandomState(0)
    mean = rng.rand(5) * 10
    std = np.array([1.0, 2.0, 0.5, 0.1, 5.0])
    np.savez(tmp_path / "fixture_lstm.scaler.npz", mean=mean, std=std)

    monkeypatch.setattr(lstm_service, "_MODEL_PATH", weights)
    monkeypatch.setattr(lstm_service, "_SCALER_PATH", weights.with_suffix(".scaler.npz"))
    service = lstm_service.LSTMService()
    service._do_load()
    return service


def _history(days=20):
    rng = np.random.RandomState(1)
    return np.abs(rng.rand(days, 5) * np.array([50, 10, 5, 0.2, 500]))


@pytest.mark.parametrize("horizon", [1, 7, 14])
def test_lstm_forecast_shape_and_bounds(lstm, horizon):
    result = lstm.forecast(_history(), horizon_days=horizon)
    for key in ("predicted_likes", "predicted_shares", "predicted_comments", "predicted_ctr", "predicted_reach"):
        assert len(result[key]) == horizon
        assert min(result[key]) >= 0, "negative engagement is clipped"
    assert max(result["predicted_ctr"]) <= 1
    assert set(result["confidence_intervals"]) == {"likes", "shares", "comments", "ctr", "reach"}
    for column in result["confidence_intervals"].values():
        assert all(lo <= hi for lo, hi in zip(column["lower"], column["upper"]))


def test_lstm_forecast_is_deterministic(lstm):
    assert lstm.forecast(_history(), 5) == lstm.forecast(_history(), 5)


def test_lstm_requires_at_least_fourteen_observations(lstm):
    with pytest.raises(ValueError, match="INSUFFICIENT_DATA"):
        lstm.forecast(_history(days=13), horizon_days=3)
    assert lstm.forecast(_history(days=14), horizon_days=3)["model_version"] == "lstm-v1"


def test_lstm_zero_variance_history_is_handled(lstm):
    flat = np.ones((20, 5), dtype=np.float32)
    result = lstm.forecast(flat, horizon_days=3)
    assert all(np.isfinite(result["predicted_likes"]))


def test_lstm_uses_only_the_latest_window(lstm):
    base = _history(20)
    longer = np.vstack([np.full((10, 5), 9999.0), base])  # ancient rows must not influence the forecast
    assert lstm.forecast(base, 4) == lstm.forecast(longer, 4)


@pytest.mark.parametrize("missing", ["weights", "scaler"])
def test_lstm_missing_artifact_fails_loudly(tmp_path, monkeypatch, missing):
    weights = tmp_path / "w.pt"
    scaler = tmp_path / "w.scaler.npz"
    if missing != "weights":
        torch.save(lstm_service._EngagementLSTM().state_dict(), weights)
    if missing != "scaler":
        np.savez(scaler, mean=np.zeros(5), std=np.ones(5))
    monkeypatch.setattr(lstm_service, "_MODEL_PATH", weights)
    monkeypatch.setattr(lstm_service, "_SCALER_PATH", scaler)
    with pytest.raises(RuntimeError, match="INSUFFICIENT_DATA"):
        lstm_service.LSTMService()._do_load()
