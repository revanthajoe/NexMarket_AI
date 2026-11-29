from __future__ import annotations

import subprocess
import pytest
import torch
from pydantic import ValidationError

from ai import memory_manager
from ai import device_manager as device_manager_module
from ai.device_manager import device_manager


def test_free_vram_uses_device_available_memory(monkeypatch):
    gib = 1024 ** 3
    monkeypatch.setattr(device_manager.info, "has_cuda", True)
    monkeypatch.setattr(
        device_manager_module.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args[0], 0, stdout="10240,4096\n", stderr=""
        ),
    )
    monkeypatch.setattr(torch.cuda, "memory_allocated", lambda device=0: gib)
    monkeypatch.setattr(torch.cuda, "memory_reserved", lambda device=0: 2 * gib)

    total, free = device_manager.refresh_vram()

    assert total == 10.0
    assert free == 4.0
    assert memory_manager.vram_free_gb() == 4.0


def test_cuda_memory_query_falls_back_to_torch_runtime(monkeypatch):
    gib = 1024 ** 3

    def missing_nvidia_smi(*args, **kwargs):
        raise FileNotFoundError

    monkeypatch.setattr(
        device_manager_module.subprocess,
        "run",
        missing_nvidia_smi,
    )
    monkeypatch.setattr(torch.cuda, "mem_get_info", lambda device=0: (3 * gib, 10 * gib))

    assert device_manager_module._cuda_memory_bytes() == (10 * gib, 3 * gib)


def test_cpu_vram_is_not_reported_as_unlimited(monkeypatch):
    monkeypatch.setattr(device_manager.info, "has_cuda", False)

    assert memory_manager.vram_free_gb() == 0.0


def test_cuda_cleanup_failures_are_reported(monkeypatch, caplog):
    monkeypatch.setattr(device_manager.info, "has_cuda", True)
    monkeypatch.setattr(
        torch.cuda,
        "synchronize",
        lambda: (_ for _ in ()).throw(RuntimeError("sync failed")),
    )
    monkeypatch.setattr(
        torch.cuda,
        "empty_cache",
        lambda: (_ for _ in ()).throw(RuntimeError("cache cleanup failed")),
    )
    monkeypatch.setattr(
        torch.cuda,
        "ipc_collect",
        lambda: (_ for _ in ()).throw(RuntimeError("IPC cleanup failed")),
    )
    monkeypatch.setattr(memory_manager, "_log_vram_internal", lambda *_args: None)

    memory_manager.purge()

    assert "cuda_synchronize_failed" in caplog.text
    assert "cuda_empty_cache_failed" in caplog.text
    assert "cuda_ipc_collect_failed" in caplog.text


def test_vram_budget_subtracts_configured_reserve(monkeypatch):
    from app.core.config import settings

    monkeypatch.setitem(settings.__dict__, "AI_VRAM_RESERVE_GB", 1.0)
    monkeypatch.setattr(memory_manager, "vram_free_gb", lambda: 3.25)

    assert memory_manager.vram_budget_gb() == 2.25


def test_vram_reserve_configuration_rejects_negative_values():
    from app.core.config import Settings

    with pytest.raises(ValidationError):
        Settings(_env_file=None, AI_VRAM_RESERVE_GB=-0.1)


@pytest.mark.asyncio
async def test_model_load_preserves_configured_vram_reserve(monkeypatch):
    from ai.model_manager import ModelManager
    from app.core.config import settings

    monkeypatch.setattr(device_manager.info, "has_cuda", True)
    monkeypatch.setitem(settings.__dict__, "AI_VRAM_RESERVE_GB", 1.0)
    monkeypatch.setattr(memory_manager, "vram_free_gb", lambda: 0.75)

    class Service:
        loaded = False

        def load(self):
            self.loaded = True

    service = Service()

    with pytest.raises(RuntimeError, match="reserve is"):
        await ModelManager.get()._load("qwen_llm", service)

    assert service.loaded is False
