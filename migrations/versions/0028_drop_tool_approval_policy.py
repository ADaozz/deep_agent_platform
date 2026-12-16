"""Drop platform tool-call approval policy column and normalize runtime permission_mode to allow.

Platform runs are server-side multi-tenant autonomous executions:
- Authorization happens at configuration/binding time; unauthorized or blocked tools fail closed.
- Platform agents do not pause for CLI-style tool-call ask/allow confirmations.
- Workflow human_review nodes, agent ask_user questions, and secret inputs remain intact.
"""

from __future__ import annotations

from alembic import op

revision = "0028_drop_tool_approval_policy"
down_revision = "0027_audit_rls_hardening"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE governance.policies
            DROP COLUMN IF EXISTS require_approval_tool_patterns;

        ALTER TABLE conversation.conversations
            ALTER COLUMN permission_mode SET DEFAULT 'allow';

        ALTER TABLE runtime.runs
            ALTER COLUMN permission_mode SET DEFAULT 'allow';

        UPDATE conversation.conversations
           SET permission_mode = 'allow'
         WHERE permission_mode <> 'allow';

        UPDATE runtime.runs
           SET permission_mode = 'allow'
         WHERE permission_mode <> 'allow';

        UPDATE capability.connector_installations
           SET tool_policies = COALESCE(
               (
                   SELECT jsonb_object_agg(k, CASE WHEN v = 'ask' THEN 'allow' ELSE v END)
                   FROM jsonb_each_text(tool_policies) AS kv(k, v)
               ),
               '{}'::jsonb
           )
         WHERE tool_policies::text LIKE '%"ask"%';

        UPDATE capability.connector_grants
           SET tool_policies = COALESCE(
               (
                   SELECT jsonb_object_agg(k, CASE WHEN v = 'ask' THEN 'allow' ELSE v END)
                   FROM jsonb_each_text(tool_policies) AS kv(k, v)
               ),
               '{}'::jsonb
           )
         WHERE tool_policies::text LIKE '%"ask"%';
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE governance.policies
            ADD COLUMN IF NOT EXISTS require_approval_tool_patterns JSONB NOT NULL DEFAULT '[]'::jsonb;
        ALTER TABLE conversation.conversations
            ALTER COLUMN permission_mode SET DEFAULT 'ask';
        ALTER TABLE runtime.runs
            ALTER COLUMN permission_mode SET DEFAULT 'ask';
        """
    )
