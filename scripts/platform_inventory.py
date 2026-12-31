"""Regenerate the group-operation matrix offline with python -m scripts.platform_inventory."""

import ast
from pathlib import Path

from packages.platform_core.application.platform_capability_catalog import discover_capabilities

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "docs/product/platform-operations.md"
WEB = ROOT / "apps/web/src"
API = ROOT / "apps/api"

# Entries identify the nearest real screen. The API can also back page loads and internal events.
SCREENS = {
    "登录": ("登录页", "features/auth/AuthScreen"),
    "账户": ("侧栏底部 → 账户与设置", "components/chat/SidebarUserMenu"),
    "资料卡": ("账户与设置 → 个人信息 → 个人资料", "features/profile/ProfileModal"),
    "记忆": ("设置 → 记忆", "features/settings/SettingsModal"),
    "技能": ("设置 → 扩展能力 → 技能", "features/capabilities/SkillsPanel"),
    "连接": ("设置 → 扩展能力 → 连接的服务", "features/capabilities/ConnectorsPanel"),
    "凭证": ("设置 → 高级与管理 → 凭证保险库", "features/capabilities/CredentialsPanel"),
    "模型": ("设置 → 高级与管理 → 模型服务", "features/capabilities/ModelsPanel"),
    "管理": ("设置 → 组织与项目权限 → 选择作用域", "features/management/ScopeManagementModal"),
    "引用": ("管理 → 选项目 → 选资源类别 → 授权引用", "features/management/ResourceLinksSection"),
    "项目": ("侧栏 → 项目 → 新建或打开项目菜单", "features/projects/ProjectsHomeView"),
    "配置": ("项目 → 项目配置", "features/projects/ProjectDrawer"),
    "资料": ("侧栏 → 资料 → 文件", "features/knowledge/LibraryHomeView"),
    "成员": ("管理 → 选择组织或项目 → 成员与权限", "features/management/ScopeManagementModal"),
    "策略": ("管理 → 选择组织或项目 → 安全策略", "features/management/ScopeManagementModal"),
    "库文档": ("群消息 → 打开已有的知识库资源卡片 → 检索范围", "components/chat/groupResourceNavigation"),
    "知识库": ("管理 → 知识库", "features/management/ScopeManagementModal"),
    "对话": ("侧栏 → 新建或打开对话", "components/chat/WorkspaceApp"),
    "成果": ("对话 → 消息中的成果", "components/chat/ArtifactInspector"),
    "分支": ("对话 → 分支导航", "features/conversation-graph/BranchNavigation"),
    "待办": ("通知中心 → 待处理", "features/attention/AttentionCenter"),
    "群聊": ("侧栏 → 群聊", "features/groups/GroupsHomeView"),
    "邀请": ("打开收到的邀请链接", "features/groups/GroupInviteJoinView"),
    "群管理": ("群聊 → 操作菜单 → 管理群聊", "features/groups/GroupManageModal"),
    "群消息": ("群聊 → 打开目标群", "features/groups/GroupChatView"),
    "群成员": ("群消息 → 成员与配置", "features/groups/GroupDrawer"),
    "团队": ("群成员 → 添加团队或角色成员", "features/groups/GroupAgentModals"),
    "活动": ("群消息 → 群组活动", "features/groups/GroupActivityPanel"),
    "托管": ("群组活动 → 托管会话 → 打开会话", "components/chat/ManagedSession"),
    "工作流": ("侧栏 → 工作流", "features/workflows/WorkflowsHomeView"),
    "编排": ("工作流 → 打开目标工作流", "features/workflows/WorkflowCanvasDrawer"),
    "运行": ("编排 → 运行历史 → 选择运行", "features/workflows/WorkflowRunsTabView"),
    "接入": ("编排 → 发布 → API 接入与密钥", "features/workflows/WorkflowTopToolbar"),
    "计划": ("编排 → 发布 → 环境与定时设置", "features/workflows/WorkflowTopToolbar"),
}

