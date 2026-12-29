"""Workflow `http_request` node executor with credential preflight, SSRF guard, and WAITING_INPUT recovery.

Clean Architecture invariant: ZERO imports from SQLAlchemy or FastAPI.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from packages.platform_core.application.http_connector_client import (
    execute_guarded_http_request,
)
from packages.platform_core.domain.connectors import (
    ConnectionStatus,
    ConnectorAuthType,
    ConnectorScope,
    ConnectorTransport,
)
from packages.platform_core.domain.http_scenarios import get_http_scenario
from packages.platform_core.domain.identity import AuthorizationError
from packages.platform_core.domain.tenancy import TenantContext
from packages.platform_core.domain.workflow_execution import node_log as _node_log
from packages.platform_core.domain.workflows import (
    WorkflowNodeSpec,
    WorkflowRecord,
    WorkflowRunRecord,
    resolve_templates,
)

_FORBIDDEN_HEADER_NAMES = frozenset(
    {
        "authorization",
        "cookie",
        "proxy-authorization",
        "x-api-key",
        "api-key",
        "apikey",
        "private-token",
        "x-auth-token",
    }
)


def _probe_cdp_reachable(connector_service: Any) -> bool:
    bss = getattr(connector_service, "_browser_session_service", None)
    if bss is not None and hasattr(bss, "probe_cdp_status"):
        try:
            return bool(bss.probe_cdp_status().get("reachable"))
        except Exception:  # noqa: BLE001
            return False
    return False


def execute_http_request_node(
    ctx: TenantContext,
    *,
    run: WorkflowRunRecord,
    spec: WorkflowNodeSpec,
    context: dict[str, Any],
    node_logs: list[dict[str, Any]],
    connector_service: Any,
    workflow_record: WorkflowRecord | None,
    exec_auth: Mapping[str, Any],
) -> tuple[str, dict[str, Any], list[str], str | None, dict[str, Any] | None, bool]:
    """Execute one `http_request` workflow node, returning NodeResult or pausing for credential recovery."""
    url = str(resolve_templates(spec.http_url, context) or "").strip()
    if not url or not url.lower().startswith(("http://", "https://")):
        raise ValueError("HTTP 请求节点解析后的目标地址无效，必须以 http:// 或 https:// 开头")

    method = (spec.http_method or "GET").strip().upper()
    is_write_method = method in {"POST", "PUT", "PATCH", "DELETE"}

    rendered_params: dict[str, Any] = {}
    for pk, pv in (spec.http_query_params or {}).items():
        clean_k = str(pk or "").strip()
        if not clean_k:
            continue
        val = resolve_templates(pv, context)
        if val is not None:
            rendered_params[clean_k] = val

    rendered_headers: dict[str, str] = {}
    for hk, hv in (spec.http_headers or {}).items():
        clean_k = str(hk or "").strip()
        if not clean_k:
            continue
        if clean_k.lower() in _FORBIDDEN_HEADER_NAMES:
            raise ValueError(f"禁止在节点请求头明文配置敏感鉴权字段 '{clean_k}'，请通过凭证连接器注入")
        rendered_headers[clean_k] = str(resolve_templates(hv, context) or "").strip()

    body_text: str | None = None
    json_body: Any = None
    if spec.http_body_type != "none" and spec.http_body is not None:
        resolved_body = resolve_templates(spec.http_body, context)
        if spec.http_body_type == "json":
            if isinstance(resolved_body, (dict, list, int, float, bool)):
                json_body = resolved_body
            elif isinstance(resolved_body, str) and resolved_body.strip():
                try:
                    json_body = json.loads(resolved_body)
                except json.JSONDecodeError as exc:
                    raise ValueError(f"请求体 JSON 格式错误：{exc}") from exc
        else:
            body_text = (
                json.dumps(resolved_body, ensure_ascii=False)
                if isinstance(resolved_body, (dict, list))
                else str(resolved_body)
            )
            if spec.http_body_type == "form" and not any(k.lower() == "content-type" for k in rendered_headers):
                rendered_headers["Content-Type"] = "application/x-www-form-urlencoded"

    if run.trigger_type == "test" and (spec.has_side_effect or is_write_method):
        node_logs.append(
            _node_log(
                "warn",
                f"试运行安全拦截写入型 HTTP 请求：{method} {url}（dry-run）",
                detail=f"parse_mode={spec.http_parse_mode}",
            )
        )
        return (
            f"[安全测试模式] 已拦截 {method} {url} 的真实写入请求（dry-run）",
            {
                "ok": True,
                "dry_run": True,
                "method": method,
                "url": url,
                "status_code": 0,
                "params": rendered_params,
                "_metrics": {"http_status": 0, "response_bytes": 0},
            },
            [],
            None,
            None,
            False,
        )

    wf_vis = workflow_record.visibility if workflow_record is not None else str(exec_auth.get("workflow_visibility") or "personal")
    wf_pid = workflow_record.project_id if workflow_record is not None else exec_auth.get("workflow_project_id")
    forbid_personal = bool(
        exec_auth.get("forbid_personal_resources", False)
        or wf_vis != "personal"
        or (workflow_record is not None and ctx.principal_id != workflow_record.owner_principal_id)
        or exec_auth.get("execution_source") == "group"
    )
    preset = get_http_scenario(spec.http_scenario)

    overrides = run.outputs.get("_connector_overrides") if isinstance(run.outputs, Mapping) else None
    override_cid = str(overrides.get(spec.id) or "").strip() if isinstance(overrides, Mapping) else ""
    effective_connector_id = override_cid or (spec.connector_id or "").strip()
    effective_auth_mode = "connector" if override_cid else (spec.http_auth_mode or "connector")

    def _pause_for_credential_recovery(
        reason: str,
        message: str,
        *,
        connector_id: str | None = None,
        connector_name: str | None = None,
        transport: str | None = None,
        credential_id: str | None = None,
        status_code: int | None = None,
        allowed_domains: list[str] | tuple[str, ...] | None = None,
    ) -> tuple[str, dict[str, Any], list[str], str | None, dict[str, Any] | None, bool]:
        if spec.failure_policy.on_error in {"skip", "fallback"}:
            raise RuntimeError(message)

        if transport == "http_session":
            rec_action = "refresh_chrome_session" if connector_id else "add_credential"
        elif connector_id:
            rec_action = "reconnect_credential"
        elif preset and preset.recommended_auth_mode == "browser_session" and not forbid_personal:
            rec_action = "add_credential"
        else:
            rec_action = "add_credential"

        wait_payload: dict[str, Any] = {
            "kind": "credential_recovery",
            "workflow_run_id": run.workflow_run_id,
            "node_id": spec.id,
            "title": spec.title or "网络请求凭证待修复",
            "reason": reason,
            "message": message,
            "recommended_action": rec_action,
            "scenario_id": spec.http_scenario,
            "entry_kind": spec.http_entry_kind,
            "target_url": url,
            "login_url": preset.login_url if preset else None,
            "connector_id": connector_id,
            "connector_name": connector_name,
            "transport": transport,
            "credential_id": credential_id,
            "allowed_domains": list(allowed_domains or (preset.default_domains if preset else ())),
            "status_code": status_code,
            "forbid_personal": forbid_personal,
            "workflow_visibility": wf_vis,
            "workflow_project_id": wf_pid,
            "cdp_available": _probe_cdp_reachable(connector_service),
        }
        node_logs.append(
            _node_log(
                "warn",
                f"凭证不可用或已失效，节点已暂停等待修复（{reason}）",
                detail=message[:300],
            )
        )
        return (
            message,
            {
                "ok": False,
                "recovery_required": True,
                "reason": reason,
                "url": url,
                "method": method,
                "status_code": status_code or 0,
                "_metrics": {"http_status": status_code or 0, "response_bytes": 0},
            },
            [],
            None,
            wait_payload,
            False,
        )

    if effective_auth_mode == "none":
        node_logs.append(
            _node_log(
                "info",
                f"发送免认证 {method} 请求",
                detail=url[:300],
            )
        )
        res = execute_guarded_http_request(
            url=url,
            method=method,
            caller_headers=rendered_headers,
            params=rendered_params or None,
            body=body_text,
            json_body=json_body,
            timeout=min(float(spec.timeout_seconds or 30), 60.0),
            allowed_domains=spec.http_expected_domains or None,
            parse_mode=spec.http_parse_mode,
            auth_kind="none",
            purpose="Workflow HTTP request URL",
        )
        if res.get("auth_expired"):
            return _pause_for_credential_recovery(
                "auth_failed",
                f"目标站点要求身份认证（HTTP {res.get('status_code', 401)}），请添加可用凭证连接器后继续运行。",
                status_code=int(res.get("status_code") or 401),
            )
    else:
        if connector_service is None:
            raise RuntimeError("Connector service is unavailable")
        if not effective_connector_id:
            return _pause_for_credential_recovery(
                "missing_connector",
                "当前节点尚未绑定可用连接器凭证，请添加凭证（如 Chrome 登录态或 API Token）后继续运行。",
            )

        parent_allowed_conns = exec_auth.get("allowed_connector_ids")
        if parent_allowed_conns is not None and effective_connector_id not in set(parent_allowed_conns):
            raise AuthorizationError(f"连接器 '{effective_connector_id}' 未在当前上游执行作用域中授权")

        inst = (
            connector_service._repo.get_installation(ctx, effective_connector_id)
            if hasattr(connector_service, "_repo")
            else None
        )
        if inst is None or inst.revoked_at is not None or not inst.enabled:
            return _pause_for_credential_recovery(
                "missing_connector",
                "绑定的连接器已停用或被撤销，请重新添加或选择可用凭证后继续运行。",
                connector_id=effective_connector_id,
            )
        defn = connector_service._repo.get_definition(ctx, inst.definition_id)
        if defn is None or not defn.enabled:
            return _pause_for_credential_recovery(
                "missing_connector",
                "绑定的连接器定义已不可用，请重新添加连接器后继续运行。",
                connector_id=effective_connector_id,
            )

        if forbid_personal and (
            inst.scope is ConnectorScope.PERSONAL
            or defn.transport is ConnectorTransport.HTTP_SESSION
            or defn.auth_type is ConnectorAuthType.BROWSER_SESSION
        ):
            raise AuthorizationError(
                "组织、项目、群聊或定时工作流严禁使用个人连接器或 Chrome 登录态，请改用项目或组织级 HTTP API 凭证"
            )

        if defn.transport not in {ConnectorTransport.HTTP_SESSION, ConnectorTransport.HTTP_API}:
            raise ValueError(
                f"连接器「{defn.display_name}」类型为 {defn.transport.value}，HTTP 请求节点仅支持 Chrome 登录态或 HTTP API 连接器"
            )

        is_browser = defn.transport is ConnectorTransport.HTTP_SESSION
        auth_ctx = connector_service.authorize_runtime(ctx, effective_connector_id, project_id=wf_pid)
        if auth_ctx is None:
            my_conn = connector_service._repo.get_user_connection(ctx, effective_connector_id)
            cred_id = my_conn.credential_id if my_conn is not None else inst.service_credential_id
            domains = list(defn.http_config.get("allowed_domains") or ())
            if my_conn is not None and my_conn.scopes:
                for s in my_conn.scopes:
                    if s not in domains:
                        domains.append(s)
            if my_conn is None or my_conn.revoked_at is not None:
                return _pause_for_credential_recovery(
                    "missing_credential",
                    (
                        f"连接器「{defn.display_name}」尚未同步 Chrome 登录态，请同步后继续运行。"
                        if is_browser
                        else f"连接器「{defn.display_name}」尚未绑定有效凭证，请补充认证信息后继续运行。"
                    ),
                    connector_id=effective_connector_id,
                    connector_name=defn.display_name,
                    transport=defn.transport.value,
                    credential_id=cred_id,
                    allowed_domains=domains,
                )
            if my_conn.status in {ConnectionStatus.EXPIRED, ConnectionStatus.ERROR}:
                return _pause_for_credential_recovery(
                    "session_expired" if is_browser else "auth_failed",
                    (
                        f"「{defn.display_name}」的 Chrome 登录态已失效，请重新登录目标站点并刷新登录态后继续运行。"
                        if is_browser
                        else f"「{defn.display_name}」的 API 凭证已过期或校验失败，请更新凭证后继续运行。"
                    ),
                    connector_id=effective_connector_id,
                    connector_name=defn.display_name,
                    transport=defn.transport.value,
                    credential_id=cred_id,
                    allowed_domains=domains,
                )
            raise AuthorizationError(f"连接器「{defn.display_name}」未授权或已被组织安全策略拦截")

        tool_name = (
            ("http_session_get" if method == "GET" else "http_session_request")
            if is_browser
            else ("http_api_get" if method == "GET" else "http_api_request")
        )
        node_logs.append(
            _node_log(
                "info",
                f"通过连接器「{defn.display_name}」发送 {method} 请求",
                detail=f"{url[:260]} · parse={spec.http_parse_mode}",
            )
        )
        res = connector_service.invoke_installation_tool(
            ctx,
            installation_id=effective_connector_id,
            tool_name=tool_name,
            arguments={
                "url": url,
                "method": method,
                "headers": rendered_headers,
                "params": rendered_params or None,
                "body": body_text,
                "json_body": json_body,
                "parse_mode": spec.http_parse_mode,
            },
            project_id=wf_pid,
        )
        if not isinstance(res, Mapping):
            raise RuntimeError("HTTP 连接器返回了异常数据结构")

        if res.get("session_expired") or res.get("auth_expired"):
            domains = list(defn.http_config.get("allowed_domains") or ())
            if auth_ctx.connection is not None and auth_ctx.connection.scopes:
                for s in auth_ctx.connection.scopes:
                    if s not in domains:
                        domains.append(s)
            return _pause_for_credential_recovery(
                "session_expired" if is_browser else "auth_failed",
                str(
                    res.get("message")
                    or (
                        f"「{defn.display_name}」的 Chrome 登录态已失效，请重新登录并刷新后继续运行。"
                        if is_browser
                        else f"「{defn.display_name}」接口认证失败（HTTP {res.get('status_code', 401)}），请更新凭证后继续运行。"
                    )
                ),
                connector_id=effective_connector_id,
                connector_name=defn.display_name,
                transport=defn.transport.value,
                credential_id=auth_ctx.credential_id,
                status_code=int(res.get("status_code") or 401),
                allowed_domains=domains,
            )

    status_code = int(res.get("status_code") or 0)
    latency_ms = int(res.get("latency_ms") or 0)
    response_bytes = int(res.get("response_bytes") or 0)
    warnings = list(res.get("warnings") or [])

    if not res.get("ok"):
        err_msg = str(res.get("message") or f"HTTP {status_code} 请求失败")
        raise RuntimeError(f"HTTP {status_code}: {err_msg}")

    for warn_msg in warnings:
        node_logs.append(_node_log("warn", str(warn_msg)[:240]))

    node_logs.append(
        _node_log(
            "info",
            f"请求成功（HTTP {status_code} · {latency_ms}ms · {response_bytes} bytes）",
            detail=f"解析格式={res.get('parsed_format', 'text')}",
        )
    )

    output_text = str(res.get("text") or res.get("body") or "")
    output_data: dict[str, Any] = {
        "ok": True,
        "status_code": status_code,
        "url": str(res.get("url") or url),
        "method": str(res.get("method") or method),
        "content_type": str(res.get("content_type") or ""),
        "parsed_format": str(res.get("parsed_format") or "text"),
        "title": str(res.get("title") or ""),
        "meta": dict(res.get("meta") or {}),
        "data": res.get("data"),
        "text": output_text,
        "headers": dict(res.get("headers") or {}),
        "diagnosis": str(res.get("diagnosis") or "ok"),
        "warnings": warnings,
        "_metrics": {
            "duration_ms": latency_ms,
            "http_status": status_code,
            "response_bytes": response_bytes,
        },
    }
    return (output_text, output_data, [], None, None, bool(spec.has_side_effect or is_write_method))
