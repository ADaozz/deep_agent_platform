export function conditionPath(path: string) {
  return path.split(".").map((part, i) => {
    if (i === 0) return part;
    return /^[a-zA-Z][a-zA-Z0-9_]*$/.test(part) ? "." + part : `[${JSON.stringify(part)}]`;
  }).join("");
}

export type ConditionOp =
  | "eq"
  | "neq"
  | "contains"
  | "not_contains"
  | "gt"
  | "gte"
  | "lt"
  | "lte"
  | "not_empty"
  | "is_empty"
  | "is_true"
  | "is_false";

export interface ConditionRule {
  id: string;
  variable: string;
  op: ConditionOp;
  value: string;
}

function formatLiteral(raw: string, numeric = false): string {
  const trimmed = raw.trim();
  if (numeric || (trimmed !== "" && /^-?\d+(\.\d+)?$/.test(trimmed))) {
    return trimmed === "" ? "0" : trimmed;
  }
  if (trimmed === "true" || trimmed === "True") return "True";
  if (trimmed === "false" || trimmed === "False") return "False";
  return JSON.stringify(raw);
}

function unquoteString(raw: string): string {
  const s = raw.trim();
  if ((s.startsWith('"') && s.endsWith('"')) || (s.startsWith("'") && s.endsWith("'"))) {
    try {
      return JSON.parse(s.startsWith("'") ? `"${s.slice(1, -1).replace(/"/g, '\\"')}"` : s);
    } catch {
      return s.slice(1, -1);
    }
  }
  return s;
}

export function serializeConditionRules(rules: ConditionRule[], combinator: "and" | "or"): string {
  const clauses = rules
    .filter((r) => r.variable.trim())
    .map((r) => {
      const path = conditionPath(r.variable.trim());
      switch (r.op) {
        case "is_true":
          return `${path} == True`;
        case "is_false":
          return `${path} == False`;
        case "is_empty":
          return `not ${path}`;
        case "not_empty":
          return `(${path} != None and ${path} != "")`;
        case "contains":
          return `${JSON.stringify(r.value)} in ${path}`;
        case "not_contains":
          return `${JSON.stringify(r.value)} not in ${path}`;
        case "eq":
          return `${path} == ${formatLiteral(r.value, false)}`;
        case "neq":
          return `${path} != ${formatLiteral(r.value, false)}`;
        case "gt":
          return `${path} > ${formatLiteral(r.value, true)}`;
        case "gte":
          return `${path} >= ${formatLiteral(r.value, true)}`;
        case "lt":
          return `${path} < ${formatLiteral(r.value, true)}`;
        case "lte":
          return `${path} <= ${formatLiteral(r.value, true)}`;
      }
    });
  return clauses.join(` ${combinator} `);
}

function splitTopLevel(expr: string, sep: " and " | " or "): string[] {
  const parts: string[] = [];
  let depth = 0;
  let quote: string | null = null;
  let start = 0;
  for (let i = 0; i < expr.length; i++) {
    const ch = expr[i];
    if (quote) {
      if (ch === "\\" && i + 1 < expr.length) {
        i++;
      } else if (ch === quote) {
        quote = null;
      }
      continue;
    }
    if (ch === '"' || ch === "'") {
      quote = ch;
      continue;
    }
    if (ch === "(" || ch === "[") depth++;
    else if (ch === ")" || ch === "]") depth = Math.max(0, depth - 1);
    else if (depth === 0 && expr.slice(i, i + sep.length) === sep) {
      parts.push(expr.slice(start, i).trim());
      start = i + sep.length;
      i += sep.length - 1;
    }
  }
  parts.push(expr.slice(start).trim());
  return parts;
}

const VAR_PATH_RE = String.raw`(?:inputs|nodes|state|loop|sys|env|approval)(?:\.[a-zA-Z0-9_-]+|\[(?:"[^"]+"|'[^']+')\])+`;

function normalizeVarPath(raw: string): string {
  return raw.replace(/\[(?:"([^"]+)"|'([^']+)')\]/g, (_, a, b) => `.${a ?? b}`);
}

function parseSingleClause(clause: string, index: number): ConditionRule | null {
  const c = clause.trim();
  const id = `rule_${index}`;

  const notEmptyMatch = c.match(
    new RegExp(`^\\((${VAR_PATH_RE})\\s*!=\\s*None\\s+and\\s+(${VAR_PATH_RE})\\s*!=\\s*(?:""|'')\\)$`),
  );
  if (notEmptyMatch && notEmptyMatch[1] === notEmptyMatch[2]) {
    return { id, variable: normalizeVarPath(notEmptyMatch[1]), op: "not_empty", value: "" };
  }
  const emptyMatch = c.match(new RegExp(`^not\\s+(${VAR_PATH_RE})$`));
  if (emptyMatch) {
    return { id, variable: normalizeVarPath(emptyMatch[1]), op: "is_empty", value: "" };
  }
  const containsMatch = c.match(
    new RegExp(`^((?:"(?:[^"\\\\]|\\\\.)*"|'(?:[^'\\\\]|\\\\.)*'))\\s+(not\\s+in|in)\\s+(${VAR_PATH_RE})$`),
  );
  if (containsMatch) {
    return {
      id,
      variable: normalizeVarPath(containsMatch[3]),
      op: containsMatch[2].startsWith("not") ? "not_contains" : "contains",
      value: unquoteString(containsMatch[1]),
    };
  }
  const cmpMatch = c.match(new RegExp(`^(${VAR_PATH_RE})\\s*(==|!=|>=|<=|>|<)\\s*(.+)$`));
  if (cmpMatch) {
    const variable = normalizeVarPath(cmpMatch[1]);
    const rawOp = cmpMatch[2];
    const rhs = cmpMatch[3].trim();
    if (rawOp === "==" && (rhs === "True" || rhs === "true")) {
      return { id, variable, op: "is_true", value: "" };
    }
    if (rawOp === "==" && (rhs === "False" || rhs === "false")) {
      return { id, variable, op: "is_false", value: "" };
    }
    const opMap: Record<string, ConditionOp> = {
      "==": "eq",
      "!=": "neq",
      ">": "gt",
      ">=": "gte",
      "<": "lt",
      "<=": "lte",
    };
    return { id, variable, op: opMap[rawOp], value: unquoteString(rhs) };
  }
  return null;
}

export function parseConditionExpression(
  expr: string,
): { combinator: "and" | "or"; rules: ConditionRule[] } | null {
  const clean = expr.trim();
  if (!clean) return { combinator: "and", rules: [] };

  const orParts = splitTopLevel(clean, " or ");
  if (orParts.length > 1) {
    const parsed = orParts.map((part, idx) => parseSingleClause(part, idx));
    if (parsed.every((p): p is ConditionRule => p !== null)) {
      return { combinator: "or", rules: parsed };
    }
    return null;
  }

  const andParts = splitTopLevel(clean, " and ");
  const parsed = andParts.map((part, idx) => parseSingleClause(part, idx));
  if (parsed.every((p): p is ConditionRule => p !== null)) {
    return { combinator: "and", rules: parsed };
  }
  return null;
}
