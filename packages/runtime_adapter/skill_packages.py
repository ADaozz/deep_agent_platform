"""Bounded Skill archives, immutable local cache and per-run sandbox checks."""

from __future__ import annotations

import fcntl
import hashlib
import io
import os
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
import zipfile
from collections.abc import Callable, Mapping
from pathlib import Path, PureWindowsPath

from agent.execution.policy import SandboxConfig

from packages.contracts.runtime import SkillPin
from packages.platform_core.domain.skills import MAX_PACKAGE_BYTES, SkillCheck, SkillPackage
from packages.runtime_adapter.sandbox import tenant_backend
from packages.runtime_adapter.skills_mount import (
    PLATFORM_SKILLS_MOUNT_POINT,
    SkillSnapshotMaterializer,
    skill_digest,
    skill_version,
)

_MAX_FILES = 200


def _relative(name: str) -> Path:
    parts = name.replace("\\", "/").split("/")
    if (any(part in {"", ".", ".."} for part in parts) or PureWindowsPath(name).drive
            or not name.isprintable() or len(parts) > 64 or len(name.encode()) > 4095
            or any(len(part.encode()) > 255 for part in parts)):
        raise ValueError("Invalid path in skill package")
    return Path(*parts)


class _Entries:
    """Shared limits and collision checks before reading or writing an entry."""

    def __init__(self) -> None:
        self.files: dict[Path, tuple[int, bytes]] = {}
        self.directories: set[Path] = set()
        self._size = 0

    def add(self, path: Path, size: int, executable: bool, read: Callable[[], bytes]) -> None:
        if size < 0 or self._size + size > MAX_PACKAGE_BYTES or len(self.files) >= _MAX_FILES:
            raise ValueError("Skill package exceeds safety limits")
        if path in self.files or path in self.directories or any(p in self.files for p in path.parents):
            raise ValueError("Duplicate or conflicting skill path")
        data = read()
        if len(data) != size:
            raise ValueError("Incomplete skill file")
        self._size += size
        self.files[path] = (0o755 if executable else 0o644, data)
        self.directories.update(p for p in path.parents if p.parts)

    def pack(self, *, allow_wrapper: bool = False) -> SkillPackage:
        if allow_wrapper and Path("SKILL.md") not in self.files:
            roots = {p.parts[0] for p in self.directories}
            if len(roots) == 1:
                wrapper = next(iter(roots))
                self.files = {p.relative_to(wrapper): f for p, f in self.files.items() if p.is_relative_to(wrapper)}
                self.directories = {p.relative_to(wrapper) for p in self.directories if p != Path(wrapper)}
        if Path("SKILL.md") not in self.files:
            raise ValueError("Skill package is missing SKILL.md at root")
        manifest = self.files[Path("SKILL.md")][1].decode("utf-8")
        entries: list[tuple[Path, int, bytes | None]] = [(p, 0o755, None) for p in self.directories]
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
            for path, (mode, data) in sorted(self.files.items()):
                info = tarfile.TarInfo(path.as_posix())
                info.size, info.mode = len(data), mode
                archive.addfile(info, io.BytesIO(data))
                entries.append((path, mode, hashlib.sha256(data).digest()))
        if buffer.tell() > MAX_PACKAGE_BYTES:
            raise ValueError("Skill archive exceeds safety limits")
        return SkillPackage(skill_digest(entries), tuple(sorted(map(str, self.files))), manifest, buffer.getvalue())


def _unpack(content: bytes, root: Path) -> None:
    entries = _Entries()
    try:
        with tarfile.open(fileobj=io.BytesIO(content), mode="r:gz") as tar:
            for member in tar:
                if not member.isfile() or member.issparse():
                    raise ValueError("Skill archive contains a non-regular file")
                stream = tar.extractfile(member)
                if stream is None:
                    raise ValueError("Missing skill file")
                with stream:
                    entries.add(_relative(member.name), member.size, bool(member.mode & 0o111), stream.read)
    except (tarfile.TarError, EOFError, OSError) as exc:
        raise ValueError("Invalid skill archive") from exc
    for directory in sorted(entries.directories):
        (root / directory).mkdir()
        (root / directory).chmod(0o755)
    for path, (mode, data) in entries.files.items():
        (root / path).write_bytes(data)
        (root / path).chmod(mode)


