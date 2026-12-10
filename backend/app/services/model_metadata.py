"""Idempotent database registration for the runtime model registry."""
from __future__ import annotations

import hashlib
import logging
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ai.model_registry import ModelSpec, REGISTRY
from app.models.models import ModelMetadata, ModelVersion

logger = logging.getLogger(__name__)

_BACKEND_ROOT = Path(__file__).resolve().parents[2]

_MODEL_NAMES = {
    "qwen_llm": "Qwen2.5-3B-Instruct",
    "qwen_vl": "Qwen2.5-VL-3B-Instruct",
    "sdxl": "Stable Diffusion XL",
    "distilbert": "XLM-RoBERTa Sentiment (multilingual)",
    "xgboost": "XGBoost",
    "lstm": "PyTorch LSTM",
}


def _artifact_metadata(spec: ModelSpec) -> tuple[str | None, str | None, str]:
    if not spec.model_id.startswith("local://"):
        return None, None, "HUGGINGFACE"

    path = (_BACKEND_ROOT / spec.model_id.removeprefix("local://")).resolve()
    if not path.is_file():
        return str(path), None, "UNKNOWN"

    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return str(path), digest, "LOCAL_ARTIFACT"


def _version_for(spec: ModelSpec) -> str:
    return "artifact" if spec.model_id.startswith("local://") else "configured"


async def _canonical_model_metadata(db: AsyncSession, name: str) -> ModelMetadata | None:
    """Collapse duplicate registry rows into a single canonical record."""
    rows = (await db.execute(
        select(ModelMetadata)
        .where(ModelMetadata.name == name)
        .order_by(ModelMetadata.created_at.asc())
    )).scalars().all()
    if not rows:
        return None
    canonical = rows[0]
    if len(rows) > 1:
        for duplicate in rows[1:]:
            for version in duplicate.versions:
                version.model_id = canonical.id
            await db.delete(duplicate)
        await db.flush()
    return canonical


def _refresh_registry_drift(
    version: ModelVersion,
    registry_key: str,
    configuration: dict,
    artifact_path: str,
    artifact_hash: str | None,
    source: str,
) -> None:
    """Keep a registry-managed version row truthful when the registry changes.

    The version label is constant ("configured" / "artifact"), so without this a
    changed registry model_id, or a retrained local artifact, left the row
    claiming the old model and the old file hash. Only fields the registry owns
    are compared; status is never touched (someone may have retired the row).
    """
    current = dict(version.configuration or {})
    owned = ("registry_key", "model_id", "model_type", "use_4bit")
    config_drift = any(current.get(key) != configuration[key] for key in owned)
    hash_drift = artifact_hash is not None and version.artifact_hash != artifact_hash
    path_drift = version.artifact_path != artifact_path
    if not (config_drift or hash_drift or path_drift):
        return
    version.configuration = {**current, **configuration}
    version.artifact_path = artifact_path
    version.source = source
    if artifact_hash is not None:
        version.artifact_hash = artifact_hash
    logger.info(
        "model_registry_drift_refreshed registry_key=%s config=%s hash=%s path=%s",
        registry_key, config_drift, hash_drift, path_drift,
    )


async def register_runtime_models(db: AsyncSession) -> dict[str, str]:
    """Register the current runtime registry without creating duplicates."""
    version_ids: dict[str, str] = {}
    for registry_key, spec in REGISTRY.items():
        name = _MODEL_NAMES.get(registry_key, registry_key)
        model = await _canonical_model_metadata(db, name)
        if model is None:
            model = ModelMetadata(
                name=name,
                model_type=spec.model_type,
                framework="PyTorch" if spec.model_type in {"causal_lm", "vision_lm", "diffusion", "classifier", "lstm"} else "XGBoost" if spec.model_type == "xgboost" else "Python",
                description=spec.description,
            )
            db.add(model)
            await db.flush()

        version = _version_for(spec)
        existing = (await db.execute(
            select(ModelVersion).where(
                ModelVersion.model_id == model.id,
                ModelVersion.version == version,
            )
        )).scalar_one_or_none()
        artifact_path, artifact_hash, source = _artifact_metadata(spec)
        configuration = {
            "registry_key": registry_key,
            "model_id": spec.model_id,
            "model_type": spec.model_type,
            "use_4bit": spec.use_4bit,
        }
        if existing is None:
            existing = ModelVersion(
                model_id=model.id,
                version=version,
                artifact_path=artifact_path or spec.model_id,
                artifact_hash=artifact_hash,
                source=source,
                framework=model.framework,
                configuration=configuration,
                status="ACTIVE",
            )
            db.add(existing)
            await db.flush()
        else:
            _refresh_registry_drift(
                existing, registry_key, configuration,
                artifact_path or spec.model_id, artifact_hash, source,
            )
        version_ids[registry_key] = existing.id

    await db.commit()
    return version_ids


async def active_model_version_id(db: AsyncSession, registry_key: str) -> str | None:
    name = _MODEL_NAMES.get(registry_key, registry_key)
    statement = (
        select(ModelVersion.id)
        .join(ModelMetadata, ModelMetadata.id == ModelVersion.model_id)
        .where(ModelMetadata.name == name, ModelVersion.status == "ACTIVE")
        .order_by(ModelVersion.created_at.desc())
        .limit(1)
    )
    result = await db.execute(statement)
    version_id = result.scalar_one_or_none()
    if version_id is not None:
        return version_id

    # ASGI lifespan hooks are not guaranteed to run in lightweight workers or
    # tests using a direct transport, so keep provenance registration lazy too.
    if registry_key not in REGISTRY:
        return None
    await register_runtime_models(db)
    result = await db.execute(statement)
    version_id = result.scalar_one_or_none()
    return version_id
