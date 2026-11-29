"""GPU admission control: bounded queue, serial heavy jobs, 503 on timeout."""
from __future__ import annotations

import asyncio

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from ai.gpu_guard import GpuBusyError, GpuGuard
from app.core.config import settings
from app.main import app


@pytest.fixture(autouse=True)
def _guard_settings(monkeypatch):
    monkeypatch.setattr(settings, "AI_MAX_CONCURRENT_GPU_JOBS", 1)
    monkeypatch.setattr(settings, "AI_GPU_QUEUE_TIMEOUT_SECONDS", 5)


@pytest.mark.asyncio
async def test_heavy_jobs_run_one_at_a_time():
    guard = GpuGuard()
    running = 0
    peak = 0

    async def job():
        nonlocal running, peak
        async with guard.slot("sdxl"):
            running += 1
            peak = max(peak, running)
            await asyncio.sleep(0.05)
            running -= 1

    await asyncio.gather(*[job() for _ in range(4)])
    assert peak == 1
    assert guard.status()["running"] == 0 and guard.status()["waiting"] == 0


@pytest.mark.asyncio
async def test_waiter_times_out_with_gpu_busy_error_and_slot_is_not_leaked(monkeypatch):
    monkeypatch.setattr(settings, "AI_GPU_QUEUE_TIMEOUT_SECONDS", 1)
    guard = GpuGuard()
    release = asyncio.Event()

    async def holder():
        async with guard.slot("sdxl"):
            await release.wait()

    held = asyncio.create_task(holder())
    await asyncio.sleep(0.05)
    with pytest.raises(GpuBusyError) as exc:
        async with guard.slot("qwen_llm"):
            pass  # pragma: no cover
    assert exc.value.retry_after_seconds > 0
    assert guard.status()["waiting"] == 0

    release.set()
    await held
    async with guard.slot("qwen_llm"):  # the timed-out waiter did not leak a slot
        pass


@pytest.mark.asyncio
async def test_inference_manager_methods_use_the_guard(monkeypatch):
    from ai import inference_manager as im

    seen = []

    class _Session:
        async def __aenter__(self):
            return type("S", (), {"generate_json": lambda *a, **k: {}, "evaluate": lambda *a, **k: {}})()

        async def __aexit__(self, *a):
            return False

    class _Spy(GpuGuard):
        def slot(self, job):
            seen.append(job)
            return super().slot(job)

    monkeypatch.setattr(im, "gpu_guard", _Spy())
    monkeypatch.setattr(im.model_manager, "session", lambda *a, **k: _Session())
    await im.inference_manager.generate_ad_copy("s", "u")
    await im.inference_manager.generate_visual_spec("s", "u")
    await im.inference_manager.evaluate_poster("url", "s", "u")
    assert seen == ["qwen_llm", "qwen_llm", "qwen_vl"]


@pytest_asyncio.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest.mark.asyncio
async def test_api_answers_503_with_retry_after_when_gpu_is_busy(client, monkeypatch):
    from app.api.v1.endpoints import adcopy

    async def busy(*_a, **_k):
        raise GpuBusyError("The GPU is busy", retry_after_seconds=17)

    monkeypatch.setattr(adcopy.ad_copy_generator, "generate", busy)
    created = await client.post("/api/v1/campaigns/", json={
        "name": "GPU Busy Test",
        "product_name": "CloudNotes Pro",
        "description": "Test campaign for GPU admission control",
        "offer": "50% off",
        "target_audience": "testers",
        "campaign_goal": "brand_awareness",
        "preferred_platform": "instagram",
        "budget": 100.0,
    })
    assert created.status_code in (200, 201), created.text
    campaign = created.json()
    r = await client.post("/api/v1/adcopy/generate", json={"campaign_id": campaign["id"], "platforms": ["instagram"]})
    assert r.status_code == 503
    assert r.headers["retry-after"] == "17"
