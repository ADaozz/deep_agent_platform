export const CONDITION_MAX_LENGTH = 500;

const PYTHON_KEYWORDS = new Set(
  "False None True and as assert async await break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield".split(" "),
);

export function conditionPath(path: string) {
  return path.split(".").map((part, i) => {
    if (i === 0) return part;
    return /^[a-zA-Z][a-zA-Z0-9_]*$/.test(part) && !PYTHON_KEYWORDS.has(part)
      ? "." + part
      : `[${JSON.stringify(part)}]`;
  }).join("");
}

const COMPARISONS = { eq: "==", neq: "!=", gt: ">", gte: ">=", lt: "<", lte: "<=" } as const;

export type ConditionOp =
  | keyof typeof COMPARISONS
  | "contains"
  | "not_contains"
  | "not_empty"
  | "is_empty"
  | "is_falsy"
  | "is_true"
  | "is_false";

export interface ConditionRule {
  id: string;
  variable: string;
  op: ConditionOp;
  value: string;
  literal?: "number" | "text";
}

export interface ConditionGroup {
  id: string;
  combinator: "and" | "or";
  rules: (ConditionRule | ConditionGroup)[];
  variable?: never;
  op?: never;
  value?: never;
}

const ROOT = "(?:inputs|nodes|state|loop|sys|env|approval)";
const FIELD = "[a-zA-Z0-9_-]+";
const VARIABLE = new RegExp(`^${ROOT}(?:\\.${FIELD})+$`);
const PATH = String.raw`${ROOT}(?:\.[a-zA-Z][a-zA-Z0-9_]*|\[(?:"${FIELD}"|'${FIELD}')\])+`;
const NUMBER = /^-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?$/;

function isNumber(value: string) {
  return NUMBER.test(value) && Number.isFinite(Number(value));
}

export function numericCondition(rule: ConditionRule): boolean {
  return rule.op === "eq" || rule.op === "neq" ? rule.literal === "number" : rule.op in COMPARISONS;
}

function serializeRule(rule: ConditionRule, depth: number): string {
  const variable = rule.variable.trim();
  if (!VARIABLE.test(variable)) return "";
  const path = conditionPath(variable);
  const { op, value } = rule;
  const emptyCheck = op === "is_empty" || op === "not_empty";
  // The backend counts Expression, BoolOp, Compare and every lookup up to the root Name.
  if (depth + variable.split(".").length + (emptyCheck ? 1 : 0) > 20) return "";
  switch (op) {
    case "is_true":
      return `${path} == True`;
    case "is_false":
      return `${path} == False`;
    case "is_falsy":
      return `not ${path}`;
    case "is_empty":
      return `(${path} == None or ${path} == "")`;
    case "not_empty":
      return `(${path} != None and ${path} != "")`;
    case "contains":
    case "not_contains":
      return value ? `${JSON.stringify(value)} ${op === "contains" ? "in" : "not in"} ${path}` : "";
    default: {
      if (!value) return "";
      const numeric = numericCondition(rule);
      const literal = numeric ? value.trim() : JSON.stringify(value);
      if (numeric && !isNumber(literal)) return "";
      return `${path} ${COMPARISONS[op]} ${literal}`;
    }
  }
}

export function serializeConditionRules(
  rules: ConditionGroup["rules"],
  combinator: ConditionGroup["combinator"],
  depth = 1,
): string {
  const childDepth = depth + (rules.length > 1 ? 1 : 0);
  const clauses: string[] = [];
  for (const rule of rules) {
    if ("rules" in rule) {
      const nested = serializeConditionRules(rule.rules, rule.combinator, childDepth);
      if (!nested) return "";
      clauses.push(`(${nested})`);
    } else {
      const clause = serializeRule(rule, childDepth);
      if (!clause) return "";
      clauses.push(clause);
    }
  }
  return clauses.join(` ${combinator} `);
}

function normalizePath(raw: string): string {
  return raw.replace(/\[["']([^"']+)["']\]/g, ".$1");
}

