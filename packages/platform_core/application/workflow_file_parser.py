"""Deterministic, bounded document/table/template parser for workflow `file_parse` nodes.

Clean Architecture invariant: ZERO imports from SQLAlchemy, FastAPI, or external network clients.
Supports `.xlsx`, `.xlsm`, `.csv`, `.docx`, `.pptx`, `.pdf`, `.md`, `.txt`, `.json` with strict
size, ZIP-bomb, row/page, and output character bounds suitable for repeatable workflow pipelines.
"""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from zipfile import BadZipFile, ZipFile

SUPPORTED_FILE_PARSE_EXTENSIONS = frozenset(
    {".xlsx", ".xlsm", ".csv", ".docx", ".pptx", ".pdf", ".md", ".txt", ".json"}
)

MAX_PARSE_FILE_BYTES = 20 * 1024 * 1024  # 20 MB
_MAX_ZIP_ENTRIES = 2000
_MAX_ZIP_UNCOMPRESSED_BYTES = 100 * 1024 * 1024
_MAX_SHEETS = 20
_MAX_PAGES = 120
_MAX_SLIDES = 120
_MAX_COLS = 64


def _check_zip_safety(data: bytes) -> None:
    try:
        with ZipFile(io.BytesIO(data)) as zf:
            infos = zf.infolist()
            if len(infos) > _MAX_ZIP_ENTRIES:
                raise ValueError(f"Archive contains too many entries ({len(infos)} > {_MAX_ZIP_ENTRIES})")
            total_uncompressed = sum(info.file_size for info in infos)
            if total_uncompressed > _MAX_ZIP_UNCOMPRESSED_BYTES:
                raise ValueError(f"Expanded archive exceeds limit ({total_uncompressed} bytes)")
    except BadZipFile as exc:
        raise ValueError("Invalid or corrupted Office OpenXML archive") from exc