class SkillPackages:
    def __init__(self, runtime_data_dir: Path) -> None:
        self._cache = runtime_data_dir / "skill_cache"
        self._snapshots = SkillSnapshotMaterializer(runtime_data_dir / "skill_snapshots")

    def from_files(self, files: Mapping[str, bytes], *, executable_scripts: bool = False) -> SkillPackage:
        entries = _Entries()
        for name, data in files.items():
            path = _relative(name)
            entries.add(path, len(data), executable_scripts and path.parts[0] == "scripts", lambda data=data: data)
        return entries.pack()

    def from_zip(self, data: bytes) -> SkillPackage:
        if len(data) > MAX_PACKAGE_BYTES:
            raise ValueError("ZIP archive exceeds 16 MiB limit")
        entries = _Entries()
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                for info in archive.infolist():
                    if info.is_dir():
                        continue
                    path = _relative(info.orig_filename)
                    if path.parts[0] == "__MACOSX":
                        continue
                    mode = info.external_attr >> 16
                    if stat.S_IFMT(mode) not in {0, stat.S_IFREG} or info.flag_bits & 1:
                        raise ValueError("Unsupported ZIP entry")
                    remaining = MAX_PACKAGE_BYTES - entries._size
                    if info.file_size < 0 or info.file_size > remaining:
                        raise ValueError("Skill package exceeds safety limits")

                    def _read_bounded(zinfo: zipfile.ZipInfo = info, limit: int = remaining) -> bytes:
                        # Stream-read with a hard upper bound so spoofed ZIP headers (ZIP bombs) cannot OOM RAM.
                        with archive.open(zinfo, "r") as member_fp:
                            chunk = member_fp.read(limit + 1)
                        if len(chunk) > limit:
                            raise ValueError("Skill package exceeds safety limits")
                        return chunk

                    entries.add(path, info.file_size, bool(mode & 0o111), _read_bounded)
        except (zipfile.BadZipFile, NotImplementedError, EOFError) as exc:
            raise ValueError("Invalid ZIP archive") from exc
        return entries.pack(allow_wrapper=True)

    def from_git(self, url: str, ref: str, subpath: str) -> tuple[SkillPackage, str]:
        if not ref or ref.startswith("-") or not ref.isprintable():
            raise ValueError("Invalid git ref")
        relative = _relative(subpath) if subpath else Path()
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_ALLOW_PROTOCOL": "file" if url.startswith("file:") else "http:https"}
        with tempfile.TemporaryDirectory(prefix="dap-skill-git-") as tmp:
            def git(*args: str, check: bool = True) -> str:
                try:
                    result = subprocess.run(["git", "-c", "http.followRedirects=false", *args], cwd=tmp,
                                            check=check, capture_output=True, text=True, timeout=60, env=env)
                except (subprocess.SubprocessError, OSError) as exc:
                    raise ValueError("Git import failed") from exc
                return result.stdout.strip() if not result.returncode else ""

            git("clone", "--no-checkout", "--depth=1", "--", url, ".")
            git("fetch", "--depth=1", "origin", ref, check=False)
            fetched = Path(tmp) / ".git/FETCH_HEAD"
            target = "FETCH_HEAD" if fetched.is_file() and fetched.stat().st_size else ref
            git("checkout", "--force", "--detach", target)
            root = Path(tmp)
            for part in relative.parts:
                root /= part
                if root.is_symlink() or part == ".git":
                    raise ValueError("Invalid Git skill directory")
            entries = _Entries()
            for directory, names, files in os.walk(root):
                names[:] = [name for name in names if name != ".git"]
                for name in (*names, *files):
                    path = Path(directory) / name
                    info = path.lstat()
                    if stat.S_ISDIR(info.st_mode):
                        continue
                    if not stat.S_ISREG(info.st_mode):
                        raise ValueError("Only regular files are allowed in Git skill packages")
                    entries.add(_relative(str(path.relative_to(root))), info.st_size, bool(info.st_mode & 0o111), path.read_bytes)
            return entries.pack(), git("rev-parse", "HEAD")

    def cached(self, tenant_id: str, skill_id: str, version: str, load: Callable[[], bytes]) -> Path:
        if not re.fullmatch(r"sha256:[a-f0-9]{64}", version):
            raise ValueError("Invalid skill version")
        if any(len(_relative(part).parts) != 1 for part in (tenant_id, skill_id)):
            raise ValueError("Invalid cache scope")
        dest = self._cache / tenant_id / skill_id / version[7:]
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.with_suffix(".lock").open("a+b") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if dest.is_dir():
                try:
                    if skill_version(dest) == version:
                        return dest
                except (OSError, ValueError):
                    pass
                shutil.rmtree(dest)
            with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
                _unpack(load(), Path(tmp))
                if skill_version(Path(tmp)) != version:
                    raise ValueError("Immutable skill archive failed SHA256 integrity check")
                Path(tmp).rename(dest)
        return dest

    def verify(self, slug: str, source: SkillPackage | SkillPin, command: str | None = None) -> SkillCheck:
        with tempfile.TemporaryDirectory(prefix="dap-skill-test-") as tmp:
            workspace = Path(tmp) / "workspace"
            workspace.mkdir()
            if isinstance(source, SkillPackage):
                stage = Path(tmp) / "source"
                stage.mkdir()
                _unpack(source.content, stage)
                source = SkillPin(slug, source.version, stage)
            snapshot, mounts = self._snapshots.materialize(run_id="verify", pins=(source,))
            try:
                config = SandboxConfig(workspace=workspace, mode="restricted", extra_read_only_mounts=mounts, fixed_mode=True)
                executor = tenant_backend(config).backend.executor
                try:
                    mount = f"{PLATFORM_SKILLS_MOUNT_POINT}/{source.skill_id}"
                    readable = executor.execute(f"test -r {mount}/SKILL.md", timeout=10).exit_code == 0
                    read_only = executor.execute(f"touch {mount}/.ro_probe 2>/dev/null", timeout=10).exit_code != 0
                    if readable and read_only and command and command.strip():
                        result = executor.execute(command.strip(), timeout=15)
                        return SkillCheck(mount, readable, read_only, result.exit_code, (result.output or "")[:400])
                    return SkillCheck(mount, readable, read_only)
                finally:
                    executor.pool.shutdown("skill sandbox test complete")
            finally:
                if snapshot:
                    shutil.rmtree(snapshot, ignore_errors=True)