# Human decisions are deliberately explicit. A route name never grants an executable tool.
# Keyed by router or handler. All exceptions override the module's normal screen and boundary.
MANUAL = {
    "accounts": ("资料卡", "本人资料与身份"),
    "health": ("接口", "运维探活"),
    "auth": ("登录", "本人注册、认证或客户端续期"),
    "logout": ("账户", "本人退出登录"),
    "development": ("接口", "仅 dev_token_enabled 时挂载，开发身份签发"),
    "attention": ("待办", "个人通知、活动或人工处置"),
    "connectors": ("连接", "连接配置和账号授权需本人核对"),
    "credentials": ("凭证", "凭证和浏览器会话仅本人或获授权者管理"),
    "conversations": ("对话", "原会话内容与操作由用户控制"),
    "run_events": ("对话", "原运行事件与执行过程留在对话"),
    "runs": ("对话", "普通运行由原会话控制"),
    "submit_human_input": ("对话", "由被请求人补充输入或确认"),
    "files": ("资料", "个人文件、下载与删除由用户处理"),
    "governance": ("管理", "组织或项目治理，需核对权限与变更对象"),
    "groups": ("群成员", "成员、配置与授权范围由用户管理"),
    "knowledge": ("知识库", "来源、共享范围和索引维护由用户核对"),
    "sources": ("对话", "引用归属原运行"),
    "memory": ("记忆", "群聊不可读写个人记忆"),
    "model_configs": ("模型", "供应商、密钥与计费由用户管理"),
    "projects": ("管理", "项目成员、角色和归属由用户确认"),
    "list_projects": ("项目", "群聊不枚举其他项目"),
    "delete_project": ("管理", "删除项目需人工确认"),
    "resource_links": ("引用", "跨范围授权需资源方确认"),
    "skills": ("技能", "技能版本、代码与启用状态由用户管理"),
    "tenants": ("管理", "成员与组织边界由用户控制"),
    "create_tenant": ("账户", "本人选择新建组织空间"),
    "complete_connector_oauth": ("连接", "仅外部账号授权后的 OAuth 回调"),
    "list_workspaces": ("账户", "群聊只能查当前空间，不能枚举"),
    "complete_versioned_task": ("接口", "业务审批由授权审核人确认"),
    "respond_versioned_human_review": ("接口", "业务审核由授权审核人确认"),
    "workflow_invoke": ("接口", "版本化业务接入，由获授权调用方操作"),
    "get_version_contract_schema": ("接入", "版本化业务契约"),
    "workflows": ("编排", "编排界面专用操作，无对应群聊工具"),
    "publish_workflow": ("编排", "用户核对后发布"),
    "rename_workflow_version": ("编排", "人工管理正式版本"),
    "delete_workflow": ("工作流", "永久删除工作流需本人确认"),
    "archive_workflow": ("工作流", "归档影响可用性"),
    "run_single_workflow_node": ("编排", "单节点调试由用户发起"),
    "update_workflow_draft": ("编排", "仅支持带版本校验的增量修改"),
    "recover_workflow_node_credential": ("运行", "凭证恢复需本人操作"),
}