const STRING = String.raw`(?:"(?:[^"\\\r\n]|\\.)*"|'(?:[^'\\\r\n]|\\.)*')`;
const QUOTED = new RegExp(`^${STRING}$`);
const TOKENS = new RegExp(`${STRING}|[()]|\\b(?:and|or)\\b`, "g");
const MEMBERSHIP = new RegExp(`^(${STRING})\\s+(not\\s+in|in)\\s+(${PATH})$`);
const COMPARISON = new RegExp(`^(${PATH})\\s*(==|!=|>=|<=|>|<)\\s*(.+)$`);
const NEGATED = new RegExp(`^not\\s+(${PATH})$`);
const EMPTY = new RegExp(String.raw`^\(\s*(${PATH})\s*(==|!=)\s*None\s+(or|and)\s+\1\s*\2\s*(?:""|'')\s*\)$`);

function readString(raw: string): string | null {
  if (!QUOTED.test(raw)) return null;
  const inner = raw.slice(1, -1).replace(/\\.|"/g, (token) => {
    if (token === "\\'") return "'";
    if (token === '"') return '\\"';
    return token;
  });
  // Only decode escapes with the same meaning in Python and JSON.
  if (inner.match(/\\./g)?.includes("\\/")) return null;
  try {
    const value: string = JSON.parse(`"${inner}"`);
    return /[\r\n]/.test(value) ? null : value;
  } catch {
    return null;
  }
}

function parseRule(text: string, id: string): ConditionRule | null {
  const empty = EMPTY.exec(text);
  if (empty && (empty[2] === "==") === (empty[3] === "or")) {
    return { id, variable: normalizePath(empty[1]), op: empty[2] === "==" ? "is_empty" : "not_empty", value: "" };
  }
  const negated = NEGATED.exec(text);
  if (negated) return { id, variable: normalizePath(negated[1]), op: "is_falsy", value: "" };
  const membership = MEMBERSHIP.exec(text);
  if (membership) {
    const value = readString(membership[1]);
    const op = membership[2] === "in" ? "contains" : "not_contains";
    return value ? { id, variable: normalizePath(membership[3]), op, value } : null;
  }
  const comparison = COMPARISON.exec(text);
  if (!comparison) return null;
  const [, path, symbol, rhs] = comparison;
  const variable = normalizePath(path);
  if (symbol === "==" && /^(?:True|true|False|false)$/.test(rhs)) {
    return { id, variable, op: rhs.toLowerCase() === "true" ? "is_true" : "is_false", value: "" };
  }
  const op = (Object.keys(COMPARISONS) as (keyof typeof COMPARISONS)[]).find((key) => COMPARISONS[key] === symbol);
  if (!op) return null;
  if (isNumber(rhs)) {
    return { id, variable, op, value: rhs, literal: "number" };
  }
  if (op !== "eq" && op !== "neq") return null;
  const value = readString(rhs);
  return value ? { id, variable, op, value, literal: "text" } : null;
}

function parseItem(text: string, id: string, depth: number): ConditionGroup | ConditionRule | null {
  if (!text || depth > 20) return null;
  const rule = parseRule(text, id);
  if (rule) return rule;

  const splits: Record<"or" | "and", number[]> = { or: [], and: [] };
  let level = 0;
  let wrapped = text.startsWith("(");
  for (const token of text.matchAll(TOKENS)) {
    const word = token[0];
    if (word === "(") level++;
    if (word === ")") {
      if (--level < 0) return null;
      if (level === 0 && token.index !== text.length - 1) wrapped = false;
    }
    if (level === 0 && (word === "or" || word === "and")) splits[word].push(token.index);
  }
  if (level !== 0) return null;
  if (wrapped) return parseItem(text.slice(1, -1).trim(), id, depth + 1);

  // Split at the lowest precedence first, keeping the operand order for short-circuit evaluation.
  const combinator = splits.or.length ? "or" : "and";
  if (!splits[combinator].length) return null;
  const rules: ConditionGroup["rules"] = [];
  let start = 0;
  for (const end of [...splits[combinator], text.length]) {
    const child = parseItem(text.slice(start, end).trim(), `${id}.${rules.length}`, depth + 1);
    if (!child) return null;
    rules.push(child);
    start = end + combinator.length;
  }
  return { id, combinator, rules };
}

export function parseConditionExpression(expression: string): ConditionGroup | null {
  const text = expression.trim();
  if (!text) return { id: "root", combinator: "and", rules: [] };
  if ([...text].length > CONDITION_MAX_LENGTH) return null;
  const parsed = parseItem(text, "0", 0);
  if (!parsed) return null;
  return "rules" in parsed ? parsed : { id: "root", combinator: "and", rules: [parsed] };
}
