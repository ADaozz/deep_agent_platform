"""Read untrusted documents in a bounded child without platform credentials."""

from __future__ import annotations

import csv
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tomllib
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
from io import BytesIO, TextIOWrapper
from pathlib import Path
from tempfile import TemporaryFile
from typing import Any
from zipfile import ZipFile

OFFICE_DOC_FORMATS = frozenset({".docx", ".pptx", ".pdf"})
TABULAR_FORMATS = frozenset({".xlsx", ".xlsm", ".csv", ".tsv"})
TEXT_FORMATS = frozenset({".md", ".markdown", ".txt", ".rst", ".log", ".ini", ".cfg", ".conf", ".sql"})
MARKUP_FORMATS = frozenset({".html", ".htm", ".xhtml", ".xml"})
STRUCTURED_DATA_FORMATS = frozenset({".json", ".jsonl", ".ndjson", ".yaml", ".yml", ".toml"})
IMAGE_FORMATS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif"})
VECTOR_IMAGE_FORMATS = frozenset({".svg"})

FORMATS = (
    OFFICE_DOC_FORMATS
    | TABULAR_FORMATS
    | TEXT_FORMATS
    | MARKUP_FORMATS
    | STRUCTURED_DATA_FORMATS
    | IMAGE_FORMATS
    | VECTOR_IMAGE_FORMATS
)

_SAFE_CHILD_ENV = {
    "PATH": "/usr/local/bin:/usr/bin:/bin",
    "OPENBLAS_NUM_THREADS": "1",
    "OMP_THREAD_LIMIT": "1",
    "HF_HUB_OFFLINE": "1",
    "HOME": "/nonexistent",
    "LC_ALL": "C.UTF-8",
}

_MAX_DOM_BYTES = 32 * 1024 * 1024
_MAX_IMAGE_BYTES = 20 * 1024 * 1024
_MAX_PDF_OCR_BYTES = 32 * 1024 * 1024
_MAX_PDF_OCR_PAGES = 20
_MAX_IMAGE_FRAMES = 10
_MAX_TABLE_ROWS = 10_000
_MAX_STRUCTURED_ITEMS = 10_000


def parse_document(filename: str, stream: Any) -> Iterator[tuple[str, str]]:
    suffix = Path(filename).suffix.lower()
    if suffix not in FORMATS:
        raise ValueError("Unsupported document")
    for loc, body in _parse_child(suffix, stream):
        yield str(loc), str(body)


def spreadsheet_preview(stream: Any) -> list[dict[str, Any]]:
    return list(_parse_child("spreadsheet", stream))


@contextmanager
def _file_stdin(stream: Any):
    try:
        stream.fileno()
    except (AttributeError, io.UnsupportedOperation):
        with TemporaryFile() as tmp:
            shutil.copyfileobj(stream, tmp)
            tmp.seek(0)
            yield tmp
    else:
        yield stream


def _parse_child(suffix: str, stream: Any):
    with (
        _file_stdin(stream) as stdin_file,
        subprocess.Popen(
            [sys.executable, "-I", __file__, suffix],
            stdin=stdin_file,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=_SAFE_CHILD_ENV,
        ) as child,
    ):
        try:
            assert child.stdout is not None
            for line in child.stdout:
                yield json.loads(line)
            if child.wait() != 0:
                raise ValueError("Document parsing failed")
        finally:
            if child.poll() is None:
                child.kill()


