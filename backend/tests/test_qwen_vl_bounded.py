"""Qwen-VL poster evaluation is bounded, validated and evaluated once.

Evidence: three live runs produced '!!!!...' (NaN logits) and one burned ~10 minutes of GPU time before
falling back, after which the pipeline evaluated the same poster again. No GPU here: fakes only.
"""
from __future__ import annotations

import asyncio
import json
import threading
import time

import pytest
import pytest_asyncio
import torch
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from ai.vision import qwen_vl_service as qvl
from ai.vision.evaluation_schema import unscored_evaluation
from ai.vision.generation_guard import GenerationGuard
from app.main import app
from app.services.ai.poster_evaluator import poster_evaluator

from test_qwen_vl_validation import GOOD

PROMPT = 5


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def _ids(*generated):
    return torch.tensor([[1] * PROMPT + list(generated)])


def _ok_scores():
    return torch.zeros(1, 8)


# ── Guard: every way a run can go bad ends it ─────────────────────────────────

def test_guard_passes_a_healthy_json_run():
    g = GenerationGuard(PROMPT, deadline=100, decode=lambda ids: "{" * len(ids), clock=lambda: 0)
    for n in range(1, 40):
        assert not bool(g(_ids(*([5, 6] * n))[:, : PROMPT + n], _ok_scores())[0])
    assert g.reason is None


def test_guard_stops_on_nan_or_inf_logits():
    for bad in (float("nan"), float("inf")):
        g = GenerationGuard(PROMPT, deadline=100, clock=lambda: 0)
        scores = _ok_scores()
        scores[0, 3] = bad
        assert bool(g(_ids(0), scores)[0]) and g.reason == "nan_logits"


def test_detector_flags_non_finite_logits_even_when_scores_are_not_passed_to_the_guard():
    g = GenerationGuard(PROMPT, deadline=100, clock=lambda: 0)
    bad = _ok_scores()
    bad[0, 1] = float("nan")
    g.detector(_ids(0), _ok_scores())
    assert not bool(g(_ids(0), None)[0])
    g.detector(_ids(0), bad)
    assert bool(g(_ids(0), None)[0]) and g.reason == "nan_logits"


def test_guard_stops_on_a_repeated_token_run():
    g = GenerationGuard(PROMPT, deadline=100, clock=lambda: 0, repeat_limit=16)
    assert not bool(g(_ids(*[0] * 15), _ok_scores())[0])
    assert bool(g(_ids(*[0] * 16), _ok_scores())[0]) and g.reason == "degenerate_output"


def test_guard_stops_when_output_cannot_become_json():
    g = GenerationGuard(PROMPT, deadline=100, decode=lambda ids: "I think this poster", clock=lambda: 0)
    assert bool(g(_ids(*range(10, 22)), _ok_scores())[0]) and g.reason == "degenerate_output"


def test_guard_stops_at_the_deadline_and_on_cancel():
    clock = Clock()
    g = GenerationGuard(PROMPT, deadline=50, clock=clock)
    assert not bool(g(_ids(1), _ok_scores())[0])
    clock.t = 50
    assert bool(g(_ids(1), _ok_scores())[0]) and g.reason == "timeout"
    cancel = threading.Event()
    g2 = GenerationGuard(PROMPT, deadline=1e9, cancel=cancel, clock=lambda: 0)
    cancel.set()
    assert bool(g2(_ids(1), _ok_scores())[0]) and g2.reason == "timeout"


def test_a_generator_that_never_finishes_returns_within_the_budget():
    """Fake decode loop: one 'token' per second of fake time, never emits EOS."""
    clock = Clock()

    def generate(attempt, deadline):
        guard = GenerationGuard(PROMPT, deadline, clock=clock)
        tokens = []
        while True:
            tokens.append(7 + len(tokens) % 3)          # varied, so not a repeat run
            clock.t += 1.0
            if guard(_ids(*tokens), _ok_scores())[0]:
                return "x", guard.reason

    result = qvl.evaluate_with_retry(generate, attempt_timeout=100, total_timeout=180, clock=clock)
    assert result["unscored"] and result["reason"] == "timeout"
    assert clock.t <= 101, "one attempt only: a timeout is never retried"


