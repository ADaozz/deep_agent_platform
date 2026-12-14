export interface AgentAvatarTone {
  id: string;
  avatarClass: string;
  badgeClass: string;
  nameClass: string;
  mentionClass: string;
}

const AGENT_AVATAR_PALETTE: readonly AgentAvatarTone[] = [
  {
    id: "indigo",
    avatarClass: "bg-indigo-500/14 text-indigo-700/90 dark:bg-indigo-400/18 dark:text-indigo-300/90",
    badgeClass: "bg-indigo-500/12 text-indigo-700/85 dark:bg-indigo-400/15 dark:text-indigo-300/85",
    nameClass: "text-indigo-700/85 dark:text-indigo-300/90",
    mentionClass: "text-indigo-600/90 hover:text-indigo-700 dark:text-indigo-300/90 dark:hover:text-indigo-200",
  },
  {
    id: "emerald",
    avatarClass: "bg-emerald-500/14 text-emerald-700/90 dark:bg-emerald-400/18 dark:text-emerald-300/90",
    badgeClass: "bg-emerald-500/12 text-emerald-700/85 dark:bg-emerald-400/15 dark:text-emerald-300/85",
    nameClass: "text-emerald-700/85 dark:text-emerald-300/90",
    mentionClass: "text-emerald-700/90 hover:text-emerald-800 dark:text-emerald-300/90 dark:hover:text-emerald-200",
  },
  {
    id: "amber",
    avatarClass: "bg-amber-500/15 text-amber-700/90 dark:bg-amber-400/18 dark:text-amber-300/90",
    badgeClass: "bg-amber-500/12 text-amber-700/85 dark:bg-amber-400/15 dark:text-amber-300/85",
    nameClass: "text-amber-700/85 dark:text-amber-300/90",
    mentionClass: "text-amber-700/90 hover:text-amber-800 dark:text-amber-300/90 dark:hover:text-amber-200",
  },
  {
    id: "rose",
    avatarClass: "bg-rose-500/14 text-rose-700/90 dark:bg-rose-400/18 dark:text-rose-300/90",
    badgeClass: "bg-rose-500/12 text-rose-700/85 dark:bg-rose-400/15 dark:text-rose-300/85",
    nameClass: "text-rose-700/85 dark:text-rose-300/90",
    mentionClass: "text-rose-600/90 hover:text-rose-700 dark:text-rose-300/90 dark:hover:text-rose-200",
  },
  {
    id: "sky",
    avatarClass: "bg-sky-500/14 text-sky-700/90 dark:bg-sky-400/18 dark:text-sky-300/90",
    badgeClass: "bg-sky-500/12 text-sky-700/85 dark:bg-sky-400/15 dark:text-sky-300/85",
    nameClass: "text-sky-700/85 dark:text-sky-300/90",
    mentionClass: "text-sky-600/90 hover:text-sky-700 dark:text-sky-300/90 dark:hover:text-sky-200",
  },
  {
    id: "violet",
    avatarClass: "bg-violet-500/14 text-violet-700/90 dark:bg-violet-400/18 dark:text-violet-300/90",
    badgeClass: "bg-violet-500/12 text-violet-700/85 dark:bg-violet-400/15 dark:text-violet-300/85",
    nameClass: "text-violet-700/85 dark:text-violet-300/90",
    mentionClass: "text-violet-600/90 hover:text-violet-700 dark:text-violet-300/90 dark:hover:text-violet-200",
  },
  {
    id: "teal",
    avatarClass: "bg-teal-500/14 text-teal-700/90 dark:bg-teal-400/18 dark:text-teal-300/90",
    badgeClass: "bg-teal-500/12 text-teal-700/85 dark:bg-teal-400/15 dark:text-teal-300/85",
    nameClass: "text-teal-700/85 dark:text-teal-300/90",
    mentionClass: "text-teal-700/90 hover:text-teal-800 dark:text-teal-300/90 dark:hover:text-teal-200",
  },
  {
    id: "orange",
    avatarClass: "bg-orange-500/14 text-orange-700/90 dark:bg-orange-400/18 dark:text-orange-300/90",
    badgeClass: "bg-orange-500/12 text-orange-700/85 dark:bg-orange-400/15 dark:text-orange-300/85",
    nameClass: "text-orange-700/85 dark:text-orange-300/90",
    mentionClass: "text-orange-700/90 hover:text-orange-800 dark:text-orange-300/90 dark:hover:text-orange-200",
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
  return buildParticipantToneMap(agents, []);
}

/**
 * Builds a deterministic, collision-avoiding low-saturation tone map for all
 * group participants (Agents and human members) so each member keeps a stable
 * identity color across avatar, sender name, and @Mention.
 */
export function buildParticipantToneMap(
  agents: ReadonlyArray<{ agent_id: string; name?: string }>,
  members: ReadonlyArray<{ principal_id: string; display_name?: string; email?: string }>,
): Map<string, AgentAvatarTone> {
  const map = new Map<string, AgentAvatarTone>();
  const used = new Set<number>();

  const assign = (key: string, aliases: string[]) => {
    let idx = hashString(key) % AGENT_AVATAR_PALETTE.length;
    if (used.size < AGENT_AVATAR_PALETTE.length) {
      while (used.has(idx)) {
        idx = (idx + 1) % AGENT_AVATAR_PALETTE.length;
      }
    }
    used.add(idx);
    const tone = AGENT_AVATAR_PALETTE[idx];
    for (const alias of aliases) {
      if (alias) map.set(alias, tone);
    }
  };

  for (const agent of agents) {
    const key = agent.agent_id || agent.name || "agent";
    const aliases = [agent.agent_id];
    if (agent.name) {
      aliases.push(agent.name.toLowerCase());
      aliases.push(agent.name.replace(/\s+/g, "").toLowerCase());
    }
    assign(key, aliases);
  }

  for (const member of members) {
    const key = member.principal_id || member.email || member.display_name || "member";
    const aliases = [member.principal_id];
    if (member.display_name) {
      aliases.push(member.display_name.toLowerCase());
      aliases.push(member.display_name.replace(/\s+/g, "").toLowerCase());
    }
    if (member.email) {
      aliases.push(member.email.toLowerCase());
      const prefix = member.email.split("@")[0];
      if (prefix) aliases.push(prefix.toLowerCase());
    }
    assign(key, aliases);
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
