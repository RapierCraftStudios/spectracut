# SPDX-License-Identifier: AGPL-3.0-or-later
"""post-stream run progress (#478): VOD, asset, video, candidates, error, missed and finished

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-02 22:42:40.139426
"""

from collections.abc import Sequence

import sqlalchemy as sa
import sqlmodel.sql.sqltypes
from alembic import op

revision: str = "0019"
down_revision: str | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COLUMNS = ("vod_id", "asset_id", "video_id", "candidates", "error", "missed_at", "finished_at")


def upgrade() -> None:
    with op.batch_alter_table("poststreamrun") as batch_op:
        batch_op.add_column(
            sa.Column("vod_id", sqlmodel.sql.sqltypes.AutoString(length=32), nullable=True)
        )
        batch_op.add_column(sa.Column("asset_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("video_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("candidates", sa.Text(), server_default="[]", nullable=False))
        batch_op.add_column(
            sa.Column("error", sqlmodel.sql.sqltypes.AutoString(length=2000), nullable=True)
        )
        batch_op.add_column(sa.Column("missed_at", sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column("finished_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("poststreamrun") as batch_op:
        for name in reversed(COLUMNS):
            batch_op.drop_column(name)
