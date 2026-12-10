"""Disposable migration-chain regression tests."""
from __future__ import annotations

import os
import subprocess
import sys

import pytest

from sqlalchemy import create_engine, inspect, text


def _alembic(environment, *args):
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=os.path.dirname(os.path.dirname(__file__)),
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )


def _sqlite_environment(database_path):
    return {
        **os.environ,
        "APP_ENV": "development",
        "DATABASE_URL": f"sqlite+aiosqlite:///{database_path.as_posix()}",
        "SYNC_DATABASE_URL": f"sqlite:///{database_path.as_posix()}",
        "USE_SQLITE_FALLBACK": "false",
    }


def test_migrated_schema_matches_models_without_drift(tmp_path):
    """`alembic upgrade head` must produce exactly the schema the ORM expects."""
    from app.db.schema import schema_diffs

    database_path = tmp_path / "drift.db"
    result = _alembic(_sqlite_environment(database_path), "upgrade", "head")
    assert result.returncode == 0, result.stderr

    engine = create_engine(f"sqlite:///{database_path.as_posix()}")
    with engine.connect() as connection:
        diffs = schema_diffs(connection)
    assert diffs == [], f"migrations and models have drifted: {diffs}"


def test_ensure_schema_builds_empty_stamps_matching_and_rejects_drifted(tmp_path):
    from app.db.schema import SchemaError, ensure_schema_sync
    from app.db.session import Base

    # Empty database -> built through the migration chain; re-running is safe.
    empty_url = f"sqlite:///{(tmp_path / 'empty.db').as_posix()}"
    assert ensure_schema_sync(empty_url) == "upgraded"
    with create_engine(empty_url).connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert ensure_schema_sync(empty_url) == "upgraded"

    # Legacy create_all database with an identical schema -> stamped, not rebuilt.
    legacy_url = f"sqlite:///{(tmp_path / 'legacy.db').as_posix()}"
    Base.metadata.create_all(create_engine(legacy_url))
    assert ensure_schema_sync(legacy_url) == "stamped"

    # Legacy database whose schema differs from the models -> refuse loudly.
    broken_url = f"sqlite:///{(tmp_path / 'broken.db').as_posix()}"
    broken_engine = create_engine(broken_url)
    Base.metadata.create_all(broken_engine)
    with broken_engine.begin() as connection:
        connection.execute(text("DROP TABLE post_logs"))
    with pytest.raises(SchemaError):
        ensure_schema_sync(broken_url)


