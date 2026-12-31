# 群聊操作覆盖矩阵

扫描到 12 个 Web 页面、262 条 API（含条件开发接口）。其中 35 条有范围受限的同类操作，227 条没有对应群聊动作。目录中 47 个非人工动作有 39 个可对照 API，8 个独立动作另列。另有 22 个人工指引。

在仓库根目录执行 `python -m scripts.platform_inventory` 更新。依据 [API 注册](../../apps/api/main.py)、[路由](../../apps/api/routers)、[能力目录](../../packages/platform_core/application/platform_capability_catalog.py) 与 Web 源码静态核对。详细执行限制见[群聊能力与执行边界](platform-capabilities.md)。

## 人工导航

页面文件在 [app](../../apps/web/src/app) 下，方括号表示参数。下表列关联页面，部分接口由页面内部触发。标为「接口」的操作没有核实到独立 Web 入口。设置从侧栏底部账户菜单打开。入口可见性及变更权限取决于实时身份与策略。

`(workspace)/chat/[conversationId]/page.tsx`、`(workspace)/chat/new/page.tsx`、`(workspace)/groups/[groupId]/page.tsx`、`(workspace)/groups/join/[token]/page.tsx`、`(workspace)/groups/page.tsx`、`(workspace)/library/page.tsx`、`(workspace)/page.tsx`、`(workspace)/projects/page.tsx`、`(workspace)/workflows/[workflowId]/page.tsx`、`(workspace)/workflows/page.tsx`、`login/page.tsx`、`oauth/callback/page.tsx`

| 入口 | 导航 | 源码 |
| --- | --- | --- |
| 登录 | 登录页 | [AuthScreen](../../apps/web/src/features/auth/AuthScreen.tsx) |
| 账户 | 侧栏底部 → 账户与设置 | [SidebarUserMenu](../../apps/web/src/components/chat/SidebarUserMenu.tsx) |
| 资料卡 | 账户与设置 → 个人信息 → 个人资料 | [ProfileModal](../../apps/web/src/features/profile/ProfileModal.tsx) |
| 记忆 | 设置 → 记忆 | [SettingsModal](../../apps/web/src/features/settings/SettingsModal.tsx) |
| 技能 | 设置 → 扩展能力 → 技能 | [SkillsPanel](../../apps/web/src/features/capabilities/SkillsPanel.tsx) |
| 连接 | 设置 → 扩展能力 → 连接的服务 | [ConnectorsPanel](../../apps/web/src/features/capabilities/ConnectorsPanel.tsx) |
| 凭证 | 设置 → 高级与管理 → 凭证保险库 | [CredentialsPanel](../../apps/web/src/features/capabilities/CredentialsPanel.tsx) |
| 模型 | 设置 → 高级与管理 → 模型服务 | [ModelsPanel](../../apps/web/src/features/capabilities/ModelsPanel.tsx) |
| 管理 | 设置 → 组织与项目权限 → 选择作用域 | [ScopeManagementModal](../../apps/web/src/features/management/ScopeManagementModal.tsx) |
| 引用 | 管理 → 选项目 → 选资源类别 → 授权引用 | [ResourceLinksSection](../../apps/web/src/features/management/ResourceLinksSection.tsx) |
| 项目 | 侧栏 → 项目 → 新建或打开项目菜单 | [ProjectsHomeView](../../apps/web/src/features/projects/ProjectsHomeView.tsx) |
| 配置 | 项目 → 项目配置 | [ProjectDrawer](../../apps/web/src/features/projects/ProjectDrawer.tsx) |
| 资料 | 侧栏 → 资料 → 文件 | [LibraryHomeView](../../apps/web/src/features/knowledge/LibraryHomeView.tsx) |
| 成员 | 管理 → 选择组织或项目 → 成员与权限 | [ScopeManagementModal](../../apps/web/src/features/management/ScopeManagementModal.tsx) |
| 策略 | 管理 → 选择组织或项目 → 安全策略 | [ScopeManagementModal](../../apps/web/src/features/management/ScopeManagementModal.tsx) |
| 库文档 | 群消息 → 打开已有的知识库资源卡片 → 检索范围 | [groupResourceNavigation](../../apps/web/src/components/chat/groupResourceNavigation.tsx) |
| 知识库 | 管理 → 知识库 | [ScopeManagementModal](../../apps/web/src/features/management/ScopeManagementModal.tsx) |
| 对话 | 侧栏 → 新建或打开对话 | [WorkspaceApp](../../apps/web/src/components/chat/WorkspaceApp.tsx) |
| 成果 | 对话 → 消息中的成果 | [ArtifactInspector](../../apps/web/src/components/chat/ArtifactInspector.tsx) |
| 分支 | 对话 → 分支导航 | [BranchNavigation](../../apps/web/src/features/conversation-graph/BranchNavigation.tsx) |
| 待办 | 通知中心 → 待处理 | [AttentionCenter](../../apps/web/src/features/attention/AttentionCenter.tsx) |
| 群聊 | 侧栏 → 群聊 | [GroupsHomeView](../../apps/web/src/features/groups/GroupsHomeView.tsx) |
| 邀请 | 打开收到的邀请链接 | [GroupInviteJoinView](../../apps/web/src/features/groups/GroupInviteJoinView.tsx) |
| 群管理 | 群聊 → 操作菜单 → 管理群聊 | [GroupManageModal](../../apps/web/src/features/groups/GroupManageModal.tsx) |
| 群消息 | 群聊 → 打开目标群 | [GroupChatView](../../apps/web/src/features/groups/GroupChatView.tsx) |
| 群成员 | 群消息 → 成员与配置 | [GroupDrawer](../../apps/web/src/features/groups/GroupDrawer.tsx) |
| 团队 | 群成员 → 添加团队或角色成员 | [GroupAgentModals](../../apps/web/src/features/groups/GroupAgentModals.tsx) |
| 活动 | 群消息 → 群组活动 | [GroupActivityPanel](../../apps/web/src/features/groups/GroupActivityPanel.tsx) |
| 托管 | 群组活动 → 托管会话 → 打开会话 | [ManagedSession](../../apps/web/src/components/chat/ManagedSession.tsx) |
| 工作流 | 侧栏 → 工作流 | [WorkflowsHomeView](../../apps/web/src/features/workflows/WorkflowsHomeView.tsx) |
| 编排 | 工作流 → 打开目标工作流 | [WorkflowCanvasDrawer](../../apps/web/src/features/workflows/WorkflowCanvasDrawer.tsx) |
| 运行 | 编排 → 运行历史 → 选择运行 | [WorkflowRunsTabView](../../apps/web/src/features/workflows/WorkflowRunsTabView.tsx) |
| 接入 | 编排 → 发布 → API 接入与密钥 | [WorkflowTopToolbar](../../apps/web/src/features/workflows/WorkflowTopToolbar.tsx) |
| 计划 | 编排 → 发布 → 环境与定时设置 | [WorkflowTopToolbar](../../apps/web/src/features/workflows/WorkflowTopToolbar.tsx) |

## 群聊动作与权限

权限来自目录，在项目群取项目列。组织群创建项目另受组织策略约束。「独立」表示没有直接对应的 HTTP 操作，例如读取授权知识库索引正文与用户下载原文件不同。可用性仍需工具提供方与实际授权，目录本身不允许调用接口。

