"""Read-only per-run Skill snapshot materializer with path-traversal and symlink guards."""

from __future__ import annotations

import re
import shutil
from collections.abc import Sequence
from pathlib import Path

from agent.execution.policy import BindMount

from packages.contracts.runtime import SkillPin

PLATFORM_SKILLS_MOUNT_POINT = "/platform-skills"
_SAFE_SKILL_ID = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")


class SkillSnapshotError(ValueError):
    """Raised when a skill package violates path, symlink, or manifest safety rules."""


def _validate_skill_tree(source_dir: Path) -> Path:
    if not source_dir.exists() or not source_dir.is_dir():
        raise SkillSnapshotError(f"Skill directory does not exist: {source_dir}")
    if source_dir.is_symlink():
        raise SkillSnapshotError(f"Skill root must not be a symlink: {source_dir}")
    resolved_root = source_dir.resolve()
    skill_md = resolved_root / "SKILL.md"
    if not skill_md.is_file() or skill_md.is_symlink():
        raise SkillSnapshotError(f"Skill missing regular SKILL.md: {source_dir}")
    for entry in resolved_root.rglob("*"):
        if entry.is_symlink():
            raise SkillSnapshotError(f"Symlinks are forbidden inside skill packages: {entry}")
        resolved = entry.resolve()
        if resolved != resolved_root and resolved_root not in resolved.parents:
            raise SkillSnapshotError(f"Path traversal detected in skill package: {entry}")
    return resolved_root


class SkillSnapshotMaterializer:
    """Materializes only authorized, version-pinned skills into a per-run read-only mount."""

    def __init__(self, snapshot_base_dir: Path) -> None:
        self._base_dir = snapshot_base_dir
        self._base_dir.mkdir(parents=True, exist_ok=True)

    def materialize(self, *, run_id: str, pins: Sequence[SkillPin]) -> tuple[Path | None, tuple[BindMount, ...]]:
        if not pins:
            return None, ()
        run_dir = self._base_dir / f"run-{run_id}"
        if run_dir.exists():
            shutil.rmtree(run_dir)
        run_dir.mkdir(parents=True, exist_ok=True)
        seen: set[str] = set()
        for pin in pins:
            if not _SAFE_SKILL_ID.match(pin.skill_id):
                raise SkillSnapshotError(f"Invalid skill_id: {pin.skill_id!r}")
            if pin.skill_id in seen:
                raise SkillSnapshotError(f"Duplicate skill_id in run manifest: {pin.skill_id}")
            seen.add(pin.skill_id)
            validated_source = _validate_skill_tree(pin.source_dir)
            dest = run_dir / pin.skill_id
            shutil.copytree(validated_source, dest, symlinks=False)
        mount = BindMount(source=run_dir, destination=PLATFORM_SKILLS_MOUNT_POINT)
        return run_dir, (mount,)
