"""Remove duplicate model-metadata name uniqueness."""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f2a4c6e8b0d1"
down_revision: Union[str, None] = "e1f2a3b4c5d6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_LEGACY_NAME = "model_metadata_name_key"
_CURRENT_NAME = "uq_model_metadata_name"


def _unique_constraint_names(bind) -> set[str]:
    return {
        constraint["name"]
        for constraint in sa.inspect(bind).get_unique_constraints("model_metadata")
        if constraint["name"]
    }


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        names = _unique_constraint_names(bind)
        if _LEGACY_NAME in names and _CURRENT_NAME in names:
            op.drop_constraint(_LEGACY_NAME, "model_metadata", type_="unique")
        elif _LEGACY_NAME in names:
            op.execute(sa.text(
                "ALTER TABLE model_metadata "
                f"RENAME CONSTRAINT {_LEGACY_NAME} TO {_CURRENT_NAME}"
            ))
        return

    indexes = {
        index["name"]: index
        for index in sa.inspect(bind).get_indexes("model_metadata")
        if index.get("unique")
    }
    if _LEGACY_NAME in indexes:
        op.drop_index(_LEGACY_NAME, table_name="model_metadata")


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        names = _unique_constraint_names(bind)
        if _LEGACY_NAME not in names and _CURRENT_NAME in names:
            op.create_unique_constraint(_LEGACY_NAME, "model_metadata", ["name"])
        return

    indexes = {
        index["name"]: index
        for index in sa.inspect(bind).get_indexes("model_metadata")
        if index.get("unique")
    }
    if _LEGACY_NAME not in indexes:
        op.create_index(
            _LEGACY_NAME,
            "model_metadata",
            ["name"],
            unique=True,
        )