for names, screen, reason in (
    ("get_org_policy update_org_policy get_project_policy update_project_policy", "策略", "安全策略只由授权人员核定"),
    (("list_members add_member update_member_role add_project_member update_project_member_role "
     "remove_project_member"), "成员", "成员与角色管理需人工确认"),
    ("include upload remove retry_index", "库文档", "来源、共享范围和索引维护由用户核对"),
    ("graph_nodes compare_branches commit_reference update_branch fork_branch", "分支", "分支原文和修改由用户控制"),
    ("takeover_conversation redelegate_conversation", "托管", "发起人决定控制权"),
    ("list_artifacts get_artifact preview_artifact download_artifact", "成果", "用户查看原成果或保存文件"),
    ("list_groups create_group", "群聊", "跨群列表仅供本人"),
    ("preview_group_invite accept_group_invite", "邀请", "邀请令牌仅供受邀人"),
    ("create_group_invite dissolve_group", "群管理", "人工确认访问范围"),
    (("list_group_presets list_custom_roles create_custom_role delete_custom_role list_custom_teams create_custom_team "
     "update_custom_team delete_custom_team apply_team_preset"), "团队", "角色库和团队由用户管理"),
    ("list_group_messages resolve_group_block stream_group_events stop_group_tasks", "群消息", "原群消息与全群控制"),
    ("post_group_message set_message_reaction remove_message_reaction", "群消息", "本人发送消息或表态"),
    ("list_group_tasks get_group_task_trace", "活动", "任务轨迹仅在原群查看"),
    ("attach_project_file detach_project_file list_project_spaces bind_project_space unbind_project_space",
     "配置", "项目资源绑定由用户核对"),
    ("list_workflow_run_approvals complete_platform_approval_task respond_workflow_human_review",
     "运行", "审批信息及决定交给授权人员"),
    (("list_workflow_applications create_workflow_application list_workflow_deployments create_workflow_deployment "
     "update_workflow_deployment list_workflow_api_keys create_workflow_api_key rotate_workflow_api_key "
     "revoke_workflow_api_key"), "接入", "生产部署、接入范围与密钥需人工管理"),
    (("update_workflow_environments create_workflow_schedule preview_workflow_schedule update_workflow_schedule "
     "delete_workflow_schedule"), "计划", "环境及持续执行计划由用户管理"),
    ("list_audit_events get_quota_policy update_quota_policy get_quota_usage", "接口", "治理审计与配额"),
    ("create_team_workspace upload_workspace_file download_workspace_file", "接口", "工作空间与路径文件操作"),
    ("list_credential_grants revoke_credential_grant grant_credential reveal_credential", "接口", "凭证授权或明文访问"),
    ("list_connector_connections delete_connector_definition invoke_http_session_connector", "接口", "账号或外部请求"),
    ("search_memories search_conversation_index propagate_revocation", "接口", "个人记忆与撤权处理"),
    ("prepare_branch_convergence commit_branch_convergence list_branch_convergences_endpoint", "接口", "分支合并"),
    ("list_group_invites revoke_group_invite update_custom_role", "接口", "邀请与角色管理"),
    ("ask supported_formats", "接口", "知识问答或格式目录，无等价群聊工具"),
    ("bind_project_skill unbind_project_skill extract_skill_blueprint validate_skill_draft publish_skill_draft",
     "接口", "技能绑定与构建需人工核对"),
    ("list_workflow_resource_states bind_legacy_workflow_api_key", "接口", "部署资源及密钥管理"),
    ("configure_workflow_application_webhook list_workflow_webhook_outbox replay_workflow_webhook_outbox",
     "接口", "回调配置、外部消息与重发须人工核对"),
):
    MANUAL.update(dict.fromkeys(names.split(), (screen, reason)))