| 动作 | 名称 | 模式 | 范围 | 目录权限 | 项目群权限 | 目录输出摘要 | 对照 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `cancel_workflow_run` | 取消本会话的工作流运行 | executor | workspace | group.member | group.member、project.execute_tasks | status | API |
| `control_managed_session` | 暂停、继续或取消执行会话 | coordinator | group | group.member | group.member、project.view_resources | session_status control_version | API |
| `create_group` | 在当前工作空间和项目创建仅含本人的空群 | executor | group_creation | group.member、workspace.write | group.member、project.create_collab | group_id name | API |
| `create_managed_session` | 创建独立托管会话 | coordinator | group | group.member | group.member、project.view_resources | conversation_id task_id | API |
| `create_project` | 在组织群当前工作空间创建空项目 | executor | organization | group.member、org.create_project | 不适用 | project_id name | API |
| `create_project_knowledge_space` | 创建项目空知识库 | executor | project | group.member、project.manage_resources | group.member、project.manage_resources | space_id name | API |
| `create_workflow_draft` | 创建工作流草稿 | executor | workspace | group.member、org_admin/owner | group.member、project.edit_workflows | workflow_id updated_at validation | API |
| `create_workflow_from_template` | 从模板创建工作流草稿 | executor | workspace | group.member、org_admin/owner | group.member、project.edit_workflows | workflow_id updated_at validation | API |
| `diagnose_workflow_run` | 诊断本人发起的工作流运行并定位失败节点 | executor | workspace | group.member | group.member、project.view_resources | workflow_id workflow_run_id status version_id published_version_id input_contract failed_nodes | API |
| `discover_platform_capabilities` | 查找平台能力 | coordinator | group | group.member | group.member、project.view_resources | id name mode | 独立 |
| `discover_workflows` | 查找工作流 | coordinator | workspace | group.member | group.member、project.view_resources | workflow_id name latest_run_status | API |
| `get_current_project` | 查看当前项目名称、说明和更新时间 | executor | project | group.member、project.view_resources | group.member、project.view_resources | project_id name description updated_at | API |
| `get_current_workspace` | 查看当前工作空间名称和类型 | executor | workspace | group.member | group.member、project.view_resources | workspace_id name kind | 独立 |
| `get_project_file` | 定位项目文件并核对文件信息 | executor | project | group.member、project.view_resources | group.member、project.view_resources | file_id filename size_bytes content_type | 独立 |
| `get_workflow_run` | 查询工作流运行状态 | coordinator | workspace | group.member | group.member、project.view_resources | workflow_id status version_id | API |
| `inspect_current_group` | 查看当前群组及启用的智能体数量 | executor | group | group.member | group.member、project.view_resources | group_id name description updated_at agent_count | API |
| `inspect_managed_session` | 查询托管会话状态 | coordinator | group | group.member | group.member、project.view_resources | session_status control_version latest_run_id | API |
| `inspect_workflow` | 查看工作流草稿 | executor | workspace | group.member | group.member、project.view_resources | draft_dsl updated_at can_edit | API |
| `instruct_managed_session` | 补充执行指令 | coordinator | group | group.member | group.member、project.view_resources | session_status control_version | API |
| `list_group_agents` | 查找群组智能体 | coordinator | group | group.member | group.member、project.view_resources | agent_id name role_description is_default | API |
| `list_group_attention` | 查看当前群组待办状态 | executor | group | group.member | group.member、project.view_resources | id type status | API |
| `list_group_knowledge_spaces` | 查询群组已授权的知识库 | executor | group | group.member | group.member、project.view_resources | space_id name | API |
| `list_group_members` | 查询本群成员显示名和角色 | executor | group | group.member | group.member、project.view_resources | display_name role | API |
| `list_knowledge_documents` | 分页列出授权知识库的全部文档和索引状态 | executor | group | group.member | group.member、project.view_resources | space_id documents next_offset | API |
| `list_managed_sessions` | 列出托管会话 | coordinator | group | group.member | group.member、project.view_resources | conversation_id session_status | API |
| `list_project_files` | 查询项目文件 | executor | project | group.member、project.view_resources | group.member、project.view_resources | file_id filename size_bytes content_type | API |
| `list_project_members` | 查询项目成员及角色 | executor | project | group.member、project.view_resources | group.member、project.view_resources | display_name role | API |
| `list_project_skills` | 查询项目绑定的技能和版本 | executor | project | group.member、project.view_resources | group.member、project.view_resources | skill_id name version | API |
| `list_session_branches` | 查询本托管会话分支名称和状态 | executor | session | group.member、session.initiator | group.member、project.view_resources、session.initiator | branch_id name is_default archived | API |
| `list_workflow_runs` | 查询工作流运行列表 | coordinator | workspace | group.member | group.member、project.view_resources | workflow_run_id status | API |
| `list_workflow_schedules` | 查询工作流定时计划 | executor | workspace | group.member | group.member、project.view_resources | schedule_id status next_run_at | API |
| `list_workflow_templates` | 列出审批和自动化模板 | executor | workspace | group.member | group.member、project.view_resources | template_id name | API |
| `list_workflow_versions` | 查询工作流已发布版本 | executor | workspace | group.member | group.member、project.view_resources | version_id version_num | API |
| `patch_workflow` | 修改工作流草稿和定时配置 | executor | workspace | group.member、org_admin/owner | group.member、project.edit_workflows | workflow_id updated_at changes validation | API |
| `query_attention_inbox` | 查询群组待办 | coordinator | group | group.member | group.member、project.view_resources | items total | API |
| `query_group_resources` | 查询群组的知识库与连接器授权 | coordinator | group | group.member | group.member、project.view_resources | knowledge_spaces connectors | API |
| `read_knowledge_document` | 分页读取授权知识库文档的已索引正文 | executor | group | group.member | group.member、project.view_resources | space_id file_id version_id filename passages next_offset | 独立 |
| `read_project_file` | 读取当前项目不超过 16 KiB 的 UTF-8 文本、Markdown、CSV 或 JSON 文件 | executor | project | group.member、project.view_resources | group.member、project.view_resources | file_id filename size_bytes content_type text | 独立 |
| `resume_workflow_run` | 重试本会话失败的工作流 | executor | workspace | group.member | group.member、project.execute_tasks | status | API |
| `run_workflow` | 运行已发布工作流 | executor | workspace | group.member | group.member、project.execute_tasks | workflow_run_id version_id status | API |
| `search_knowledge` | 检索授权知识库 | conditional | group | group.member | group.member、project.view_resources | evidence remaining skipped_files more_matches | 独立 |
| `test_workflow` | 试运行工作流草稿 | executor | workspace | group.member | group.member、project.execute_tasks | workflow_run_id status | API |
| `update_current_group` | 按版本修改当前群名称或说明 | executor | group_profile | group.member、group.owner/scope.admin | group.member、project.view_resources、group.owner/scope.admin | group_id name description updated_at | API |
| `update_current_project` | 修改当前项目名称或说明 | executor | project | group.member、project.manage_resources | group.member、project.manage_resources | project_id name description updated_at | API |
| `validate_workflow` | 验证工作流草稿 | executor | workspace | group.member | group.member、project.view_resources | valid issues | API |
| `web_fetch` | 抓取公开网页 | conditional | group | group.member | group.member、project.view_resources | results | 独立 |
| `web_search` | 搜索公开网页 | conditional | group | group.member | group.member、project.view_resources | results | 独立 |

## 调用与交付契约

参数名后的问号代表可选。`none` 为只读，`external_query` 为外部只读请求。`live` 需要实时权限，`provider` 还依赖提供方授权和配置。空缺用「—」表示。查询列也列出可供核验的页面。目标为平台内部标识。

| 动作 | 参数 | 影响 | 授权 | 幂等规则 | 结果查询 | 取消 | 呈现与目标 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `cancel_workflow_run` | workflow_run_id | cancel | live | check_status | get_workflow_run | — | workflow_run → workflows |
| `control_managed_session` | conversation_id action expected_version expected_run_id expected_task_id? idempotency_key? | control | live | compare_and_swap | inspect_managed_session | — | execution_session → conversations |
| `create_group` | name idempotency_key description? | create | live | principal_group_key | 群聊列表 | — | group → groups |
| `create_managed_session` | title initial_instruction executor_agent_id? expected_output? required_connector_id? depends_on_task_ids? max_runs? draft_only? idempotency_key? | create | live | idempotency_key | inspect_managed_session | control_managed_session | execution_session → conversations |
| `create_project` | name idempotency_key description? | create | live | principal_workspace_group_key | 项目列表 | — | project → projects |
| `create_project_knowledge_space` | name | create | live | principal_group_project_name | 知识库列表 | — | knowledge_space → knowledge |
| `create_workflow_draft` | dsl visibility? | create | live | conversation_and_name | inspect_workflow | — | workflow → workflows |
| `create_workflow_from_template` | template_id name? description? visibility? | create | live | conversation_and_name | inspect_workflow | — | workflow → workflows |
| `diagnose_workflow_run` | workflow_run_id | none | live | read_only | diagnose_workflow_run | — | workflow_run → workflows |
| `discover_platform_capabilities` | query? | none | live | read_only | discover_platform_capabilities | — | text → groups |
| `discover_workflows` | query? | none | live | read_only | discover_workflows | — | workflow → workflows |
| `get_current_project` | — | none | live | read_only | get_current_project | — | project → projects |
| `get_current_workspace` | — | none | live | read_only | get_current_workspace | — | text → management |
| `get_project_file` | file_id | none | live | read_only | get_project_file | — | file → files |
| `get_workflow_run` | workflow_run_id | none | live | read_only | get_workflow_run | — | workflow_run → workflows |
| `inspect_current_group` | — | none | live | read_only | inspect_current_group | — | group → groups |
| `inspect_managed_session` | conversation_id | none | live | read_only | inspect_managed_session | — | execution_session → conversations |
| `inspect_workflow` | workflow_id | none | live | read_only | inspect_workflow | — | workflow → workflows |
| `instruct_managed_session` | conversation_id instruction expected_version expected_run_id mode? idempotency_key? expected_output? draft_only? | instruct | live | compare_and_swap | inspect_managed_session | control_managed_session | execution_session → conversations |
| `list_group_agents` | — | none | live | read_only | list_group_agents | — | text → groups |
| `list_group_attention` | — | none | live | read_only | list_group_attention | — | attention → attention |
| `list_group_knowledge_spaces` | — | none | live | read_only | list_group_knowledge_spaces | — | knowledge_space → knowledge |
| `list_group_members` | — | none | live | read_only | list_group_members | — | text → groups |
| `list_knowledge_documents` | space_id offset? limit? | none | live | read_only | list_knowledge_documents | — | knowledge_space → knowledge |
| `list_managed_sessions` | status_filter? | none | live | read_only | list_managed_sessions | — | execution_session → conversations |
| `list_project_files` | — | none | live | read_only | list_project_files | — | file → files |
| `list_project_members` | — | none | live | read_only | list_project_members | — | text → projects |
| `list_project_skills` | — | none | live | read_only | list_project_skills | — | text → skills |
| `list_session_branches` | — | none | live | read_only | list_session_branches | — | text → conversations |
| `list_workflow_runs` | workflow_id limit? | none | live | read_only | list_workflow_runs | — | workflow_run → workflows |
| `list_workflow_schedules` | workflow_id | none | live | read_only | list_workflow_schedules | — | workflow → workflows |
| `list_workflow_templates` | category? | none | live | read_only | list_workflow_templates | — | workflow → workflows |
| `list_workflow_versions` | workflow_id | none | live | read_only | list_workflow_versions | — | workflow → workflows |
| `patch_workflow` | workflow_id expected_updated_at operations | update | live | compare_and_swap | inspect_workflow | — | workflow → workflows |
| `query_attention_inbox` | item_type? | none | live | read_only | query_attention_inbox | — | attention → attention |
| `query_group_resources` | — | none | live | read_only | query_group_resources | — | text → groups |
| `read_knowledge_document` | space_id file_id version_id? offset? | none | live | read_only | read_knowledge_document | — | knowledge_space → knowledge |
| `read_project_file` | file_id | none | live | read_only | read_project_file | — | file → files |
| `resume_workflow_run` | workflow_run_id retry_failed? | retry | live | failed_only | get_workflow_run | cancel_workflow_run | workflow_run → workflows |
| `run_workflow` | workflow_id version_id? inputs? | run | live | parent_run_version_inputs | get_workflow_run | cancel_workflow_run | workflow_run → workflows |
| `search_knowledge` | query? exact? around? | none | provider | read_only | search_knowledge | — | text → knowledge |
| `test_workflow` | workflow_id inputs? | debug_run | live | parent_run_version_inputs | get_workflow_run | cancel_workflow_run | workflow_run → workflows |
| `update_current_group` | expected_updated_at name? description? | update | live | compare_and_swap | inspect_current_group | — | group → groups |
| `update_current_project` | expected_updated_at name? description? | update | live | compare_and_swap | get_current_project | — | project → projects |
| `validate_workflow` | workflow_id | none | live | read_only | validate_workflow | — | workflow → workflows |
| `web_fetch` | urls objective? search_queries? full_content? | external_query | provider | repeatable | — | — | text → conversations |
| `web_search` | objective search_queries? | external_query | provider | repeatable | — | — | text → conversations |