# ── Retry policy ──────────────────────────────────────────────────────────────

def test_timeout_is_never_retried():
    calls = []

    def generate(attempt, deadline):
        calls.append(attempt)
        return "", "timeout"

    result = qvl.evaluate_with_retry(generate, 10, 100, clock=Clock())
    assert calls == [1] and result["reason"] == "timeout"


def test_nan_logits_get_exactly_one_retry_and_can_recover():
    calls = []

    def generate(attempt, deadline):
        calls.append(attempt)
        return ("!!!", "nan_logits") if attempt == 1 else (json.dumps(GOOD), None)

    result = qvl.evaluate_with_retry(generate, 10, 100, clock=Clock())
    assert calls == [1, 2] and result["overall_score"] == 71.5 and "fallback" not in result


def test_persistent_nan_logits_end_unscored_after_one_retry():
    calls = []

    def generate(attempt, deadline):
        calls.append(attempt)
        return "!!!!", "nan_logits"

    result = qvl.evaluate_with_retry(generate, 10, 100, clock=Clock())
    assert calls == [1, 2] and result["unscored"] and result["reason"] == "nan_logits"
    assert result["raw_head"] == "!!!!"


def test_total_budget_is_respected_and_caps_each_deadline():
    clock = Clock()
    seen = []

    def generate(attempt, deadline):
        seen.append((attempt, deadline - clock.t))
        clock.t += 95            # first attempt eats nearly its whole 100 s
        return "garbage", None

    result = qvl.evaluate_with_retry(generate, attempt_timeout=100, total_timeout=100, clock=clock)
    assert seen == [(1, 100)], "5 s of budget is left: no meaningful retry"
    assert result["unscored"]

    clock.t, seen[:] = 0, []

    def generate2(attempt, deadline):
        seen.append((attempt, deadline - clock.t))
        clock.t += 60
        return "garbage", None

    qvl.evaluate_with_retry(generate2, attempt_timeout=100, total_timeout=100, clock=clock)
    assert seen == [(1, 100), (2, 40)], "the retry deadline is capped by the total budget"


def test_a_raising_generate_is_unscored_not_an_exception():
    def generate(attempt, deadline):
        raise RuntimeError("probability tensor contains either inf, nan or element < 0")

    result = qvl.evaluate_with_retry(generate, 10, 100, clock=Clock())
    assert result["unscored"] and result["reason"] == "unavailable"


# ── One unscored shape, from both layers ──────────────────────────────────────

def test_both_layers_share_one_honest_unscored_shape(monkeypatch):
    service_side = qvl.evaluate_with_retry(lambda a, d: ("!!!", None), 10, 100, clock=Clock())
    dims = service_side["dimensions"]
    assert set(dims.values()) == {0} and service_side["overall_score"] == 0
    assert service_side["verdict"] == "unscored" and service_side["strengths"] == []

    import ai.inference_manager as im

    async def broken(*_a, **_k):
        raise RuntimeError("model exploded")

    monkeypatch.setattr(im.inference_manager, "evaluate_poster", broken)
    adapter_side = asyncio.run(poster_evaluator.evaluate("x.png"))
    assert adapter_side["fallback"] and adapter_side["unscored"] and adapter_side["is_fallback"]
    assert adapter_side["reason"] == "unavailable"
    assert adapter_side["source_type"] == "FALLBACK" and adapter_side["model_name"] is None
    for key in ("overall_score", "readability_score", "layout_score", "branding_score",
                "contrast_score", "cta_score", "visual_appeal_score"):
        assert adapter_side[key] == 0, key
    assert adapter_side["strengths"] == [] and adapter_side["weaknesses"] == []
    assert adapter_side["raw_response"].get("verdict") == "unscored"