def test_complete_migration_chain_on_disposable_sqlite(tmp_path):
    database_path = tmp_path / "migration_regression.db"
    database_url = f"sqlite:///{database_path.as_posix()}"
    async_database_url = f"sqlite+aiosqlite:///{database_path.as_posix()}"
    environment = os.environ.copy()
    environment.update(
        {
            "APP_ENV": "development",
            "DATABASE_URL": async_database_url,
            "SYNC_DATABASE_URL": database_url,
            "USE_SQLITE_FALLBACK": "false",
        }
    )

    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "d1e2f3a4b5c6"],
        cwd=os.path.dirname(os.path.dirname(__file__)),
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr

    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(
            text(
                "CREATE UNIQUE INDEX model_metadata_name_key "
                "ON model_metadata (name)"
            )
        )

    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO model_metadata (id, name, model_type) "
                "VALUES ('model-1', 'migration test model', 'test')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO training_datasets (id, name, version, source, status) "
                "VALUES ('dataset-1', 'migration test dataset', 'v1', 'TEST', 'REGISTERED')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO training_runs (id, model_id, dataset_id, status) "
                "VALUES ('run-1', 'model-1', 'dataset-1', 'REGISTERED')"
            )
        )

    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=os.path.dirname(os.path.dirname(__file__)),
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr

    with engine.connect() as connection:
        inspector = inspect(connection)
        assert connection.execute(
            text("SELECT version_num FROM alembic_version")
        ).scalar_one() == "k7e9a1b3c5d7"
        assert len(inspector.get_table_names()) >= 20
        assert [
            constraint["name"]
            for constraint in inspector.get_unique_constraints("model_metadata")
        ] == ["uq_model_metadata_name"]
        assert not any(
            index["name"] == "model_metadata_name_key"
            for index in inspector.get_indexes("model_metadata")
        )
        assert "analytics_events" in inspector.get_table_names()
        assert "ad_copies" in inspector.get_table_names()
        training_run_fks = inspector.get_foreign_keys("training_runs")
        dataset_fk = next(
            fk for fk in training_run_fks
            if fk["constrained_columns"] == ["dataset_id"]
        )
        assert dataset_fk["referred_table"] == "training_datasets"
        assert dataset_fk["options"]["ondelete"].upper() == "SET NULL"
        training_run = connection.execute(
            text(
                "SELECT id, model_id, dataset_id, status "
                "FROM training_runs WHERE id = 'run-1'"
            )
        ).one()
        assert tuple(training_run) == ("run-1", "model-1", "dataset-1", "REGISTERED")

    with engine.connect() as connection:
        connection.execute(text("PRAGMA foreign_keys=ON"))
        connection.commit()
        connection.execute(text("DELETE FROM training_datasets WHERE id = 'dataset-1'"))
        connection.commit()
        assert connection.execute(
            text("SELECT dataset_id FROM training_runs WHERE id = 'run-1'")
        ).scalar_one() is None

    downgrade_cleanup = subprocess.run(
        [sys.executable, "-m", "alembic", "downgrade", "e1f2a3b4c5d6"],
        cwd=os.path.dirname(os.path.dirname(__file__)),
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert downgrade_cleanup.returncode == 0, downgrade_cleanup.stderr

    with engine.connect() as connection:
        inspector = inspect(connection)
        assert connection.execute(
            text("SELECT version_num FROM alembic_version")
        ).scalar_one() == "e1f2a3b4c5d6"
        assert any(
            index["name"] == "model_metadata_name_key" and index["unique"]
            for index in inspector.get_indexes("model_metadata")
        )

    downgrade_fk = subprocess.run(
        [sys.executable, "-m", "alembic", "downgrade", "-1"],
        cwd=os.path.dirname(os.path.dirname(__file__)),
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert downgrade_fk.returncode == 0, downgrade_fk.stderr

    with engine.connect() as connection:
        inspector = inspect(connection)
        dataset_fk = next(
            fk for fk in inspector.get_foreign_keys("training_runs")
            if fk["constrained_columns"] == ["dataset_id"]
        )
        dataset_column = next(
            column for column in inspector.get_columns("training_runs")
            if column["name"] == "dataset_id"
        )
        assert dataset_fk["options"]["ondelete"].upper() == "RESTRICT"
        assert dataset_column["nullable"] is True
        assert connection.execute(
            text("SELECT dataset_id FROM training_runs WHERE id = 'run-1'")
        ).scalar_one() is None

    upgrade_again = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=os.path.dirname(os.path.dirname(__file__)),
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert upgrade_again.returncode == 0, upgrade_again.stderr

    with engine.connect() as connection:
        assert connection.execute(
            text("SELECT version_num FROM alembic_version")
        ).scalar_one() == "k7e9a1b3c5d7"


@pytest.mark.skipif(
    not os.environ.get("TEST_POSTGRES_ADMIN_URL"),
    reason="set TEST_POSTGRES_ADMIN_URL (sync URL to the 'postgres' maintenance DB) to run",
)
def test_postgres_migration_chain_has_no_drift_and_round_trips():
    """Full chain on a scratch PostgreSQL database, created and dropped here.

    The admin URL is only used to CREATE/DROP a uniquely named database; no
    existing database is ever modified.
    """
    import uuid

    from sqlalchemy.engine import make_url

    from app.db.schema import schema_diffs

    admin_url = make_url(os.environ["TEST_POSTGRES_ADMIN_URL"])
    scratch = f"nexmarket_migtest_{uuid.uuid4().hex[:10]}"
    admin = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{scratch}"'))
    try:
        sync_url = admin_url.set(database=scratch)
        async_url = sync_url.set(drivername="postgresql+asyncpg")
        environment = {
            **os.environ,
            "APP_ENV": "development",
            "USE_SQLITE_FALLBACK": "false",
            "SYNC_DATABASE_URL": sync_url.render_as_string(hide_password=False),
            "DATABASE_URL": async_url.render_as_string(hide_password=False),
        }

        result = _alembic(environment, "upgrade", "head")
        assert result.returncode == 0, result.stderr

        engine = create_engine(sync_url)
        with engine.connect() as connection:
            assert schema_diffs(connection) == [], "PostgreSQL schema drifted from models"
            dataset_fk = next(
                fk for fk in inspect(connection).get_foreign_keys("training_runs")
                if fk["constrained_columns"] == ["dataset_id"]
            )
            assert dataset_fk["options"]["ondelete"].upper() == "SET NULL"

        for args in (("downgrade", "e1f2a3b4c5d6"), ("upgrade", "head")):
            result = _alembic(environment, *args)
            assert result.returncode == 0, result.stderr

        with engine.connect() as connection:
            assert schema_diffs(connection) == [], "drift after downgrade/upgrade round trip"
        engine.dispose()
    finally:
        with admin.connect() as connection:
            connection.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :name AND pid <> pg_backend_pid()"
                ),
                {"name": scratch},
            )
            connection.execute(text(f'DROP DATABASE IF EXISTS "{scratch}"'))
        admin.dispose()
