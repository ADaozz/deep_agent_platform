"""Real multi-format document & OCR parser tests (zero mocks, real isolated subprocess)."""

from __future__ import annotations

import io
import os
import shutil

import pytest
from PIL import Image, ImageDraw, ImageFont
from pptx import Presentation
from pptx.util import Inches

from packages.platform_core.adapters import documents
from packages.platform_core.application.knowledge_service import KnowledgeService

_FONT_CANDIDATES = (
    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", 2),  # Noto Sans CJK SC
    ("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", 0),
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 0),
)


def _load_font(size: int = 34):
    for path, index in _FONT_CANDIDATES:
        if os.path.exists(path):
            return ImageFont.truetype(path, size, index=index)
    return ImageFont.load_default()


def _render_text_image(text: str, *, mode: str = "RGB", bg=(255, 255, 255), fg=(0, 0, 0), fmt: str = "PNG") -> bytes:
    img = Image.new(mode, (960, 180), color=bg)
    draw = ImageDraw.Draw(img)
    draw.text((28, 60), text, fill=fg, font=_load_font(36))
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


def _build_scanned_pdf_bytes(text: str) -> bytes:
    """Create a real 1-page image-only PDF with zero embedded text layer."""
    img = Image.new("RGB", (900, 260), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.text((40, 90), text, fill=(0, 0, 0), font=_load_font(42))
    buf = io.BytesIO()
    img.save(buf, format="PDF", resolution=200.0)
    return buf.getvalue()


def test_parse_html_strips_scripts_and_preserves_headings_and_tables():
    html = """<!doctype html>
    <html>
      <head>
        <title>Q4 研发预算报告</title>
        <style>.hidden { display: none; }</style>
        <script>const SECRET_SCRIPT = "DO_NOT_INDEX_999";</script>
      </head>
      <body>
        <h1>核心指标</h1>
        <p>本季度研发总投入为 2680 万元。</p>
        <table>
          <tr><th>部门</th><th>预算</th></tr>
          <tr><td>算法组</td><td>1200 万</td></tr>
        </table>
      </body>
    </html>
    """.encode()

    chunks = list(documents.parse_document("report.html", io.BytesIO(html)))
    joined = "\n".join(body for _, body in chunks)
    assert "Q4 研发预算报告" in joined
    assert "2680 万元" in joined
    assert "部门 算法组 | 预算 1200 万" in joined
    assert "DO_NOT_INDEX_999" not in joined


def test_parse_json_jsonl_yaml_toml_and_csv_gb18030():
    # JSON
    raw_json = b'{"project": "\xe6\x98\x9f\xe6\xb2\xb3", "budget": {"limit": 4800, "unit": "CNY"}}'
    json_chunks = list(documents.parse_document("config.json", io.BytesIO(raw_json)))
    assert any("4800" in body and "budget.limit" in body for _, body in json_chunks)

    # JSONL
    raw_jsonl = b'{"id": 1, "owner": "Alice"}\n{"id": 2, "owner": "Bob"}\n'
    jsonl_chunks = list(documents.parse_document("events.jsonl", io.BytesIO(raw_jsonl)))
    assert len(jsonl_chunks) == 2
    assert jsonl_chunks[0][0] == "第 1 条" and "Alice" in jsonl_chunks[0][1]
    assert jsonl_chunks[1][0] == "第 2 条" and "Bob" in jsonl_chunks[1][1]

    # YAML
    raw_yaml = b"service:\n  name: deep-agent\n  port: 28000\n"
    yaml_chunks = list(documents.parse_document("deploy.yaml", io.BytesIO(raw_yaml)))
    assert any("deep-agent" in body and "28000" in body for _, body in yaml_chunks)

    # TOML
    raw_toml = b'[database]\nhost = "db.internal"\nport = 5432\n'
    toml_chunks = list(documents.parse_document("settings.toml", io.BytesIO(raw_toml)))
    assert any("db.internal" in body and "5432" in body for _, body in toml_chunks)

    # GB18030 Chinese CSV
    raw_csv = "城市,住宿上限\n杭州,480\n上海,650\n".encode("gb18030")
    csv_chunks = list(documents.parse_document("travel.csv", io.BytesIO(raw_csv)))
    assert any("城市 杭州 | 住宿上限 480" in body for _, body in csv_chunks)

    # TSV
    raw_tsv = b"sku\tqty\nAX-90\t77\n"
    tsv_chunks = list(documents.parse_document("stock.tsv", io.BytesIO(raw_tsv)))
    assert any("sku AX-90 | qty 77" in body for _, body in tsv_chunks)


def test_parse_xml_svg_and_reject_xxe():
    raw_svg = (
        '<svg xmlns="http://www.w3.org/2000/svg">'
        "<title>架构总览图</title>"
        "<text>API Gateway -> Temporal Worker</text>"
        "</svg>"
    ).encode()
    svg_chunks = list(documents.parse_document("diagram.svg", io.BytesIO(raw_svg)))
    assert svg_chunks == [("SVG 文本", "架构总览图\nAPI Gateway -> Temporal Worker")]

    raw_xml = b'<invoice xmlns="urn:test"><id>INV-771</id><amount>9200</amount></invoice>'
    xml_chunks = list(documents.parse_document("invoice.xml", io.BytesIO(raw_xml)))
    assert any(loc == "invoice.id" and body == "INV-771" for loc, body in xml_chunks)
    assert any(loc == "invoice.amount" and body == "9200" for loc, body in xml_chunks)

    # XXE entity expansion must be rejected cleanly inside the bounded child
    xxe = b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><root>&xxe;</root>'
    with pytest.raises(ValueError):
        list(documents.parse_document("evil.xml", io.BytesIO(xxe)))


def test_parse_pptx_extracts_slide_tables_and_notes():
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    slide.shapes.title.text = "季度复盘"
    tbl = slide.shapes.add_table(2, 2, Inches(1), Inches(2), Inches(4), Inches(1.5)).table
    tbl.cell(0, 0).text = "模块"
    tbl.cell(0, 1).text = "状态"
    tbl.cell(1, 0).text = "知识库"
    tbl.cell(1, 1).text = "已上线"
    slide.notes_slide.notes_text_frame.text = "重点讲解 OCR 扩展能力"
    buf = io.BytesIO()
    prs.save(buf)
    buf.seek(0)

    chunks = list(documents.parse_document("deck.pptx", buf))
    assert any("季度复盘" in body for _, body in chunks)
    assert any("表 1" in loc and "知识库 | 已上线" in body for loc, body in chunks)
    assert any("备注" in loc and "OCR 扩展能力" in body for loc, body in chunks)


@pytest.mark.skipif(not shutil.which("tesseract"), reason="tesseract not installed")
def test_parse_raster_images_with_real_ocr_including_transparent_png_and_webp():
    # Standard PNG
    png_bytes = _render_text_image("Contract ID: DAP-2026-8842", fmt="PNG")
    png_chunks = list(documents.parse_document("scan.png", io.BytesIO(png_bytes)))
    assert png_chunks and png_chunks[0][0] == "图片 OCR"
    assert "DAP-2026-8842" in png_chunks[0][1]

    # Transparent RGBA PNG (black text on alpha=0 must be composited onto white, not turned black-on-black)
    rgba_bytes = _render_text_image(
        "ALPHA CHART 7391",
        mode="RGBA",
        bg=(255, 255, 255, 0),
        fg=(0, 0, 0, 255),
        fmt="PNG",
    )
    rgba_chunks = list(documents.parse_document("transparent_chart.png", io.BytesIO(rgba_bytes)))
    assert rgba_chunks and "7391" in rgba_chunks[0][1]

    # WebP & JPEG
    webp_bytes = _render_text_image("WEBP REPORT 5520", fmt="WEBP")
    webp_chunks = list(documents.parse_document("photo.webp", io.BytesIO(webp_bytes)))
    assert webp_chunks and "5520" in webp_chunks[0][1]

    jpg_bytes = _render_text_image("JPEG RECEIPT 9104", fmt="JPEG")
    jpg_chunks = list(documents.parse_document("receipt.jpg", io.BytesIO(jpg_bytes)))
    assert jpg_chunks and "9104" in jpg_chunks[0][1]

    # Chinese + English mixed OCR when chi_sim pack and CJK SC font are present
    if os.path.exists("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"):
        zh_bytes = _render_text_image("杭州出差住宿费上限 480 元 TRV-01", fmt="PNG")
        zh_chunks = list(documents.parse_document("policy_zh.png", io.BytesIO(zh_bytes)))
        assert zh_chunks and "480" in zh_chunks[0][1] and "杭州" in zh_chunks[0][1] and "住宿" in zh_chunks[0][1]

    # Multi-page TIFF OCR preserves per-page locations
    p1 = Image.new("RGB", (900, 180), (255, 255, 255))
    ImageDraw.Draw(p1).text((32, 60), "TIFF PAGE ONE 1111", fill=(0, 0, 0), font=_load_font(36))
    p2 = Image.new("RGB", (900, 180), (255, 255, 255))
    ImageDraw.Draw(p2).text((32, 60), "TIFF PAGE TWO 2222", fill=(0, 0, 0), font=_load_font(36))
    tbuf = io.BytesIO()
    p1.save(tbuf, format="TIFF", save_all=True, append_images=[p2])
    tiff_chunks = list(documents.parse_document("scan.tiff", io.BytesIO(tbuf.getvalue())))
    assert len(tiff_chunks) == 2
    assert tiff_chunks[0][0] == "第 1 页 · OCR" and "1111" in tiff_chunks[0][1]
    assert tiff_chunks[1][0] == "第 2 页 · OCR" and "2222" in tiff_chunks[1][1]


@pytest.mark.skipif(
    not (shutil.which("tesseract") and shutil.which("pdftoppm")),
    reason="tesseract/pdftoppm not installed",
)
def test_parse_scanned_image_only_pdf_uses_ocr_fallback():
    pdf_bytes = _build_scanned_pdf_bytes("SCANNED PDF CODE 6419")
    chunks = list(documents.parse_document("scanned_invoice.pdf", io.BytesIO(pdf_bytes)))
    assert chunks and chunks[0][0] == "第 1 页 · OCR"
    assert "6419" in chunks[0][1]


def test_unsupported_binary_extension_is_still_rejected():
    with pytest.raises(ValueError, match="Unsupported document"):
        list(documents.parse_document("malware.exe", io.BytesIO(b"MZ...")))


def test_knowledge_service_requeues_previously_unsupported_now_supported_files():
    class FakeIndex:
        def documents(self, _ctx, _space):
            return [
                {"file_id": "f_png", "filename": "chart.png", "state": "unsupported", "indexed": False},
                {"file_id": "f_exe", "filename": "tool.exe", "state": "unsupported", "indexed": False},
                {"file_id": "f_ok", "filename": "note.txt", "state": "indexed", "indexed": True},
            ]

    svc = KnowledgeService(FakeIndex(), None, documents.parse_document, documents.FORMATS)
    docs, requeue = svc.list_documents(None, "base")
    assert requeue == ["f_png"]
    by_id = {d["file_id"]: d for d in docs}
    assert by_id["f_png"]["state"] == "pending"
    assert by_id["f_exe"]["state"] == "unsupported"
    assert by_id["f_ok"]["state"] == "indexed"
