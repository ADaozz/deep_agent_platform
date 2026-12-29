"""Pure node-level data masking / desensitization engine for Workflows.

Clean Architecture invariant: ZERO imports from SQLAlchemy, FastAPI, Temporal, or adapter packages.
Supports deterministic masking (Phase 1: partial masking & redaction) and reserves deterministic
placeholder tokenization hooks (Phase 2) for downstream authorized restoration.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

# ReDoS guard: reject nested quantifiers like (a+)+, (.*)*, ([a-z]+){2,}
_REDOS_NESTED_QUANTIFIER_RE = re.compile(r"\([^)]*[+*?][^)]*\)\s*[+*{]")

# Built-in enterprise PII / secret detection patterns
_PHONE_CN_RE = re.compile(r"(?<!\d)(1[3-9]\d)(\d{4})(\d{4})(?!\d)")
_ID_CARD_CN_RE = re.compile(r"(?<!\d)([1-9]\d{3})(\d{10})(\d{3}[0-9Xx])(?!\d)")
_BANK_CARD_RE = re.compile(r"(?<!\d)(\d{4})([\d -]{7,13})(\d{4})(?!\d)")
_EMAIL_RE = re.compile(r"\b([a-zA-Z0-9._%+-])([a-zA-Z0-9._%+-]*)(@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,})\b")
_IPV4_RE = re.compile(r"(?<!\d)(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?!\d)")
_SECRET_KEY_RE = re.compile(
    r"(?i)(?:\b(?:sk|pk|ak|dap_wf|ghp|gho|glpat|xoxb|xoxp)_[A-Za-z0-9_-]{8,}\b"
    r"|\bAKIA[0-9A-Z]{16}\b)"
)
_SECRET_BEARER_RE = re.compile(r"(?i)(\bBearer\s+)([A-Za-z0-9._~+/=-]{12,})")
_SECRET_KV_RE = re.compile(r"(?i)(\b(?:password|passwd|secret|api_key|apikey|access_token)\s*[=:]\s*)([^\s,;\"']{4,})")

VALID_MASKING_PRESETS = frozenset({"phone_cn", "id_card_cn", "bank_card", "email", "ipv4", "secret_key"})


def validate_custom_regex(pattern: str) -> None:
    """Validate regex syntax and reject obvious catastrophic backtracking patterns."""
    raw = (pattern or "").strip()
    if not raw:
        raise ValueError("脱敏正则表达式不能为空")
    if len(raw) > 200:
        raise ValueError("脱敏正则表达式长度不能超过 200 字符")
    if _REDOS_NESTED_QUANTIFIER_RE.search(raw):
        raise ValueError("脱敏正则表达式存在嵌套量词风险（ReDoS），请简化表达式")
    try:
        re.compile(raw)
    except re.error as exc:
        raise ValueError(f"脱敏正则表达式语法无效：{exc}") from exc


def _luhn_or_card_like(digits: str) -> bool:
    return 16 <= len(digits) <= 19 and digits.isdigit()


def _mask_scalar_value(value: Any, *, strategy: str, label: str = "FIELD") -> Any:
    """Mask an entire targeted field value (used for target_fields matching)."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "[REDACTED]" if strategy == "redact" else "***"
    if isinstance(value, (int, float)):
        return "[REDACTED]" if strategy == "redact" else "***"
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return value
        if strategy == "redact":
            return f"[已脱敏:{label}]"
        if strategy == "placeholder_token":
            return f"{{{{MASK_{label}}}}}"
        # mask_partial: keep subtle prefix/suffix for readability while hiding core payload
        if len(s) <= 2:
            return "*" * len(s)
        if len(s) <= 6:
            return s[0] + "*" * (len(s) - 2) + s[-1]
        return s[:2] + "*" * min(8, len(s) - 4) + s[-2:]
    if isinstance(value, list):
        return [_mask_scalar_value(item, strategy=strategy, label=label) for item in value]
    if isinstance(value, Mapping):
        return {k: _mask_scalar_value(v, strategy=strategy, label=str(k).upper()[:16]) for k, v in value.items()}
    return "[已脱敏]"