# Only reviewed, scoped equivalents of the operation. A read does not authorize a related write.
MAPPED = {
    "GET /api/v1/attention": ("待办", "仅群共享状态，Bot 另可查同项目共享工作流", "list_group_attention query_attention_inbox"),
    "GET /api/v1/attention/items": ("待办", "仅共享待办摘要，不含个人项", "list_group_attention query_attention_inbox"),
    "GET /api/v1/connectors/installations": ("连接", "仅本群授权且启用的非个人安装摘要", "query_group_resources"),
    "GET /api/v1/conversations/{conversation_id}": ("分支", "仅当前托管会话分支标识与状态", "list_session_branches"),
    "POST /api/v1/groups": ("群聊", "仅同一范围空群，不邀请成员或授权", "create_group"),
    "PATCH /api/v1/groups/{group_id}": ("群成员", "仅本群名称和说明，需管理权限和版本", "update_current_group"),
    "GET /api/v1/groups/{group_id}": ("群成员", "仅本群概况、成员显示名与角色、智能体名册",
                  "inspect_current_group list_group_members list_group_agents"),
    "GET /api/v1/groups/{group_id}/sessions": ("活动", "仅本人且由本角色统筹的会话", "list_managed_sessions"),
    "POST /api/v1/groups/{group_id}/agents/{agent_id}/sessions": ("群成员", "仅从群任务派发，不能指定任意模型", "create_managed_session"),
    "GET /api/v1/groups/{group_id}/sessions/{conversation_id}": ("托管", "会话状态和控制版本", "inspect_managed_session"),
    "POST /api/v1/groups/{group_id}/sessions/{conversation_id}/instruct": ("托管", "本人会话，需核对版本和运行", "instruct_managed_session"),
    "POST /api/v1/groups/{group_id}/sessions/{conversation_id}/control": ("托管", "本角色统筹的本人会话暂停、继续或取消", "control_managed_session"),
    "GET /api/v1/knowledge/spaces": ("知识库", "仅授权共享库", "list_group_knowledge_spaces query_group_resources"),
    "POST /api/v1/knowledge/spaces": ("知识库", "仅本项目空库，不自动授权", "create_project_knowledge_space"),
    "GET /api/v1/knowledge/spaces/{space}/files": ("库文档", "仅授权库文档、版本与索引状态", "list_knowledge_documents"),
    "POST /api/v1/projects": ("项目", "仅组织群当前工作空间，需策略允许", "create_project"),
    "GET /api/v1/projects/{project_id}": ("项目", "仅当前项目基本信息", "get_current_project"),
    "PATCH /api/v1/projects/{project_id}": ("项目", "仅名称与说明，需版本，不可归档", "update_current_project"),
    "GET /api/v1/projects/{project_id}/members": ("成员", "仅显示名与角色", "list_project_members"),
    "GET /api/v1/projects/{project_id}/files": ("配置", "仅当前项目就绪文件元数据", "list_project_files"),
    "GET /api/v1/projects/{project_id}/skills": ("接口", "仅本项目已启用共享技能与版本", "list_project_skills"),
    "GET /api/v1/workflows": ("工作流", "仅可见工作流摘要", "discover_workflows"),
    "POST /api/v1/workflows": ("工作流", "仅本项目或组织草稿", "create_workflow_draft"),
    "GET /api/v1/workflows/{workflow_id}": ("编排", "仅执行会话检查草稿", "inspect_workflow"),
    "PATCH /api/v1/workflows/{workflow_id}/draft": ("编排", "仅带版本的草稿补丁，不启停计划", "patch_workflow"),
    "POST /api/v1/workflows/{workflow_id}/validate": ("编排", "只校验已有草稿", "validate_workflow"),
    "GET /api/v1/workflows/{workflow_id}/versions": ("编排", "已发布版本摘要", "list_workflow_versions"),
    "POST /api/v1/workflows/{workflow_id}/runs": ("编排", "试运行或已发布版本，外部操作及凭证需人工", "test_workflow run_workflow"),
    "GET /api/v1/workflows/{workflow_id}/runs": ("运行", "仅运行摘要", "list_workflow_runs"),
    "GET /api/v1/workflow-runs/{workflow_run_id}": ("运行", "状态摘要，可诊断本人运行的失败节点，不含节点输出", "get_workflow_run diagnose_workflow_run"),
    "POST /api/v1/workflow-runs/{workflow_run_id}/cancel": ("运行", "仅本会话发起的运行", "cancel_workflow_run"),
    "POST /api/v1/workflow-runs/{workflow_run_id}/resume": ("运行", "仅本会话失败重试，禁止代审批", "resume_workflow_run"),
    "GET /api/v1/workflow-schedules": ("计划", "仅指定工作流计划状态", "list_workflow_schedules"),
    "GET /api/v1/workflow-templates": ("工作流", "仅模板摘要，不返回完整 DSL", "list_workflow_templates"),
    "POST /api/v1/workflows/from-template": ("工作流", "仅从模板创建草稿", "create_workflow_from_template"),
}


def keyword(call, name):
    return next((ast.literal_eval(k.value) for k in call.keywords if k.arg == name), "")


def mounts():
    """Read the direct, grouped and conditional includes without importing main or building its container."""
    modules = {p.stem for p in (API / "routers").glob("*.py") if p.stem != "__init__"}
    main = ast.parse((API / "main.py").read_text())
    factory = next(n for n in main.body if isinstance(n, ast.FunctionDef) and n.name == "create_app")
    prefixes = {}
    for statement in factory.body:
        nodes = list(ast.walk(statement))
        for call in nodes:
            if isinstance(call, ast.Call) and getattr(call.func, "attr", "") == "include_router":
                for module in {n.id for n in nodes if isinstance(n, ast.Name)} & modules:
                    if module in prefixes:
                        raise ValueError(f"Review duplicate or ambiguous router mount: {module}")
                    prefixes[module] = keyword(call, "prefix")
    if modules != prefixes.keys():
        raise ValueError(f"Review router mounts: {modules - prefixes.keys()}")
    return prefixes