## 人工指引

定向查找返回人工操作块，点击打开指定页面，具体对象和权限由目标服务核对。

| 目录标识 | 操作 | 原因 | 目标 |
| --- | --- | --- | --- |
| `authorize_connector` | 安装与授权连接器 | 需要用户确认账号和权限范围。 | `connectors` |
| `configure_model` | 配置模型与供应商 | 涉及供应商密钥及计费。 | `models` |
| `confirm_workflow_execution` | 确认含外部操作或凭据的工作流运行 | 需用户检查目标、版本、参数、通知和下游影响。 | `workflows` |
| `deploy_workflow` | 部署工作流和管理 API 密钥 | 涉及生产环境或凭据。 | `workflows` |
| `download_artifact` | 下载交付物 | 由用户选择本地保存位置。 | `files` |
| `manage_account` | 管理账户与登录 | 需要本人身份验证。 | `profile` |
| `manage_branches` | 创建、比较与合并会话分支 | 分支内容保留在原会话中。 | `conversations` |
| `manage_credentials` | 配置或轮换凭据 | 仅用户可提交密钥。 | `credentials` |
| `manage_files` | 上传、删除或共享文件 | 需要用户选取文件并确认共享范围。 | `files` |
| `manage_governance` | 管理组织、权限策略、审计与配额 | 需要组织治理权限。 | `management` |
| `manage_group_members` | 配置群组成员与智能体 | 会改变群组访问范围。 | `groups` |
| `manage_knowledge_sources` | 上传或移除知识库文档 | 需要核对来源文件与共享范围。 | `knowledge` |
| `manage_links` | 创建或撤销跨项目资源授权 | 需要资源所有方确认授权对象和权限。 | `management` |
| `manage_memory` | 管理个人记忆 | 群聊禁止访问个人记忆。 | `memory` |
| `manage_project` | 归档、删除、转移项目或配置成员与角色 | 会改变项目可用性、权限或归属。 | `projects` |
| `manage_workflow_schedule` | 启停或删除定时计划 | 定时计划可在本次任务结束后继续执行。 | `workflows` |
| `manage_workspace` | 创建组织或团队工作空间 | 会改变组织和工作空间的边界。 | `management` |
| `publish_skill` | 导入或发布技能 | 引入新的可执行内容。 | `skills` |
| `publish_workflow` | 发布工作流 | 用户需核对草稿与目标版本。 | `workflows` |
| `respond_workflow_human_review` | 人工审批工作流 | 仅指定审核人可作出决定。 | `attention` |
| `submit_human_input` | 补充人工输入或批准工具调用 | 只能由被请求人确认。 | `attention` |
| `takeover_conversation` | 接管或交还会话 | 控制权由发起人决定。 | `conversations` |

## API 逐项对照

身份列取自[依赖](../../apps/api/dependencies.py)。TenantCtx 校验登录与租户，Principal 和 AuthenticatedSession 校验登录。业务接口支持登录租户或工作流密钥，斜线后为密钥权限。服务列给出路由及一层本地辅助函数引用的服务成员，缺省显示处理函数。资源级权限仍由服务检查。动作栏「—」表示群聊没有等价工具，包括后台、人工和集成操作。登录、凭证、授权确认与外部消息须由本人或授权人员处理。

