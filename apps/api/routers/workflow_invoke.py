"""Embeddable fixed-version Workflow Business API (JSON / Safe-XML / Files + Sync/Async approval lifecycle)."""

from __future__ import annotations

import asyncio
import base64
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Header, Query, Request, Response

from apps.api.dependencies import ContainerDep
from packages.platform_core.domain.identity import AuthenticationError, AuthorizationError
from packages.platform_core.domain.tenancy import TenantContext
from packages.platform_core.domain.workflow_wire import (
    MAX_INLINE_FILE_BASE64_BYTES,
    WireFormatError,
    parse_json_bytes,
    parse_safe_xml_bytes,
    serialize_workflow_response,
)
from packages.platform_core.domain.workflows import (
    TERMINAL_WORKFLOW_STATUSES,
    WorkflowApiKeyRecord,
    WorkflowDSL,
    WorkflowRunStatus,
)

router = APIRouter(prefix="/api/v1", tags=["workflow-business-api"])


def _authenticate_workflow_caller(
    container: ContainerDep,
    *,
    workflow_id: str,
    required_scope: str,
    x_workflow_api_key: str | None,
    authorization: str | None,
    x_tenant_id: str | None,
) -> tuple[TenantContext, WorkflowApiKeyRecord | None]:
    raw_api_key = (x_workflow_api_key or "").strip()
    if not raw_api_key and authorization and authorization.lower().startswith("bearer "):
        candidate = authorization[7:].strip()
        if candidate.startswith("dap_wf_"):
            raw_api_key = candidate
    if raw_api_key:
        return container.workflow_service.authenticate_api_key(
            raw_api_key, workflow_id=workflow_id, required_scope=required_scope
        )
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
        principal, claims = container.identity_service.authenticate_with_claims(token)
        jti = claims.raw_claims.get("jti")
        if isinstance(jti, str) and jti and container.redis.get_value(f"auth:revoked:{jti}"):
            raise AuthenticationError("Token has been revoked")
        if not x_tenant_id:
            raise AuthorizationError("使用用户登录态调用时需提供 X-Tenant-Id 请求头，或改用 X-Workflow-Api-Key")
        ctx = container.identity_service.resolve_tenant_context(principal, x_tenant_id)
        return ctx, None
    raise AuthenticationError("缺少认证凭证：请提供 X-Workflow-Api-Key 或 Authorization Bearer Token")


def _validate_file_extension(filename: str, accepted_types: list[str]) -> None:
    if not accepted_types:
        return
    normalized = {ext.strip().lower().lstrip(".") for ext in accepted_types if ext.strip()}
    if not normalized:
        return
    ext = Path(filename or "").suffix.lower().lstrip(".")
    if not ext or ext not in normalized:
        raise WireFormatError(f"文件 '{filename}' 类型不受支持，允许格式：{', '.join(sorted(normalized))}")


def _decode_base64_file_obj(
    container: ContainerDep,
    ctx: TenantContext,
    workflow_id: str,
    obj: Mapping[str, Any],
    accepted_types: list[str],
) -> dict[str, Any]:
    filename = str(obj.get("filename") or "upload.bin").strip() or "upload.bin"
    _validate_file_extension(filename, accepted_types)
    b64_raw = str(obj.get("content_base64") or "").strip()
    if not b64_raw:
        raise WireFormatError(f"文件 '{filename}' 缺少 content_base64 内容")
    try:
        raw_bytes = base64.b64decode(b64_raw, validate=True)
    except Exception as exc:
        raise WireFormatError(f"文件 '{filename}' 的 Base64 编码无效") from exc
    if len(raw_bytes) > MAX_INLINE_FILE_BASE64_BYTES:
        raise WireFormatError(f"文件 '{filename}' 超过单个 Base64 文件大小上限（5MB）")
    return container.workflow_service.upload_api_input_file(
        ctx,
        workflow_id,
        filename=filename,
        content_type=str(obj.get("content_type") or "application/octet-stream"),
        data=raw_bytes,
    )