def _decode_bytes(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    try:
        from charset_normalizer import from_bytes

        best = from_bytes(data).best()
        if best is not None:
            return str(best)
    except (ImportError, ValueError, RuntimeError):
        return data.decode("utf-8", errors="replace")
    return data.decode("utf-8", errors="replace")


def _read_bounded_bytes(stream: Any, limit: int = _MAX_DOM_BYTES) -> bytes:
    data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Document exceeds safe parsing size limit")
    return data


@lru_cache(maxsize=1)
def _tesseract_bin() -> str | None:
    return shutil.which("tesseract", path=_SAFE_CHILD_ENV["PATH"])


@lru_cache(maxsize=1)
def _pdftoppm_bin() -> str | None:
    return shutil.which("pdftoppm", path=_SAFE_CHILD_ENV["PATH"])


@lru_cache(maxsize=1)
def _tesseract_langs() -> str:
    tess = _tesseract_bin()
    if not tess:
        return "eng"
    try:
        proc = subprocess.run(
            [tess, "--list-langs"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=_SAFE_CHILD_ENV,
            timeout=5,
            check=False,
        )
        langs = {
            line.strip()
            for line in proc.stdout.decode("utf-8", errors="ignore").splitlines()
            if line.strip() and not line.lower().startswith("list of available")
        }
        chosen = [lang for lang in ("chi_sim", "eng") if lang in langs]
        return "+".join(chosen) if chosen else "eng"
    except (OSError, subprocess.SubprocessError):
        return "eng"


def _clean_ocr_text(raw: str) -> str:
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in raw.replace("\x00", "").splitlines()]
    non_empty = [line for line in lines if line]
    return "\n".join(non_empty)


def _ocr_image_bytes(image_bytes: bytes, *, strict: bool = True) -> list[str]:
    """Run Tesseract (Leptonica handles PNG/RGBA/JPEG/WebP/BMP/GIF/multi-page TIFF natively)."""
    tess = _tesseract_bin()
    if not tess or not image_bytes:
        return []
    proc = subprocess.run(
        [tess, "stdin", "stdout", "-l", _tesseract_langs(), "--psm", "3"],
        input=image_bytes,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=_SAFE_CHILD_ENV,
        timeout=30,
        check=False,
    )
    if proc.returncode != 0:
        if strict:
            raise ValueError("Invalid or unreadable image")
        return []
    raw = proc.stdout.decode("utf-8", errors="replace")
    return [_clean_ocr_text(page) for page in raw.split("\x0c")]


def _parse_image(suffix: str, stream: Any) -> Iterator[tuple[str, str]]:
    if not _tesseract_bin():
        raise ValueError("OCR engine unavailable")
    raw = _read_bounded_bytes(stream, _MAX_IMAGE_BYTES)
    pages = [page for page in _ocr_image_bytes(raw) if page]
    if not pages:
        return
    if suffix in {".tif", ".tiff"} and len(pages) > 1:
        for idx, text in enumerate(pages[:_MAX_IMAGE_FRAMES], 1):
            yield f"第 {idx} 页 · OCR", text
    else:
        yield "图片 OCR", "\n".join(pages[:_MAX_IMAGE_FRAMES])


def _strip_xml_ns(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _parse_svg(stream: Any) -> Iterator[tuple[str, str]]:
    from defusedxml import ElementTree as DefusedET

    raw = _read_bounded_bytes(stream)
    root = DefusedET.fromstring(raw)
    texts: list[str] = []
    for elem in root.iter():
        tag = _strip_xml_ns(str(elem.tag)).lower()
        if tag in {"title", "desc", "text", "tspan"}:
            part = " ".join("".join(elem.itertext()).split())
            if part and (not texts or texts[-1] != part):
                texts.append(part)
    if texts:
        yield "SVG 文本", "\n".join(texts)


def _parse_html(stream: Any) -> Iterator[tuple[str, str]]:
    from bs4 import BeautifulSoup, Tag

    raw = _read_bounded_bytes(stream)
    html = _decode_bytes(raw)
    soup = BeautifulSoup(html, "lxml")

    title_tag = soup.find("title")
    title = " ".join(title_tag.get_text(" ", strip=True).split())[:120] if title_tag else ""

    for noise in soup.find_all(["script", "style", "noscript", "template", "iframe"]):
        noise.decompose()

    heading = title or "HTML"
    emitted = False
    para_idx = 0
    table_idx = 0
    block_tags = {"h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "blockquote", "pre", "dt", "dd", "figcaption"}
    container_tags = {"div", "section", "article", "main", "header", "footer", "aside"}

    if title:
        yield "标题", title
        emitted = True

    body = soup.body or soup
    for el in body.descendants:
        if not isinstance(el, Tag):
            continue
        name = el.name.lower()
        if name == "table":
            table_idx += 1
            headers: list[str] | None = None
            row_idx = 0
            for tr in el.find_all("tr", recursive=True):
                if tr.find_parent("table") is not el:
                    continue
                cells = [" ".join(c.get_text(" ", strip=True).split()) for c in tr.find_all(["th", "td"], recursive=False)]
                if not any(cells):
                    continue
                row_idx += 1
                if headers is None:
                    headers = cells
                    yield f"表 {table_idx} · 行 {row_idx}", " | ".join(c for c in cells if c)
                else:
                    parts = [
                        f"{headers[i]} {c}" if i < len(headers) and headers[i] else c
                        for i, c in enumerate(cells)
                        if c
                    ]
                    yield f"表 {table_idx} · 行 {row_idx}", " | ".join(parts)
                emitted = True
            continue
        if el.find_parent("table") is not None:
            continue
        if name in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            txt = " ".join(el.get_text(" ", strip=True).split())
            if txt:
                heading = txt[:120]
                para_idx += 1
                yield f"{heading} · 标题", txt
                emitted = True
            continue
        if name in block_tags:
            if el.find(list(block_tags | {"table"})) is not None:
                continue
            txt = el.get_text("\n" if name == "pre" else " ", strip=True)
            if name != "pre":
                txt = " ".join(txt.split())
            if txt:
                para_idx += 1
                yield f"{heading} · 段落 {para_idx}", txt
                emitted = True
            continue
        if name in container_tags:
            # Emit leaf text containers (common in generated dashboards / HTML forms) without double-counting nested blocks.
            if el.find(list(block_tags | container_tags | {"table"})) is not None:
                continue
            txt = " ".join(el.get_text(" ", strip=True).split())
            if txt:
                para_idx += 1
                yield f"{heading} · 区块 {para_idx}", txt
                emitted = True

    if not emitted:
        fallback = "\n".join(line.strip() for line in soup.get_text("\n").splitlines() if line.strip())
        if fallback:
            yield heading, fallback


def _parse_xml(stream: Any) -> Iterator[tuple[str, str]]:
    from defusedxml import ElementTree as DefusedET

    raw = _read_bounded_bytes(stream)
    root = DefusedET.fromstring(raw)
    count = 0

    def walk(node: Any, path: str) -> Iterator[tuple[str, str]]:
        nonlocal count
        if count >= _MAX_STRUCTURED_ITEMS:
            return
        attrs = " ".join(f"{k}={v}" for k, v in node.attrib.items() if v)
        direct = " ".join((node.text or "").split())
        if direct or (attrs and len(node) == 0):
            count += 1
            body = f"{direct} ({attrs})" if (direct and attrs) else (direct or attrs)
            yield path, body
        for child in node:
            child_tag = _strip_xml_ns(str(child.tag))
            yield from walk(child, f"{path}.{child_tag}")

    yield from walk(root, _strip_xml_ns(str(root.tag)))


def _format_structured(value: Any, prefix: str = "", depth: int = 0) -> list[str]:
    if value is None:
        return []
    if isinstance(value, bool):
        s = "true" if value else "false"
        return [f"{prefix}: {s}" if prefix else s]
    if isinstance(value, (int, float, str)):
        text = str(value).strip()
        if not text:
            return []
        return [f"{prefix}: {text}" if prefix else text]
    if depth >= 6:
        compact = json.dumps(value, ensure_ascii=False)
        return [f"{prefix}: {compact}" if prefix else compact]
    lines: list[str] = []
    if isinstance(value, dict):
        for k, v in value.items():
            sub = f"{prefix}.{k}" if prefix else str(k)
            lines.extend(_format_structured(v, sub, depth + 1))
    elif isinstance(value, list):
        if all(not isinstance(item, (dict, list)) for item in value):
            joined = ", ".join(str(item).strip() for item in value if item is not None and str(item).strip())
            if joined:
                lines.append(f"{prefix}: {joined}" if prefix else joined)
        else:
            for idx, item in enumerate(value[:500], 1):
                sub = f"{prefix}[{idx}]" if prefix else f"[{idx}]"
                lines.extend(_format_structured(item, sub, depth + 1))
    return lines


def _emit_structured_root(data: Any, *, key_prefix: str = "字段", item_prefix: str = "条目") -> Iterator[tuple[str, str]]:
    if isinstance(data, dict):
        # Keep small objects in a single cohesive chunk so sibling keys (e.g. subject + value) stay co-located for retrieval.
        all_lines = _format_structured(data)
        combined = "\n".join(all_lines)
        if combined and len(combined) <= 800:
            yield "内容", combined
            return
        scalar_lines: list[str] = []
        nested_items: list[tuple[str, list[str]]] = []
        for idx, (k, v) in enumerate(data.items(), 1):
            if idx > _MAX_STRUCTURED_ITEMS:
                break
            lines = _format_structured(v, str(k))
            if not lines:
                continue
            if isinstance(v, (dict, list)):
                nested_items.append((str(k), lines))
            else:
                scalar_lines.extend(lines)
        summary_context = " | ".join(scalar_lines[:6])[:160]
        if scalar_lines:
            yield f"{key_prefix} 概览", "\n".join(scalar_lines)
        for k, lines in nested_items:
            body = "\n".join(lines)
            if summary_context:
                body = f"{summary_context}\n{body}"
            yield f"{key_prefix} {k}", body
    elif isinstance(data, list):
        for idx, item in enumerate(data[:_MAX_STRUCTURED_ITEMS], 1):
            lines = _format_structured(item)
            if lines:
                yield f"{item_prefix} {idx}", "\n".join(lines)
    else:
        lines = _format_structured(data)
        if lines:
            yield "内容", "\n".join(lines)


def _parse_json(stream: Any) -> Iterator[tuple[str, str]]:
    text = _decode_bytes(_read_bounded_bytes(stream))
    data = json.loads(text)
    yield from _emit_structured_root(data)


def _parse_jsonl(stream: Any) -> Iterator[tuple[str, str]]:
    text = _decode_bytes(_read_bounded_bytes(stream))
    for n, raw_line in enumerate(text.splitlines(), 1):
        if n > _MAX_STRUCTURED_ITEMS:
            break
        line = raw_line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
            formatted = "\n".join(_format_structured(obj))
            if formatted:
                yield f"第 {n} 条", formatted
        except json.JSONDecodeError:
            yield f"第 {n} 行", line


def _parse_yaml(stream: Any) -> Iterator[tuple[str, str]]:
    import yaml

    text = _decode_bytes(_read_bounded_bytes(stream))
    try:
        docs = [d for d in yaml.safe_load_all(text) if d is not None]
    except yaml.YAMLError:
        for n, line in enumerate(text.splitlines(), 1):
            if line.strip():
                yield f"行 {n}", line
        return
    if len(docs) == 1:
        yield from _emit_structured_root(docs[0], key_prefix="配置", item_prefix="条目")
    else:
        for doc_idx, doc in enumerate(docs[:200], 1):
            yield from _emit_structured_root(
                doc,
                key_prefix=f"文档 {doc_idx} · 配置",
                item_prefix=f"文档 {doc_idx} · 条目",
            )


def _parse_toml(stream: Any) -> Iterator[tuple[str, str]]:
    text = _decode_bytes(_read_bounded_bytes(stream))
    data = tomllib.loads(text)
    yield from _emit_structured_root(data, key_prefix="配置", item_prefix="条目")


def _parse_delimited(stream: Any, *, delimiter: str | None) -> Iterator[tuple[str, str]]:
    text = _decode_bytes(_read_bounded_bytes(stream))
    sample = text[:4096]
    if delimiter is None:
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
            delimiter = dialect.delimiter
        except csv.Error:
            delimiter = ","
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    headers: list[str] | None = None
    row_num = 0
    for row in reader:
        cells = [c.replace("\x00", "").strip() for c in row]
        if not any(cells):
            continue
        row_num += 1
        if row_num > _MAX_TABLE_ROWS:
            break
        if headers is None:
            headers = cells
            yield f"第 {row_num} 行", " | ".join(c for c in cells if c)
        else:
            parts = [
                f"{headers[i]} {c}" if i < len(headers) and headers[i] else c
                for i, c in enumerate(cells)
                if c
            ]
            yield f"第 {row_num} 行", " | ".join(parts)


def _parse_markdown_lines(stream: Any) -> Iterator[tuple[str, str]]:
    heading = "Markdown"
    fence = ""
    for n, line in enumerate(TextIOWrapper(stream, encoding="utf-8-sig", errors="replace"), 1):
        stripped = line.lstrip()
        if stripped.startswith(("```", "~~~")):
            fence = "" if fence and stripped.startswith(fence) else (fence or stripped[:3])
        if not fence and stripped.startswith("#") and stripped.lstrip("#").startswith(" "):
            heading = stripped.lstrip("#").strip()[:120]
        yield f"{heading} · 行 {n}", line


def _parse_pdf(stream: Any, size: int) -> Iterator[tuple[str, str]]:
    from pypdf import PdfReader

    reader = PdfReader(stream)
    pdf_bytes: bytes | None = None
    ocr_pages = 0
    can_ocr = bool(_pdftoppm_bin() and _tesseract_bin() and size <= _MAX_PDF_OCR_BYTES)

    for n, page in enumerate(reader.pages, 1):
        extracted = (page.extract_text() or "").strip()
        if extracted:
            yield f"第 {n} 页", extracted
            continue
        if not can_ocr or ocr_pages >= _MAX_PDF_OCR_PAGES:
            continue
        if pdf_bytes is None:
            stream.seek(0)
            pdf_bytes = stream.read()
        pdftoppm = _pdftoppm_bin()
        assert pdftoppm is not None
        proc = subprocess.run(
            [pdftoppm, "-png", "-r", "200", "-f", str(n), "-l", str(n), "-singlefile"],
            input=pdf_bytes,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=_SAFE_CHILD_ENV,
            timeout=20,
            check=False,
        )
        ocr_pages += 1
        if proc.returncode == 0 and proc.stdout:
            ocr_pages_text = [p for p in _ocr_image_bytes(proc.stdout, strict=False) if p]
            if ocr_pages_text:
                yield f"第 {n} 页 · OCR", "\n".join(ocr_pages_text)


def _sheets(stream: Any):
    from openpyxl import load_workbook

    book = load_workbook(stream, read_only=True, data_only=True, keep_links=False)
    try:
        for sheet in book.worksheets[:20]:
            rows = sheet.iter_rows(
                max_row=min(sheet.max_row or 500, 500),
                max_col=min(sheet.max_column or 40, 40),
                values_only=True,
            )
            yield {"name": sheet.title, "rows": [["" if v is None else str(v) for v in row] for row in rows]}
    finally:
        book.close()


def _blocks(suffix: str, stream: Any) -> Iterator[tuple[str, str]]:
    size = os.fstat(stream.fileno()).st_size
    if suffix in {".docx", ".pptx", ".xlsx", ".xlsm", "spreadsheet"}:
        with ZipFile(stream) as archive:
            if sum(entry.file_size for entry in archive.infolist()) > min(
                2 * 1024**3, max(128 * 1024**2, size * 100)
            ):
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
    elif suffix in {".xlsx", ".xlsm"}:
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
            texts = [s.text for s in slide.shapes if s.has_text_frame and s.text.strip()]
            if texts:
                yield f"幻灯片 {n}", "\n".join(texts)
            tbl_idx = 0
            for shape in slide.shapes:
                if getattr(shape, "has_table", False):
                    tbl_idx += 1
                    for r_idx, row in enumerate(shape.table.rows, 1):
                        row_txt = " | ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
                        if row_txt:
                            yield f"幻灯片 {n} · 表 {tbl_idx} · 行 {r_idx}", row_txt
            if getattr(slide, "has_notes_slide", False) and slide.notes_slide and slide.notes_slide.notes_text_frame:
                note_txt = (slide.notes_slide.notes_text_frame.text or "").strip()
                if note_txt:
                    yield f"幻灯片 {n} · 备注", note_txt
    elif suffix == ".pdf":
        yield from _parse_pdf(stream, size)
    elif suffix in {".md", ".markdown"} and size > 1024 * 1024:
        yield from _parse_markdown_lines(stream)
    elif suffix in {".md", ".markdown"}:
        raw = stream.read()
        try:
            from docling.datamodel.base_models import DocumentStream, InputFormat
            from docling.document_converter import DocumentConverter

            doc = (
                DocumentConverter(allowed_formats=[InputFormat.MD])
                .convert(DocumentStream(name="document.md", stream=BytesIO(raw)))
                .document
            )
            heading = "Markdown"
            for n, (item, _) in enumerate(doc.iterate_items(), 1):
                if str(item.label) in {"title", "section_header"}:
                    heading = item.text[:120]
                elif getattr(item, "text", None):
                    yield f"{heading} · 块 {n}", item.text
        except (ImportError, ValueError, RuntimeError, OSError):
            yield from _parse_markdown_lines(BytesIO(raw))
    elif suffix in {".html", ".htm", ".xhtml"}:
        yield from _parse_html(stream)
    elif suffix == ".xml":
        yield from _parse_xml(stream)
    elif suffix == ".svg":
        yield from _parse_svg(stream)
    elif suffix in {".csv", ".tsv"}:
        yield from _parse_delimited(stream, delimiter="\t" if suffix == ".tsv" else None)
    elif suffix == ".json":
        yield from _parse_json(stream)
    elif suffix in {".jsonl", ".ndjson"}:
        yield from _parse_jsonl(stream)
    elif suffix in {".yaml", ".yml"}:
        yield from _parse_yaml(stream)
    elif suffix == ".toml":
        yield from _parse_toml(stream)
    elif suffix in IMAGE_FORMATS:
        yield from _parse_image(suffix, stream)
    else:
        for n, line in enumerate(TextIOWrapper(stream, encoding="utf-8-sig", errors="replace"), 1):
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
