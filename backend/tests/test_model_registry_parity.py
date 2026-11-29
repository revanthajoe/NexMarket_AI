"""The runtime registry (what to load) and the governance tables (provenance)
must not drift apart. See docs/model-layer.md."""
from __future__ import annotations

import dataclasses

import pytest
from sqlalchemy import select

from ai.model_registry import REGISTRY
from app.db.session import AsyncSessionLocal
from app.models.models import ModelMetadata, ModelVersion
from app.services import model_metadata
from app.services.model_metadata import (
    _MODEL_NAMES,
    active_model_version_id,
    register_runtime_models,
)


def test_every_registry_key_has_a_governance_display_name():
    missing = sorted(set(REGISTRY) - set(_MODEL_NAMES))
    extra = sorted(set(_MODEL_NAMES) - set(REGISTRY))
    assert not missing, f"registry keys without a _MODEL_NAMES entry: {missing}"
    assert not extra, f"_MODEL_NAMES entries with no registry key: {extra}"


@pytest.mark.asyncio
async def test_registration_gives_each_registry_key_one_active_version_and_is_idempotent():
    async with AsyncSessionLocal() as db:
        first = await register_runtime_models(db)
    async with AsyncSessionLocal() as db:
        second = await register_runtime_models(db)
    assert first == second
    assert set(first) == set(REGISTRY)
    assert len(set(first.values())) == len(REGISTRY)

    async with AsyncSessionLocal() as db:
        for key in REGISTRY:
            assert await active_model_version_id(db, key) == first[key]
        names = (await db.execute(select(ModelMetadata.name))).scalars().all()
        assert len(names) == len(set(names)), "duplicate ModelMetadata rows"
        versions = (await db.execute(select(ModelVersion))).scalars().all()
        assert len(versions) == len(REGISTRY)


@pytest.mark.asyncio
async def test_registry_change_refreshes_the_existing_version_instead_of_going_stale(monkeypatch):
    async with AsyncSessionLocal() as db:
        ids = await register_runtime_models(db)

    changed = dataclasses.replace(REGISTRY["qwen_llm"], model_id="Qwen/Qwen2.5-7B-Instruct")
    monkeypatch.setitem(REGISTRY, "qwen_llm", changed)

    async with AsyncSessionLocal() as db:
        again = await register_runtime_models(db)
        version = await db.get(ModelVersion, again["qwen_llm"])
        assert again["qwen_llm"] == ids["qwen_llm"], "same row is refreshed, not duplicated"
        assert version.configuration["model_id"] == "Qwen/Qwen2.5-7B-Instruct"
        assert version.artifact_path == "Qwen/Qwen2.5-7B-Instruct"


@pytest.mark.asyncio
async def test_retrained_local_artifact_refreshes_the_recorded_hash(monkeypatch, tmp_path):
    artifact = tmp_path / "lead_model.json"
    artifact.write_bytes(b"v1")
    monkeypatch.setattr(model_metadata, "_BACKEND_ROOT", tmp_path)
    monkeypatch.setitem(
        REGISTRY, "xgboost",
        dataclasses.replace(REGISTRY["xgboost"], model_id="local://lead_model.json"),
    )

    async with AsyncSessionLocal() as db:
        ids = await register_runtime_models(db)
        first_hash = (await db.get(ModelVersion, ids["xgboost"])).artifact_hash

    artifact.write_bytes(b"v2 retrained")
    async with AsyncSessionLocal() as db:
        ids = await register_runtime_models(db)
        refreshed = (await db.get(ModelVersion, ids["xgboost"])).artifact_hash

    assert first_hash and refreshed and refreshed != first_hash
