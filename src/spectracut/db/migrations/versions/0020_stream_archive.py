# SPDX-License-Identifier: AGPL-3.0-or-later
"""stream archive ops and recap trigger (#479): post-stream run columns and archiveapproval

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-02 23:59:28.306503
"""

from collections.abc import Sequence

import sqlalchemy as sa
import sqlmodel.sql.sqltypes
from alembic import op

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "archiveapproval",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("run_id", sa.Integer(), nullable=False),
        sa.Column("approved_by", sqlmodel.sql.sqltypes.AutoString(length=64), nullable=False),
        sa.Column("approved_at", sa.DateTime(), nullable=False),
        sa.Column("payload_hash", sqlmodel.sql.sqltypes.AutoString(length=64), nullable=False),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["poststreamrun.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("archiveapproval", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_archiveapproval_run_id"), ["run_id"], unique=False)

    with op.batch_alter_table("poststreamrun", schema=None) as batch_op:
        batch_op.add_column(sa.Column("story", sa.Text(), server_default="[]", nullable=False))
        batch_op.add_column(sa.Column("archive", sa.Text(), server_default="{}", nullable=False))
        batch_op.add_column(
            sa.Column("archive_hash", sqlmodel.sql.sqltypes.AutoString(length=64), nullable=True)
        )
        batch_op.add_column(
            sa.Column("archive_result", sa.Text(), server_default="{}", nullable=False)
        )
        batch_op.add_column(sa.Column("archive_applied_at", sa.DateTime(), nullable=True))
        batch_op.add_column(
            sa.Column("archive_error", sqlmodel.sql.sqltypes.AutoString(length=2000), nullable=True)
        )
        batch_op.add_column(sa.Column("recap", sa.Text(), server_default="{}", nullable=False))
        batch_op.add_column(sa.Column("recap_deadline_at", sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column("recap_missed_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("poststreamrun", schema=None) as batch_op:
        batch_op.drop_column("recap_missed_at")
        batch_op.drop_column("recap_deadline_at")
        batch_op.drop_column("recap")
        batch_op.drop_column("archive_error")
        batch_op.drop_column("archive_applied_at")
        batch_op.drop_column("archive_result")
        batch_op.drop_column("archive_hash")
        batch_op.drop_column("archive")
        batch_op.drop_column("story")

    with op.batch_alter_table("archiveapproval", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_archiveapproval_run_id"))

    op.drop_table("archiveapproval")
