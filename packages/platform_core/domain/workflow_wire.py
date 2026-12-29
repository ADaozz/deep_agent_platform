"""Wire-format contract utilities for embeddable Workflow Business APIs (JSON / Safe-XML / Files).

Clean Architecture invariant: ZERO imports from SQLAlchemy, FastAPI, Temporal, or adapter packages.
Provides:
- XXE-hardened XML parsing (rejects DOCTYPE/ENTITY/SYSTEM/PUBLIC, enforces payload size & depth bounds)
- Deterministic XML & JSON serialization
- Input field type coercion & strict validation against WorkflowDSL.inputs
- Output field assembly & type coercion against Output Node's output_fields
- Versioned + hashed endpoint URL generation and sample payload builder
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from collections.abc import Mapping
from typing import Any
from xml.sax.saxutils import escape as xml_escape

MAX_WIRE_PAYLOAD_BYTES = 5 * 1024 * 1024  # 5 MB
MAX_XML_DEPTH = 32
MAX_INLINE_FILE_BASE64_BYTES = 5 * 1024 * 1024  # 5 MB

XML_TAG_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,63}$")
_UNSAFE_XML_DECL_RE = re.compile(rb"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)


class WireFormatError(ValueError):
    """Raised when an incoming API request fails wire-format parsing or schema validation."""

    def __init__(self, message: str, *, field_errors: list[dict[str, str]] | None = None):
        super().__init__(message)
        self.field_errors = field_errors or []


def short_version_hash(dsl_hash: str) -> str:
    clean = (dsl_hash or "").strip().lower()
    return clean[:12] if len(clean) >= 12 else clean


def version_ref_slug(version_num: int, dsl_hash: str) -> str:
    return f"v{int(version_num)}-{short_version_hash(dsl_hash)}"


def version_invoke_path(workflow_id: str, version_num: int, dsl_hash: str) -> str:
    return f"/api/v1/workflows/{workflow_id}/versions/{version_ref_slug(version_num, dsl_hash)}/invoke"


def validate_xml_tag(tag: str, *, fallback: str = "payload") -> str:
    clean = (tag or "").strip() or fallback
    if not XML_TAG_RE.match(clean):
        raise ValueError(f"XML 标签名 '{clean}' 不合法：必须以字母或下划线开头，仅支持字母、数字、下划线、连字符和点号")
    if clean.lower().startswith("xml"):
        raise ValueError(f"XML 标签名 '{clean}' 不能以保留前缀 'xml' 开头")
    return clean


def parse_safe_xml_bytes(raw: bytes, *, expected_root: str | None = None) -> dict[str, Any]:
    """Parse XML bytes safely with strict XXE, size, and depth guards."""
    if not raw or not raw.strip():
        return {}
    if len(raw) > MAX_WIRE_PAYLOAD_BYTES:
        raise WireFormatError(f"XML 请求体超过最大限制（{MAX_WIRE_PAYLOAD_BYTES // (1024 * 1024)} MB）")
    if _UNSAFE_XML_DECL_RE.search(raw):
        raise WireFormatError("安全拦截：XML 请求禁止包含 DOCTYPE 或 ENTITY 声明（防 XXE）")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise WireFormatError(f"XML 格式解析失败：{exc}") from exc

    root_tag = _strip_ns(root.tag)
    if expected_root and expected_root.strip() and root_tag != expected_root.strip():
        raise WireFormatError(f"XML 根节点不匹配：期望 <{expected_root.strip()}>，实际为 <{root_tag}>")

    parsed = _xml_element_to_python(root, depth=0)
    if isinstance(parsed, dict):
        return parsed
    return {root_tag: parsed}


def _strip_ns(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


def _xml_element_to_python(elem: ET.Element, *, depth: int) -> Any:
    if depth > MAX_XML_DEPTH:
        raise WireFormatError(f"XML 嵌套层级超过最大限制（{MAX_XML_DEPTH} 层）")
    children = list(elem)
    if not children:
        text = (elem.text or "").strip()
        if elem.attrib:
            out: dict[str, Any] = {f"@{_strip_ns(k)}": v for k, v in elem.attrib.items()}
            if text:
                out["#text"] = text
            return out
        return text

    # Group repeated sibling tags into lists; also unwrap <item> container lists cleanly
    grouped: dict[str, list[Any]] = {}
    for child in children:
        tag = _strip_ns(child.tag)
        grouped.setdefault(tag, []).append(_xml_element_to_python(child, depth=depth + 1))

    if len(grouped) == 1 and "item" in grouped:
        return grouped["item"]

    result: dict[str, Any] = {}
    for tag, values in grouped.items():
        result[tag] = values[0] if len(values) == 1 else values
    return result


def parse_json_bytes(raw: bytes) -> dict[str, Any]:
    if not raw or not raw.strip():
        return {}
    if len(raw) > MAX_WIRE_PAYLOAD_BYTES:
        raise WireFormatError(f"JSON 请求体超过最大限制（{MAX_WIRE_PAYLOAD_BYTES // (1024 * 1024)} MB）")
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise WireFormatError(f"JSON 格式解析失败：{exc}") from exc
    if not isinstance(parsed, dict):
        raise WireFormatError("JSON 请求体顶层必须为对象（Object）")
    return parsed


def coerce_field_value(field_name: str, raw_val: Any, field_type: str) -> Any:
    """Coerce an incoming JSON/XML value into the declared workflow field type."""
    if raw_val is None:
        return None
    ft = (field_type or "string").strip().lower()
    if ft in {"string", "date_range", "file"}:
        if isinstance(raw_val, (dict, list)):
            return raw_val if ft == "file" else json.dumps(raw_val, ensure_ascii=False)
        return str(raw_val)
    if ft == "number":
        if isinstance(raw_val, bool):
            raise WireFormatError(f"字段 '{field_name}' 期望数字类型")
        if isinstance(raw_val, (int, float)):
            return raw_val
        s = str(raw_val).strip()
        try:
            return int(s) if re.fullmatch(r"[+-]?\d+", s) else float(s)
        except ValueError as exc:
            raise WireFormatError(f"字段 '{field_name}' 无法转换为数字：{raw_val!r}") from exc
    if ft == "boolean":
        if isinstance(raw_val, bool):
            return raw_val
        s = str(raw_val).strip().lower()
        if s in {"true", "1", "yes", "on"}:
            return True
        if s in {"false", "0", "no", "off"}:
            return False
        raise WireFormatError(f"字段 '{field_name}' 无法转换为布尔值：{raw_val!r}")
    if ft in {"json", "object"}:
        if isinstance(raw_val, (dict, list)):
            return raw_val
        if isinstance(raw_val, str):
            s = raw_val.strip()
            if not s:
                return {}
            try:
                return json.loads(s)
            except json.JSONDecodeError as exc:
                raise WireFormatError(f"字段 '{field_name}' 不是合法的 JSON 对象：{exc}") from exc
        return raw_val
    if ft in {"array", "list"}:
        if isinstance(raw_val, list):
            return raw_val
        if isinstance(raw_val, tuple):
            return list(raw_val)
        if isinstance(raw_val, str):
            s = raw_val.strip()
            if not s:
                return []
            if s.startswith("["):
                try:
                    loaded = json.loads(s)
                    if isinstance(loaded, list):
                        return loaded
                except json.JSONDecodeError:
                    pass
            return [part.strip() for part in s.split(",") if part.strip()]
        return [raw_val]
    return raw_val


def validate_and_coerce_inputs(
    raw_inputs: Mapping[str, Any],
    input_specs: Mapping[str, Any],
) -> dict[str, Any]:
    """Validate and coerce incoming API inputs against WorkflowDSL.inputs."""
    coerced: dict[str, Any] = {}
    errors: list[dict[str, str]] = []

    for name, spec in input_specs.items():
        val = raw_inputs.get(name)
        is_missing = val is None or (isinstance(val, str) and not val.strip() and spec.type != "string")
        if is_missing:
            if spec.default is not None:
                coerced[name] = spec.default
            elif spec.required:
                errors.append({"field": name, "message": f"缺少必填输入字段 '{name}'"})
            continue
        try:
            coerced[name] = coerce_field_value(name, val, spec.type)
        except WireFormatError as exc:
            errors.append({"field": name, "message": str(exc)})

    if errors:
        summary = "；".join(e["message"] for e in errors[:5])
        raise WireFormatError(f"输入参数校验失败：{summary}", field_errors=errors)

    # Preserve extra non-declared keys (e.g. uploaded _files) for downstream template/code access
    for k, v in raw_inputs.items():
        if k not in coerced:
            coerced[k] = v
    return coerced


def _safe_xml_tag_for_key(key: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9_.-]", "_", str(key or "").strip())
    if not clean or not re.match(r"^[A-Za-z_]", clean) or clean.lower().startswith("xml"):
        clean = f"field_{clean}"
    return clean[:64]


def _render_xml_node(tag: str, value: Any, *, indent: int = 0) -> str:
    pad = "  " * indent
    safe_tag = _safe_xml_tag_for_key(tag)
    if value is None:
        return f"{pad}<{safe_tag} />"
    if isinstance(value, bool):
        return f"{pad}<{safe_tag}>{'true' if value else 'false'}</{safe_tag}>"
    if isinstance(value, (int, float)):
        return f"{pad}<{safe_tag}>{value}</{safe_tag}>"
    if isinstance(value, str):
        return f"{pad}<{safe_tag}>{xml_escape(value)}</{safe_tag}>"
    if isinstance(value, list):
        if not value:
            return f"{pad}<{safe_tag} />"
        lines = [f"{pad}<{safe_tag}>"]
        item_tag = "file" if safe_tag == "files" else "item"
        for item in value:
            lines.append(_render_xml_node(item_tag, item, indent=indent + 1))
        lines.append(f"{pad}</{safe_tag}>")
        return "\n".join(lines)
    if isinstance(value, Mapping):
        if not value:
            return f"{pad}<{safe_tag} />"
        lines = [f"{pad}<{safe_tag}>"]
        for k, v in value.items():
            lines.append(_render_xml_node(str(k), v, indent=indent + 1))
        lines.append(f"{pad}</{safe_tag}>")
        return "\n".join(lines)
    return f"{pad}<{safe_tag}>{xml_escape(str(value))}</{safe_tag}>"


def serialize_to_xml(payload: Mapping[str, Any], *, root_tag: str = "response") -> str:
    safe_root = _safe_xml_tag_for_key(root_tag or "response")
    attrs = []
    body_keys: list[tuple[str, Any]] = []
    for k, v in payload.items():
        if k in {"run_id", "workflow_id", "version", "dsl_hash", "status"} and v is not None:
            attrs.append(f'{k}="{xml_escape(str(v), {chr(34): "&quot;"})}"')
        else:
            body_keys.append((k, v))
    attr_str = (" " + " ".join(attrs)) if attrs else ""
    lines = ['<?xml version="1.0" encoding="UTF-8"?>', f"<{safe_root}{attr_str}>"]
    for k, v in body_keys:
        lines.append(_render_xml_node(k, v, indent=1))
    lines.append(f"</{safe_root}>")
    return "\n".join(lines)


def serialize_workflow_response(
    envelope: Mapping[str, Any],
    *,
    response_format: str = "json",
    xml_root: str = "response",
) -> tuple[bytes, str]:
    """Serialize response envelope to UTF-8 bytes + exact Content-Type header."""
    fmt = (response_format or "json").strip().lower()
    if fmt == "xml":
        xml_text = serialize_to_xml(envelope, root_tag=xml_root or "response")
        return xml_text.encode("utf-8"), "application/xml; charset=utf-8"
    json_text = json.dumps(envelope, ensure_ascii=False, indent=2)
    return json_text.encode("utf-8"), "application/json; charset=utf-8"


def sample_value_for_type(field_type: str, field_name: str, default: Any = None) -> Any:
    if default is not None:
        return default
    ft = (field_type or "string").strip().lower()
    if ft == "number":
        return 100
    if ft == "boolean":
        return True
    if ft in {"array", "list"}:
        return ["item_1"]
    if ft in {"json", "object"}:
        return {"key": "value"}
    if ft == "file":
        return "fil_example_001"
    if ft == "date_range":
        return "2026-01-01 ~ 2026-01-31"
    return f"示例_{field_name}"


def build_sample_request(
    input_specs: Mapping[str, Any],
    *,
    fmt: str = "json",
    xml_root: str = "request",
) -> str:
    sample_dict = {
        name: sample_value_for_type(getattr(spec, "type", "string"), name, getattr(spec, "default", None))
        for name, spec in input_specs.items()
    }
    if (fmt or "json").lower() == "xml":
        lines = ['<?xml version="1.0" encoding="UTF-8"?>', f"<{_safe_xml_tag_for_key(xml_root or 'request')}>"]
        for k, v in sample_dict.items():
            lines.append(_render_xml_node(k, v, indent=1))
        lines.append(f"</{_safe_xml_tag_for_key(xml_root or 'request')}>")
        return "\n".join(lines)
    return json.dumps(sample_dict, ensure_ascii=False, indent=2)
