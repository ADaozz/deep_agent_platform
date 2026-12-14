"""Core session title summary adapter reusing deep-agent-core summary logic."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import urlparse

import structlog
from agent.models.profile import ModelProfile
from agent.models.session_summary import generate_session_summary
from agent.sessions.summary import (
    SessionSummaryRequest,
    fallback_query_summary,
    redact_summary_input,
    validate_summary,
)

logger = structlog.get_logger(__name__)

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _run_async(coro: Any) -> Any:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def fallback_conversation_title(user_request: str) -> str | None:
    """Reuse deep-agent-core's redacted first-line fallback summary."""
    return fallback_query_summary(user_request)


def extract_summary_profile(settings: Any, model_id: str | None = None) -> ModelProfile | None:
    """Resolve the Core ModelProfile from RuntimeModel settings."""
    profiles = tuple(getattr(settings, "llm_profiles", ()) or ()) if settings is not None else ()
    if not profiles:
        return None
    if model_id:
        for profile in profiles:
            if isinstance(profile, ModelProfile) and profile.id == model_id:
                return profile
    first = profiles[0]
    return first if isinstance(first, ModelProfile) else None


def _default_trust_env(profile: ModelProfile) -> bool:
    host = (urlparse(profile.base_url or "").hostname or "").lower()
    if not host:
        return False
    return host not in _LOOPBACK_HOSTS


def generate_core_conversation_title(
    *,
    thread_id: str,
    user_request: str,
    model_id: str,
    settings: Any,
    trust_env: bool | None = None,
    summary_request: SessionSummaryRequest | None = None,
) -> str | None:
    """Generate a concise Chinese session title via deep-agent-core's session summary pipeline."""
    cleaned_input = redact_summary_input(user_request).strip()
    if not cleaned_input and not isinstance(summary_request, SessionSummaryRequest):
        return None

    req = summary_request
    if not isinstance(req, SessionSummaryRequest):
        req = SessionSummaryRequest(
            thread_id=thread_id,
            user_request=cleaned_input[:2000],
            model_id=model_id,
        )

    profile = extract_summary_profile(settings, model_id=req.model_id or model_id)
    if profile is not None:
        effective_trust_env = _default_trust_env(profile) if trust_env is None else trust_env
        try:
            title = _run_async(
                generate_session_summary(
                    req,
                    profile,
                    trust_env=effective_trust_env,
                )
            )
            if title:
                validated = validate_summary(title)
                if validated:
                    return validated
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "session_summary.generate_failed",
                thread_id=req.thread_id,
                error_type=type(exc).__name__,
            )

    return fallback_query_summary(req.user_request)
