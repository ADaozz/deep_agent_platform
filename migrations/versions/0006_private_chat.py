"""Limit ordinary Agent chats and their run data to the owning principal."""

from alembic import op

revision = "0006_private_chat"
down_revision = "0005_context_archives"
branch_labels = None
depends_on = None

_OWNER = "NULLIF(current_setting('app.principal_id', true), '')"
_FILTERS = {
    "conversation.conversations": f"owner_principal_id = {_OWNER}",
    "conversation.branches": "EXISTS (SELECT 1 FROM conversation.conversations c "
                             "WHERE c.conversation_id = branches.conversation_id)",
    "conversation.message_nodes": "EXISTS (SELECT 1 FROM conversation.branches b "
                                  "WHERE b.branch_id = message_nodes.branch_id "
                                  "AND b.conversation_id = message_nodes.conversation_id)",
    "runtime.runs": f"principal_id = {_OWNER} AND EXISTS (SELECT 1 FROM conversation.branches b "
                    "WHERE b.branch_id = runs.branch_id AND b.conversation_id = runs.conversation_id "
                    "AND b.runtime_thread_id = runs.runtime_thread_id)",
    "runtime.run_events": "EXISTS (SELECT 1 FROM runtime.runs r WHERE r.run_id = run_events.run_id)",
    "runtime.run_commands": f"principal_id = {_OWNER} AND EXISTS (SELECT 1 FROM runtime.runs r "
                            "WHERE r.run_id = run_commands.run_id)",
}


def upgrade() -> None:
    for table, predicate in _FILTERS.items():
        op.execute(f"CREATE POLICY chat_owner ON {table} AS RESTRICTIVE USING ({predicate})")


def downgrade() -> None:
    for table in reversed(_FILTERS):
        op.execute(f"DROP POLICY chat_owner ON {table}")
