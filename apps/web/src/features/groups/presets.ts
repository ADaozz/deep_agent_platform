import type { GroupRolePreset, GroupTeamPreset } from "@/lib/api";

export const FALLBACK_GROUP_ROLES: GroupRolePreset[] = [
  {
    role_id: "researcher",
    name: "研究员",
    role_description: "负责信息检索、资料调研、事实核查与来源验证，提供可靠、可追溯的信息与证据，明确区分事实和推测。",
  },
  {
    role_id: "analyst",
    name: "分析师",
    role_description: "负责数据分析、逻辑推演、方案比较与结论提炼，从已有信息中发现规律、问题和潜在价值。",
  },
  {
    role_id: "planner",
    name: "规划师",
    role_description: "负责目标分析、需求定义、方案设计、任务拆解与验收标准制定，权衡成本、收益和可行性。",
  },
  {
    role_id: "engineer",
    name: "工程师",
    role_description: "负责技术实现、代码编写、系统构建、故障排查与自动化执行，以实际可运行、可验证的成果为目标。",
  },
  {
    role_id: "designer",
    name: "设计师",
    role_description: "负责视觉设计、交互体验、信息表达与创意构思，兼顾审美、功能、可用性与一致性。",
  },
  {
    role_id: "reviewer",
    name: "审查员",
    role_description: "负责独立审查方案与交付成果，识别错误、风险、遗漏及不合理假设，提供有证据支撑的修改建议。",
  },
];

export const FALLBACK_GROUP_TEAMS: GroupTeamPreset[] = [
  {
    team_id: "research",
    name: "研究团队",
    role_ids: ["researcher", "analyst", "reviewer"],
    role_names: ["研究员", "分析师", "审查员"],
    default_role_id: "researcher",
    default_role_name: "研究员",
    goal: "可信的信息、知识与研究结论",
  },
  {
    team_id: "engineering",
    name: "研发团队",
    role_ids: ["planner", "engineer", "reviewer"],
    role_names: ["规划师", "工程师", "审查员"],
    default_role_id: "engineer",
    default_role_name: "工程师",
    goal: "可运行、可验证的技术成果",
  },
  {
    team_id: "creative",
    name: "创意团队",
    role_ids: ["researcher", "designer", "reviewer"],
    role_names: ["研究员", "设计师", "审查员"],
    default_role_id: "designer",
    default_role_name: "设计师",
    goal: "具有质量与创意的设计作品",
  },
  {
    team_id: "decision",
    name: "决策团队",
    role_ids: ["researcher", "analyst", "planner", "reviewer"],
    role_names: ["研究员", "分析师", "规划师", "审查员"],
    default_role_id: "planner",
    default_role_name: "规划师",
    goal: "有依据的决策与行动方案",
  },
];