def _apply_presets_to_text(text: str, presets: Sequence[str], *, strategy: str) -> tuple[str, int]:
    if not text or not presets:
        return text, 0
    hits = 0
    out = text

    if "secret_key" in presets:
        def _rep_secret(m: re.Match[str]) -> str:
            nonlocal hits
            hits += 1
            if strategy == "placeholder_token":
                return f"{{{{MASK_SECRET_{hits}}}}}"
            return "[REDACTED_SECRET]"

        def _rep_prefixed_secret(m: re.Match[str]) -> str:
            nonlocal hits
            hits += 1
            token = f"{{{{MASK_SECRET_{hits}}}}}" if strategy == "placeholder_token" else "[REDACTED_SECRET]"
            return f"{m.group(1)}{token}"

        out = _SECRET_KEY_RE.sub(_rep_secret, out)
        out = _SECRET_BEARER_RE.sub(_rep_prefixed_secret, out)
        out = _SECRET_KV_RE.sub(_rep_prefixed_secret, out)

    if "id_card_cn" in presets:
        def _rep_id(m: re.Match[str]) -> str:
            nonlocal hits
            hits += 1
            if strategy == "redact":
                return "[已脱敏:ID_CARD]"
            if strategy == "placeholder_token":
                return f"{{{{MASK_ID_CARD_{hits}}}}}"
            return f"{m.group(1)}**********{m.group(3)}"

        out = _ID_CARD_CN_RE.sub(_rep_id, out)

    if "bank_card" in presets:
        def _rep_bank(m: re.Match[str]) -> str:
            nonlocal hits
            digits = re.sub(r"[\s-]", "", m.group(0))
            if not _luhn_or_card_like(digits):
                return m.group(0)
            hits += 1
            if strategy == "redact":
                return "[已脱敏:BANK_CARD]"
            if strategy == "placeholder_token":
                return f"{{{{MASK_BANK_CARD_{hits}}}}}"
            return f"{m.group(1)} **** **** {m.group(3)}"

        out = _BANK_CARD_RE.sub(_rep_bank, out)

    if "phone_cn" in presets:
        def _rep_phone(m: re.Match[str]) -> str:
            nonlocal hits
            hits += 1
            if strategy == "redact":
                return "[已脱敏:PHONE]"
            if strategy == "placeholder_token":
                return f"{{{{MASK_PHONE_{hits}}}}}"
            return f"{m.group(1)}****{m.group(3)}"

        out = _PHONE_CN_RE.sub(_rep_phone, out)

    if "email" in presets:
        def _rep_email(m: re.Match[str]) -> str:
            nonlocal hits
            hits += 1
            if strategy == "redact":
                return "[已脱敏:EMAIL]"
            if strategy == "placeholder_token":
                return f"{{{{MASK_EMAIL_{hits}}}}}"
            return f"{m.group(1)}***{m.group(3)}"

        out = _EMAIL_RE.sub(_rep_email, out)

    if "ipv4" in presets:
        def _rep_ip(m: re.Match[str]) -> str:
            nonlocal hits
            octets = [int(m.group(i)) for i in range(1, 5)]
            if any(o > 255 for o in octets):
                return m.group(0)
            hits += 1
            if strategy == "redact":
                return "[已脱敏:IP]"
            if strategy == "placeholder_token":
                return f"{{{{MASK_IP_{hits}}}}}"
            return f"{octets[0]}.*.*.{octets[3]}"

        out = _IPV4_RE.sub(_rep_ip, out)

    return out, hits


def _apply_custom_patterns_to_text(
    text: str,
    custom_patterns: Sequence[Any],
    *,
    strategy: str,
) -> tuple[str, int]:
    if not text or not custom_patterns:
        return text, 0
    hits = 0
    out = text
    for item in custom_patterns:
        pat = item.pattern if hasattr(item, "pattern") else str(item.get("pattern") or "")
        rep = item.replacement if hasattr(item, "replacement") else str(item.get("replacement") or "***")
        name = item.name if hasattr(item, "name") else str(item.get("name") or "CUSTOM")
        if not pat:
            continue
        try:
            compiled = re.compile(pat)
        except re.error:
            continue

        def _replace(m: re.Match[str], _rep: str = rep, _name: str = name) -> str:
            nonlocal hits
            hits += 1
            if strategy == "placeholder_token":
                safe_tag = re.sub(r"[^A-Za-z0-9_]", "_", _name.upper())[:20] or "CUSTOM"
                return f"{{{{MASK_{safe_tag}_{hits}}}}}"
            if strategy == "redact" and _rep == "***":
                return f"[已脱敏:{_name}]"
            return _rep

        out = compiled.sub(_replace, out)
    return out, hits


def _policy_applies(policy: Any | None, scope: str) -> bool:
    if policy is None:
        return False
    enabled = policy.enabled if hasattr(policy, "enabled") else bool(policy.get("enabled"))
    if not enabled:
        return False
    scopes = policy.apply_to if hasattr(policy, "apply_to") else policy.get("apply_to") or ()
    return scope in scopes