def test_adapter_never_turns_a_malformed_service_result_into_a_score(monkeypatch):
    import ai.inference_manager as im

    async def malformed(*_a, **_k):
        return {"overall_score": 150, "dimensions": {}}

    monkeypatch.setattr(im.inference_manager, "evaluate_poster", malformed)
    result = asyncio.run(poster_evaluator.evaluate("x.png"))
    assert result["unscored"] and result["overall_score"] == 0 and result["reason"] == "invalid_output"


def test_unscored_never_approves_and_does_not_look_like_a_low_score():
    from app.services.ai.poster_generator import _effective_score

    normalized = poster_evaluator.normalize(unscored_evaluation("timeout"))
    assert _effective_score(normalized) < 0


# ── inference_manager: outer guard and slot release ───────────────────────────

class _FakeSlot:
    def __init__(self, log):
        self.log = log

    async def __aenter__(self):
        self.log.append("enter")

    async def __aexit__(self, *a):
        self.log.append("exit")


def _patch_manager(monkeypatch, svc, log):
    import ai.inference_manager as im

    monkeypatch.setattr(im.gpu_guard, "slot", lambda job: _FakeSlot(log))

    class _Session(_FakeSlot):
        async def __aenter__(self):
            return svc

    monkeypatch.setattr(im.model_manager, "session", lambda key, **k: _Session(log))
    monkeypatch.setattr(qvl, "_limits", lambda: (512, 1.0, 0.2))   # hard limit = 0.2 + 20 s grace pad
    return im


@pytest.mark.asyncio
async def test_hard_timeout_returns_unscored_and_releases_the_slot_after_the_worker_stops(monkeypatch):
    log = []
    stopped = threading.Event()

    class Svc:
        def evaluate(self, url, sp, up, cancel=None):
            cancel.wait(30)               # a worker that only stops when told to
            time.sleep(0.05)
            log.append("worker_stopped")
            stopped.set()
            return unscored_evaluation("timeout")

    im = _patch_manager(monkeypatch, Svc(), log)
    # shrink the outer guard: patch the module's constants via a tiny total
    monkeypatch.setattr(qvl, "_limits", lambda: (512, 0.05, -19.9))
    t0 = time.monotonic()
    result = await im.inference_manager.evaluate_poster("x.png", "s", "u")
    assert time.monotonic() - t0 < 5
    assert result["unscored"] and result["reason"] == "timeout"
    assert log == ["enter", "worker_stopped", "exit", "exit"], "the slot is released only after the worker stopped"


