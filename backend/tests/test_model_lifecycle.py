from __future__ import annotations

import asyncio
import threading
import time

import pytest

from ai.device_manager import device_manager
from ai.model_manager import ModelManager
from ai.base_model import BaseModelService


class PartialLoadService(BaseModelService):
    def __init__(self) -> None:
        super().__init__("partial-load")
        self.cleanup_calls = 0

    def _do_load(self) -> None:
        self._model = object()
        raise RuntimeError("model initialization failed")

    def _do_unload(self) -> None:
        self._model = None
        self.cleanup_calls += 1

    def health_check(self) -> bool:
        return self._model is not None


def test_failed_model_load_cleans_partial_resources():
    service = PartialLoadService()

    with pytest.raises(RuntimeError, match="model initialization failed"):
        service.load()

    assert service.is_loaded is False
    assert service._model is None
    assert service.cleanup_calls == 1


class TrackingService(BaseModelService):
    def __init__(self, name: str, *, fail_first_load: bool = False) -> None:
        super().__init__(name)
        self.load_calls = 0
        self.unload_calls = 0
        self.fail_first_load = fail_first_load

    def _do_load(self) -> None:
        self.load_calls += 1
        self._model = object()
        if self.fail_first_load and self.load_calls == 1:
            raise RuntimeError("first load failed")

    def _do_unload(self) -> None:
        self._model = None
        self.unload_calls += 1

    def health_check(self) -> bool:
        return self._model is not None


def _isolated_manager(
    monkeypatch,
    services: dict[str, TrackingService],
    fail_first_load: tuple[str, ...] = (),
) -> ModelManager:
    manager = object.__new__(ModelManager)
    manager._setup()
    monkeypatch.setattr(device_manager.info, "has_cuda", False)

    def get_or_create(key: str) -> TrackingService:
        if key not in services:
            services[key] = TrackingService(
                key,
                fail_first_load=key in fail_first_load,
            )
        manager._services[key] = services[key]
        return services[key]

    monkeypatch.setattr(manager, "_get_or_create", get_or_create)
    return manager


@pytest.mark.asyncio
async def test_concurrent_same_model_requests_load_once(monkeypatch):
    services: dict[str, TrackingService] = {}
    manager = _isolated_manager(monkeypatch, services)
    original_load = TrackingService._do_load

    def slow_load(service):
        time.sleep(0.05)
        original_load(service)

    monkeypatch.setattr(TrackingService, "_do_load", slow_load)

    async def use_model():
        async with manager.session("qwen_vl"):
            await asyncio.sleep(0.01)

    await asyncio.gather(use_model(), use_model())

    assert services["qwen_vl"].load_calls == 1
    assert services["qwen_vl"].is_loaded is True
    assert manager._active_users == 0


@pytest.mark.asyncio
async def test_concurrent_different_models_never_overlap(monkeypatch):
    services: dict[str, TrackingService] = {}
    manager = _isolated_manager(monkeypatch, services)
    resident: set[str] = set()
    resident_lock = threading.Lock()
    original_load = TrackingService._do_load
    original_unload = TrackingService._do_unload

    def tracked_load(service):
        original_load(service)
        with resident_lock:
            resident.add(service.name)
            assert len(resident) == 1

    def tracked_unload(service):
        original_unload(service)
        with resident_lock:
            resident.remove(service.name)

    monkeypatch.setattr(TrackingService, "_do_load", tracked_load)
    monkeypatch.setattr(TrackingService, "_do_unload", tracked_unload)

    async def use_model(key: str):
        async with manager.session(key):
            await asyncio.sleep(0.02)

    await asyncio.gather(use_model("qwen_llm"), use_model("qwen_vl"))

    assert len(resident) == 1
    assert manager._active_name in {"qwen_llm", "qwen_vl"}
    assert manager._active_users == 0


@pytest.mark.asyncio
async def test_model_switching_and_repeated_cycles_unload_previous_service(monkeypatch):
    services: dict[str, TrackingService] = {}
    manager = _isolated_manager(monkeypatch, services)

    for model_key in ("qwen_llm", "qwen_vl", "qwen_llm", "qwen_vl"):
        async with manager.session(model_key):
            pass

    assert services["qwen_llm"].load_calls == 2
    assert services["qwen_vl"].load_calls == 2
    assert services["qwen_llm"].unload_calls == 2
    assert services["qwen_vl"].unload_calls == 1
    assert manager._active_name == "qwen_vl"


@pytest.mark.asyncio
async def test_failed_load_recovers_and_can_load_another_model(monkeypatch):
    services: dict[str, TrackingService] = {}
    manager = _isolated_manager(monkeypatch, services, fail_first_load=("qwen_llm",))

    with pytest.raises(RuntimeError, match="first load failed"):
        async with manager.session("qwen_llm"):
            pass

    assert services["qwen_llm"]._model is None
    assert services["qwen_llm"].is_loaded is False
    assert manager._active_name is None
    assert manager._active_users == 0

    async with manager.session("qwen_vl"):
        pass

    assert manager._active_name == "qwen_vl"
    assert services["qwen_vl"].is_loaded is True


@pytest.mark.asyncio
async def test_warm_sdxl_reloads_when_runtime_changes(monkeypatch):
    services: dict[str, TrackingService] = {}
    manager = _isolated_manager(monkeypatch, services)
    monkeypatch.setattr(TrackingService, "configure_runtime", lambda svc, config: setattr(svc, "runtime", config), raising=False)
    first = {"lora_path": "v1.safetensors", "model_version_id": "first"}
    second = {"lora_path": None, "model_version_id": "base"}
    for requested in (first, first, second):
        async with manager.session("sdxl", runtime_config=requested) as service:
            assert service.runtime == requested
    assert services["sdxl"].load_calls == 2
    assert services["sdxl"].unload_calls == 1


@pytest.mark.asyncio
async def test_cancelling_ad_does_not_release_gpu_slot_before_worker_finishes(monkeypatch):
    from contextlib import asynccontextmanager
    from ai import inference_manager as inference

    started, release = threading.Event(), threading.Event()
    exited = asyncio.Event()

    class Model:
        def generate_json(self, *_args):
            started.set()
            assert release.wait(5)
            return {}

    @asynccontextmanager
    async def slot(_):
        try:
            yield
        finally:
            exited.set()

    @asynccontextmanager
    async def session(_):
        yield Model()

    monkeypatch.setattr(inference.gpu_guard, "slot", slot)
    monkeypatch.setattr(inference.model_manager, "session", session)
    task = asyncio.create_task(inference.inference_manager.generate_ad_copy("s", "u"))
    try:
        assert await asyncio.to_thread(started.wait, 3)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        assert not exited.is_set()
    finally:
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert exited.is_set()