def _extract_policy_parts(policy: Any) -> tuple[str, tuple[str, ...], set[str], list[Any]]:
    strategy = str(policy.strategy if hasattr(policy, "strategy") else policy.get("strategy") or "mask_partial")
    presets = tuple(str(p) for p in (policy.presets if hasattr(policy, "presets") else policy.get("presets") or ()))
    raw_fields = policy.target_fields if hasattr(policy, "target_fields") else policy.get("target_fields") or ()
    target_fields = {str(f).strip().lower() for f in raw_fields if str(f).strip()}
    custom_patterns = list(
        policy.custom_patterns if hasattr(policy, "custom_patterns") else policy.get("custom_patterns") or ()
    )
    return strategy, presets, target_fields, custom_patterns


def _field_matches(key: str, dotted_path: str, targets: set[str]) -> bool:
    if not targets:
        return False
    k_low = key.lower()
    p_low = dotted_path.lower()
    if k_low in targets or p_low in targets:
        return True
    for t in targets:
        # Allow matching "inputs.phone" against "phone" or "applicant.phone" against suffix ".phone"
        if t.endswith("." + k_low) and (p_low == t or p_low.endswith("." + t) or p_low == k_low):
            return True
        if p_low.endswith("." + t):
            return True
    return False


def mask_text(text: str, policy: Any | None, *, scope: str) -> tuple[str, int]:
    """Apply node masking policy to a text string for the given execution scope."""
    if not text or not _policy_applies(policy, scope):
        return text, 0
    strategy, presets, _targets, custom_patterns = _extract_policy_parts(policy)
    out, hits1 = _apply_presets_to_text(text, presets, strategy=strategy)
    out, hits2 = _apply_custom_patterns_to_text(out, custom_patterns, strategy=strategy)
    return out, hits1 + hits2


def mask_value(value: Any, policy: Any | None, *, scope: str, _path: str = "") -> tuple[Any, int]:
    """Recursively apply node masking policy (target_fields + presets + custom regex) to structured data."""
    if not _policy_applies(policy, scope):
        return value, 0
    strategy, presets, target_fields, custom_patterns = _extract_policy_parts(policy)

    def _walk(obj: Any, cur_path: str) -> tuple[Any, int]:
        if isinstance(obj, str):
            s1, h1 = _apply_presets_to_text(obj, presets, strategy=strategy)
            s2, h2 = _apply_custom_patterns_to_text(s1, custom_patterns, strategy=strategy)
            return s2, h1 + h2
        if isinstance(obj, list):
            total = 0
            items = []
            for item in obj:
                m_item, h = _walk(item, cur_path)
                items.append(m_item)
                total += h
            return items, total
        if isinstance(obj, tuple):
            total = 0
            items = []
            for item in obj:
                m_item, h = _walk(item, cur_path)
                items.append(m_item)
                total += h
            return tuple(items), total
        if isinstance(obj, Mapping):
            total = 0
            out: dict[str, Any] = {}
            for k, v in obj.items():
                sk = str(k)
                # Preserve internal system keys except _logs which is masked explicitly by logs_and_trace
                if sk.startswith("_") and sk != "_logs":
                    out[sk] = v
                    continue
                next_path = f"{cur_path}.{sk}" if cur_path else sk
                if _field_matches(sk, next_path, target_fields):
                    out[sk] = _mask_scalar_value(v, strategy=strategy, label=sk.upper()[:16])
                    total += 1
                else:
                    mv, h = _walk(v, next_path)
                    out[sk] = mv
                    total += h
            return out, total
        return obj, 0

    return _walk(value, _path)


def mask_node_logs(logs: Sequence[Mapping[str, Any]], policy: Any | None) -> tuple[list[dict[str, Any]], int]:
    """Mask node execution logs when logs_and_trace scope is enabled."""
    if not _policy_applies(policy, "logs_and_trace"):
        return [dict(item) for item in logs], 0
    masked_logs: list[dict[str, Any]] = []
    total_hits = 0
    for entry in logs:
        item = dict(entry)
        if isinstance(item.get("message"), str):
            msg, h = mask_text(item["message"], policy, scope="logs_and_trace")
            item["message"] = msg
            total_hits += h
        if isinstance(item.get("detail"), str):
            det, h = mask_text(item["detail"], policy, scope="logs_and_trace")
            item["detail"] = det
            total_hits += h
        masked_logs.append(item)
    return masked_logs, total_hits