async def _parse_incoming_inputs(
    request: Request,
    container: ContainerDep,
    ctx: TenantContext,
    workflow_id: str,
    dsl: WorkflowDSL,
) -> dict[str, Any]:
    contract = dsl.input_contract
    ctype = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    uploaded_files: list[dict[str, Any]] = []

    if ctype == "multipart/form-data":
        if not contract.carry_files:
            raise WireFormatError("当前固定版本未开启「输入携带文件」，请改用标准 JSON/XML 请求体")
        form = await request.form()
        payload_field = form.get("payload")
        raw_payload_bytes = b""
        if isinstance(payload_field, str):
            raw_payload_bytes = payload_field.encode("utf-8")
        elif payload_field is not None and hasattr(payload_field, "read"):
            raw_payload_bytes = await payload_field.read()

        if raw_payload_bytes.strip():
            if contract.format == "xml":
                parsed = parse_safe_xml_bytes(raw_payload_bytes, expected_root=contract.xml_root or "request")
            else:
                parsed = parse_json_bytes(raw_payload_bytes)
        else:
            parsed = {}

        # Also support flat form fields when payload isn't wrapped
        for key, value in form.multi_items():
            if key == "payload":
                continue
            if hasattr(value, "read") and hasattr(value, "filename"):
                if len(uploaded_files) >= contract.max_files:
                    raise WireFormatError(f"上传文件数量超过契约上限（最多 {contract.max_files} 个）")
                fname = str(getattr(value, "filename", None) or "upload.bin")
                _validate_file_extension(fname, contract.accepted_file_types)
                raw_bytes = await value.read()
                stored = container.workflow_service.upload_api_input_file(
                    ctx,
                    workflow_id,
                    filename=fname,
                    content_type=str(getattr(value, "content_type", None) or "application/octet-stream"),
                    data=raw_bytes,
                )
                uploaded_files.append(stored)
                if key in dsl.inputs and dsl.inputs[key].type == "file":
                    parsed[key] = stored["file_id"]
            elif isinstance(value, str) and key not in parsed:
                parsed[key] = value

        if uploaded_files:
            parsed["_files"] = uploaded_files
            # Auto-bind first uploaded file to any single required file input left empty
            file_input_keys = [k for k, s in dsl.inputs.items() if s.type == "file"]
            if len(file_input_keys) == 1 and not parsed.get(file_input_keys[0]):
                parsed[file_input_keys[0]] = uploaded_files[0]["file_id"]
        return parsed

    raw_body = await request.body()
    if contract.format == "xml":
        if ctype and ctype not in {"application/xml", "text/xml", "text/plain"}:
            raise WireFormatError(
                f"当前固定版本配置为 XML 请求格式（根节点 <{contract.xml_root or 'request'}>），"
                f"请使用 Content-Type: application/xml（实际收到：{ctype}）"
            )
        parsed = parse_safe_xml_bytes(raw_body, expected_root=contract.xml_root or "request")
    else:
        if ctype and ctype not in {"application/json", "text/plain", ""}:
            raise WireFormatError(
                f"当前固定版本配置为 JSON 请求格式，请使用 Content-Type: application/json（实际收到：{ctype}）"
            )
        parsed = parse_json_bytes(raw_body)

    # Handle inline base64 files when carry_files is enabled
    if contract.carry_files:
        for fname_key, fspec in dsl.inputs.items():
            if fspec.type != "file":
                continue
            val = parsed.get(fname_key)
            if isinstance(val, Mapping) and val.get("content_base64"):
                if len(uploaded_files) >= contract.max_files:
                    raise WireFormatError(f"上传文件数量超过契约上限（最多 {contract.max_files} 个）")
                stored = _decode_base64_file_obj(container, ctx, workflow_id, val, contract.accepted_file_types)
                uploaded_files.append(stored)
                parsed[fname_key] = stored["file_id"]
        extra_files = parsed.get("files")
        if isinstance(extra_files, list):
            for item in extra_files:
                if isinstance(item, Mapping) and item.get("content_base64"):
                    if len(uploaded_files) >= contract.max_files:
                        raise WireFormatError(f"上传文件数量超过契约上限（最多 {contract.max_files} 个）")
                    stored = _decode_base64_file_obj(container, ctx, workflow_id, item, contract.accepted_file_types)
                    uploaded_files.append(stored)
        if uploaded_files:
            parsed["_files"] = uploaded_files
    return parsed