@pytest.mark.asyncio
async def test_cancelled_request_stops_the_decode_loop(monkeypatch):
    log = []
    flag = {}

    class Svc:
        def evaluate(self, url, sp, up, cancel=None):
            flag["cancel"] = cancel
            cancel.wait(10)
            return unscored_evaluation("timeout")

    im = _patch_manager(monkeypatch, Svc(), log)
    monkeypatch.setattr(qvl, "_limits", lambda: (512, 100, 100))
    task = asyncio.create_task(im.inference_manager.evaluate_poster("x.png", "s", "u"))
    await asyncio.sleep(0.2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert flag["cancel"].is_set()


# ── Evaluated once: pipeline and endpoints ────────────────────────────────────

CAMPAIGN = {
    "name": "Eval Once", "product_name": "CloudNotes Pro", "description": "A test campaign description", "offer": "50% off",
    "target_audience": "testers", "campaign_goal": "brand_awareness",
    "preferred_platform": "instagram", "budget": 100.0,
}


@pytest_asyncio.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


def _real():
    return poster_evaluator.normalize(GOOD)


def _unscored():
    return poster_evaluator.normalize(unscored_evaluation("nan_logits", "!!!!"))


@pytest.fixture
def counting(monkeypatch):
    from app.api.v1.endpoints import n8n_webhooks, posters

    state = {"evaluate_calls": 0, "generator_eval": _real(), "generated": 0}

    async def fake_evaluate(url, context=""):
        state["evaluate_calls"] += 1
        return _real()

    async def fake_generate(**kw):
        state["generated"] += 1
        return {
            "image_url": f"http://test/static/posters/p{state['generated']}.png",
            "prompt_used": "p", "provider": "local-sdxl-designed", "variation_index": 0,
            "metadata_": {"evaluation": state["generator_eval"]},
        }

    for mod in (n8n_webhooks, posters):
        monkeypatch.setattr(mod.poster_evaluator, "evaluate", fake_evaluate)
        monkeypatch.setattr(mod.poster_generator, "generate", fake_generate)
    return state


async def _campaign(client):
    r = await client.post("/api/v1/campaigns/", json=CAMPAIGN)
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


async def _run(client, cid, steps, **extra):
    r = await client.post("/api/v1/n8n/trigger/campaign",
                          json={"campaign_id": cid, "execution_id": "t", "steps": steps, **extra})
    assert r.status_code == 200, r.text


async def _rows(cid):
    from app.db.session import AsyncSessionLocal
    from app.models.models import Poster, PosterEvaluation

    async with AsyncSessionLocal() as db:
        ids = (await db.execute(select(Poster.id).where(Poster.campaign_id == cid))).scalars().all()
        return (await db.execute(select(PosterEvaluation).where(PosterEvaluation.poster_id.in_(ids)))).scalars().all()


@pytest.mark.asyncio
async def test_pipeline_does_not_evaluate_a_poster_the_generator_already_evaluated(client, counting):
    cid = await _campaign(client)
    await _run(client, cid, ["poster", "evaluate"])
    rows = await _rows(cid)
    assert counting["evaluate_calls"] == 0 and len(rows) == 1 and rows[0].is_fallback is False
    await _run(client, cid, ["poster", "evaluate"])          # second run: poster exists, row exists
    await _run(client, cid, ["evaluate"])
    assert counting["evaluate_calls"] == 0 and len(await _rows(cid)) == 1


@pytest.mark.asyncio
async def test_pipeline_keeps_an_unscored_generator_result_and_does_not_rerun_the_model(client, counting):
    counting["generator_eval"] = _unscored()
    cid = await _campaign(client)
    await _run(client, cid, ["poster", "evaluate"])
    await _run(client, cid, ["evaluate"])
    rows = await _rows(cid)
    assert counting["evaluate_calls"] == 0
    assert len(rows) == 1 and rows[0].is_fallback is True and rows[0].overall_score == 0


@pytest.mark.asyncio
async def test_pipeline_evaluates_a_poster_that_was_never_evaluated_exactly_once(client, counting):
    from app.db.session import AsyncSessionLocal
    from app.models.models import Poster

    cid = await _campaign(client)
    async with AsyncSessionLocal() as db:
        db.add(Poster(campaign_id=cid, image_url="http://test/static/posters/old.png", prompt_used="p",
                      provider="local-sdxl-designed", variation_index=0))
        await db.commit()
    await _run(client, cid, ["evaluate"])
    await _run(client, cid, ["evaluate"])
    assert counting["evaluate_calls"] == 1 and len(await _rows(cid)) == 1


@pytest.mark.asyncio
async def test_poster_generate_endpoint_stores_the_generators_evaluation(client, counting):
    cid = await _campaign(client)
    r = await client.post("/api/v1/posters/generate", json={"campaign_id": cid, "variations": 1})
    assert r.status_code == 200, r.text
    assert counting["evaluate_calls"] == 0 and len(await _rows(cid)) == 1


@pytest.mark.asyncio
async def test_explicit_evaluate_runs_fresh_and_never_replays_a_cached_fallback(client, counting):
    counting["generator_eval"] = _unscored()
    cid = await _campaign(client)
    r = await client.post("/api/v1/posters/generate", json={"campaign_id": cid, "variations": 1})
    pid = r.json()[0]["id"]
    assert counting["evaluate_calls"] == 0
    r = await client.post(f"/api/v1/posters/{pid}/evaluate")
    assert r.status_code == 200, r.text
    assert counting["evaluate_calls"] == 1
    assert r.json()["is_fallback"] is False and r.json()["overall_score"] == 71.5
