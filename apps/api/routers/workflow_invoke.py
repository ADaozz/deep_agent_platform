"""Embeddable fixed-version Workflow Business API (JSON / Safe-XML / Files + Reliable Async, Tasks & Events)."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Header, Query, Request, Response
from pydantic import BaseModel, Field

from apps.api.dependencies import ContainerDep
from packages.platform_core.domain.identity import AuthenticationError, AuthorizationError
from packages.platform_core.domain.tenancy import TenantContext
from packages.platform_core.domain.workflow_events import IdempotencyConflictError
from packages.platform_core.domain.workflow_wire import (
    MAX_INLINE_FILE_BASE64_BYTES,
    WireFormatError,
    parse_json_bytes,
    parse_safe_xml_bytes,
    serialize_workflow_response,
    version_ref_slug,
)
from packages.platform_core.domain.workflows import (
    TERMINAL_WORKFLOW_STATUSES,
    WorkflowApiKeyRecord,
    WorkflowDSL,
    WorkflowRecord,
    WorkflowRunStatus,
    WorkflowVersionRecord,
)

router = APIRouter(prefix="/api/v1", tags=["workflow-business-api"])

_ACTIVE_OR_WAITING = {
    WorkflowRunStatus.PENDING,
    WorkflowRunStatus.READY,
    WorkflowRunStatus.RUNNING,
    WorkflowRunStatus.WAITING_APPROVAL,
    WorkflowRunStatus.WAITING_INPUT,
}


def _authenticate_and_resolve(
    container: ContainerDep,
    *,
    workflow_id: str,
    version_ref: str,
    required_scope: str,
    x_workflow_api_key: str | None,
    authorization: str | None,
    x_tenant_id: str | None,
) -> tuple[TenantContext, WorkflowApiKeyRecord | None, WorkflowRecord, WorkflowVersionRecord]:
    """Authenticate caller and resolve the immutable target version ONCE per request."""
    raw_api_key = (x_workflow_api_key or "").strip()
    if not raw_api_key and authorization and authorization.lower().startswith("bearer "):
        candidate = authorization[7:].strip()
        if candidate.startswith("dap_wf_"):
            raw_api_key = candidate
    if raw_api_key:
        ctx, api_key = container.workflow_service.authenticate_api_key(
            raw_api_key, workflow_id=workflow_id, required_scope=required_scope
        )
        wf, ver = container.workflow_service.resolve_version_by_ref(ctx, workflow_id, version_ref)
        if api_key.pinned_version_id != ver.version_id:
            raise AuthorizationError("该 API Key 已锁定至其他固定版本，无权访问当前版本")
        if getattr(container, "workflow_rate_limiter", None) is not None:
            container.workflow_rate_limiter.check(
                tenant_id=ctx.tenant_id,
                workflow_id=workflow_id,
                bucket_id=f"key:{api_key.api_key_id}",
            )
        return ctx, api_key, wf, ver

    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
        principal, claims = container.identity_service.authenticate_with_claims(token)
        jti = claims.raw_claims.get("jti")
        if isinstance(jti, str) and jti and container.redis.get_value(f"auth:revoked:{jti}"):
            raise AuthenticationError("Token has been revoked")
        if not x_tenant_id:
            raise AuthorizationError("使用用户登录态调用时需提供 X-Tenant-Id 请求头，或改用 X-Workflow-Api-Key")
        ctx = container.identity_service.resolve_tenant_context(principal, x_tenant_id)
        wf, ver = container.workflow_service.resolve_version_by_ref(ctx, workflow_id, version_ref)
        if getattr(container, "workflow_rate_limiter", None) is not None:
            container.workflow_rate_limiter.check(
                tenant_id=ctx.tenant_id,
                workflow_id=workflow_id,
                bucket_id=f"usr:{ctx.principal_id}",
            )
        return ctx, None, wf, ver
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
    stored = container.workflow_service.upload_api_input_file(
        ctx,
        workflow_id,
        filename=filename,
        content_type=str(obj.get("content_type") or "application/octet-stream"),
        data=raw_bytes,
    )
    stored.setdefault("sha256", hashlib.sha256(raw_bytes).hexdigest())
    return stored


async def _parse_incoming_inputs(
    request: Request,
    container: ContainerDep,
    ctx: TenantContext,
    workflow_id: str,
    dsl: WorkflowDSL,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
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

        for key, value in form.multi_items():
            if key == "payload":
                continue
            if hasattr(value, "read") and hasattr(value, "filename"):
                if len(uploaded_files) >= contract.max_files:
                    raise WireFormatError(f"上传文件数量超过契约上限（最多 {contract.max_files} 个）")
                fname = str(getattr(value, "filename", None) or "upload.bin")
                _validate_file_extension(fname, contract.accepted_file_types)
                raw_bytes = await value.read()
                stored = await asyncio.to_thread(
                    container.workflow_service.upload_api_input_file,
                    ctx,
                    workflow_id,
                    filename=fname,
                    content_type=str(getattr(value, "content_type", None) or "application/octet-stream"),
                    data=raw_bytes,
                )
                stored.setdefault("sha256", hashlib.sha256(raw_bytes).hexdigest())
                uploaded_files.append(stored)
                if key in dsl.inputs and dsl.inputs[key].type == "file":
                    parsed[key] = stored["file_id"]
            elif isinstance(value, str) and key not in parsed:
                parsed[key] = value

        if uploaded_files:
            parsed["_files"] = uploaded_files
            file_input_keys = [k for k, s in dsl.inputs.items() if s.type == "file"]
            if len(file_input_keys) == 1 and not parsed.get(file_input_keys[0]):
                parsed[file_input_keys[0]] = uploaded_files[0]["file_id"]
        return parsed, uploaded_files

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

    if contract.carry_files:
        for fname_key, fspec in dsl.inputs.items():
            if fspec.type != "file":
                continue
            val = parsed.get(fname_key)
            if isinstance(val, Mapping) and val.get("content_base64"):
                if len(uploaded_files) >= contract.max_files:
                    raise WireFormatError(f"上传文件数量超过契约上限（最多 {contract.max_files} 个）")
                stored = await asyncio.to_thread(
                    _decode_base64_file_obj, container, ctx, workflow_id, val, contract.accepted_file_types
                )
                uploaded_files.append(stored)
                parsed[fname_key] = stored["file_id"]
        extra_files = parsed.get("files")
        if isinstance(extra_files, list):
            for item in extra_files:
                if isinstance(item, Mapping) and item.get("content_base64"):
                    if len(uploaded_files) >= contract.max_files:
                        raise WireFormatError(f"上传文件数量超过契约上限（最多 {contract.max_files} 个）")
                    stored = await asyncio.to_thread(
                        _decode_base64_file_obj, container, ctx, workflow_id, item, contract.accepted_file_types
                    )
                    uploaded_files.append(stored)
        if uploaded_files:
            parsed["_files"] = uploaded_files
    return parsed, uploaded_files


def _cleanup_uploaded_files(container: ContainerDep, ctx: TenantContext, files: list[dict[str, Any]]) -> None:
    if not files or not hasattr(container, "file_service") or container.file_service is None:
        return
    deleter = getattr(container.file_service, "delete_file", None)
    if not callable(deleter):
        return
    for item in files:
        fid = str(item.get("file_id") or "").strip()
        if not fid:
            continue
        try:
            deleter(ctx, fid)
        except Exception:  # noqa: BLE001, S112
            continue


def _parse_explicit_approved(payload: Mapping[str, Any]) -> bool | None:
    if "approved" not in payload or payload.get("approved") is None:
        return None
    raw = payload["approved"]
    if isinstance(raw, bool):
        return raw
    low = str(raw).strip().lower()
    if low in {"true", "1", "yes"}:
        return True
    if low in {"false", "0", "no"}:
        return False
    raise ValueError("approved 字段必须为布尔值 true 或 false")


def _status_headers(
    workflow_id: str,
    ver: WorkflowVersionRecord,
    run_id: str,
    status_code: int,
    next_poll_after: int | None,
) -> dict[str, str]:
    headers: dict[str, str] = {}
    if status_code == 202:
        ref_slug = version_ref_slug(ver.version_num, ver.dsl_hash)
        headers["Location"] = f"/api/v1/workflows/{workflow_id}/versions/{ref_slug}/runs/{run_id}"
        headers["Retry-After"] = str(next_poll_after or 3)
    return headers


@router.get("/workflows/{workflow_id}/versions/{version_ref}/schema")
def get_version_contract_schema(
    workflow_id: str,
    version_ref: str,
    container: ContainerDep,
    x_workflow_api_key: str | None = Header(default=None, alias="X-Workflow-Api-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
) -> dict[str, Any]:
    ctx, _api_key, wf, ver = _authenticate_and_resolve(
        container,
        workflow_id=workflow_id,
        version_ref=version_ref,
        required_scope="read_run",
        x_workflow_api_key=x_workflow_api_key,
        authorization=authorization,
        x_tenant_id=x_tenant_id,
    )
    return container.workflow_service.build_version_contract_schema(
        ctx, workflow_id, version_ref, resolved=(wf, ver)
    )


@router.post("/workflows/{workflow_id}/versions/{version_ref}/invoke")
async def invoke_versioned_workflow(
    workflow_id: str,
    version_ref: str,
    request: Request,
    container: ContainerDep,
    mode: str = Query(default="sync", pattern="^(sync|async)$"),
    wait_seconds: int = Query(default=8, ge=1, le=60),
    environment: str | None = Query(default=None, pattern="^(test|prod)$"),
    x_workflow_api_key: str | None = Header(default=None, alias="X-Workflow-Api-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    x_business_key: str | None = Header(default=None, alias="X-Business-Key"),
) -> Response:
    ctx, api_key, wf, ver = await asyncio.to_thread(
        _authenticate_and_resolve,
        container,
        workflow_id=workflow_id,
        version_ref=version_ref,
        required_scope="invoke",
        x_workflow_api_key=x_workflow_api_key,
        authorization=authorization,
        x_tenant_id=x_tenant_id,
    )
    dsl = WorkflowDSL.model_validate(ver.dsl)
    raw_inputs, uploaded_files = await _parse_incoming_inputs(request, container, ctx, workflow_id, dsl)
    file_digests = [str(f.get("sha256") or "") for f in uploaded_files if f.get("sha256")]

    try:
        ver, run, nodes = await asyncio.to_thread(
            container.workflow_service.invoke_published_version,
            ctx,
            workflow_id,
            version_ref,
            raw_inputs=raw_inputs,
            mode=mode,
            wait_seconds=wait_seconds,
            api_key=api_key,
            idempotency_key=idempotency_key,
            business_key=x_business_key,
            file_digests=file_digests,
            resolved=(wf, ver),
            environment=environment,  # type: ignore[arg-type]
        )
    except IdempotencyConflictError:
        await asyncio.to_thread(_cleanup_uploaded_files, container, ctx, uploaded_files)
        raise

    # Clean up duplicate temporary uploads when an idempotent replay returned an earlier run
    if uploaded_files and isinstance(run.inputs, Mapping):
        kept_ids = {
            str(item.get("file_id"))
            for item in (run.inputs.get("_files") or ())
            if isinstance(item, Mapping) and item.get("file_id")
        }
        orphan_uploads = [u for u in uploaded_files if str(u.get("file_id") or "") not in kept_ids]
        if orphan_uploads:
            await asyncio.to_thread(_cleanup_uploaded_files, container, ctx, orphan_uploads)

    envelope, resp_fmt, xml_root = container.workflow_service.build_api_run_envelope(ver, run, nodes)
    body_bytes, content_type = serialize_workflow_response(envelope, response_format=resp_fmt, xml_root=xml_root)
    status_code = 202 if (mode == "async" or run.status in _ACTIVE_OR_WAITING) else 200
    headers = _status_headers(workflow_id, ver, run.workflow_run_id, status_code, envelope.get("next_poll_after"))
    return Response(content=body_bytes, status_code=status_code, media_type=content_type, headers=headers)


@router.get("/workflows/{workflow_id}/versions/{version_ref}/runs/{workflow_run_id}")
def get_versioned_run_status(
    workflow_id: str,
    version_ref: str,
    workflow_run_id: str,
    container: ContainerDep,
    view: str = Query(default="full", pattern="^(full|summary)$"),
    x_workflow_api_key: str | None = Header(default=None, alias="X-Workflow-Api-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
) -> Response:
    ctx, api_key, _wf, ver = _authenticate_and_resolve(
        container,
        workflow_id=workflow_id,
        version_ref=version_ref,
        required_scope="read_run",
        x_workflow_api_key=x_workflow_api_key,
        authorization=authorization,
        x_tenant_id=x_tenant_id,
    )
    run, nodes = container.workflow_service.get_run_detail(ctx, workflow_run_id)
    container.workflow_service.assert_api_run_access(
        ctx, workflow_id=workflow_id, ver=ver, run=run, api_key=api_key
    )
    envelope, resp_fmt, xml_root = container.workflow_service.build_api_run_envelope(ver, run, nodes, view=view)
    body_bytes, content_type = serialize_workflow_response(envelope, response_format=resp_fmt, xml_root=xml_root)
    return Response(content=body_bytes, status_code=200, media_type=content_type)


@router.get("/workflows/{workflow_id}/versions/{version_ref}/runs/{workflow_run_id}/approvals")
def get_versioned_run_approvals(
    workflow_id: str,
    version_ref: str,
    workflow_run_id: str,
    container: ContainerDep,
    x_workflow_api_key: str | None = Header(default=None, alias="X-Workflow-Api-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
) -> dict[str, Any]:
    ctx, api_key, _wf, ver = _authenticate_and_resolve(
        container,
        workflow_id=workflow_id,
        version_ref=version_ref,
        required_scope="read_run",
        x_workflow_api_key=x_workflow_api_key,
        authorization=authorization,
        x_tenant_id=x_tenant_id,
    )
    items = container.workflow_service.list_run_approvals(
        ctx, workflow_run_id, workflow_id=workflow_id, ver=ver, api_key=api_key
    )
    return {
        "run_id": workflow_run_id,
        "workflow_id": workflow_id,
        "version": f"v{ver.version_num}",
        "items": items,
    }


@router.get("/workflows/{workflow_id}/versions/{version_ref}/runs/{workflow_run_id}/files/{file_id}")
def download_versioned_run_file(
    workflow_id: str,
    version_ref: str,
    workflow_run_id: str,
    file_id: str,
    container: ContainerDep,
    x_workflow_api_key: str | None = Header(default=None, alias="X-Workflow-Api-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
) -> Response:
    ctx, api_key, _wf, ver = _authenticate_and_resolve(
        container,
        workflow_id=workflow_id,
        version_ref=version_ref,
        required_scope="read_run",
        x_workflow_api_key=x_workflow_api_key,
        authorization=authorization,
        x_tenant_id=x_tenant_id,
    )
    meta, raw = container.workflow_service.download_api_run_file(
        ctx,
        workflow_id=workflow_id,
        ver=ver,
        workflow_run_id=workflow_run_id,
        file_id=file_id,
        api_key=api_key,
    )
    safe_name = (getattr(meta, "filename", None) or file_id).replace('"', "").replace("\r", "").replace("\n", "")
    return Response(
        content=raw,
        status_code=200,
        media_type=getattr(meta, "content_type", None) or "application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{safe_name}"'},
    )


@router.get("/workflows/{workflow_id}/versions/{version_ref}/tasks")
def list_versioned_tasks(
    workflow_id: str,
    version_ref: str,
    container: ContainerDep,
    status: str | None = Query(default="pending"),
    run_id: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
    x_workflow_api_key: str | None = Header(default=None, alias="X-Workflow-Api-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
) -> dict[str, Any]:
    ctx, api_key, _wf, ver = _authenticate_and_resolve(
        container,
        workflow_id=workflow_id,
        version_ref=version_ref,
        required_scope="read_run",
        x_workflow_api_key=x_workflow_api_key,
        authorization=authorization,
        x_tenant_id=x_tenant_id,
    )
    tasks = container.workflow_service.list_approval_tasks(
        ctx,
        workflow_id=workflow_id,
        workflow_run_id=run_id,
        ver=ver,
        api_key=api_key,
        status=(status or None),
        limit=limit,
    )
    dsl = WorkflowDSL.model_validate(ver.dsl)
    spec_by_id = {n.id: n for n in dsl.nodes}
    return {
        "workflow_id": workflow_id,
        "version": f"v{ver.version_num}",
        "execution_channel": "external_api",
        "items": [
            {
                "task_id": t.task_id,
                "workflow_run_id": t.workflow_run_id,
                "node_id": t.node_id,
                "activation_seq": t.activation_seq,
                "run_revision": t.run_revision,
                "revision": t.revision,
                "environment": t.environment,
                "status": t.status,
                "title": t.title,
                "status_text": (
                    (spec_by_id[t.node_id].status_text or f"待{t.title or t.node_id}")
                    if t.node_id in spec_by_id
                    else f"待{t.title or t.node_id}"
                ),
                "approval_mode": (
                    spec_by_id[t.node_id].approval_mode if t.node_id in spec_by_id else "any_one"
                ),
                "assignee_policy": (
                    spec_by_id[t.node_id].assignee_policy.model_dump(mode="json")
                    if (t.node_id in spec_by_id and spec_by_id[t.node_id].assignee_policy is not None)
                    else None
                ),
                "allowed_actions": list(t.allowed_actions),
                "candidate_principal_ids": list(t.candidate_principal_ids),
                "candidate_roles": list(t.candidate_roles),
                "review_fields": list(t.review_fields),
                "decision": t.decision,
                "decided_by_label": t.decided_by_label,
                "created_at": t.created_at.isoformat(),
                "decided_at": t.decided_at.isoformat() if t.decided_at else None,
            }
            for t in tasks
        ],
    }


@router.post("/workflows/{workflow_id}/versions/{version_ref}/tasks/{task_id}/complete")
async def complete_versioned_task(
    workflow_id: str,
    version_ref: str,
    task_id: str,
    request: Request,
    container: ContainerDep,
    mode: str = Query(default="sync", pattern="^(sync|async)$"),
    wait_seconds: int = Query(default=8, ge=1, le=60),
    x_workflow_api_key: str | None = Header(default=None, alias="X-Workflow-Api-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    x_delegated_approver_id: str | None = Header(default=None, alias="X-Delegated-Approver-Id"),
    x_external_actor_id: str | None = Header(default=None, alias="X-External-Actor-Id"),
    x_external_actor_label: str | None = Header(default=None, alias="X-External-Actor-Label"),
) -> Response:
    ctx, api_key, _wf, ver = await asyncio.to_thread(
        _authenticate_and_resolve,
        container,
        workflow_id=workflow_id,
        version_ref=version_ref,
        required_scope="respond_review",
        x_workflow_api_key=x_workflow_api_key,
        authorization=authorization,
        x_tenant_id=x_tenant_id,
    )
    ctype = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    raw = await request.body()
    payload = parse_safe_xml_bytes(raw) if ctype in {"application/xml", "text/xml"} else parse_json_bytes(raw)

    approved = _parse_explicit_approved(payload)
    action = str(payload.get("action") or "").strip() or None
    expected_revision = int(payload["expected_revision"]) if payload.get("expected_revision") is not None else None
    values = payload.get("values") if isinstance(payload.get("values"), dict) else {}
    comment = str(payload.get("comment") or "")
    reason = str(payload.get("reason") or "") or None
    att_raw = payload.get("attachment_file_ids")
    att_ids = [str(x) for x in att_raw] if isinstance(att_raw, list) else []
    ext_actor_ref = (x_external_actor_id or str(payload.get("actor_ref") or "")).strip() or None
    ext_actor_label = (x_external_actor_label or str(payload.get("actor_label") or "")).strip() or None

    run_inline = mode == "sync" and container.workflow_service._dispatch_workflow is None
    run = await asyncio.to_thread(
        container.workflow_service.complete_approval_task,
        ctx,
        task_id,
        action=action,
        approved=approved,
        expected_revision=expected_revision,
        values=values,
        comment=comment,
        reason=reason,
        attachment_file_ids=att_ids,
        idempotency_key=idempotency_key,
        api_key=api_key,
        delegated_approver_id=x_delegated_approver_id,
        external_actor_ref=ext_actor_ref,
        external_actor_label=ext_actor_label,
        ver=ver,
        workflow_id=workflow_id,
        execute_inline=run_inline,
        allow_inline_fallback=(mode == "sync"),
        channel="external_api",
    )
    if mode == "sync" and not run_inline:
        deadline = time.monotonic() + min(max(int(wait_seconds or 8), 1), 60)
        settle_states = set(TERMINAL_WORKFLOW_STATUSES) | {
            WorkflowRunStatus.WAITING_APPROVAL,
            WorkflowRunStatus.WAITING_INPUT,
        }
        while run.status not in settle_states and time.monotonic() < deadline:
            await asyncio.sleep(0.15)
            run = await asyncio.to_thread(container.workflow_service.get_run, ctx, run.workflow_run_id)

    run, nodes = await asyncio.to_thread(container.workflow_service.get_run_detail, ctx, run.workflow_run_id)
    envelope, resp_fmt, xml_root = container.workflow_service.build_api_run_envelope(
        ver, run, nodes, closed_task_ids=[task_id]
    )
    body_bytes, content_type = serialize_workflow_response(envelope, response_format=resp_fmt, xml_root=xml_root)
    status_code = 202 if run.status in _ACTIVE_OR_WAITING else 200
    headers = _status_headers(workflow_id, ver, run.workflow_run_id, status_code, envelope.get("next_poll_after"))
    return Response(content=body_bytes, status_code=status_code, media_type=content_type, headers=headers)


@router.post("/workflows/{workflow_id}/versions/{version_ref}/runs/{workflow_run_id}/nodes/{node_id}/respond")
async def respond_versioned_human_review(
    workflow_id: str,
    version_ref: str,
    workflow_run_id: str,
    node_id: str,
    request: Request,
    container: ContainerDep,
    mode: str = Query(default="sync", pattern="^(sync|async)$"),
    wait_seconds: int = Query(default=8, ge=1, le=60),
    x_workflow_api_key: str | None = Header(default=None, alias="X-Workflow-Api-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    x_delegated_approver_id: str | None = Header(default=None, alias="X-Delegated-Approver-Id"),
    x_external_actor_id: str | None = Header(default=None, alias="X-External-Actor-Id"),
    x_external_actor_label: str | None = Header(default=None, alias="X-External-Actor-Label"),
) -> Response:
    ctx, api_key, _wf, ver = await asyncio.to_thread(
        _authenticate_and_resolve,
        container,
        workflow_id=workflow_id,
        version_ref=version_ref,
        required_scope="respond_review",
        x_workflow_api_key=x_workflow_api_key,
        authorization=authorization,
        x_tenant_id=x_tenant_id,
    )
    existing_run, existing_nodes = await asyncio.to_thread(container.workflow_service.get_run_detail, ctx, workflow_run_id)
    container.workflow_service.assert_api_run_access(
        ctx, workflow_id=workflow_id, ver=ver, run=existing_run, api_key=api_key
    )

    ctype = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    raw = await request.body()
    payload = parse_safe_xml_bytes(raw) if ctype in {"application/xml", "text/xml"} else parse_json_bytes(raw)

    approved = _parse_explicit_approved(payload)
    action = str(payload.get("action") or "").strip() or None
    task_id = str(payload.get("task_id") or "").strip() or None
    if not task_id:
        match_node = next((n for n in existing_nodes if n.node_id == node_id), None)
        if match_node and isinstance(match_node.pending_interaction, Mapping):
            task_id = str(match_node.pending_interaction.get("task_id") or "").strip() or None
    expected_revision = int(payload["expected_revision"]) if payload.get("expected_revision") is not None else None
    values = payload.get("values") if isinstance(payload.get("values"), dict) else {}
    comment = str(payload.get("comment") or "")
    reason = str(payload.get("reason") or "") or None
    att_raw = payload.get("attachment_file_ids")
    att_ids = [str(x) for x in att_raw] if isinstance(att_raw, list) else []
    ext_actor_ref = (x_external_actor_id or str(payload.get("actor_ref") or "")).strip() or None
    ext_actor_label = (x_external_actor_label or str(payload.get("actor_label") or "")).strip() or None

    run_inline = mode == "sync" and container.workflow_service._dispatch_workflow is None
    run = await asyncio.to_thread(
        container.workflow_service.respond_human_review,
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
        allow_inline_fallback=(mode == "sync"),
        task_id=task_id,
        expected_revision=expected_revision,
        idempotency_key=idempotency_key,
        api_key=api_key,
        delegated_approver_id=x_delegated_approver_id,
        external_actor_ref=ext_actor_ref,
        external_actor_label=ext_actor_label,
        channel="external_api",
    )
    if mode == "sync" and not run_inline:
        deadline = time.monotonic() + min(max(int(wait_seconds or 8), 1), 60)
        settle_states = set(TERMINAL_WORKFLOW_STATUSES) | {
            WorkflowRunStatus.WAITING_APPROVAL,
            WorkflowRunStatus.WAITING_INPUT,
        }
        while run.status not in settle_states and time.monotonic() < deadline:
            await asyncio.sleep(0.15)
            run = await asyncio.to_thread(container.workflow_service.get_run, ctx, workflow_run_id)

    run, nodes = await asyncio.to_thread(container.workflow_service.get_run_detail, ctx, workflow_run_id)
    envelope, resp_fmt, xml_root = container.workflow_service.build_api_run_envelope(
        ver, run, nodes, closed_task_ids=[task_id] if task_id else ()
    )
    body_bytes, content_type = serialize_workflow_response(envelope, response_format=resp_fmt, xml_root=xml_root)
    status_code = 202 if run.status in _ACTIVE_OR_WAITING else 200
    headers = _status_headers(workflow_id, ver, run.workflow_run_id, status_code, envelope.get("next_poll_after"))
    return Response(content=body_bytes, status_code=status_code, media_type=content_type, headers=headers)


@router.get("/workflows/{workflow_id}/versions/{version_ref}/events")
def poll_versioned_events(
    workflow_id: str,
    version_ref: str,
    container: ContainerDep,
    cursor: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
    event_types: str | None = Query(default=None),
    deployment_id: str | None = Query(default=None),
    application_id: str | None = Query(default=None),
    environment: str | None = Query(default=None, pattern="^(test|prod)$"),
    x_workflow_api_key: str | None = Header(default=None, alias="X-Workflow-Api-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
) -> dict[str, Any]:
    ctx, api_key, _wf, ver = _authenticate_and_resolve(
        container,
        workflow_id=workflow_id,
        version_ref=version_ref,
        required_scope="read_events",
        x_workflow_api_key=x_workflow_api_key,
        authorization=authorization,
        x_tenant_id=x_tenant_id,
    )
    parsed_types = [t.strip() for t in (event_types or "").split(",") if t.strip()] or None
    return container.workflow_service.poll_domain_events(
        ctx,
        workflow_id=workflow_id,
        ver=ver,
        api_key=api_key,
        cursor=cursor,
        limit=limit,
        event_types=parsed_types,
        deployment_id=deployment_id,
        application_id=application_id,
        environment=environment,  # type: ignore[arg-type]
    )


@router.get("/workflows/{workflow_id}/versions/{version_ref}/reconcile")
def reconcile_versioned_deployment(
    workflow_id: str,
    version_ref: str,
    container: ContainerDep,
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    deployment_id: str | None = Query(default=None),
    application_id: str | None = Query(default=None),
    environment: str | None = Query(default=None, pattern="^(test|prod)$"),
    x_workflow_api_key: str | None = Header(default=None, alias="X-Workflow-Api-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
) -> dict[str, Any]:
    ctx, api_key, _wf, ver = _authenticate_and_resolve(
        container,
        workflow_id=workflow_id,
        version_ref=version_ref,
        required_scope="read_events",
        x_workflow_api_key=x_workflow_api_key,
        authorization=authorization,
        x_tenant_id=x_tenant_id,
    )
    return container.workflow_service.reconcile_deployment_state(
        ctx,
        workflow_id=workflow_id,
        ver=ver,
        api_key=api_key,
        limit=limit,
        offset=offset,
        deployment_id=deployment_id,
        application_id=application_id,
        environment=environment,  # type: ignore[arg-type]
    )


class AckResourceReconcileRequest(BaseModel):
    target_generation: int = Field(ge=0)
    succeeded: bool = True
    observed_state: dict[str, Any] | None = None
    error_message: str | None = Field(default=None, max_length=500)


class ReleaseResourceLeasesRequest(BaseModel):
    resource_type: str | None = Field(default=None, max_length=80)
    resource_keys: list[str] | None = Field(default=None, max_length=200)
    owner_run_id: str | None = Field(default=None, max_length=80)
    claim_ids: list[str] | None = Field(default=None, max_length=200)
    reason: str = Field(default="external_api_release", max_length=200)


@router.get("/workflows/{workflow_id}/versions/{version_ref}/resource-reconcile/pending")
def pull_pending_resource_reconciles(
    workflow_id: str,
    version_ref: str,
    container: ContainerDep,
    resource_type: str | None = Query(default=None),
    environment: str | None = Query(default=None, pattern="^(test|prod)$"),
    limit: int = Query(default=100, ge=1, le=200),
    x_workflow_api_key: str | None = Header(default=None, alias="X-Workflow-Api-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
) -> dict[str, Any]:
    ctx, api_key, _wf, ver = _authenticate_and_resolve(
        container,
        workflow_id=workflow_id,
        version_ref=version_ref,
        required_scope="read_events",
        x_workflow_api_key=x_workflow_api_key,
        authorization=authorization,
        x_tenant_id=x_tenant_id,
    )
    eff_env = (api_key.environment if api_key is not None and api_key.environment else None) or environment or "prod"
    items = (
        container.resource_lease_service.list_pending_pull_ack(
            ctx, environment=eff_env, resource_type=resource_type, limit=limit
        )
        if container.resource_lease_service is not None
        else []
    )
    return {
        "workflow_id": workflow_id,
        "version_ref": version_ref_slug(ver.version_num, ver.dsl_hash),
        "environment": eff_env,
        "count": len(items),
        "items": items,
    }


@router.post("/workflows/{workflow_id}/versions/{version_ref}/resource-reconcile/{state_id}/ack")
def ack_resource_reconcile(
    workflow_id: str,
    version_ref: str,
    state_id: str,
    body: AckResourceReconcileRequest,
    container: ContainerDep,
    x_workflow_api_key: str | None = Header(default=None, alias="X-Workflow-Api-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
) -> dict[str, Any]:
    ctx, _api_key, _wf, _ver = _authenticate_and_resolve(
        container,
        workflow_id=workflow_id,
        version_ref=version_ref,
        required_scope="invoke",
        x_workflow_api_key=x_workflow_api_key,
        authorization=authorization,
        x_tenant_id=x_tenant_id,
    )
    if container.resource_lease_service is None:
        raise ValueError("ResourceLeaseService is unavailable")
    return container.resource_lease_service.ack_external_reconcile(
        ctx,
        state_id=state_id,
        target_generation=body.target_generation,
        succeeded=body.succeeded,
        observed_state=body.observed_state,
        error_message=body.error_message,
    )


@router.post("/workflows/{workflow_id}/versions/{version_ref}/resource-leases/release")
def release_versioned_resource_leases(
    workflow_id: str,
    version_ref: str,
    body: ReleaseResourceLeasesRequest,
    container: ContainerDep,
    environment: str | None = Query(default=None, pattern="^(test|prod)$"),
    x_workflow_api_key: str | None = Header(default=None, alias="X-Workflow-Api-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id"),
) -> dict[str, Any]:
    ctx, api_key, _wf, _ver = _authenticate_and_resolve(
        container,
        workflow_id=workflow_id,
        version_ref=version_ref,
        required_scope="invoke",
        x_workflow_api_key=x_workflow_api_key,
        authorization=authorization,
        x_tenant_id=x_tenant_id,
    )
    if container.resource_lease_service is None:
        raise ValueError("ResourceLeaseService is unavailable")
    eff_env = (api_key.environment if api_key is not None and api_key.environment else None) or environment or "prod"
    return container.resource_lease_service.release_resources(
        ctx,
        environment=eff_env,
        resource_type=body.resource_type,
        resource_keys=body.resource_keys,
        owner_run_id=body.owner_run_id,
        claim_ids=body.claim_ids,
        reason=body.reason,
    )