@router.get("/workflows/{workflow_id}/versions/{version_ref}/schema")
def get_version_contract_schema(
    workflow_id: str,
    version_ref: str,
    container: ContainerDep,
    x_workflow_api_key: str | None = Header(default=None, alias="X-Workflow-Api-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
) -> dict[str, Any]:
    ctx, api_key = _authenticate_workflow_caller(
        container,
        workflow_id=workflow_id,
        required_scope="read_run",
        x_workflow_api_key=x_workflow_api_key,
        authorization=authorization,
        x_tenant_id=x_tenant_id,
    )
    _wf, ver = container.workflow_service.resolve_version_by_ref(ctx, workflow_id, version_ref)
    if api_key is not None and api_key.pinned_version_id and api_key.pinned_version_id != ver.version_id:
        raise AuthorizationError("该 API Key 已锁定至其他固定版本")
    return container.workflow_service.build_version_contract_schema(ctx, workflow_id, version_ref)


@router.post("/workflows/{workflow_id}/versions/{version_ref}/invoke")
async def invoke_versioned_workflow(
    workflow_id: str,
    version_ref: str,
    request: Request,
    container: ContainerDep,
    mode: str = Query(default="sync", pattern="^(sync|async)$"),
    wait_seconds: int = Query(default=30, ge=1, le=60),
    x_workflow_api_key: str | None = Header(default=None, alias="X-Workflow-Api-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
) -> Response:
    ctx, api_key = _authenticate_workflow_caller(
        container,
        workflow_id=workflow_id,
        required_scope="invoke",
        x_workflow_api_key=x_workflow_api_key,
        authorization=authorization,
        x_tenant_id=x_tenant_id,
    )
    _wf, ver = container.workflow_service.resolve_version_by_ref(ctx, workflow_id, version_ref)
    if api_key is not None and api_key.pinned_version_id and api_key.pinned_version_id != ver.version_id:
        raise AuthorizationError("该 API Key 已锁定至其他固定版本，无权调用当前版本")
    dsl = WorkflowDSL.model_validate(ver.dsl)
    raw_inputs = await _parse_incoming_inputs(request, container, ctx, workflow_id, dsl)

    ver, run, nodes = await asyncio.to_thread(
        container.workflow_service.invoke_published_version,
        ctx,
        workflow_id,
        version_ref,
        raw_inputs=raw_inputs,
        mode=mode,
        wait_seconds=wait_seconds,
        api_key=api_key,
    )
    envelope, resp_fmt, xml_root = container.workflow_service.build_api_run_envelope(ver, run, nodes)
    body_bytes, content_type = serialize_workflow_response(envelope, response_format=resp_fmt, xml_root=xml_root)
    status_code = (
        202
        if run.status
        in {
            WorkflowRunStatus.PENDING,
            WorkflowRunStatus.READY,
            WorkflowRunStatus.RUNNING,
            WorkflowRunStatus.WAITING_APPROVAL,
            WorkflowRunStatus.WAITING_INPUT,
        }
        else 200
    )
    return Response(content=body_bytes, status_code=status_code, media_type=content_type)


@router.get("/workflows/{workflow_id}/versions/{version_ref}/runs/{workflow_run_id}")
def get_versioned_run_status(
    workflow_id: str,
    version_ref: str,
    workflow_run_id: str,
    container: ContainerDep,
    x_workflow_api_key: str | None = Header(default=None, alias="X-Workflow-Api-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
) -> Response:
    ctx, api_key = _authenticate_workflow_caller(
        container,
        workflow_id=workflow_id,
        required_scope="read_run",
        x_workflow_api_key=x_workflow_api_key,
        authorization=authorization,
        x_tenant_id=x_tenant_id,
    )
    _wf, ver = container.workflow_service.resolve_version_by_ref(ctx, workflow_id, version_ref)
    if api_key is not None and api_key.pinned_version_id and api_key.pinned_version_id != ver.version_id:
        raise AuthorizationError("该 API Key 已锁定至其他固定版本")
    run, nodes = container.workflow_service.get_run_detail(ctx, workflow_run_id)
    if run.workflow_id != workflow_id or (run.version_id and run.version_id != ver.version_id):
        raise AuthorizationError("运行实例与当前工作流固定版本不匹配")
    envelope, resp_fmt, xml_root = container.workflow_service.build_api_run_envelope(ver, run, nodes)
    body_bytes, content_type = serialize_workflow_response(envelope, response_format=resp_fmt, xml_root=xml_root)
    return Response(content=body_bytes, status_code=200, media_type=content_type)


@router.post("/workflows/{workflow_id}/versions/{version_ref}/runs/{workflow_run_id}/nodes/{node_id}/respond")
async def respond_versioned_human_review(
    workflow_id: str,
    version_ref: str,
    workflow_run_id: str,
    node_id: str,
    request: Request,
    container: ContainerDep,
    mode: str = Query(default="sync", pattern="^(sync|async)$"),
    wait_seconds: int = Query(default=30, ge=1, le=60),
    x_workflow_api_key: str | None = Header(default=None, alias="X-Workflow-Api-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
) -> Response:
    ctx, api_key = _authenticate_workflow_caller(
        container,
        workflow_id=workflow_id,
        required_scope="respond_review",
        x_workflow_api_key=x_workflow_api_key,
        authorization=authorization,
        x_tenant_id=x_tenant_id,
    )
    _wf, ver = container.workflow_service.resolve_version_by_ref(ctx, workflow_id, version_ref)
    if api_key is not None and api_key.pinned_version_id and api_key.pinned_version_id != ver.version_id:
        raise AuthorizationError("该 API Key 已锁定至其他固定版本")
    existing_run, _ = container.workflow_service.get_run_detail(ctx, workflow_run_id)
    if existing_run.workflow_id != workflow_id or (existing_run.version_id and existing_run.version_id != ver.version_id):
        raise AuthorizationError("运行实例与当前工作流固定版本不匹配")

    ctype = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    raw = await request.body()
    payload = parse_safe_xml_bytes(raw) if ctype in {"application/xml", "text/xml"} else parse_json_bytes(raw)

    approved_raw = payload.get("approved", True)
    approved = approved_raw if isinstance(approved_raw, bool) else str(approved_raw).strip().lower() in {"true", "1", "yes"}
    action = str(payload.get("action") or "").strip() or None
    values = payload.get("values") if isinstance(payload.get("values"), dict) else {}
    comment = str(payload.get("comment") or "")
    reason = str(payload.get("reason") or "")
    att_raw = payload.get("attachment_file_ids")
    att_ids = [str(x) for x in att_raw] if isinstance(att_raw, list) else []

    run_inline = mode == "sync" and container.workflow_service._dispatch_workflow is None
    run = container.workflow_service.respond_human_review(
        ctx,
        workflow_run_id,
        node_id,
        approved=approved,
        action=action,
        values=values,
        comment=comment,
        reason=reason,
        attachment_file_ids=att_ids,
        execute_inline=run_inline,
    )
    if mode == "sync" and not run_inline:
        deadline = time.monotonic() + min(max(int(wait_seconds or 30), 1), 60)
        settle_states = set(TERMINAL_WORKFLOW_STATUSES) | {
            WorkflowRunStatus.WAITING_APPROVAL,
            WorkflowRunStatus.WAITING_INPUT,
        }
        while run.status not in settle_states and time.monotonic() < deadline:
            await asyncio.sleep(0.15)
            run = await asyncio.to_thread(container.workflow_service.get_run, ctx, workflow_run_id)

    run, nodes = container.workflow_service.get_run_detail(ctx, workflow_run_id)
    envelope, resp_fmt, xml_root = container.workflow_service.build_api_run_envelope(ver, run, nodes)
    body_bytes, content_type = serialize_workflow_response(envelope, response_format=resp_fmt, xml_root=xml_root)
    status_code = 202 if run.status in {WorkflowRunStatus.PENDING, WorkflowRunStatus.READY, WorkflowRunStatus.RUNNING, WorkflowRunStatus.WAITING_APPROVAL, WorkflowRunStatus.WAITING_INPUT} else 200
    return Response(content=body_bytes, status_code=status_code, media_type=content_type)