def service_members(fn, functions):
    helpers = [functions[n.func.id] for n in ast.walk(fn) if isinstance(n, ast.Call)
               and isinstance(n.func, ast.Name) and n.func.id in functions]
    members = set()
    for body in (fn, *helpers):
        # Only a direct service alias refers to the service. A call result is a different object.
        aliases = {
            target.id: node.value.attr
            for node in ast.walk(body) if isinstance(node, ast.Assign) and isinstance(node.value, ast.Attribute)
            and isinstance(node.value.value, ast.Name) and node.value.value.id == "container"
            and node.value.attr.endswith("_service")
            for target in node.targets if isinstance(target, ast.Name)
        }
        attrs = [node for node in ast.walk(body) if isinstance(node, ast.Attribute)]
        parents = {node.value for node in attrs}
        for node in attrs:
            if node in parents:
                continue
            path = []
            while isinstance(node, ast.Attribute):
                path.append(node.attr)
                node = node.value
            if not isinstance(node, ast.Name):
                continue
            if node.id in aliases:
                path.append(aliases[node.id])
            elif node.id != "container":
                continue
            if len(path) > 1 and path[-1].endswith("_service"):
                members.add(".".join(reversed(path)))
    return ", ".join(sorted(members)) or fn.name


def operations():
    for module, mount in sorted(mounts().items()):
        tree = ast.parse((API / "routers" / f"{module}.py").read_text())
        router = next(n.value for n in tree.body if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == "router")
        prefix = mount + keyword(router, "prefix")
        functions = {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        for name, fn in functions.items():
            for dec in fn.decorator_list:
                if not isinstance(dec, ast.Call) or not ast.unparse(dec.func).startswith("router."):
                    continue
                method = dec.func.attr.upper()
                if method not in {"GET", "PUT", "POST", "PATCH", "DELETE"}:
                    raise ValueError(f"Review route: {name}")
                route = f"{method} {prefix}{ast.literal_eval(dec.args[0])}"
                deps = [ast.unparse(a.annotation) for a in fn.args.args if a.annotation]
                auth = next((d.removesuffix("Dep") for d in deps if d.endswith("Dep") and d != "ContainerDep"), "见处理函数")
                if module == "workflow_invoke":
                    auth = "业务/" + next(keyword(n, "required_scope") for n in ast.walk(fn)
                                          if isinstance(n, ast.Call) and keyword(n, "required_scope"))
                yield module, route, name, auth, service_members(fn, functions)


def render():
    pages = sorted((WEB / "app").rglob("page.tsx"))
    catalog = {c["id"]: c for c in discover_capabilities()}
    project = {c["id"]: c for c in discover_capabilities(project_id="project")}
    rows, seen, mapped = [], set(), set()
    matched = set()
    for module, route, name, auth, calls in operations():
        if route in seen:
            raise ValueError(f"Duplicate API: {route}")
        seen.add(route)
        if route in MAPPED:
            screen, reason, ids = MAPPED[route]
            matched.add(route)
            mapped.update(ids.split())
        else:
            screen, reason = MANUAL.get(name, MANUAL[module])
            ids = "—"
        if screen != "接口" and screen not in SCREENS:
            raise ValueError(screen)
        rows.append(f"| `{route}` | {module} | {auth} | {calls} | {ids} | {reason} | {screen} |")
    executable = {key for key, item in catalog.items() if item["mode"] != "manual"}
    if mapped - executable or matched != MAPPED.keys():
        raise ValueError(f"Review mapped handlers and tool IDs: {MAPPED.keys() - matched}, {mapped - executable}")
    lines = [
        "# 群聊操作覆盖矩阵", "",
        (f"扫描到 {len(pages)} 个 Web 页面、{len(seen)} 条 API（含条件开发接口）。"
        f"其中 {len(matched)} 条有范围受限的同类操作，{len(seen - matched)} 条没有对应群聊动作。"
        f"目录中 {len(executable)} 个非人工动作有 {len(mapped)} 个可对照 API，"
        f"{len(executable - mapped)} 个独立动作另列。另有 {len(catalog) - len(executable)} 个人工指引。"), "",
        ("在仓库根目录执行 `python -m scripts.platform_inventory` 更新。"
        "依据 [API 注册](../../apps/api/main.py)、[路由](../../apps/api/routers)、"
        "[能力目录](../../packages/platform_core/application/platform_capability_catalog.py) 与 Web 源码静态核对。"
        "详细执行限制见[群聊能力与执行边界](platform-capabilities.md)。"), "",
        "## 人工导航", "",
        ("页面文件在 [app](../../apps/web/src/app) 下，方括号表示参数。"
        "下表列关联页面，部分接口由页面内部触发。标为「接口」的操作没有核实到独立 Web 入口。"
        "设置从侧栏底部账户菜单打开。入口可见性及变更权限取决于实时身份与策略。"), "",
        "、".join(f"`{p.parent.relative_to(WEB / 'app')}/page.tsx`" for p in pages), "",
        "| 入口 | 导航 | 源码 |", "| --- | --- | --- |",
    ]
    for label, (steps, source) in SCREENS.items():
        if not (WEB / f"{source}.tsx").is_file():
            raise ValueError(source)
        lines.append(f"| {label} | {steps} | [{Path(source).name}](../../apps/web/src/{source}.tsx) |")
    lines.extend([
        "", "## 群聊动作与权限", "",
        ("权限来自目录，在项目群取项目列。组织群创建项目另受组织策略约束。"
        "「独立」表示没有直接对应的 HTTP 操作，例如读取授权知识库索引正文与用户下载原文件不同。"
        "可用性仍需工具提供方与实际授权，目录本身不允许调用接口。"), "",
        "| 动作 | 名称 | 模式 | 范围 | 目录权限 | 项目群权限 | 目录输出摘要 | 对照 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ])
    for key in sorted(executable):
        c = catalog[key]
        extra = "、".join(project[key]["permissions"]) if c["scope"] != "organization" else "不适用"
        lines.append(f"| `{key}` | {c['name']} | {c['mode']} | {c['scope']} | {'、'.join(c['permissions'])} | {extra} | "
                     f"{' '.join(c['outputs'])} | {'API' if key in mapped else '独立'} |")
    lines.extend([
        "", "## 调用与交付契约", "",
        ("参数名后的问号代表可选。`none` 为只读，`external_query` 为外部只读请求。"
         "`live` 需要实时权限，`provider` 还依赖提供方授权和配置。空缺用「—」表示。"
         "查询列也列出可供核验的页面。目标为平台内部标识。"), "",
        "| 动作 | 参数 | 影响 | 授权 | 幂等规则 | 结果查询 | 取消 | 呈现与目标 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ])
    for key in sorted(executable):
        c = catalog[key]
        lines.append(f"| `{key}` | {' '.join(c['inputs']) or '—'} | {c['side_effects']} | {c['authorization']} | "
                     f"{c['idempotency']} | {c['query'] or '—'} | {c['cancel'] or '—'} | {c['renderer']} → {c['destination']} |")
    lines.extend(["", "## 人工指引", "", "定向查找返回人工操作块，点击打开指定页面，具体对象和权限由目标服务核对。", "",
                  "| 目录标识 | 操作 | 原因 | 目标 |", "| --- | --- | --- | --- |"])
    for key in sorted(catalog.keys() - executable):
        c = catalog[key]
        lines.append(f"| `{key}` | {c['name']} | {c['manual_reason']} | `{c['destination']}` |")
    lines.extend([
        "", "## API 逐项对照", "",
        ("身份列取自[依赖](../../apps/api/dependencies.py)。TenantCtx 校验登录与租户，Principal 和 AuthenticatedSession 校验登录。"
        "业务接口支持登录租户或工作流密钥，斜线后为密钥权限。服务列给出路由及一层本地辅助函数引用的服务成员，缺省显示处理函数。"
        "资源级权限仍由服务检查。动作栏「—」表示群聊没有等价工具，包括后台、人工和集成操作。"
        "登录、凭证、授权确认与外部消息须由本人或授权人员处理。"), "",
        "| 方法和路径 | 模块 | 身份 | 服务或处理函数 | 群聊动作 | 边界或缺口 | 入口 |",
        "| --- | --- | --- | --- | --- | --- | --- |", *rows,
    ])
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    OUTPUT.write_text(render(), encoding="utf-8")
