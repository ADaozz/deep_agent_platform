"""Add group message reactions metadata table with PostgreSQL RLS.

Revision ID: 0024_group_message_reactions
Revises: 0023_groups_and_quotas
Create Date: 2026-12-14
"""

from __future__ import annotations

from alembic import op

revision = "0024_group_message_reactions"
down_revision = "0023_groups_and_quotas"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE collab.message_reactions (
            group_id TEXT NOT NULL REFERENCES collab.groups(group_id) ON DELETE CASCADE,
            node_id TEXT NOT NULL REFERENCES conversation.message_nodes(node_id) ON DELETE CASCADE,
            tenant_id TEXT NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            reactor_kind TEXT NOT NULL CHECK (reactor_kind IN ('user', 'agent')),
            reactor_id TEXT NOT NULL,
            reactor_name TEXT NOT NULL,
            emoji TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (node_id, reactor_kind, reactor_id, emoji)
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_collab_message_reactions_group ON collab.message_reactions(tenant_id, group_id, node_id, created_at)"
    )
    op.execute("ALTER TABLE collab.message_reactions ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE collab.message_reactions FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY tenant_isolation ON collab.message_reactions
        USING (tenant_id = current_setting('app.tenant_id', true))
        WITH CHECK (tenant_id = current_setting('app.tenant_id', true))
        """
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON collab.message_reactions TO dap_app")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS collab.message_reactions")