def _decode_text_bytes(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _clean_cell(val: Any) -> Any:
    if val is None:
        return None
    if isinstance(val, (int, float, bool)):
        return val
    s = str(val).replace("\x00", "").strip()
    return s if s != "" else None


def _table_to_markdown(headers: list[str], rows: list[dict[str, Any]], *, max_preview: int = 30) -> str:
    if not headers:
        return ""
    lines = [
        "| " + " | ".join(h.replace("|", "\\|") for h in headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows[:max_preview]:
        vals = [str(row.get(h, "") if row.get(h) is not None else "").replace("\n", " ").replace("|", "\\|")[:120] for h in headers]
        lines.append("| " + " | ".join(vals) + " |")
    if len(rows) > max_preview:
        lines.append(f"…（其余 {len(rows) - max_preview} 行已省略，完整数据见结构化字段 rows）")
    return "\n".join(lines)


def _detect_header_index(raw_rows: list[list[Any]], *, parse_mode: str) -> int:
    """Detect the most likely column-header row (skipping single-cell report title banners)."""
    if not raw_rows:
        return 0
    best_idx = 0
    best_score = -1
    scan_limit = min(len(raw_rows), 10 if parse_mode == "template" else 5)
    for idx in range(scan_limit):
        row = raw_rows[idx]
        non_empty = [c for c in row if c is not None]
        if not non_empty:
            continue
        str_cells = [c for c in non_empty if isinstance(c, str) and not c.replace(".", "", 1).replace("-", "", 1).isdigit()]
        # Single-cell row at the top is usually a merged report title banner rather than headers
        if len(non_empty) == 1 and idx + 1 < scan_limit:
            continue
        score = len(str_cells) * 3 + len(non_empty)
        if score > best_score:
            best_score = score
            best_idx = idx
        if len(str_cells) >= 2 and len(non_empty) >= 2:
            # First multi-column textual header row wins
            return idx
    return best_idx


def _parse_excel(data: bytes, *, parse_mode: str, max_rows: int, max_chars: int) -> tuple[str, dict[str, Any]]:
    _check_zip_safety(data)
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter

    need_merged = parse_mode in {"template", "auto"}
    wb = load_workbook(io.BytesIO(data), read_only=not need_merged, data_only=True, keep_links=False)
    try:
        sheets: list[dict[str, Any]] = []
        tables: list[dict[str, Any]] = []
        md_sections: list[str] = []
        total_rows = 0

        for ws in wb.worksheets[:_MAX_SHEETS]:
            raw_rows: list[list[Any]] = []
            max_col_seen = 0
            for r_idx, row_vals in enumerate(ws.iter_rows(values_only=True)):
                if r_idx >= max_rows + 15:
                    break
                cleaned = [_clean_cell(c) for c in row_vals[:_MAX_COLS]]
                if not any(c is not None for c in cleaned):
                    continue
                # Trim trailing Nones
                while cleaned and cleaned[-1] is None:
                    cleaned.pop()
                max_col_seen = max(max_col_seen, len(cleaned))
                raw_rows.append(cleaned)

            merged_ranges: list[str] = []
            if need_merged and hasattr(ws, "merged_cells"):
                merged_ranges = [str(rng) for rng in list(ws.merged_cells.ranges)[:60]]

            if not raw_rows:
                sheets.append(
                    {
                        "name": ws.title,
                        "headers": [],
                        "rows": [],
                        "row_count": 0,
                        "col_count": 0,
                        "merged_ranges": merged_ranges,
                        "title_rows": [],
                        "candidate_fields": [],
                    }
                )
                continue

            header_idx = _detect_header_index(raw_rows, parse_mode=parse_mode)
            title_rows = [
                " ".join(str(c) for c in r if c is not None)
                for r in raw_rows[:header_idx]
            ]
            header_raw = raw_rows[header_idx]
            col_count = max(max_col_seen, len(header_raw))
            headers: list[str] = []
            seen_h: dict[str, int] = {}
            for c_idx in range(col_count):
                base = str(header_raw[c_idx]) if c_idx < len(header_raw) and header_raw[c_idx] is not None else get_column_letter(c_idx + 1)
                count = seen_h.get(base, 0) + 1
                seen_h[base] = count
                headers.append(base if count == 1 else f"{base}_{count}")

            data_rows_raw = raw_rows[header_idx + 1 : header_idx + 1 + max_rows]
            dict_rows: list[dict[str, Any]] = []
            for r in data_rows_raw:
                entry = {headers[i]: (r[i] if i < len(r) else None) for i in range(len(headers))}
                dict_rows.append(entry)

            candidate_fields: list[dict[str, Any]] = []
            for c_idx, h_name in enumerate(headers):
                samples = [
                    r.get(h_name)
                    for r in dict_rows[:5]
                    if r.get(h_name) is not None
                ][:3]
                candidate_fields.append(
                    {
                        "col_index": c_idx,
                        "col_letter": get_column_letter(c_idx + 1),
                        "label": h_name,
                        "samples": samples,
                    }
                )

            total_rows += len(dict_rows)
            sheet_obj: dict[str, Any] = {
                "name": ws.title,
                "headers": headers,
                "rows": dict_rows,
                "row_count": len(dict_rows),
                "col_count": len(headers),
                "title_rows": title_rows,
                "merged_ranges": merged_ranges,
                "candidate_fields": candidate_fields,
            }
            if parse_mode == "template":
                sheet_obj["grid_preview"] = raw_rows[:30]
            sheets.append(sheet_obj)
            tables.append({"name": ws.title, "headers": headers, "rows": dict_rows, "row_count": len(dict_rows)})

            sec_lines = [f"### 工作表：{ws.title}（{len(dict_rows)} 行 × {len(headers)} 列）"]
            if title_rows:
                sec_lines.append("表头说明：" + " | ".join(title_rows))
            if merged_ranges and parse_mode == "template":
                sec_lines.append("合并单元格：" + ", ".join(merged_ranges[:12]))
            sec_lines.append(_table_to_markdown(headers, dict_rows))
            md_sections.append("\n".join(sec_lines))
    finally:
        wb.close()

    text = "\n\n".join(md_sections)[:max_chars]
    primary = sheets[0] if sheets else {"headers": [], "rows": []}
    return text, {
        "format": "xlsx",
        "sheets": sheets,
        "tables": tables,
        "headers": primary.get("headers", []),
        "rows": primary.get("rows", []),
        "sheet_count": len(sheets),
        "row_count": total_rows,
        "text": text,
        "char_count": len(text),
        "_metrics": {"file_count": 1, "row_count": total_rows, "sheet_count": len(sheets)},
    }


def _parse_csv(data: bytes, *, parse_mode: str, max_rows: int, max_chars: int) -> tuple[str, dict[str, Any]]:
    raw_text = _decode_text_bytes(data)
    reader = csv.reader(io.StringIO(raw_text))
    raw_rows: list[list[Any]] = []
    for idx, row in enumerate(reader):
        if idx >= max_rows + 10:
            break
        cleaned = [_clean_cell(c) for c in row[:_MAX_COLS]]
        if any(c is not None for c in cleaned):
            raw_rows.append(cleaned)
    if not raw_rows:
        return "", {
            "format": "csv",
            "sheets": [],
            "tables": [],
            "headers": [],
            "rows": [],
            "row_count": 0,
            "text": "",
            "char_count": 0,
            "_metrics": {"file_count": 1, "row_count": 0},
        }
    header_idx = _detect_header_index(raw_rows, parse_mode=parse_mode)
    header_raw = raw_rows[header_idx]
    headers = [str(c) if c is not None else f"col_{i + 1}" for i, c in enumerate(header_raw)]
    dict_rows = [
        {headers[i]: (r[i] if i < len(r) else None) for i in range(len(headers))}
        for r in raw_rows[header_idx + 1 : header_idx + 1 + max_rows]
    ]
    md = _table_to_markdown(headers, dict_rows)[:max_chars]
    table_obj = {"name": "csv", "headers": headers, "rows": dict_rows, "row_count": len(dict_rows)}
    return md, {
        "format": "csv",
        "sheets": [table_obj],
        "tables": [table_obj],
        "headers": headers,
        "rows": dict_rows,
        "row_count": len(dict_rows),
        "text": md,
        "char_count": len(md),
        "_metrics": {"file_count": 1, "row_count": len(dict_rows)},
    }


def _parse_docx(data: bytes, *, max_rows: int, max_chars: int) -> tuple[str, dict[str, Any]]:
    _check_zip_safety(data)
    from docx import Document

    doc = Document(io.BytesIO(data))
    paragraphs: list[str] = []
    headings: list[dict[str, Any]] = []
    md_parts: list[str] = []
    for p in doc.paragraphs:
        txt = (p.text or "").replace("\x00", "").strip()
        if not txt:
            continue
        style_name = str(getattr(p.style, "name", "") or "")
        paragraphs.append(txt)
        if style_name.lower().startswith("heading"):
            level = 2
            for ch in style_name:
                if ch.isdigit():
                    level = max(1, min(6, int(ch)))
                    break
            headings.append({"level": level, "text": txt})
            md_parts.append(f"{'#' * level} {txt}")
        else:
            md_parts.append(txt)

    tables: list[dict[str, Any]] = []
    total_rows = 0
    for t_idx, tbl in enumerate(doc.tables[:30], 1):
        raw_t: list[list[Any]] = []
        for row in tbl.rows[: max_rows + 5]:
            cells = [_clean_cell(c.text) for c in row.cells[:_MAX_COLS]]
            if any(c is not None for c in cells):
                raw_t.append(cells)
        if not raw_t:
            continue
        headers = [str(c) if c is not None else f"列{i + 1}" for i, c in enumerate(raw_t[0])]
        dict_rows = [
            {headers[i]: (r[i] if i < len(r) else None) for i in range(len(headers))}
            for r in raw_t[1 : 1 + max_rows]
        ]
        total_rows += len(dict_rows)
        tables.append({"name": f"表格 {t_idx}", "headers": headers, "rows": dict_rows, "row_count": len(dict_rows)})
        md_parts.append(f"\n### 表格 {t_idx}\n" + _table_to_markdown(headers, dict_rows))

    text = "\n\n".join(md_parts)[:max_chars]
    primary_tbl = tables[0] if tables else {"headers": [], "rows": []}
    return text, {
        "format": "docx",
        "paragraphs": paragraphs[:300],
        "headings": headings,
        "tables": tables,
        "headers": primary_tbl.get("headers", []),
        "rows": primary_tbl.get("rows", []),
        "row_count": total_rows,
        "text": text,
        "char_count": len(text),
        "_metrics": {"file_count": 1, "row_count": total_rows, "paragraph_count": len(paragraphs)},
    }


def _parse_pptx(data: bytes, *, max_chars: int) -> tuple[str, dict[str, Any]]:
    _check_zip_safety(data)
    from pptx import Presentation

    prs = Presentation(io.BytesIO(data))
    slides: list[dict[str, Any]] = []
    tables: list[dict[str, Any]] = []
    md_parts: list[str] = []

    for s_idx, slide in enumerate(list(prs.slides)[:_MAX_SLIDES], 1):
        title = ""
        texts: list[str] = []
        slide_tables: list[dict[str, Any]] = []
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False):
                t = (shape.text_frame.text or "").replace("\x00", "").strip()
                if not t:
                    continue
                if not title and slide.shapes.title == shape:
                    title = t
                else:
                    texts.append(t)
            if getattr(shape, "has_table", False):
                raw_t = [[_clean_cell(c.text) for c in r.cells] for r in shape.table.rows]
                raw_t = [r for r in raw_t if any(c is not None for c in r)]
                if raw_t:
                    headers = [str(c) if c is not None else f"列{i + 1}" for i, c in enumerate(raw_t[0])]
                    rows = [{headers[i]: (r[i] if i < len(r) else None) for i in range(len(headers))} for r in raw_t[1:]]
                    tbl_obj = {"name": f"幻灯片{s_idx}-表", "headers": headers, "rows": rows, "row_count": len(rows)}
                    slide_tables.append(tbl_obj)
                    tables.append(tbl_obj)
        notes = ""
        if getattr(slide, "has_notes_slide", False) and slide.notes_slide and slide.notes_slide.notes_text_frame:
            notes = (slide.notes_slide.notes_text_frame.text or "").strip()

        slides.append({"slide_num": s_idx, "title": title, "texts": texts, "tables": slide_tables, "notes": notes})
        sec = [f"### 幻灯片 {s_idx}" + (f"：{title}" if title else "")]
        if texts:
            sec.append("\n".join(texts))
        for tbl_obj in slide_tables:
            sec.append(_table_to_markdown(tbl_obj["headers"], tbl_obj["rows"]))
        if notes:
            sec.append(f"> 备注：{notes}")
        md_parts.append("\n".join(sec))

    text = "\n\n".join(md_parts)[:max_chars]
    return text, {
        "format": "pptx",
        "slides": slides,
        "slide_count": len(slides),
        "tables": tables,
        "text": text,
        "char_count": len(text),
        "_metrics": {"file_count": 1, "page_count": len(slides)},
    }


def _parse_pdf(data: bytes, *, max_chars: int) -> tuple[str, dict[str, Any]]:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    pages: list[dict[str, Any]] = []
    md_parts: list[str] = []
    for p_idx, page in enumerate(reader.pages[:_MAX_PAGES], 1):
        txt = (page.extract_text() or "").replace("\x00", "").strip()
        pages.append({"page_num": p_idx, "text": txt})
        if txt:
            md_parts.append(f"### 第 {p_idx} 页\n{txt}")

    text = "\n\n".join(md_parts)[:max_chars]
    return text, {
        "format": "pdf",
        "pages": pages,
        "page_count": len(pages),
        "text": text,
        "char_count": len(text),
        "_metrics": {"file_count": 1, "page_count": len(pages)},
    }


def _parse_text_like(suffix: str, data: bytes, *, max_chars: int) -> tuple[str, dict[str, Any]]:
    raw = _decode_text_bytes(data).replace("\x00", "").strip()
    text = raw[:max_chars]
    out: dict[str, Any] = {
        "format": suffix.lstrip("."),
        "text": text,
        "char_count": len(text),
        "_metrics": {"file_count": 1},
    }
    if suffix == ".json":
        try:
            out["parsed_json"] = json.loads(raw)
        except json.JSONDecodeError:
            pass
    elif suffix == ".md":
        headings = []
        for line in raw.splitlines():
            st = line.lstrip()
            if st.startswith("#") and " " in st:
                hashes, _, title = st.partition(" ")
                if set(hashes) == {"#"} and 1 <= len(hashes) <= 6:
                    headings.append({"level": len(hashes), "text": title.strip()})
        out["headings"] = headings
    return text, out


def parse_workflow_file_bytes(
    *,
    filename: str,
    data: bytes,
    parse_mode: str = "auto",
    max_rows: int = 200,
    max_chars: int = 30_000,
) -> tuple[str, dict[str, Any]]:
    """Parse a single untrusted document into deterministic text + structured JSON data."""
    if len(data) > MAX_PARSE_FILE_BYTES:
        raise ValueError(f"File '{filename}' exceeds 20MB parsing limit ({len(data)} bytes)")
    suffix = Path(filename or "").suffix.lower()
    if suffix not in SUPPORTED_FILE_PARSE_EXTENSIONS:
        raise ValueError(
            f"Unsupported file format '{suffix or 'unknown'}'. Supported: {', '.join(sorted(SUPPORTED_FILE_PARSE_EXTENSIONS))}"
        )
    mode = (parse_mode or "auto").strip().lower()
    if suffix in {".xlsx", ".xlsm"}:
        text, payload = _parse_excel(data, parse_mode=mode, max_rows=max_rows, max_chars=max_chars)
    elif suffix == ".csv":
        text, payload = _parse_csv(data, parse_mode=mode, max_rows=max_rows, max_chars=max_chars)
    elif suffix == ".docx":
        text, payload = _parse_docx(data, max_rows=max_rows, max_chars=max_chars)
    elif suffix == ".pptx":
        text, payload = _parse_pptx(data, max_chars=max_chars)
    elif suffix == ".pdf":
        text, payload = _parse_pdf(data, max_chars=max_chars)
    else:
        text, payload = _parse_text_like(suffix, data, max_chars=max_chars)

    payload["filename"] = filename
    payload["parse_mode"] = mode
    payload["size_bytes"] = len(data)
    return text, payload


def parse_workflow_files(
    files: Sequence[tuple[str, bytes]],
    *,
    parse_mode: str = "auto",
    max_rows: int = 200,
    max_chars: int = 30_000,
) -> tuple[str, dict[str, Any]]:
    """Parse one or multiple files and return unified structured output for workflow nodes."""
    if not files:
        raise ValueError("No files provided to file_parse node")
    if len(files) == 1:
        fname, raw = files[0]
        text, payload = parse_workflow_file_bytes(
            filename=fname,
            data=raw,
            parse_mode=parse_mode,
            max_rows=max_rows,
            max_chars=max_chars,
        )
        payload["file_count"] = 1
        payload["files"] = [
            {
                "filename": fname,
                "format": payload.get("format"),
                "size_bytes": len(raw),
                "char_count": payload.get("char_count", 0),
                "row_count": payload.get("row_count", 0),
            }
        ]
        return text, payload

    per_file_budget = max(4000, max_chars // len(files))
    texts: list[str] = []
    parsed_files: list[dict[str, Any]] = []
    all_tables: list[dict[str, Any]] = []
    all_sheets: list[dict[str, Any]] = []
    total_rows = 0
    total_pages = 0

    for fname, raw in files:
        t, p = parse_workflow_file_bytes(
            filename=fname,
            data=raw,
            parse_mode=parse_mode,
            max_rows=max_rows,
            max_chars=per_file_budget,
        )
        metrics = p.pop("_metrics", {})
        parsed_files.append(p)
        texts.append(f"## 文件：{fname}\n{t}")
        for tbl in p.get("tables") or []:
            all_tables.append({**tbl, "filename": fname})
        for sh in p.get("sheets") or []:
            all_sheets.append({**sh, "filename": fname})
        total_rows += int(metrics.get("row_count") or 0)
        total_pages += int(metrics.get("page_count") or 0)

    combined_text = "\n\n".join(texts)[:max_chars]
    primary_tbl = all_tables[0] if all_tables else {"headers": [], "rows": []}
    agg_metrics: dict[str, Any] = {"file_count": len(files)}
    if total_rows:
        agg_metrics["row_count"] = total_rows
    if total_pages:
        agg_metrics["page_count"] = total_pages
    return combined_text, {
        "filename": ", ".join(f for f, _ in files),
        "format": "multi",
        "parse_mode": parse_mode,
        "file_count": len(files),
        "files": parsed_files,
        "tables": all_tables,
        "sheets": all_sheets,
        "headers": primary_tbl.get("headers", []),
        "rows": primary_tbl.get("rows", []),
        "row_count": total_rows,
        "page_count": total_pages,
        "text": combined_text,
        "char_count": len(combined_text),
        "_metrics": agg_metrics,
    }


__all__ = [
    "MAX_PARSE_FILE_BYTES",
    "SUPPORTED_FILE_PARSE_EXTENSIONS",
    "parse_workflow_file_bytes",
    "parse_workflow_files",
]
