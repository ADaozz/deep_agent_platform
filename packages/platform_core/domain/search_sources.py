"""File search previews are rebuilt from currently accessible, versioned evidence."""

import re
from collections.abc import Iterable, Mapping
from dataclasses import replace
from typing import Any

from packages.contracts.runtime import PresentationEvent, PresentationEventType


def file_source_refs(evidence: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    refs = {}
    for idx, hit in enumerate(evidence):
        if not isinstance(hit, Mapping):
            continue
        fid = str(hit.get("file_id") or "").strip()
        name = str(hit.get("filename") or hit.get("title") or "").strip()
        if not (name or fid):
            continue
        location = str(hit.get("location") or "").strip()
        key = str(hit.get("key") or "").strip()
        identity = fid or key or name
        snippet = str(hit.get("text") or hit.get("snippet") or "").strip()
        refs.setdefault((identity, location), {
            "id": f"file:{identity}:{location or idx}",
            "kind": "file",
            "title": name or fid,
            "file_id": fid or None,
            "version_id": str(hit.get("version_id") or "").strip() or None,
            "location": location or None,
            "snippet": snippet[:160] or None,
            **({"key": key} if key else {}),
        })
        if len(refs) == 20:
            break
    return list(refs.values())


def needs_file_sources(event: PresentationEvent) -> bool:
    if event.event_type is not PresentationEventType.ACTIVITY_SUMMARY_UPDATED:
        return False
    payload = event.payload
    if payload.get("search_kind"):
        return payload["search_kind"] == "file" and bool(payload.get("source_refs") or payload.get("source_count"))
    summary = str(payload.get("summary", ""))
    return payload.get("phase") == "searching" and "网页" not in summary and (
        bool(payload.get("source_refs")) or bool(re.search(r"[1-9]\d* 条.*依据", summary))
    )


def with_live_sources(event: PresentationEvent, hits: list[dict[str, Any]]) -> PresentationEvent:
    """Legacy events can lack keys. Never guess between multiple files with the same name."""
    existing = event.payload.get("source_refs")
    if existing:
        matched = []
        for ref in existing:
            if not isinstance(ref, Mapping):
                continue
            candidates = hits
            for field in ("key", "file_id", "version_id", "location"):
                if ref.get(field):
                    candidates = [hit for hit in candidates if hit.get(field) == ref[field]]
            if not ref.get("key") and not ref.get("file_id"):
                candidates = [hit for hit in candidates if hit["filename"] == ref.get("title")]
            if len(candidates) == 1:
                matched.append(candidates[0])
        hits = matched
    refs = file_source_refs(hits)
    return replace(event, payload={**event.payload, "source_refs": refs, "source_count": len(refs)})