| 方法和路径 | 模块 | 身份 | 服务或处理函数 | 群聊动作 | 边界或缺口 | 入口 |
| --- | --- | --- | --- | --- | --- | --- |
| `GET /api/v1/health` | accounts | 见处理函数 | health | — | 运维探活 | 接口 |
| `GET /api/v1/me` | accounts | Principal | identity_service.list_spaces | — | 本人资料与身份 | 资料卡 |
| `PATCH /api/v1/me` | accounts | Principal | identity_service.rename | — | 本人资料与身份 | 资料卡 |
| `GET /api/v1/attention` | attention | TenantCtx | attention_service.list_items | list_group_attention query_attention_inbox | 仅群共享状态，Bot 另可查同项目共享工作流 | 待办 |
| `GET /api/v1/attention/items` | attention | TenantCtx | attention_service.list_items | list_group_attention query_attention_inbox | 仅共享待办摘要，不含个人项 | 待办 |
| `GET /api/v1/attention/count` | attention | TenantCtx | attention_service.count | — | 个人通知、活动或人工处置 | 待办 |
| `GET /api/v1/attention/activity` | attention | TenantCtx | attention_service.activity_overview | — | 个人通知、活动或人工处置 | 待办 |
| `POST /api/v1/attention/items/{item_id}/dismiss` | attention | TenantCtx | attention_service.dismiss | — | 个人通知、活动或人工处置 | 待办 |
| `POST /api/v1/attention/items/{item_id}/transfer` | attention | TenantCtx | attention_service.transfer | — | 个人通知、活动或人工处置 | 待办 |
| `GET /api/v1/attention/events` | attention | TenantCtx | attention_service.list_items, identity_service.worker_context | — | 个人通知、活动或人工处置 | 待办 |
| `POST /api/v1/attention/{item_id:path}/dismiss` | attention | TenantCtx | attention_service.dismiss | — | 个人通知、活动或人工处置 | 待办 |
| `POST /api/v1/auth/register` | auth | 见处理函数 | identity_service.list_spaces, identity_service.register_local, tenancy_service.create_tenant | — | 本人注册、认证或客户端续期 | 登录 |
| `POST /api/v1/auth/login` | auth | 见处理函数 | identity_service.authenticate_local, identity_service.list_spaces, tenancy_service.create_tenant | — | 本人注册、认证或客户端续期 | 登录 |
| `POST /api/v1/auth/refresh` | auth | 见处理函数 | identity_service.get_by_id, identity_service.list_spaces, tenancy_service.create_tenant | — | 本人注册、认证或客户端续期 | 登录 |
| `POST /api/v1/auth/logout` | auth | AuthenticatedSession | logout | — | 本人退出登录 | 账户 |
| `GET /api/v1/connectors/catalog` | connectors | TenantCtx | get_connector_catalog | — | 连接配置和账号授权需本人核对 | 连接 |
| `GET /api/v1/connectors/http-scenarios` | connectors | TenantCtx | get_http_scenarios | — | 连接配置和账号授权需本人核对 | 连接 |
| `POST /api/v1/connectors/http-preflight` | connectors | TenantCtx | connector_service.preflight_http_access | — | 连接配置和账号授权需本人核对 | 连接 |
| `GET /api/v1/connectors/definitions` | connectors | TenantCtx | connector_service.list_definitions | — | 连接配置和账号授权需本人核对 | 连接 |
| `POST /api/v1/connectors/definitions` | connectors | TenantCtx | connector_service.create_definition | — | 连接配置和账号授权需本人核对 | 连接 |
| `DELETE /api/v1/connectors/definitions/{definition_id}` | connectors | TenantCtx | connector_service.delete_definition | — | 账号或外部请求 | 接口 |
| `GET /api/v1/connectors/installations` | connectors | TenantCtx | connector_service.list_installations | query_group_resources | 仅本群授权且启用的非个人安装摘要 | 连接 |
| `POST /api/v1/connectors/installations` | connectors | TenantCtx | connector_service.create_installation | — | 连接配置和账号授权需本人核对 | 连接 |
| `PATCH /api/v1/connectors/installations/{installation_id}` | connectors | TenantCtx | connector_service.update_installation | — | 连接配置和账号授权需本人核对 | 连接 |
| `DELETE /api/v1/connectors/installations/{installation_id}` | connectors | TenantCtx | connector_service.revoke_installation | — | 连接配置和账号授权需本人核对 | 连接 |
| `POST /api/v1/connectors/installations/{installation_id}/test` | connectors | TenantCtx | connector_service.test_installation | — | 连接配置和账号授权需本人核对 | 连接 |
| `POST /api/v1/connectors/installations/{installation_id}/http-session/request` | connectors | TenantCtx | connector_service.invoke_installation_tool | — | 账号或外部请求 | 接口 |
| `POST /api/v1/connectors/installations/{installation_id}/connect` | connectors | TenantCtx | connector_service.connect_personal | — | 连接配置和账号授权需本人核对 | 连接 |
| `POST /api/v1/connectors/installations/{installation_id}/oauth/start` | connectors | TenantCtx | connector_service.start_oauth | — | 连接配置和账号授权需本人核对 | 连接 |
| `POST /api/v1/connectors/installations/{installation_id}/oauth/complete` | connectors | TenantCtx | connector_service.complete_oauth | — | 仅外部账号授权后的 OAuth 回调 | 连接 |
| `GET /api/v1/connectors/connections` | connectors | TenantCtx | connector_service.list_connections | — | 账号或外部请求 | 接口 |
| `DELETE /api/v1/connectors/connections/{connection_id}` | connectors | TenantCtx | connector_service.revoke_connection | — | 连接配置和账号授权需本人核对 | 连接 |
| `GET /api/v1/connectors/grants` | connectors | TenantCtx | connector_service.list_grants | — | 连接配置和账号授权需本人核对 | 连接 |
| `POST /api/v1/connectors/grants` | connectors | TenantCtx | connector_service.create_grant | — | 连接配置和账号授权需本人核对 | 连接 |
| `DELETE /api/v1/connectors/grants/{grant_id}` | connectors | TenantCtx | connector_service.revoke_grant | — | 连接配置和账号授权需本人核对 | 连接 |
| `POST /api/v1/conversations` | conversations | TenantCtx | agent_run_service.create_conversation | — | 原会话内容与操作由用户控制 | 对话 |
| `GET /api/v1/conversations` | conversations | TenantCtx | agent_run_service.list_conversations, group_service._repo.get_agent, group_service._repo.get_group | — | 原会话内容与操作由用户控制 | 对话 |
| `GET /api/v1/conversations/{conversation_id}` | conversations | TenantCtx | agent_run_service.get_conversation, group_service._repo.get_agent, group_service._repo.get_group, group_service.sessions.position | list_session_branches | 仅当前托管会话分支标识与状态 | 分支 |
| `POST /api/v1/conversations/{conversation_id}/takeover` | conversations | TenantCtx | agent_run_service.takeover_conversation, group_service._repo.get_agent, group_service._repo.get_group, group_service.sessions.position | — | 发起人决定控制权 | 托管 |
| `POST /api/v1/conversations/{conversation_id}/redelegate` | conversations | TenantCtx | agent_run_service.redelegate_conversation, group_service._repo.get_agent, group_service._repo.get_group, group_service.sessions.position | — | 发起人决定控制权 | 托管 |
| `PATCH /api/v1/conversations/{conversation_id}` | conversations | TenantCtx | agent_run_service.update_conversation | — | 原会话内容与操作由用户控制 | 对话 |
| `DELETE /api/v1/conversations/{conversation_id}` | conversations | TenantCtx | agent_run_service.delete_conversation, memory_service.propagate_revocation | — | 原会话内容与操作由用户控制 | 对话 |
| `PATCH /api/v1/conversations/{conversation_id}/memory-policy` | conversations | TenantCtx | agent_run_service.update_conversation_memory_policy | — | 原会话内容与操作由用户控制 | 对话 |
| `GET /api/v1/conversations/{conversation_id}/graph` | conversations | TenantCtx | agent_run_service.graph_nodes | — | 分支原文和修改由用户控制 | 分支 |
| `POST /api/v1/branches/{branch_id}/references/prepare` | conversations | TenantCtx | agent_run_service.compare_branches | — | 分支原文和修改由用户控制 | 分支 |
| `POST /api/v1/branches/{branch_id}/references/commit` | conversations | TenantCtx | agent_run_service.commit_reference | — | 分支原文和修改由用户控制 | 分支 |
| `POST /api/v1/branches/{branch_id}/converge/prepare` | conversations | TenantCtx | agent_run_service.prepare_convergence | — | 分支合并 | 接口 |
| `POST /api/v1/branches/{branch_id}/converge/{convergence_id}/commit` | conversations | TenantCtx | agent_run_service.commit_convergence | — | 分支合并 | 接口 |
| `GET /api/v1/branches/{branch_id}/convergences` | conversations | TenantCtx | agent_run_service.list_convergences | — | 分支合并 | 接口 |
| `PATCH /api/v1/branches/{branch_id}` | conversations | TenantCtx | agent_run_service.update_branch | — | 分支原文和修改由用户控制 | 分支 |
| `POST /api/v1/branches/{branch_id}/forks` | conversations | TenantCtx | agent_run_service.fork_branch | — | 分支原文和修改由用户控制 | 分支 |
| `GET /api/v1/branches/{branch_id}/messages` | conversations | TenantCtx | agent_run_service.list_messages | — | 原会话内容与操作由用户控制 | 对话 |
| `POST /api/v1/credentials` | credentials | TenantCtx | vault_service.create_credential | — | 凭证和浏览器会话仅本人或获授权者管理 | 凭证 |
| `GET /api/v1/credentials` | credentials | TenantCtx | browser_session_service.list_personal_session_summaries, connector_service.list_credential_bindings, vault_service.list_credentials | — | 凭证和浏览器会话仅本人或获授权者管理 | 凭证 |
| `GET /api/v1/credentials/{credential_id}/grants` | credentials | TenantCtx | vault_service.list_grants | — | 凭证授权或明文访问 | 接口 |
| `DELETE /api/v1/credentials/{credential_id}/grants/{grantee_principal_id}` | credentials | TenantCtx | vault_service.revoke_grant | — | 凭证授权或明文访问 | 接口 |
| `POST /api/v1/credentials/{credential_id}/rotate` | credentials | TenantCtx | connector_service.reactivate_connections_for_credential, vault_service.rotate_credential | — | 凭证和浏览器会话仅本人或获授权者管理 | 凭证 |
| `POST /api/v1/credentials/{credential_id}/grants` | credentials | TenantCtx | vault_service.grant_permission | — | 凭证授权或明文访问 | 接口 |
| `GET /api/v1/credentials/{credential_id}/reveal` | credentials | TenantCtx | vault_service.reveal_secret | — | 凭证授权或明文访问 | 接口 |
| `POST /api/v1/credentials/{credential_id}/revoke` | credentials | TenantCtx | vault_service.revoke_credential | — | 凭证和浏览器会话仅本人或获授权者管理 | 凭证 |
| `POST /api/v1/credentials/browser-session/sync-cdp` | credentials | TenantCtx | browser_session_service.sync_from_chrome_cdp | — | 凭证和浏览器会话仅本人或获授权者管理 | 凭证 |
| `POST /api/v1/credentials/browser-session/import` | credentials | TenantCtx | browser_session_service.import_session | — | 凭证和浏览器会话仅本人或获授权者管理 | 凭证 |
| `GET /api/v1/credentials/browser-session/cdp-status` | credentials | TenantCtx | browser_session_service.probe_cdp_status | — | 凭证和浏览器会话仅本人或获授权者管理 | 凭证 |
| `POST /api/v1/credentials/browser-session/refresh` | credentials | TenantCtx | browser_session_service.refresh_session_from_cdp, browser_session_service.refresh_session_from_import, connector_service.test_installation | — | 凭证和浏览器会话仅本人或获授权者管理 | 凭证 |
| `GET /api/v1/credentials/{credential_id}/browser-session/meta` | credentials | TenantCtx | browser_session_service.get_redacted_metadata | — | 凭证和浏览器会话仅本人或获授权者管理 | 凭证 |
| `POST /api/v1/auth/dev-token` | development | 见处理函数 | issue_dev_token | — | 仅 dev_token_enabled 时挂载，开发身份签发 | 接口 |
| `POST /api/v1/files/uploads` | files | TenantCtx | file_service.upload_file, knowledge_service.index_file | — | 个人文件、下载与删除由用户处理 | 资料 |
| `GET /api/v1/files` | files | TenantCtx | file_service.list_files, file_service.list_participated_file_ids | — | 个人文件、下载与删除由用户处理 | 资料 |
| `GET /api/v1/files/{file_id}/content` | files | TenantCtx | file_service.download_file | — | 个人文件、下载与删除由用户处理 | 资料 |
| `GET /api/v1/files/{file_id}/chunks` | files | TenantCtx | file_service.download_file, file_service.get_file, file_service.open_version, knowledge_service.formats, knowledge_service.index.file_chunks, knowledge_service.parse | — | 个人文件、下载与删除由用户处理 | 资料 |
| `GET /api/v1/files/{file_id}/preview` | files | TenantCtx | file_service.download_file | — | 个人文件、下载与删除由用户处理 | 资料 |
| `GET /api/v1/files/{file_id}/spreadsheet` | files | TenantCtx | file_service.open_version | — | 个人文件、下载与删除由用户处理 | 资料 |
| `DELETE /api/v1/files/{file_id}` | files | TenantCtx | file_service.delete_file | — | 个人文件、下载与删除由用户处理 | 资料 |
| `GET /api/v1/artifacts` | files | TenantCtx | artifact_service.list_artifacts | — | 用户查看原成果或保存文件 | 成果 |
| `GET /api/v1/artifacts/{artifact_id}` | files | TenantCtx | artifact_service.get_artifact | — | 用户查看原成果或保存文件 | 成果 |
| `GET /api/v1/artifacts/{artifact_id}/preview` | files | TenantCtx | artifact_service.preview_artifact | — | 用户查看原成果或保存文件 | 成果 |
| `GET /api/v1/artifacts/{artifact_id}/download` | files | TenantCtx | artifact_service.download_artifact | — | 用户查看原成果或保存文件 | 成果 |
| `POST /api/v1/tenants/transfer-ownership` | governance | TenantCtx | tenancy_service.transfer_org_ownership | — | 组织或项目治理，需核对权限与变更对象 | 管理 |
| `GET /api/v1/tenants/projects/directory` | governance | TenantCtx | tenancy_service.list_governance_project_directory | — | 组织或项目治理，需核对权限与变更对象 | 管理 |
| `GET /api/v1/authz/effective` | governance | TenantCtx | policy_service.get_org_policy, policy_service.get_project_policy, tenancy_service._projects.get_project, tenancy_service.get_project_member | — | 组织或项目治理，需核对权限与变更对象 | 管理 |
| `GET /api/v1/policies/org` | governance | TenantCtx | policy_service.get_effective_policy, policy_service.get_org_policy | — | 安全策略只由授权人员核定 | 策略 |
| `PUT /api/v1/policies/org` | governance | TenantCtx | policy_service.get_effective_policy, policy_service.update_org_policy | — | 安全策略只由授权人员核定 | 策略 |
| `GET /api/v1/policies/projects/{project_id}` | governance | TenantCtx | policy_service.get_effective_policy, policy_service.get_org_policy, policy_service.get_project_policy | — | 安全策略只由授权人员核定 | 策略 |
| `PUT /api/v1/policies/projects/{project_id}` | governance | TenantCtx | policy_service.get_effective_policy, policy_service.get_org_policy, policy_service.update_project_policy | — | 安全策略只由授权人员核定 | 策略 |
| `POST /api/v1/projects/{project_id}/transfer-ownership` | governance | TenantCtx | tenancy_service.transfer_project_ownership | — | 组织或项目治理，需核对权限与变更对象 | 管理 |
| `POST /api/v1/projects/{project_id}/governance/archive` | governance | TenantCtx | tenancy_service.governance_archive_project | — | 组织或项目治理，需核对权限与变更对象 | 管理 |
| `POST /api/v1/projects/{project_id}/governance/reassign-owner` | governance | TenantCtx | tenancy_service.governance_reassign_project_owner | — | 组织或项目治理，需核对权限与变更对象 | 管理 |
| `GET /api/v1/audit/events` | governance | TenantCtx | tenancy_service.list_audit_events | — | 治理审计与配额 | 接口 |
| `GET /api/v1/quotas` | governance | TenantCtx | quota_service.get_policy | — | 治理审计与配额 | 接口 |
| `PUT /api/v1/quotas` | governance | TenantCtx | quota_service.set_policy | — | 治理审计与配额 | 接口 |
| `GET /api/v1/quotas/usage` | governance | TenantCtx | quota_service.get_policy, quota_service.get_usage | — | 治理审计与配额 | 接口 |
| `GET /api/v1/groups/presets` | groups | TenantCtx | group_service.list_presets | — | 角色库和团队由用户管理 | 团队 |
| `GET /api/v1/groups/custom-roles` | groups | TenantCtx | group_service.list_custom_roles | — | 角色库和团队由用户管理 | 团队 |
| `POST /api/v1/groups/custom-roles` | groups | TenantCtx | group_service.create_custom_role | — | 角色库和团队由用户管理 | 团队 |
| `PATCH /api/v1/groups/custom-roles/{role_id}` | groups | TenantCtx | group_service.update_custom_role | — | 邀请与角色管理 | 接口 |
| `DELETE /api/v1/groups/custom-roles/{role_id}` | groups | TenantCtx | group_service.delete_custom_role | — | 角色库和团队由用户管理 | 团队 |
| `GET /api/v1/groups/custom-teams` | groups | TenantCtx | group_service.list_custom_teams | — | 角色库和团队由用户管理 | 团队 |
| `POST /api/v1/groups/custom-teams` | groups | TenantCtx | group_service.create_custom_team | — | 角色库和团队由用户管理 | 团队 |
| `PATCH /api/v1/groups/custom-teams/{team_id}` | groups | TenantCtx | group_service.update_custom_team | — | 角色库和团队由用户管理 | 团队 |
| `DELETE /api/v1/groups/custom-teams/{team_id}` | groups | TenantCtx | group_service.delete_custom_team | — | 角色库和团队由用户管理 | 团队 |
| `GET /api/v1/groups/invites/{token}` | groups | Principal | group_service.preview_invite | — | 邀请令牌仅供受邀人 | 邀请 |
| `POST /api/v1/groups/invites/{token}/accept` | groups | Principal | group_service.accept_invite | — | 邀请令牌仅供受邀人 | 邀请 |
| `GET /api/v1/groups` | groups | TenantCtx | group_service.list_group_summaries | — | 跨群列表仅供本人 | 群聊 |
| `POST /api/v1/groups` | groups | TenantCtx | group_service.create_group | create_group | 仅同一范围空群，不邀请成员或授权 | 群聊 |
| `GET /api/v1/groups/{group_id}` | groups | TenantCtx | group_service.get_group_detail | inspect_current_group list_group_members list_group_agents | 仅本群概况、成员显示名与角色、智能体名册 | 群成员 |
| `PATCH /api/v1/groups/{group_id}` | groups | TenantCtx | group_service.update_group | update_current_group | 仅本群名称和说明，需管理权限和版本 | 群成员 |
| `DELETE /api/v1/groups/{group_id}` | groups | TenantCtx | group_service.dissolve_group | — | 人工确认访问范围 | 群管理 |
| `POST /api/v1/groups/{group_id}/invites` | groups | TenantCtx | group_service.create_invite | — | 人工确认访问范围 | 群管理 |
| `GET /api/v1/groups/{group_id}/invites` | groups | TenantCtx | group_service.list_invites | — | 邀请与角色管理 | 接口 |
| `DELETE /api/v1/groups/{group_id}/invites/{invite_id}` | groups | TenantCtx | group_service.revoke_invite | — | 邀请与角色管理 | 接口 |
| `POST /api/v1/groups/{group_id}/members` | groups | TenantCtx | group_service.invite_member | — | 成员、配置与授权范围由用户管理 | 群成员 |
| `DELETE /api/v1/groups/{group_id}/members/{principal_id}` | groups | TenantCtx | group_service.remove_member | — | 成员、配置与授权范围由用户管理 | 群成员 |
| `POST /api/v1/groups/{group_id}/agents` | groups | TenantCtx | group_service.add_agent | — | 成员、配置与授权范围由用户管理 | 群成员 |
| `POST /api/v1/groups/{group_id}/presets/{team_id}` | groups | TenantCtx | group_service.apply_team_preset | — | 角色库和团队由用户管理 | 团队 |
| `PATCH /api/v1/groups/{group_id}/agents/{agent_id}` | groups | TenantCtx | group_service.update_agent | — | 成员、配置与授权范围由用户管理 | 群成员 |
| `DELETE /api/v1/groups/{group_id}/agents/{agent_id}` | groups | TenantCtx | group_service.remove_agent | — | 成员、配置与授权范围由用户管理 | 群成员 |
| `GET /api/v1/groups/{group_id}/messages` | groups | TenantCtx | group_service.list_messages | — | 原群消息与全群控制 | 群消息 |
| `POST /api/v1/groups/{group_id}/messages` | groups | TenantCtx | group_service.post_message | — | 本人发送消息或表态 | 群消息 |
| `GET /api/v1/groups/{group_id}/messages/{node_id}/blocks/{block_id}` | groups | TenantCtx | group_service.blocks.resolve | — | 原群消息与全群控制 | 群消息 |
| `POST /api/v1/groups/{group_id}/messages/{node_id}/reactions` | groups | TenantCtx | group_service.set_reaction | — | 本人发送消息或表态 | 群消息 |
| `DELETE /api/v1/groups/{group_id}/messages/{node_id}/reactions` | groups | TenantCtx | group_service.set_reaction | — | 本人发送消息或表态 | 群消息 |
| `GET /api/v1/groups/{group_id}/events` | groups | TenantCtx | group_service.require_group_member, identity_service.worker_context | — | 原群消息与全群控制 | 群消息 |
| `GET /api/v1/groups/{group_id}/tasks` | groups | TenantCtx | group_service.list_tasks_enriched | — | 任务轨迹仅在原群查看 | 活动 |
| `GET /api/v1/groups/{group_id}/tasks/{task_id}/trace` | groups | TenantCtx | group_service.get_task_trace | — | 任务轨迹仅在原群查看 | 活动 |
| `GET /api/v1/groups/{group_id}/sessions` | groups | TenantCtx | group_service.list_managed_sessions | list_managed_sessions | 仅本人且由本角色统筹的会话 | 活动 |
| `POST /api/v1/groups/{group_id}/agents/{agent_id}/sessions` | groups | TenantCtx | group_service.create_managed_session | create_managed_session | 仅从群任务派发，不能指定任意模型 | 群成员 |
| `GET /api/v1/groups/{group_id}/sessions/{conversation_id}` | groups | TenantCtx | group_service.inspect_managed_session | inspect_managed_session | 会话状态和控制版本 | 托管 |
| `POST /api/v1/groups/{group_id}/sessions/{conversation_id}/instruct` | groups | TenantCtx | group_service.instruct_managed_session | instruct_managed_session | 本人会话，需核对版本和运行 | 托管 |
| `POST /api/v1/groups/{group_id}/sessions/{conversation_id}/control` | groups | TenantCtx | group_service.control_managed_session | control_managed_session | 本角色统筹的本人会话暂停、继续或取消 | 托管 |
| `POST /api/v1/groups/{group_id}/tasks/stop` | groups | TenantCtx | group_service.stop_active_tasks | — | 原群消息与全群控制 | 群消息 |
| `POST /api/v1/knowledge/ask` | knowledge | TenantCtx | knowledge_service.ask | — | 知识问答或格式目录，无等价群聊工具 | 接口 |
| `GET /api/v1/knowledge/spaces` | knowledge | TenantCtx | knowledge_service.list_spaces | list_group_knowledge_spaces query_group_resources | 仅授权共享库 | 知识库 |
| `POST /api/v1/knowledge/spaces` | knowledge | TenantCtx | knowledge_service.create_space | create_project_knowledge_space | 仅本项目空库，不自动授权 | 知识库 |
| `GET /api/v1/knowledge/formats` | knowledge | 见处理函数 | knowledge_service.formats | — | 知识问答或格式目录，无等价群聊工具 | 接口 |
| `GET /api/v1/knowledge/spaces/{space}/files` | knowledge | TenantCtx | knowledge_service.index_file, knowledge_service.list_documents | list_knowledge_documents | 仅授权库文档、版本与索引状态 | 库文档 |
| `PUT /api/v1/knowledge/spaces/{space}/files/{file_id}` | knowledge | TenantCtx | knowledge_service.include, knowledge_service.index_file | — | 来源、共享范围和索引维护由用户核对 | 库文档 |
| `POST /api/v1/knowledge/spaces/{space}/uploads` | knowledge | TenantCtx | knowledge_service.index_file, knowledge_service.upload | — | 来源、共享范围和索引维护由用户核对 | 库文档 |
| `DELETE /api/v1/knowledge/spaces/{space}/files/{file_id}` | knowledge | TenantCtx | knowledge_service.remove, memory_service.propagate_revocation | — | 来源、共享范围和索引维护由用户核对 | 库文档 |
| `GET /api/v1/knowledge/runs/{run_id}/sources` | knowledge | TenantCtx | agent_run_service.get_run, agent_run_service.run_sources | — | 引用归属原运行 | 对话 |
| `POST /api/v1/knowledge/spaces/{space}/files/{file_id}/index` | knowledge | TenantCtx | knowledge_service.index.documents, knowledge_service.index_file | — | 来源、共享范围和索引维护由用户核对 | 库文档 |
| `GET /api/v1/knowledge/projects/{project_id}/spaces` | knowledge | TenantCtx | knowledge_service.project_spaces | — | 项目资源绑定由用户核对 | 配置 |
| `PUT /api/v1/knowledge/projects/{project_id}/spaces/{space_id}` | knowledge | TenantCtx | knowledge_service.bind_project_space | — | 项目资源绑定由用户核对 | 配置 |
| `DELETE /api/v1/knowledge/projects/{project_id}/spaces/{space_id}` | knowledge | TenantCtx | knowledge_service.unbind_project_space, memory_service.propagate_revocation | — | 项目资源绑定由用户核对 | 配置 |
| `GET /api/v1/memories` | memory | TenantCtx | memory_service.list_memories | — | 群聊不可读写个人记忆 | 记忆 |
| `POST /api/v1/memories` | memory | TenantCtx | memory_service.upsert_memory | — | 群聊不可读写个人记忆 | 记忆 |
| `PATCH /api/v1/memories/{memory_id}` | memory | TenantCtx | memory_service.edit_memory | — | 群聊不可读写个人记忆 | 记忆 |
| `DELETE /api/v1/memories/{memory_id}` | memory | TenantCtx | memory_service.delete_memory | — | 群聊不可读写个人记忆 | 记忆 |
| `POST /api/v1/memories/search` | memory | TenantCtx | memory_service.recall | — | 个人记忆与撤权处理 | 接口 |
| `GET /api/v1/memories/conversations/search` | memory | TenantCtx | memory_service.search_conversations | — | 个人记忆与撤权处理 | 接口 |
| `POST /api/v1/memories/revoke` | memory | TenantCtx | memory_service.propagate_revocation | — | 个人记忆与撤权处理 | 接口 |
| `GET /api/v1/model-configs` | model_configs | TenantCtx | model_catalog_service.list_configs | — | 供应商、密钥与计费由用户管理 | 模型 |
| `POST /api/v1/model-configs` | model_configs | TenantCtx | model_catalog_service.create_config | — | 供应商、密钥与计费由用户管理 | 模型 |
| `PATCH /api/v1/model-configs/{config_id}` | model_configs | TenantCtx | model_catalog_service.update_config | — | 供应商、密钥与计费由用户管理 | 模型 |
| `DELETE /api/v1/model-configs/{config_id}` | model_configs | TenantCtx | model_catalog_service.delete_config | — | 供应商、密钥与计费由用户管理 | 模型 |
| `POST /api/v1/model-configs/{config_id}/test` | model_configs | TenantCtx | model_catalog_service.test_connectivity | — | 供应商、密钥与计费由用户管理 | 模型 |
| `POST /api/v1/projects` | projects | TenantCtx | tenancy_service.create_project | create_project | 仅组织群当前工作空间，需策略允许 | 项目 |
| `GET /api/v1/projects` | projects | TenantCtx | tenancy_service.list_projects | — | 群聊不枚举其他项目 | 项目 |
| `GET /api/v1/projects/{project_id}` | projects | TenantCtx | tenancy_service.get_project, tenancy_service.get_project_member | get_current_project | 仅当前项目基本信息 | 项目 |
| `PATCH /api/v1/projects/{project_id}` | projects | TenantCtx | tenancy_service.update_project | update_current_project | 仅名称与说明，需版本，不可归档 | 项目 |
| `DELETE /api/v1/projects/{project_id}` | projects | TenantCtx | memory_service.propagate_member_revocation, memory_service.propagate_revocation, tenancy_service.delete_project, tenancy_service.list_project_members | — | 删除项目需人工确认 | 管理 |
| `GET /api/v1/projects/{project_id}/members` | projects | TenantCtx | tenancy_service.list_project_members | list_project_members | 仅显示名与角色 | 成员 |
| `POST /api/v1/projects/{project_id}/members` | projects | TenantCtx | tenancy_service.add_project_member | — | 成员与角色管理需人工确认 | 成员 |
| `PATCH /api/v1/projects/{project_id}/members/{principal_id}` | projects | TenantCtx | tenancy_service.update_project_member_role | — | 成员与角色管理需人工确认 | 成员 |
| `DELETE /api/v1/projects/{project_id}/members/{principal_id}` | projects | TenantCtx | memory_service.propagate_member_revocation, tenancy_service.remove_project_member | — | 成员与角色管理需人工确认 | 成员 |
| `GET /api/v1/projects/{project_id}/files` | projects | TenantCtx | file_service.list_project_files | list_project_files | 仅当前项目就绪文件元数据 | 配置 |
| `PUT /api/v1/projects/{project_id}/files/{file_id}` | projects | TenantCtx | file_service.set_project_file, memory_service.propagate_revocation | — | 项目资源绑定由用户核对 | 配置 |
| `DELETE /api/v1/projects/{project_id}/files/{file_id}` | projects | TenantCtx | file_service.set_project_file, memory_service.propagate_revocation | — | 项目资源绑定由用户核对 | 配置 |
| `GET /api/v1/resource-links` | resource_links | TenantCtx | resource_link_service.list_links | — | 跨范围授权需资源方确认 | 引用 |
| `POST /api/v1/resource-links` | resource_links | TenantCtx | resource_link_service.create_or_update_link | — | 跨范围授权需资源方确认 | 引用 |
| `PATCH /api/v1/resource-links/{link_id}` | resource_links | TenantCtx | resource_link_service.update_link | — | 跨范围授权需资源方确认 | 引用 |
| `DELETE /api/v1/resource-links/{link_id}` | resource_links | TenantCtx | memory_service.propagate_revocation, resource_link_service.get_link, resource_link_service.revoke_link | — | 跨范围授权需资源方确认 | 引用 |
| `GET /api/v1/runs/{run_id}/trace` | run_events | TenantCtx | agent_run_service.run_trace | — | 原运行事件与执行过程留在对话 | 对话 |
| `GET /api/v1/runs/{run_id}/events` | run_events | TenantCtx | agent_run_service.get_run, agent_run_service.run_event_page, identity_service.worker_context | — | 原运行事件与执行过程留在对话 | 对话 |
| `GET /api/v1/models` | runs | TenantCtx | agent_run_service.list_models | — | 普通运行由原会话控制 | 对话 |
| `POST /api/v1/branches/{branch_id}/runs` | runs | TenantCtx | agent_run_service.start_run | — | 普通运行由原会话控制 | 对话 |
| `GET /api/v1/branches/{branch_id}/runs` | runs | TenantCtx | agent_run_service.list_runs_for_branch | — | 普通运行由原会话控制 | 对话 |
| `GET /api/v1/runs/{run_id}` | runs | TenantCtx | agent_run_service.get_run | — | 普通运行由原会话控制 | 对话 |
| `POST /api/v1/runs/{run_id}/commands` | runs | TenantCtx | agent_run_service.submit_command | — | 普通运行由原会话控制 | 对话 |
| `POST /api/v1/runs/{run_id}/retry` | runs | TenantCtx | agent_run_service.retry_run | — | 普通运行由原会话控制 | 对话 |
| `POST /api/v1/runs/{run_id}/human-input` | runs | TenantCtx | agent_run_service.submit_human_input_secure | — | 由被请求人补充输入或确认 | 对话 |
| `GET /api/v1/skills` | skills | TenantCtx | skill_service.list_skills | — | 技能版本、代码与启用状态由用户管理 | 技能 |
| `POST /api/v1/skills` | skills | TenantCtx | skill_service.upload_files | — | 技能版本、代码与启用状态由用户管理 | 技能 |
| `POST /api/v1/skills/import/zip` | skills | TenantCtx | skill_service.import_zip | — | 技能版本、代码与启用状态由用户管理 | 技能 |
| `POST /api/v1/skills/import/git` | skills | TenantCtx | skill_service.import_git | — | 技能版本、代码与启用状态由用户管理 | 技能 |
| `GET /api/v1/skills/{skill_id}/versions` | skills | TenantCtx | skill_service.list_versions | — | 技能版本、代码与启用状态由用户管理 | 技能 |
| `PATCH /api/v1/skills/{skill_id}` | skills | TenantCtx | skill_service.update_skill | — | 技能版本、代码与启用状态由用户管理 | 技能 |
| `DELETE /api/v1/skills/{skill_id}` | skills | TenantCtx | skill_service.delete_skill | — | 技能版本、代码与启用状态由用户管理 | 技能 |
| `POST /api/v1/skills/{skill_id}/test` | skills | TenantCtx | skill_service.test_in_sandbox | — | 技能版本、代码与启用状态由用户管理 | 技能 |
| `GET /api/v1/projects/{project_id}/skills` | skills | TenantCtx | skill_service.list_project_skills | list_project_skills | 仅本项目已启用共享技能与版本 | 接口 |
| `PUT /api/v1/projects/{project_id}/skills/{skill_id}` | skills | TenantCtx | skill_service.bind_project_skill | — | 技能绑定与构建需人工核对 | 接口 |
| `DELETE /api/v1/projects/{project_id}/skills/{skill_id}` | skills | TenantCtx | skill_service.unbind_project_skill | — | 技能绑定与构建需人工核对 | 接口 |
| `POST /api/v1/skills/builder/extract` | skills | TenantCtx | skill_builder_service.extract_from_conversation | — | 技能绑定与构建需人工核对 | 接口 |
| `POST /api/v1/skills/builder/validate` | skills | TenantCtx | skill_builder_service.validate_and_test_draft | — | 技能绑定与构建需人工核对 | 接口 |
| `POST /api/v1/skills/builder/publish` | skills | TenantCtx | skill_builder_service.publish_draft | — | 技能绑定与构建需人工核对 | 接口 |
| `POST /api/v1/tenants` | tenants | Principal | tenancy_service.create_tenant | — | 本人选择新建组织空间 | 账户 |
| `POST /api/v1/tenants/members` | tenants | TenantCtx | tenancy_service.add_member | — | 成员与角色管理需人工确认 | 成员 |
| `GET /api/v1/tenants/members` | tenants | TenantCtx | tenancy_service.list_members | — | 成员与角色管理需人工确认 | 成员 |
| `PATCH /api/v1/tenants/members/{principal_id}` | tenants | TenantCtx | tenancy_service.update_member_role | — | 成员与角色管理需人工确认 | 成员 |
| `DELETE /api/v1/tenants/current` | tenants | TenantCtx | tenancy_service.delete_tenant | — | 成员与组织边界由用户控制 | 管理 |
| `DELETE /api/v1/tenants/members/{principal_id}` | tenants | TenantCtx | memory_service.propagate_member_revocation, tenancy_service.remove_member | — | 成员与组织边界由用户控制 | 管理 |
| `GET /api/v1/workspaces` | tenants | TenantCtx | tenancy_service.list_workspaces | — | 群聊只能查当前空间，不能枚举 | 账户 |
| `POST /api/v1/workspaces` | tenants | TenantCtx | tenancy_service.create_team_workspace | — | 工作空间与路径文件操作 | 接口 |
| `PUT /api/v1/workspaces/{workspace_id}/files/{relative_path:path}` | tenants | TenantCtx | storage_service.upload_file | — | 工作空间与路径文件操作 | 接口 |
| `GET /api/v1/workspaces/{workspace_id}/files/{relative_path:path}` | tenants | TenantCtx | storage_service.download_file | — | 工作空间与路径文件操作 | 接口 |
| `GET /api/v1/workflows/{workflow_id}/versions/{version_ref}/schema` | workflow_invoke | 业务/read_run | identity_service.authenticate_with_claims, identity_service.resolve_tenant_context, workflow_service.authenticate_api_key, workflow_service.build_version_contract_schema, workflow_service.resolve_version_by_ref | — | 版本化业务契约 | 接入 |
| `POST /api/v1/workflows/{workflow_id}/versions/{version_ref}/invoke` | workflow_invoke | 业务/invoke | workflow_service.build_api_run_envelope, workflow_service.invoke_published_version, workflow_service.upload_api_input_file | — | 版本化业务接入，由获授权调用方操作 | 接口 |
| `GET /api/v1/workflows/{workflow_id}/versions/{version_ref}/runs/{workflow_run_id}` | workflow_invoke | 业务/read_run | identity_service.authenticate_with_claims, identity_service.resolve_tenant_context, workflow_service.assert_api_run_access, workflow_service.authenticate_api_key, workflow_service.build_api_run_envelope, workflow_service.get_run_detail, workflow_service.resolve_version_by_ref | — | 版本化业务接入，由获授权调用方操作 | 接口 |
| `GET /api/v1/workflows/{workflow_id}/versions/{version_ref}/runs/{workflow_run_id}/approvals` | workflow_invoke | 业务/read_run | identity_service.authenticate_with_claims, identity_service.resolve_tenant_context, workflow_service.authenticate_api_key, workflow_service.list_run_approvals, workflow_service.resolve_version_by_ref | — | 版本化业务接入，由获授权调用方操作 | 接口 |
| `GET /api/v1/workflows/{workflow_id}/versions/{version_ref}/runs/{workflow_run_id}/files/{file_id}` | workflow_invoke | 业务/read_run | identity_service.authenticate_with_claims, identity_service.resolve_tenant_context, workflow_service.authenticate_api_key, workflow_service.download_api_run_file, workflow_service.resolve_version_by_ref | — | 版本化业务接入，由获授权调用方操作 | 接口 |
| `GET /api/v1/workflows/{workflow_id}/versions/{version_ref}/tasks` | workflow_invoke | 业务/read_run | identity_service.authenticate_with_claims, identity_service.resolve_tenant_context, workflow_service.authenticate_api_key, workflow_service.list_approval_tasks, workflow_service.resolve_version_by_ref | — | 版本化业务接入，由获授权调用方操作 | 接口 |
| `POST /api/v1/workflows/{workflow_id}/versions/{version_ref}/tasks/{task_id}/complete` | workflow_invoke | 业务/respond_review | workflow_service._dispatch_workflow, workflow_service.build_api_run_envelope, workflow_service.complete_approval_task, workflow_service.get_run, workflow_service.get_run_detail | — | 业务审批由授权审核人确认 | 接口 |
| `POST /api/v1/workflows/{workflow_id}/versions/{version_ref}/runs/{workflow_run_id}/nodes/{node_id}/respond` | workflow_invoke | 业务/respond_review | workflow_service._dispatch_workflow, workflow_service.assert_api_run_access, workflow_service.build_api_run_envelope, workflow_service.get_run, workflow_service.get_run_detail, workflow_service.respond_human_review | — | 业务审核由授权审核人确认 | 接口 |
| `GET /api/v1/workflows/{workflow_id}/versions/{version_ref}/events` | workflow_invoke | 业务/read_events | identity_service.authenticate_with_claims, identity_service.resolve_tenant_context, workflow_service.authenticate_api_key, workflow_service.poll_domain_events, workflow_service.resolve_version_by_ref | — | 版本化业务接入，由获授权调用方操作 | 接口 |
| `GET /api/v1/workflows/{workflow_id}/versions/{version_ref}/reconcile` | workflow_invoke | 业务/read_events | identity_service.authenticate_with_claims, identity_service.resolve_tenant_context, workflow_service.authenticate_api_key, workflow_service.reconcile_deployment_state, workflow_service.resolve_version_by_ref | — | 版本化业务接入，由获授权调用方操作 | 接口 |
| `GET /api/v1/workflows/{workflow_id}/versions/{version_ref}/resource-reconcile/pending` | workflow_invoke | 业务/read_events | identity_service.authenticate_with_claims, identity_service.resolve_tenant_context, resource_lease_service.list_pending_pull_ack, workflow_service.authenticate_api_key, workflow_service.resolve_version_by_ref | — | 版本化业务接入，由获授权调用方操作 | 接口 |
| `POST /api/v1/workflows/{workflow_id}/versions/{version_ref}/resource-reconcile/{state_id}/ack` | workflow_invoke | 业务/invoke | identity_service.authenticate_with_claims, identity_service.resolve_tenant_context, resource_lease_service.ack_external_reconcile, workflow_service.authenticate_api_key, workflow_service.resolve_version_by_ref | — | 版本化业务接入，由获授权调用方操作 | 接口 |
| `POST /api/v1/workflows/{workflow_id}/versions/{version_ref}/resource-leases/release` | workflow_invoke | 业务/invoke | identity_service.authenticate_with_claims, identity_service.resolve_tenant_context, resource_lease_service.release_resources, workflow_service.authenticate_api_key, workflow_service.resolve_version_by_ref | — | 版本化业务接入，由获授权调用方操作 | 接口 |
| `GET /api/v1/workflows` | workflows | TenantCtx | workflow_service.list_workflow_summaries | discover_workflows | 仅可见工作流摘要 | 工作流 |
| `POST /api/v1/workflows` | workflows | TenantCtx | workflow_service.create_workflow | create_workflow_draft | 仅本项目或组织草稿 | 工作流 |
| `GET /api/v1/workflows/{workflow_id}` | workflows | TenantCtx | workflow_service.get_workflow_detail | inspect_workflow | 仅执行会话检查草稿 | 编排 |
| `GET /api/v1/workflows/{workflow_id}/tools` | workflows | TenantCtx | workflow_service.get_workflow, workflow_service.list_workflow_tools | — | 编排界面专用操作，无对应群聊工具 | 编排 |
| `PUT /api/v1/workflows/{workflow_id}/draft` | workflows | TenantCtx | workflow_service.update_draft | — | 仅支持带版本校验的增量修改 | 编排 |
| `PATCH /api/v1/workflows/{workflow_id}/draft` | workflows | TenantCtx | workflow_service.patch_workflow | patch_workflow | 仅带版本的草稿补丁，不启停计划 | 编排 |
| `POST /api/v1/workflows/{workflow_id}/validate` | workflows | TenantCtx | workflow_service.get_workflow, workflow_service.validate_dsl | validate_workflow | 只校验已有草稿 | 编排 |
| `POST /api/v1/workflows/{workflow_id}/publish` | workflows | TenantCtx | workflow_service.publish_workflow | — | 用户核对后发布 | 编排 |
| `GET /api/v1/workflows/{workflow_id}/versions` | workflows | TenantCtx | workflow_service.list_versions | list_workflow_versions | 已发布版本摘要 | 编排 |
| `PATCH /api/v1/workflows/{workflow_id}/versions/{version_id}` | workflows | TenantCtx | workflow_service.rename_version | — | 人工管理正式版本 | 编排 |
| `PUT /api/v1/workflows/{workflow_id}/environments` | workflows | TenantCtx | workflow_service.update_environment_configs | — | 环境及持续执行计划由用户管理 | 计划 |
| `GET /api/v1/workflows/{workflow_id}/applications` | workflows | TenantCtx | workflow_service.list_applications | — | 生产部署、接入范围与密钥需人工管理 | 接入 |
| `POST /api/v1/workflows/{workflow_id}/applications` | workflows | TenantCtx | workflow_service.create_application | — | 生产部署、接入范围与密钥需人工管理 | 接入 |
| `GET /api/v1/workflows/{workflow_id}/deployments` | workflows | TenantCtx | workflow_service.list_deployment_views | — | 生产部署、接入范围与密钥需人工管理 | 接入 |
| `POST /api/v1/workflows/{workflow_id}/deployments` | workflows | TenantCtx | workflow_service.create_deployment | — | 生产部署、接入范围与密钥需人工管理 | 接入 |
| `PATCH /api/v1/workflows/{workflow_id}/deployments/{deployment_id}` | workflows | TenantCtx | workflow_service.update_deployment | — | 生产部署、接入范围与密钥需人工管理 | 接入 |
| `GET /api/v1/workflows/{workflow_id}/api-keys` | workflows | TenantCtx | workflow_service.list_api_keys | — | 生产部署、接入范围与密钥需人工管理 | 接入 |
| `POST /api/v1/workflows/{workflow_id}/api-keys` | workflows | TenantCtx | workflow_service.create_api_key | — | 生产部署、接入范围与密钥需人工管理 | 接入 |
| `POST /api/v1/workflows/{workflow_id}/api-keys/{api_key_id}/rotate` | workflows | TenantCtx | workflow_service.rotate_api_key | — | 生产部署、接入范围与密钥需人工管理 | 接入 |
| `POST /api/v1/workflows/{workflow_id}/api-keys/{api_key_id}/bind` | workflows | TenantCtx | workflow_service.bind_legacy_api_key | — | 部署资源及密钥管理 | 接口 |
| `DELETE /api/v1/workflows/{workflow_id}/api-keys/{api_key_id}` | workflows | TenantCtx | workflow_service.revoke_api_key | — | 生产部署、接入范围与密钥需人工管理 | 接入 |
| `DELETE /api/v1/workflows/{workflow_id}` | workflows | TenantCtx | workflow_service.delete_workflow | — | 永久删除工作流需本人确认 | 工作流 |
| `POST /api/v1/workflows/{workflow_id}/archive` | workflows | TenantCtx | workflow_service.archive_workflow | — | 归档影响可用性 | 工作流 |
| `POST /api/v1/workflows/{workflow_id}/conversation` | workflows | TenantCtx | workflow_service.ensure_workspace_conversation | — | 编排界面专用操作，无对应群聊工具 | 编排 |
| `POST /api/v1/workflows/{workflow_id}/runs` | workflows | TenantCtx | workflow_service.get_run_detail, workflow_service.start_run | test_workflow run_workflow | 试运行或已发布版本，外部操作及凭证需人工 | 编排 |
| `POST /api/v1/workflows/{workflow_id}/nodes/{node_id}/run` | workflows | TenantCtx | workflow_service.run_single_node | — | 单节点调试由用户发起 | 编排 |
| `GET /api/v1/workflows/{workflow_id}/runs` | workflows | TenantCtx | workflow_service.list_runs | list_workflow_runs | 仅运行摘要 | 运行 |
| `GET /api/v1/workflow-runs/{workflow_run_id}` | workflows | TenantCtx | workflow_service.get_safe_run_detail | get_workflow_run diagnose_workflow_run | 状态摘要，可诊断本人运行的失败节点，不含节点输出 | 运行 |
| `GET /api/v1/workflow-runs/{workflow_run_id}/approvals` | workflows | TenantCtx | workflow_service.list_run_approvals | — | 审批信息及决定交给授权人员 | 运行 |
| `POST /api/v1/workflow-tasks/{task_id}/complete` | workflows | TenantCtx | workflow_service.complete_approval_task, workflow_service.get_run_detail | — | 审批信息及决定交给授权人员 | 运行 |
| `POST /api/v1/workflow-runs/{workflow_run_id}/cancel` | workflows | TenantCtx | workflow_service.cancel_run | cancel_workflow_run | 仅本会话发起的运行 | 运行 |
| `POST /api/v1/workflow-runs/{workflow_run_id}/resume` | workflows | TenantCtx | workflow_service.get_run_detail, workflow_service.resume_run | resume_workflow_run | 仅本会话失败重试，禁止代审批 | 运行 |
| `POST /api/v1/workflow-runs/{workflow_run_id}/nodes/{node_id}/respond` | workflows | TenantCtx | workflow_service.get_run_detail, workflow_service.respond_human_review | — | 审批信息及决定交给授权人员 | 运行 |
| `POST /api/v1/workflow-runs/{workflow_run_id}/nodes/{node_id}/recover-credential` | workflows | TenantCtx | workflow_service.get_run_detail, workflow_service.recover_node_credential | — | 凭证恢复需本人操作 | 运行 |
| `POST /api/v1/workflows/{workflow_id}/schedules` | workflows | TenantCtx | workflow_service.create_schedule | — | 环境及持续执行计划由用户管理 | 计划 |
| `GET /api/v1/workflow-schedules` | workflows | TenantCtx | workflow_service.list_schedules | list_workflow_schedules | 仅指定工作流计划状态 | 计划 |
| `POST /api/v1/workflow-schedules/preview` | workflows | TenantCtx | workflow_service.preview_schedule | — | 环境及持续执行计划由用户管理 | 计划 |
| `PATCH /api/v1/workflow-schedules/{schedule_id}` | workflows | TenantCtx | workflow_service.update_schedule | — | 环境及持续执行计划由用户管理 | 计划 |
| `DELETE /api/v1/workflow-schedules/{schedule_id}` | workflows | TenantCtx | workflow_service.update_schedule_status | — | 环境及持续执行计划由用户管理 | 计划 |
| `GET /api/v1/workflow-templates` | workflows | TenantCtx | get_workflow_templates | list_workflow_templates | 仅模板摘要，不返回完整 DSL | 工作流 |
| `POST /api/v1/workflows/from-template` | workflows | TenantCtx | workflow_service.create_workflow | create_workflow_from_template | 仅从模板创建草稿 | 工作流 |
| `GET /api/v1/workflows/{workflow_id}/resource-states` | workflows | TenantCtx | resource_lease_service.query_resources, workflow_service.get_workflow | — | 部署资源及密钥管理 | 接口 |
| `PATCH /api/v1/workflows/{workflow_id}/applications/{application_id}/webhook` | workflows | TenantCtx | webhook_outbox_service.configure_application_webhook, workflow_service._authorize_workflow_write, workflow_service.get_workflow | — | 回调配置、外部消息与重发须人工核对 | 接口 |
| `GET /api/v1/workflows/{workflow_id}/webhook-outbox` | workflows | TenantCtx | webhook_outbox_service.list_outbox, workflow_service.get_workflow | — | 回调配置、外部消息与重发须人工核对 | 接口 |
| `POST /api/v1/workflows/{workflow_id}/webhook-outbox/{outbox_id}/replay` | workflows | TenantCtx | webhook_outbox_service.replay_outbox, workflow_service._authorize_workflow_write, workflow_service.get_workflow | — | 回调配置、外部消息与重发须人工核对 | 接口 |
