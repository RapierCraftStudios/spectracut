# SPDX-License-Identifier: AGPL-3.0-or-later
"""workspace projects: the video-level project becomes Video under a default workspace Project

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-02 18:07:29.408787
"""

from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
import sqlmodel.sql.sqltypes
from alembic import op

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# The video-level table is renamed, not rebuilt: SQLite >= 3.26 rewrites the foreign keys of
# scriptversion, takemark, render, publication, rankobservation and searchtrafficshare to video(id).
DEFAULT_SLUG = "default"
DEFAULT_NAME = "Default"
VIDEO_FK = "fk_video_project_id_project"


def upgrade() -> None:
    with op.batch_alter_table("project", schema=None) as batch_op:
        batch_op.drop_index("ix_project_slug")
    op.rename_table("project", "video")
    with op.batch_alter_table("video", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_video_slug"), ["slug"], unique=True)

    project = op.create_table(
        "project",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sqlmodel.sql.sqltypes.AutoString(length=200), nullable=False),
        sa.Column("voice_guide", sa.Text(), nullable=False),
        sa.Column("house_style", sa.Text(), nullable=False),
        sa.Column("audience", sa.Text(), nullable=False),
        sa.Column("goals", sa.Text(), nullable=False),
        sa.Column("platform_accounts", sa.Text(), nullable=False),
        sa.Column("sources", sa.Text(), nullable=False),
        sa.Column("slug", sqlmodel.sql.sqltypes.AutoString(length=220), nullable=False),
        sa.Column("created_at", sqlmodel.sql.sqltypes.UTCDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("project", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_project_slug"), ["slug"], unique=True)
    assert project is not None
    op.bulk_insert(
        project,
        [
            {
                "name": DEFAULT_NAME,
                "slug": DEFAULT_SLUG,
                "voice_guide": "",
                "house_style": "",
                "audience": "",
                "goals": "[]",
                "platform_accounts": "{}",
                "sources": "[]",
                "created_at": datetime.now(UTC),
            }
        ],
    )

    with op.batch_alter_table("video", schema=None) as batch_op:
        batch_op.add_column(sa.Column("project_id", sa.Integer(), nullable=True))
    op.execute(
        sa.text(
            "UPDATE video SET project_id = (SELECT id FROM project WHERE slug = :slug)"
        ).bindparams(slug=DEFAULT_SLUG)
    )
    with op.batch_alter_table("video", schema=None) as batch_op:
        batch_op.alter_column("project_id", existing_type=sa.Integer(), nullable=False)
        batch_op.create_index(batch_op.f("ix_video_project_id"), ["project_id"], unique=False)
        batch_op.create_foreign_key(VIDEO_FK, "project", ["project_id"], ["id"])


def downgrade() -> None:
    with op.batch_alter_table("video", schema=None) as batch_op:
        batch_op.drop_constraint(VIDEO_FK, type_="foreignkey")
        batch_op.drop_index(batch_op.f("ix_video_project_id"))
        batch_op.drop_column("project_id")
    with op.batch_alter_table("project", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_project_slug"))
    op.drop_table("project")

    with op.batch_alter_table("video", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_video_slug"))
    op.rename_table("video", "project")
    with op.batch_alter_table("project", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_project_slug"), ["slug"], unique=True)
