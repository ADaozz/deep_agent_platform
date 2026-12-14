export interface AgentAvatarTone {
  id: string;
  avatarClass: string;
  badgeClass: string;
}

const AGENT_AVATAR_PALETTE: readonly AgentAvatarTone[] = [
  {
    id: "indigo",
    avatarClass: "bg-indigo-500/18 text-indigo-700 dark:bg-indigo-400/22 dark:text-indigo-300",
    badgeClass: "bg-indigo-500/12 text-indigo-700 dark:bg-indigo-400/15 dark:text-indigo-300",
  },
  {
    id: "emerald",
    avatarClass: "bg-emerald-500/18 text-emerald-700 dark:bg-emerald-400/22 dark:text-emerald-300",
    badgeClass: "bg-emerald-500/12 text-emerald-700 dark:bg-emerald-400/15 dark:text-emerald-300",
  },
  {
    id: "amber",
    avatarClass: "bg-amber-500/20 text-amber-700 dark:bg-amber-400/22 dark:text-amber-300",
    badgeClass: "bg-amber-500/14 text-amber-700 dark:bg-amber-400/15 dark:text-amber-300",
  },
  {
    id: "rose",
    avatarClass: "bg-rose-500/18 text-rose-700 dark:bg-rose-400/22 dark:text-rose-300",
    badgeClass: "bg-rose-500/12 text-rose-700 dark:bg-rose-400/15 dark:text-rose-300",
  },
  {
    id: "sky",
    avatarClass: "bg-sky-500/18 text-sky-700 dark:bg-sky-400/22 dark:text-sky-300",
    badgeClass: "bg-sky-500/12 text-sky-700 dark:bg-sky-400/15 dark:text-sky-300",
  },
  {
    id: "violet",
    avatarClass: "bg-violet-500/18 text-violet-700 dark:bg-violet-400/22 dark:text-violet-300",
    badgeClass: "bg-violet-500/12 text-violet-700 dark:bg-violet-400/15 dark:text-violet-300",
  },
  {
    id: "teal",
    avatarClass: "bg-teal-500/18 text-teal-700 dark:bg-teal-400/22 dark:text-teal-300",
    badgeClass: "bg-teal-500/12 text-teal-700 dark:bg-teal-400/15 dark:text-teal-300",
  },
  {
    id: "orange",
    avatarClass: "bg-orange-500/18 text-orange-700 dark:bg-orange-400/22 dark:text-orange-300",
    badgeClass: "bg-orange-500/12 text-orange-700 dark:bg-orange-400/15 dark:text-orange-300",
  },
];

function hashString(input: string): number {
  let hash = 2166136261;
  for (let i = 0; i < input.length; i += 1) {
    hash ^= input.charCodeAt(i);
    hash = Math.imul(hash, 16777619);
  }
  return hash >>> 0;
}

/**
 * Builds a deterministic, collision-avoiding tone map for all agents in a group
 * so each agent gets a distinct avatar color within the group.
 */
export function buildAgentToneMap(
  agents: ReadonlyArray<{ agent_id: string; name?: string }>,
): Map<string, AgentAvatarTone> {
  const map = new Map<string, AgentAvatarTone>();
  const used = new Set<number>();

  for (const agent of agents) {
    const key = agent.agent_id || agent.name || "";
    let idx = hashString(key) % AGENT_AVATAR_PALETTE.length;
    if (used.size < AGENT_AVATAR_PALETTE.length) {
      while (used.has(idx)) {
        idx = (idx + 1) % AGENT_AVATAR_PALETTE.length;
      }
    }
    used.add(idx);
    const tone = AGENT_AVATAR_PALETTE[idx];
    if (agent.agent_id) map.set(agent.agent_id, tone);
    if (agent.name) map.set(agent.name.toLowerCase(), tone);
  }
  return map;
}

export function getAgentAvatarTone(
  agentIdOrName: string,
  toneMap?: ReadonlyMap<string, AgentAvatarTone>,
): AgentAvatarTone {
  if (toneMap) {
    const byId = toneMap.get(agentIdOrName);
    if (byId) return byId;
    const byName = toneMap.get(agentIdOrName.toLowerCase());
    if (byName) return byName;
  }
  const idx = hashString(agentIdOrName || "agent") % AGENT_AVATAR_PALETTE.length;
  return AGENT_AVATAR_PALETTE[idx];
}
