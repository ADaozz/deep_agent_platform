"""Translate a non-streaming model call and normalize provider usage counters."""

from collections.abc import Mapping, Sequence
from math import isfinite
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage

from packages.contracts.runtime import RuntimeModel


def _usage(response: Any) -> dict[str, int]:
    metadata = getattr(response, "response_metadata", None)
    source = getattr(response, "usage_metadata", None)
    if not source and isinstance(metadata, Mapping):
        source = metadata.get("token_usage") or metadata.get("usage")
    if not isinstance(source, Mapping):
        return {}
    details = source.get("input_token_details") or source.get("prompt_tokens_details")
    cached = details.get("cache_read", details.get("cached_tokens")) if isinstance(details, Mapping) else None
    counts = {
        "input_tokens": source.get("input_tokens", source.get("prompt_tokens")),
        "output_tokens": source.get("output_tokens", source.get("completion_tokens")),
        "total_tokens": source.get("total_tokens"),
        "cached_tokens": cached if cached is not None else source.get("cached_tokens"),
    }
    result = {k: int(v) for k, v in counts.items()
              if type(v) in (float, int) and 0 <= v < 2**63 and isfinite(v) and (v or k != "cached_tokens")}
    if "input_tokens" in result and "output_tokens" in result:
        result.setdefault("total_tokens", result["input_tokens"] + result["output_tokens"])
    return result


def complete(
    binding: RuntimeModel, system: str, messages: Sequence[str], temperature: float | None,
) -> tuple[str, dict[str, int]]:
    client = binding.client
    if temperature is not None and hasattr(client, "bind"):
        try:
            client = client.bind(temperature=temperature)
        except (TypeError, ValueError, NotImplementedError):
            pass
    prompts = [SystemMessage(content=system)] if system else []
    response = client.invoke([*prompts, *(HumanMessage(content=text) for text in messages)])
    content = getattr(response, "content", response)
    if isinstance(content, list):
        content = "".join(
            item if isinstance(item, str) else str(item.get("text") or "") for item in content
            if isinstance(item, str) or (isinstance(item, dict) and item.get("type") == "text")
        )
    return str(content or "").strip(), _usage(response)
