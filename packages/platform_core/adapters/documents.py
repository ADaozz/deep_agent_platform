"""Read untrusted documents in a bounded child without platform credentials."""

import json
import os
import signal
import subprocess
import sys
from io import BytesIO, TextIOWrapper
from pathlib import Path
from zipfile import ZipFile

FORMATS = {".docx", ".xlsx", ".pptx", ".pdf", ".md", ".txt"}


def parse_document(filename, stream):
    suffix = Path(filename).suffix.lower()
    if suffix not in FORMATS:
        raise ValueError("Unsupported document")
    yield from _parse_child(suffix, stream)


def spreadsheet_preview(stream):
    return list(_parse_child("spreadsheet", stream))


def _parse_child(suffix, stream):
    with subprocess.Popen(
        [sys.executable, "-I", __file__, suffix],
        stdin=stream,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env={"OPENBLAS_NUM_THREADS": "1", "HF_HUB_OFFLINE": "1", "HOME": "/nonexistent"},
    ) as child:
        try:
            for line in child.stdout:
                yield json.loads(line)
            if child.wait() != 0:
                raise ValueError("Document parsing failed")
        finally:
            if child.poll() is None:
                child.kill()


def _sheets(stream):
    from openpyxl import load_workbook

    book = load_workbook(stream, read_only=True, data_only=True, keep_links=False)
    try:
        for sheet in book.worksheets[:20]:
            rows = sheet.iter_rows(max_row=min(sheet.max_row or 500, 500),
                                   max_col=min(sheet.max_column or 40, 40), values_only=True)
            yield {"name": sheet.title, "rows": [["" if v is None else str(v) for v in row] for row in rows]}
    finally:
        book.close()


def _blocks(suffix, stream):
    size = os.fstat(stream.fileno()).st_size
    if suffix in {".docx", ".pptx", ".xlsx", "spreadsheet"}:
        with ZipFile(stream) as archive:
            if sum(entry.file_size for entry in archive.infolist()) > min(2 * 1024**3, max(128 * 1024**2, size * 100)):
                raise ValueError("Expanded document too large")
        stream.seek(0)
    if suffix == "spreadsheet":
        total = 0
        for sheet in _sheets(stream):
            data = json.dumps(sheet, ensure_ascii=False)
            total += len(data.encode())
            if total > 32 * 1024**2:
                raise ValueError("Spreadsheet preview exceeds the limit")
            print(data)
        return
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
    elif suffix == ".md" and size > 1024 * 1024:
        # Large text archives are line-addressable without constructing a full Docling tree.
        heading = "Markdown"
        fence = ""
        for n, line in enumerate(TextIOWrapper(stream, encoding="utf-8-sig"), 1):
            stripped = line.lstrip()
            if stripped.startswith(("```", "~~~")):
                fence = "" if fence and stripped.startswith(fence) else (fence or stripped[:3])
            if not fence and stripped.startswith("#") and stripped.lstrip("#").startswith(" "):
                heading = stripped.lstrip("#").strip()[:120]
            yield f"{heading} · 行 {n}", line
    elif suffix == ".md":
        from docling.datamodel.base_models import DocumentStream, InputFormat
        from docling.document_converter import DocumentConverter

        doc = (
            DocumentConverter(allowed_formats=[InputFormat.MD])
            .convert(DocumentStream(name="document.md", stream=BytesIO(stream.read())))
            .document
        )
        heading = "Markdown"
        for n, (item, _) in enumerate(doc.iterate_items(), 1):
            if str(item.label) in {"title", "section_header"}:
                heading = item.text[:120]
            elif getattr(item, "text", None):
                yield f"{heading} · 块 {n}", item.text
    else:
        for n, line in enumerate(TextIOWrapper(stream, encoding="utf-8-sig"), 1):
            yield f"行 {n}", line


if __name__ == "__main__":
    import resource

    resource.setrlimit(resource.RLIMIT_AS, (1536 * 1024**2,) * 2)
    resource.setrlimit(resource.RLIMIT_CPU, (180, 180))
    signal.alarm(600)
    for location, body in _blocks(sys.argv[1], sys.stdin.buffer):
        clean = body.replace("\x00", "").strip()
        start = 0
        while start < len(clean):
            print(json.dumps((location.replace("\x00", ""), clean[start : start + 800]), ensure_ascii=False))
            if start + 800 >= len(clean):
                break
            start += 720
