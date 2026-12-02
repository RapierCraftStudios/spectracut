# SPDX-License-Identifier: AGPL-3.0-or-later
"""assets belong to a workspace project

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-02 19:02:11.512004
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FK = "fk_asset_project_id_project"


def upgrade() -> None:
    with op.batch_alter_table("asset", schema=None) as batch_op:
        batch_op.add_column(sa.Column("project_id", sa.Integer(), nullable=True))
    # Every existing asset goes under the default workspace project made by 0015.
    op.execute(
        sa.text("UPDATE asset SET project_id = (SELECT id FROM project WHERE slug = 'default')")
    )
    with op.batch_alter_table("asset", schema=None) as batch_op:
        batch_op.alter_column("project_id", existing_type=sa.Integer(), nullable=False)
        batch_op.create_index(batch_op.f("ix_asset_project_id"), ["project_id"], unique=False)
        batch_op.create_foreign_key(FK, "project", ["project_id"], ["id"])


def downgrade() -> None:
    with op.batch_alter_table("asset", schema=None) as batch_op:
        batch_op.drop_constraint(FK, type_="foreignkey")
        batch_op.drop_index(batch_op.f("ix_asset_project_id"))
        batch_op.drop_column("project_id")
