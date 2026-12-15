import hashlib
import os
from pathlib import Path
from unittest.mock import Mock

import pytest

from packages.platform_core.application.file_service import LibraryFileService
from packages.platform_core.domain.conversations import StoredFile
from packages.platform_core.domain.identity import ResourceNotFoundError
from packages.platform_core.domain.tenancy import TenantContext, TenantRole


def workspace_files():
    from packages.platform_core.adapters.workspace_files import WorkspaceFiles

    return WorkspaceFiles()


def test_snapshot_tracks_nested_changes_even_when_mtime_and_size_do_not_change(tmp_path, monkeypatch):
    files = workspace_files()
    digests = Mock(wraps=hashlib.file_digest)
    monkeypatch.setattr(hashlib, "file_digest", digests)
    path = tmp_path / "files/a/文档.txt"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"old")
    times = path.stat()
    before = {"files/a/文档.txt": hashlib.sha256(b"old").hexdigest()}
    for _ in range(3):
        assert files.snapshot(tmp_path) == before
    assert digests.call_count == 1
    path.write_bytes(b"new")
    os.utime(path, ns=(times.st_atime_ns, times.st_mtime_ns))
    assert files.snapshot(tmp_path) == {"files/a/文档.txt": hashlib.sha256(b"new").hexdigest()}
    path.unlink()
    assert not files.snapshot(tmp_path)
    path.write_bytes(b"new")
    os.utime(path, ns=(times.st_atime_ns, times.st_mtime_ns))
    assert files.snapshot(tmp_path) != before
    with pytest.raises(ValueError, match="changed"):
        files.read(tmp_path, "files/a/文档.txt", next(iter(before.values())), limit=8)


def test_workspace_link_rejection_and_batch_validation(tmp_path: Path):
    files = workspace_files()
    root = tmp_path / "workspace"
    (root / "files").mkdir(parents=True)
    external = tmp_path / "other"
    external.mkdir()
    doc = external / "test"
    doc.write_bytes(b"old")
    (root / "files/link").symlink_to(external)
    (root / "files/outside").symlink_to(doc)
    os.mkfifo(root / "files/pipe")
    assert files.snapshot(root) == {}
    for path in ("files/link/test", "files/outside", "files/../file", "files/pipe", str(doc)):
        with pytest.raises(ValueError):
            files.write(root, [("files/first", b"hello"), (path, b"no")])
        assert not (root / "files/first").exists()
        assert doc.read_bytes() == b"old"
    files.write(root, [("files/test", b"one"), ("files/nested/test", b"two")])
    with pytest.raises(FileExistsError):
        files.write(root, [("files/test", b"three")], exclusive=True)
    assert (root / "files/test").read_bytes() == b"one"


def test_attachment_names_match_real_files_and_failed_batch_keeps_old_workspace(tmp_path):
    workspace = workspace_files()
    files = LibraryFileService(files=Mock(), storage=Mock(), tenancy=Mock(), audits=Mock(), workspace=workspace)
    ctx = TenantContext("tenant", "p", TenantRole.MEMBER)

    def download(ctx, fid):
        if fid == "missing":
            raise ResourceNotFoundError(fid)
        data = fid.encode()
        return StoredFile(fid, "tenant", "ws", "p", "report.txt", "text/plain", len(data),
                          hashlib.sha256(data).hexdigest(), "key"), data

    files.download_file = download
    kwargs = {"workspace_id": "ws", "sandbox_workspace_root": tmp_path}
    refs, paths = files.materialize_attachments_to_workspace(ctx, attachment_ids=["1", "2", "2"], **kwargs)
    assert len(refs) == 2
    assert len(paths) == 2
    assert {f"files/{ref.filename}" for ref in refs} == set(paths)
    for ref in refs:
        assert (tmp_path / "files" / ref.filename).read_text() == ref.file_id
    with pytest.raises(ResourceNotFoundError):
        files.materialize_attachments_to_workspace(ctx, attachment_ids=["3", "missing"], **kwargs)
    assert (tmp_path / "files/report.txt").read_bytes() == b"1"
