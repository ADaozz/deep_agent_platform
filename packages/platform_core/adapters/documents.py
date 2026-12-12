"""Read untrusted documents in a bounded child without platform credentials."""

import json
import subprocess
import sys
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

FORMATS = {".docx", ".xlsx", ".pptx", ".pdf", ".md", ".txt"}
MAX_BYTES = 8 * 1024 * 1024


def parse_document(filename: str, data: bytes) -> list[list[str]]:
    suffix = Path(filename).suffix.lower()
    if suffix not in FORMATS or len(data) > MAX_BYTES:
        raise ValueError("Unsupported document")
    result = subprocess.run(
        [sys.executable, "-I", __file__, suffix],
        input=data,
        capture_output=True,
        timeout=20,
        check=True,
        env={"OPENBLAS_NUM_THREADS": "1", "HF_HUB_OFFLINE": "1", "HOME": "/nonexistent"},
    )
    return json.loads(result.stdout)


def _blocks(suffix, data):
    stream = BytesIO(data)
    if suffix in {".docx", ".pptx", ".xlsx"}:
        with ZipFile(stream) as archive:
            if sum(entry.file_size for entry in archive.infolist()) > 32 * 1024 * 1024:
                raise ValueError("Expanded document too large")
        stream.seek(0)
    if suffix == ".docx":
        from docx import Document

        doc = Document(stream)
        for n, p in enumerate(doc.paragraphs, 1):
            yield f"段落 {n}", p.text
        for t, table in enumerate(doc.tables, 1):
            for n, row in enumerate(table.rows, 1):
                yield f"表 {t} · 行 {n}", " | ".join(cell.text for cell in row.cells)
    elif suffix == ".xlsx":
        from openpyxl import load_workbook
        from openpyxl.utils import get_column_letter

        book = load_workbook(stream, read_only=True, data_only=True, keep_links=False)
        for sheet in book:
            headers = None
            for n, row in enumerate(sheet.values, 1):
                if not any(x is not None for x in row):
                    continue
                if headers is None:
                    headers = row
                    body = " | ".join(str(x) for x in row if x is not None)
                else:
                    body = " | ".join(
                        f"{headers[i] or get_column_letter(i + 1)} {x}" for i, x in enumerate(row) if x is not None
                    )
                yield f"{sheet.title}!A{n}:{get_column_letter(len(row))}{n}", body
    elif suffix == ".pptx":
        from pptx import Presentation

        for n, slide in enumerate(Presentation(stream).slides, 1):
            yield f"幻灯片 {n}", "\n".join(s.text for s in slide.shapes if s.has_text_frame)
    elif suffix == ".pdf":
        from pypdf import PdfReader

        for n, page in enumerate(PdfReader(stream).pages, 1):
            yield f"第 {n} 页", page.extract_text() or ""
    elif suffix == ".md":
        from docling.datamodel.base_models import DocumentStream, InputFormat
        from docling.document_converter import DocumentConverter

        doc = (
            DocumentConverter(allowed_formats=[InputFormat.MD])
            .convert(DocumentStream(name="document.md", stream=stream))
            .document
        )
        heading = "Markdown"
        for n, (item, _) in enumerate(doc.iterate_items(), 1):
            if str(item.label) in {"title", "section_header"}:
                heading = item.text[:120]
            elif getattr(item, "text", None):
                yield f"{heading} · 块 {n}", item.text
    else:
        for n, line in enumerate(data.decode("utf-8-sig").splitlines(), 1):
            yield f"行 {n}", line


if __name__ == "__main__":
    import resource

    resource.setrlimit(resource.RLIMIT_AS, (1536 * 1024**2,) * 2)
    resource.setrlimit(resource.RLIMIT_CPU, (12, 12))
    chunks = []
    for location, body in _blocks(sys.argv[1], sys.stdin.buffer.read()):
        clean = body.replace("\x00", "").strip()
        for start in range(0, len(clean), 720):
            chunks.append((location.replace("\x00", ""), clean[start : start + 800]))
            if len(chunks) > 2000:
                raise ValueError("Too many chunks")
    print(json.dumps(chunks, ensure_ascii=False))
