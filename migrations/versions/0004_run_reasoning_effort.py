"""Persist per-run reasoning effort from the PromptBox hold gesture.

Revision ID: 0004_run_reasoning_effort
Revises: 0003_phase2_web_agent_artifact
Create Date: 2026-12-10
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_run_reasoning_effort"
down_revision: str | Sequence[str] | None = "0003_phase2_web_agent_artifact"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "runs",
        sa.Column("reasoning_effort", sa.String(length=32), nullable=False, server_default="default"),
        schema="runtime",
    )


def downgrade() -> None:
    op.drop_column("runs", "reasoning_effort", schema="runtime")
