"""Composite tenant-scoped PKs on runtime_threads and run_leases to prevent cross-tenant existence oracles.

Revision ID: 0002_composite_runtime_pks
Revises: 0001_phase1_foundation
Create Date: 2026-12-10
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0002_composite_runtime_pks"
down_revision: str | Sequence[str] | None = "0001_phase1_foundation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE runtime.runtime_threads DROP CONSTRAINT runtime_threads_pkey;
        ALTER TABLE runtime.runtime_threads ADD PRIMARY KEY (tenant_id, runtime_thread_id);

        ALTER TABLE runtime.run_leases DROP CONSTRAINT run_leases_pkey;
        ALTER TABLE runtime.run_leases ADD PRIMARY KEY (tenant_id, thread_id);
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE runtime.run_leases DROP CONSTRAINT run_leases_pkey;
        ALTER TABLE runtime.run_leases ADD PRIMARY KEY (thread_id);

        ALTER TABLE runtime.runtime_threads DROP CONSTRAINT runtime_threads_pkey;
        ALTER TABLE runtime.runtime_threads ADD PRIMARY KEY (runtime_thread_id);
        """
    )
