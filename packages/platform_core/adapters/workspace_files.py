"""Local workspace I/O. Never follow a link from the agent's writable tree."""

from __future__ import annotations

import hashlib
import os
import stat
import tempfile
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

_DIRECTORY = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
Stamp = tuple[int, int, int, int, int]


@contextmanager
def _parent(root: Path, relative: str, *, create: bool = False) -> Iterator[tuple[int, str]]:
    parts = relative.split("/")
    if parts[0] != "files" or len(parts) < 2 or any(p in {"", ".", ".."} for p in parts):
        raise ValueError("Invalid file snapshot")
    directory = os.open(root, _DIRECTORY)
    try:
        for component in parts[:-1]:
            if create:
                try:
                    os.mkdir(component, dir_fd=directory)
                except FileExistsError:
                    pass
            try:
                child = os.open(component, _DIRECTORY, dir_fd=directory)
            except NotADirectoryError as exc:
                raise ValueError("Invalid workspace directory") from exc
            os.close(directory)
            directory = child
        yield directory, parts[-1]
    finally:
        os.close(directory)


def _stamp(info: os.stat_result) -> Stamp:
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("Expected a regular workspace file")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


@contextmanager
def _open(root: Path, relative: str):
    with _parent(root, relative) as (directory, name):
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    with os.fdopen(fd, "rb") as stream:
        yield stream, _stamp(os.fstat(fd))


def _digest(root: Path, relative: str, stamp: Stamp) -> str:
    with _open(root, relative) as (stream, actual):
        result = hashlib.file_digest(stream, "sha256").hexdigest()
        if stamp != actual or stamp != _stamp(os.fstat(stream.fileno())):
            raise ValueError("Workspace file changed during scan")
        return result


def _entries(root: Path) -> Iterator[tuple[str, Stamp]]:
    files = root / "files"
    if files.is_symlink() or not files.is_dir():
        return
    for base, _, names, directory in os.fwalk(files, follow_symlinks=False):
        prefix = os.path.relpath(base, root)
        for name in names:
            try:
                info = os.stat(name, dir_fd=directory, follow_symlinks=False)
            except FileNotFoundError:
                continue
            if stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                yield f"{prefix}/{name}", _stamp(info)


class WorkspaceFiles:
    def __init__(self, cache_size: int = 4096) -> None:
        self._cached = lru_cache(maxsize=cache_size)(_digest)

    def paths(self, root: Path) -> set[str]:
        return {relative for relative, _ in _entries(root)}

    def snapshot(self, root: Path) -> dict[str, str]:
        root = root.absolute()
        result = {}
        for path, stamp in sorted(_entries(root)):
            # On coarse filesystems a same-size write can share a timestamp. Prefer a fresh digest.
            digest = self._cached if stamp[1] and stamp[-1] % 1_000_000 else _digest
            result[path] = digest(root, path, stamp)
        return result

    def read(self, root: Path, relative: str, expected: str, *, limit: int) -> bytes:
        with _open(root, relative) as (stream, stamp):
            if stamp[2] > limit:
                raise ValueError("File exceeds configured upload limit")
            data = stream.read(stamp[2] + 1)
            if len(data) != stamp[2] or hashlib.sha256(data).hexdigest() != expected:
                raise ValueError("Workspace file changed after scan")
            return data

    def write(
        self,
        root: Path,
        items: Iterable[tuple[str, bytes]],
        *,
        exclusive: bool = False,
        prune_missing: bool = False,
    ) -> None:
        """Validate the full batch before replacing any file. Stage outside the mounted workspace."""
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root.parent) as staging:
            ready = {}
            for path, content in items:
                if path in ready:
                    raise ValueError("Duplicate workspace target")
                with _parent(root, path, create=True) as (directory, name):
                    try:
                        existing = os.stat(name, dir_fd=directory, follow_symlinks=False)
                    except FileNotFoundError:
                        pass
                    else:
                        _stamp(existing)
                        if exclusive:
                            raise FileExistsError(path)
                temp = Path(staging) / str(len(ready))
                temp.write_bytes(content)
                ready[path] = temp
            for path, source in ready.items():
                with _parent(root, path) as (directory, name):
                    if exclusive:
                        os.link(source, name, dst_dir_fd=directory)
                    else:
                        os.replace(source, name, dst_dir_fd=directory)
            if prune_missing and not exclusive:
                keep = set(ready)
                for existing_path in list(self.snapshot(root)):
                    if existing_path not in keep:
                        with _parent(root, existing_path) as (directory, name):
                            try:
                                os.unlink(name, dir_fd=directory)
                            except FileNotFoundError:
                                pass
