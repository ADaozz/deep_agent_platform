"""Server-side Office document (DOCX/PPTX/XLSX) -> PDF preview adapter using LibreOffice."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

_OFFICE_EXTENSIONS = frozenset({".docx", ".pptx", ".xlsx", ".doc", ".ppt", ".xls"})


class LibreOfficePreviewAdapter:
    """Converts Office deliverables into PDF previews using headless `soffice` in an isolated temp dir."""

    def __init__(self, *, soffice_bin: str | None = None, timeout_seconds: int = 45) -> None:
        self._soffice = soffice_bin or shutil.which("soffice") or shutil.which("libreoffice") or "/home/neo/.local/bin/soffice"
        self._timeout = timeout_seconds

    def generate_preview(self, filename: str, raw_bytes: bytes, content_type: str) -> tuple[bytes, str] | None:
        del content_type
        ext = Path(filename).suffix.lower()
        if ext not in _OFFICE_EXTENSIONS:
            return None
        if not Path(self._soffice).exists() and shutil.which(self._soffice) is None:
            return None

        with tempfile.TemporaryDirectory(prefix="dap-preview-") as tmpdir:
            tmp_path = Path(tmpdir)
            profile_dir = tmp_path / "lo-profile"
            profile_dir.mkdir()
            src_file = tmp_path / f"input{ext}"
            src_file.write_bytes(raw_bytes)
            cmd = [
                self._soffice,
                f"-env:UserInstallation=file://{profile_dir}",
                "--headless",
                "--norestore",
                "--convert-to",
                "pdf",
                "--outdir",
                str(tmp_path),
                str(src_file),
            ]
            try:
                proc = subprocess.run(cmd, capture_output=True, timeout=self._timeout, check=False)
            except Exception:  # noqa: BLE001
                return None
            pdf_file = tmp_path / "input.pdf"
            if proc.returncode != 0 or not pdf_file.is_file():
                return None
            return pdf_file.read_bytes(), "application/pdf"
