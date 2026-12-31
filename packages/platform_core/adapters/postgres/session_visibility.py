"""Live scope for queries against an execution conversation aliased as c, with parameter pid."""

MANAGED_SESSION_ACCESS = """
    c.manager_kind = 'group_agent'
    AND c.owner_principal_id = :pid AND c.execution_policy->>'initiator_principal_id' = :pid
    AND EXISTS (
        SELECT 1 FROM collab.groups mg
        JOIN collab.group_members gm USING (tenant_id, group_id)
        JOIN identity.memberships m ON m.tenant_id = gm.tenant_id AND m.principal_id = gm.principal_id
        JOIN identity.users u ON u.principal_id = m.principal_id AND u.is_active
        JOIN identity.tenants t ON t.tenant_id = m.tenant_id AND t.status = 'active'
        JOIN identity.workspaces ws ON ws.tenant_id = mg.tenant_id AND ws.workspace_id = mg.workspace_id
        WHERE mg.tenant_id = c.tenant_id AND mg.group_id = c.manager_group_id AND NOT mg.archived
          AND gm.principal_id = :pid AND mg.workspace_id = c.workspace_id
          AND (ws.kind <> 'personal' OR ws.owner_principal_id = :pid)
          AND mg.project_id IS NOT DISTINCT FROM c.project_id
          AND (mg.project_id IS NULL OR EXISTS (
              SELECT 1 FROM identity.projects p
              JOIN identity.project_members pm USING (tenant_id, project_id)
              WHERE p.tenant_id = mg.tenant_id AND p.project_id = mg.project_id AND NOT p.archived
                AND p.workspace_id = mg.workspace_id AND pm.principal_id = :pid
          ))
    )
"""
