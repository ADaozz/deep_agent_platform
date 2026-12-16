"""Read-only per-run Skill snapshot materializer with path-traversal and symlink guards."""

from __future__ import annotations

import fcntl
import hashlib
import os
import re
import shutil
import tempfile
import time
from collections.abc import Iterable, Sequence
from io import BufferedRandom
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
        if not entry.is_file() and not entry.is_dir():
            raise SkillSnapshotError("Only directories and regular files are allowed")
        resolved = entry.resolve()
        if resolved != resolved_root and resolved_root not in resolved.parents:
            raise SkillSnapshotError(f"Path traversal detected in skill package: {entry}")
    return resolved_root


def skill_digest(entries: Iterable[tuple[Path, int, bytes | None]]) -> str:
    """Stable version for the same relative paths, modes and content, on disk or in an archive."""
    digest = hashlib.sha256()
    for relative, mode, checksum in sorted(entries, key=lambda entry: entry[0]):
        name = relative.as_posix().encode()
        digest.update(len(name).to_bytes(8, "big"))
        digest.update(name)
        digest.update((mode & 0o777).to_bytes(2, "big"))
        digest.update(b"D" if checksum is None else b"F" + checksum)
    return "sha256:" + digest.hexdigest()


def skill_version(source_dir: Path) -> str:
    root = _validate_skill_tree(source_dir)
    entries = []
    for entry in root.rglob("*"):
        checksum = None
        if entry.is_file():
            with entry.open("rb") as stream:
                checksum = hashlib.file_digest(stream, "sha256").digest()
        entries.append((entry.relative_to(root), entry.stat().st_mode, checksum))
    return skill_digest(entries)


def snapshot_lock_path(snapshot_dir: Path) -> Path:
    """Return the sibling flock path outside the bind-mounted directory (never visible inside sandbox)."""
    return snapshot_dir.parent / f".lock-{snapshot_dir.name}"


def acquire_snapshot_lock(snapshot_dir: Path) -> BufferedRandom:
    lock_file = snapshot_lock_path(snapshot_dir).open("w+b")
    try:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BaseException:
        lock_file.close()
        raise
    return lock_file


def release_snapshot_lock(snapshot_dir: Path | None, lock_handle: BufferedRandom | None) -> None:
    if lock_handle is not None:
        try:
            fcntl.flock(lock_handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        try:
            lock_handle.close()
        except OSError:
            pass
    if snapshot_dir is not None:
        try:
            os.unlink(snapshot_lock_path(snapshot_dir))
        except OSError:
            pass


class SkillSnapshotMaterializer:
    """Materializes only authorized, version-pinned skills into a per-run read-only mount."""

    def __init__(self, snapshot_base_dir: Path) -> None:
        self._base_dir = snapshot_base_dir
        self._base_dir.mkdir(parents=True, exist_ok=True)

    def materialize(self, *, run_id: str, pins: Sequence[SkillPin]) -> tuple[Path | None, tuple[BindMount, ...]]:
        if not pins:
            return None, ()
        # A retry must never mutate a snapshot still mounted by another attempt.
        if not run_id:
            raise SkillSnapshotError("Missing run ID")
        run_dir = Path(tempfile.mkdtemp(prefix="run-", dir=self._base_dir))
        try:
            seen: set[str] = set()
            for pin in pins:
                if not _SAFE_SKILL_ID.fullmatch(pin.skill_id) or not pin.version.strip():
                    raise SkillSnapshotError("Invalid skill ID or missing version")
                if pin.skill_id in seen:
                    raise SkillSnapshotError(f"Duplicate skill_id in run manifest: {pin.skill_id}")
                seen.add(pin.skill_id)
                source = _validate_skill_tree(pin.source_dir)
                if run_dir.is_relative_to(source):
                    raise SkillSnapshotError("Snapshot directory overlaps skill source")
                dest = run_dir / pin.skill_id
                shutil.copytree(source, dest, symlinks=True)
                if pin.version.startswith("sha256:"):
                    if skill_version(dest) != pin.version:
                        raise SkillSnapshotError("Skill snapshot version mismatch")
                else:
                    _validate_skill_tree(dest)
            mount = BindMount(source=run_dir, destination=PLATFORM_SKILLS_MOUNT_POINT)
            return run_dir, (mount,)
        except BaseException:
            shutil.rmtree(run_dir)
            raise


def cleanup_stale_snapshots(runtime_data_dir: Path, *, max_age_seconds: float = 3600.0) -> int:
    """Remove orphaned per-run read-only skill snapshot temp directories older than max_age_seconds.

    Never deletes a snapshot currently locked by an active ScopedAgentRunner (OS-level flock).
    """
    snap_dir = runtime_data_dir / "skill_snapshots"
    if not snap_dir.is_dir():
        return 0
    now = time.time()
    removed = 0
    for child in snap_dir.iterdir():
        if not child.is_dir() or not child.name.startswith("run-"):
            continue
        lock_file = snapshot_lock_path(child)
        try:
            age = now - child.stat().st_mtime
            if age < max_age_seconds:
                continue
            with lock_file.open("a+b") as handle:
                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    # Active runner holds this snapshot lock; never delete.
                    continue
                try:
                    shutil.rmtree(child, ignore_errors=True)
                    removed += 1
                finally:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            try:
                os.unlink(lock_file)
            except OSError:
                pass
        except OSError:
            continue
    return removed
