"""Project only actionable events under the caller's RLS scope."""

from packages.platform_core.adapters.postgres.db import PostgresRepository
from packages.platform_core.adapters.postgres.records import record
from packages.platform_core.domain.attention import AttentionItem
from packages.platform_core.domain.connectors import CONNECTOR_CAPABILITY_PREFIX
from packages.platform_core.domain.tenancy import TenantContext

# Filter candidates before checking branch recency. A later completed run suppresses a failure.
_RUNS = """
    SELECT 'run:' || r.run_id AS item_id,
           CASE WHEN r.status = 'FAILED' THEN 'run_failed' ELSE 'human_input' END AS kind,
           CASE WHEN jsonb_typeof(r.pending_interaction #> '{prompt,title}') = 'string'
                THEN trim(r.pending_interaction #>> '{prompt,title}') ELSE '' END AS subject,
           r.updated_at, jsonb_build_object(
               'run_id', r.run_id, 'conversation_id', c.conversation_id,
               'conversation_title', coalesce(nullif(c.title, ''), '未命名对话'),
               'branch_id', b.branch_id, 'branch_name', CASE WHEN b.is_default THEN '主干' ELSE b.name END
           ) AS target
    FROM runtime.runs r
    JOIN conversation.conversations c USING (tenant_id, conversation_id)
    JOIN conversation.branches b USING (tenant_id, conversation_id, branch_id)
    WHERE r.tenant_id = :tid AND r.principal_id = :pid AND r.status IN ('WAITING_INPUT', 'FAILED')
      AND NOT b.archived AND c.status <> 'deleted'
      AND NOT EXISTS (
          SELECT 1 FROM runtime.runs newer
          WHERE newer.tenant_id = r.tenant_id AND newer.branch_id = r.branch_id AND newer.principal_id = :pid
            AND (newer.created_at, newer.run_id) > (r.created_at, r.run_id)
      )
      AND (r.status <> 'FAILED' OR NOT EXISTS (
          SELECT 1 FROM runtime.attention_dismissals d WHERE d.tenant_id = :tid
            AND d.principal_id = :pid AND d.item_id = 'run:' || r.run_id
      ))
    ORDER BY r.updated_at DESC, r.run_id LIMIT 50
"""

_CONNECTIONS = """
    SELECT 'conn:' || cc.connection_id, 'connector_auth', cd.display_name, cc.updated_at,
           jsonb_build_object('installation_id', ci.installation_id)
    FROM capability.connector_connections cc
    JOIN capability.connector_installations ci USING (tenant_id, installation_id)
    JOIN capability.connector_definitions cd USING (tenant_id, definition_id)
    WHERE cc.tenant_id = :tid AND cc.principal_id = :pid AND cc.revoked_at IS NULL
      AND cc.status IN ('expired', 'error') AND ci.enabled AND ci.revoked_at IS NULL
      AND cd.enabled AND cd.deleted_at IS NULL
      AND EXISTS (
          SELECT 1 FROM runtime.runs r
          JOIN conversation.conversations c USING (tenant_id, conversation_id)
          WHERE r.tenant_id = :tid AND r.principal_id = :pid AND c.status <> 'deleted'
            AND r.status IN ('RUNNING', 'WAITING_APPROVAL', 'WAITING_INPUT', 'FAILED')
            AND r.updated_at >= now() - interval '24 hours'
            AND (r.connector_calls ? (:prefix || ci.installation_id)
                 OR r.connector_calls ? ci.installation_id
                 OR strpos(lower(r.error_message), lower(ci.installation_id)) > 0
                 OR strpos(lower(r.error_message), lower(nullif(cd.slug, ''))) > 0)
      )
    ORDER BY cc.updated_at DESC, cc.connection_id LIMIT 10
"""

_REVIEWS = """
    SELECT 'wfr:' || r.workflow_run_id,
           CASE WHEN r.status = 'WAITING_INPUT' THEN 'human_input' ELSE 'approval' END,
           coalesce(nullif(r.dsl_snapshot->>'name', ''), '工作流'), r.updated_at,
           jsonb_build_object('workflow_id', r.workflow_id, 'workflow_run_id', r.workflow_run_id)
    FROM workflow.runs r JOIN workflow.workflows w USING (tenant_id, workflow_id)
    WHERE r.tenant_id = :tid AND r.principal_id = :pid AND r.status IN ('WAITING_APPROVAL', 'WAITING_INPUT')
    ORDER BY r.updated_at DESC, r.workflow_run_id LIMIT 50
"""

_PENDING = f"({_RUNS}) UNION ALL ({_CONNECTIONS}) UNION ALL ({_REVIEWS}) ORDER BY updated_at DESC, item_id LIMIT 50"


class PostgresAttentionInbox(PostgresRepository):
    def pending(self, ctx: TenantContext) -> list[AttentionItem]:
        rows = self._db.rows(ctx, _PENDING, reuse_plan=True, tid=ctx.tenant_id, pid=ctx.principal_id,
                             prefix=CONNECTOR_CAPABILITY_PREFIX)
        return [record(AttentionItem, row, tenant_id=ctx.tenant_id, principal_id=ctx.principal_id) for row in rows]

    def dismiss_failure(self, ctx: TenantContext, run_id: str) -> bool:
        return self._db.execute(ctx, """
            INSERT INTO runtime.attention_dismissals (tenant_id, principal_id, item_id, dismissed_at)
            SELECT tenant_id, principal_id, 'run:' || run_id, now() FROM runtime.runs
            WHERE tenant_id = :tid AND principal_id = :pid AND run_id = :rid AND status = 'FAILED'
            ON CONFLICT (tenant_id, principal_id, item_id) DO UPDATE SET dismissed_at = now()
        """, tid=ctx.tenant_id, pid=ctx.principal_id, rid=run_id) > 0
