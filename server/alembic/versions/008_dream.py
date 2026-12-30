"""Add tables for Dream, the memory lifecycle engine.

Revision ID: 008
Revises: 007
Create Date: 2026-12-30
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "008"
down_revision: Union[str, None] = "007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "dream_decisions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("run_id", sa.Uuid(), nullable=True),
        sa.Column("user_id", sa.String(512), nullable=False, server_default=""),
        sa.Column("bucket", sa.String(1024), nullable=False, server_default=""),
        sa.Column("action", sa.String(16), nullable=False),
        sa.Column("memory_id", sa.String(64), nullable=False),
        sa.Column("target_id", sa.String(64), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("reason", sa.Text(), nullable=False, server_default=""),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0"),
        sa.Column("memory_hash", sa.String(64), nullable=False, server_default=""),
        sa.Column("target_hash", sa.String(64), nullable=False, server_default=""),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_by", sa.String(16), nullable=False, server_default=""),
    )
    for column in ("run_id", "memory_id", "target_id", "status", "created_at"):
        op.create_index(f"ix_dream_decisions_{column}", "dream_decisions", [column])

    op.create_table(
        "dream_checks",
        sa.Column("memory_id", sa.String(64), primary_key=True),
        sa.Column("text_hash", sa.String(64), nullable=False, server_default=""),
        sa.Column("outcome", sa.String(16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )

    op.create_table(
        "dream_runs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="running"),
        sa.Column("scope", sa.JSON(), nullable=False),
        sa.Column("stats", sa.JSON(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_dream_runs_status", "dream_runs", ["status"])
    op.create_index("ix_dream_runs_started_at", "dream_runs", ["started_at"])


def downgrade() -> None:
    op.drop_table("dream_runs")
    op.drop_table("dream_checks")
    op.drop_table("dream_decisions")
