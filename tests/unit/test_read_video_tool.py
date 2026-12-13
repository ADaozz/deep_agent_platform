"""Real FFmpeg unit & security tests for Core's ``read_video`` tool (local + web streams)."""

from __future__ import annotations

import base64
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Self

from agent.runtime.contracts import RunEvent
from agent.runtime.permissions import ask_interrupt_on, read_video_requires_approval
from agent.tools.catalog import COMMON_TOOLS, EXPLORATION_TOOLS, NATIVE_TOOL_NAMES, READ_VIDEO_TOOL
from agent.tools.video import (
    READ_FILE_MEDIA_RESULT_KEY,
    build_read_video_tool,
    resolve_ffmpeg,
)
from deepagents.backends import FilesystemBackend
from langchain_core.messages import HumanMessage, ToolMessage
from langgraph.types import Command

from packages.contracts.runtime import RuntimeScope
from packages.runtime_adapter.event_projector import (
    PresentationProjector,
    approval_risk_level,
    approval_summary,
)


def _generate_test_mp4(dest: Path, *, duration: float = 2.0) -> Path:
    ffmpeg_bin = resolve_ffmpeg()
    assert ffmpeg_bin is not None, "ffmpeg binary must be available via PATH or imageio-ffmpeg"
    subprocess.run(
        [
            ffmpeg_bin,
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"testsrc=duration={duration}:size=320x240:rate=10",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={duration}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(dest),
        ],
        check=True,
        capture_output=True,
    )
    return dest


def _invoke_tool(tool: Any, args: dict[str, Any], call_id: str = "tc_video_1") -> Any:
    return tool.invoke({"name": READ_VIDEO_TOOL, "args": args, "id": call_id, "type": "tool_call"})


class _VideoHttpServer:
    """Minimal real HTTP server supporting Range requests, HTML embeds, and HLS playlists."""

    def __init__(self, mp4_bytes: bytes) -> None:
        self.mp4_bytes = mp4_bytes
        parent = self

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                del format, args

            def do_GET(self) -> None:
                if self.path == "/demo.mp4":
                    data = parent.mp4_bytes
                    total = len(data)
                    rng = self.headers.get("Range")
                    if rng and rng.startswith("bytes="):
                        start_s, end_s = rng[len("bytes=") :].split("-", 1)
                        start = int(start_s) if start_s else 0
                        end = min(total - 1, int(end_s)) if end_s else total - 1
                        chunk = data[start : end + 1]
                        self.send_response(206)
                        self.send_header("Content-Type", "video/mp4")
                        self.send_header("Accept-Ranges", "bytes")
                        self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
                        self.send_header("Content-Length", str(len(chunk)))
                        self.end_headers()
                        self.wfile.write(chunk)
                        return
                    self.send_response(200)
                    self.send_header("Content-Type", "video/mp4")
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Length", str(total))
                    self.end_headers()
                    self.wfile.write(data)
                    return

                if self.path == "/watch-tag":
                    html = (
                        b"<!doctype html><html><head><title>Embedded Video Demo</title></head>"
                        b'<body><video controls><source src="/demo.mp4" type="video/mp4"></video></body></html>'
                    )
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(html)))
                    self.end_headers()
                    self.wfile.write(html)
                    return

                if self.path == "/watch-og":
                    html = (
                        b"<!doctype html><html><head><title>OG Video Page</title>"
                        b'<meta property="og:video:secure_url" content="/demo.mp4"></head>'
                        b"<body>Watch page</body></html>"
                    )
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(html)))
                    self.end_headers()
                    self.wfile.write(html)
                    return

                if self.path == "/evil.m3u8":
                    body = b"#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXTINF:2.0,\nfile:///etc/passwd\n#EXT-X-ENDLIST\n"
                    self.send_response(200)
                    self.send_header("Content-Type", "application/vnd.apple.mpegurl")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                self.send_response(404)
                self.end_headers()

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.base_url = f"http://127.0.0.1:{self._server.server_address[1]}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(self, *args: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=3.0)


def test_read_video_catalog_and_permission_rules() -> None:
    assert READ_VIDEO_TOOL in EXPLORATION_TOOLS
    assert READ_VIDEO_TOOL in COMMON_TOOLS
    assert READ_VIDEO_TOOL in NATIVE_TOOL_NAMES

    interrupt_rules = ask_interrupt_on()
    assert READ_VIDEO_TOOL in interrupt_rules
    when_fn = interrupt_rules[READ_VIDEO_TOOL]["when"]
    assert when_fn is read_video_requires_approval

    local_req = SimpleNamespace(tool_call={"name": READ_VIDEO_TOOL, "args": {"source": "/workspace/demo.mp4"}})
    web_req = SimpleNamespace(tool_call={"name": READ_VIDEO_TOOL, "args": {"source": "https://example.com/demo.mp4"}})
    assert read_video_requires_approval(local_req) is False
    assert read_video_requires_approval(web_req) is True


def test_read_video_local_probe_and_frame_extraction(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    mp4 = _generate_test_mp4(workspace / "sample.mp4", duration=2.0)
    assert mp4.stat().st_size > 0

    backend = FilesystemBackend(root_dir=workspace, virtual_mode=True)
    tool = build_read_video_tool(backend)

    # 1. Full probe + frame extraction
    res = _invoke_tool(tool, {"source": "/sample.mp4", "max_frames": 4, "max_width": 320})
    assert isinstance(res, Command)
    msgs = res.update["messages"]
    assert len(msgs) == 2
    tool_msg, media_msg = msgs
    assert isinstance(tool_msg, ToolMessage)
    assert tool_msg.status == "success"
    assert isinstance(media_msg, HumanMessage)
    assert media_msg.additional_kwargs.get(READ_FILE_MEDIA_RESULT_KEY) is True

    meta = tool_msg.artifact["metadata"]
    assert meta["has_video"] is True
    assert meta["has_audio"] is True
    assert meta["width"] == 320
    assert meta["height"] == 240
    assert meta["video_codec"] == "h264"
    assert meta["audio_codec"] == "aac"
    assert 1.8 <= meta["duration_seconds"] <= 2.3
    assert 1 <= tool_msg.artifact["frame_count"] <= 4

    image_blocks = [b for b in media_msg.content if isinstance(b, dict) and b.get("type") == "image"]
    assert len(image_blocks) == tool_msg.artifact["frame_count"]
    for block in image_blocks:
        assert block.get("mime_type") == "image/jpeg"
        raw_jpeg = base64.b64decode(block["base64"])
        assert raw_jpeg.startswith(b"\xff\xd8")
        assert raw_jpeg.endswith(b"\xff\xd9")

    # 2. Metadata-only mode (no frame decoding or media HumanMessage)
    meta_only = _invoke_tool(tool, {"source": "sample.mp4", "extract_frames": False}, call_id="tc_meta")
    assert isinstance(meta_only, Command)
    assert len(meta_only.update["messages"]) == 1
    assert meta_only.update["messages"][0].artifact["frame_count"] == 0

    # 3. Time-window slicing
    sliced = _invoke_tool(
        tool,
        {"source": "sample.mp4", "start_seconds": 0.8, "duration_seconds": 1.0, "max_frames": 3},
        call_id="tc_slice",
    )
    assert isinstance(sliced, Command)
    timestamps = sliced.update["messages"][0].artifact["frame_timestamps"]
    assert len(timestamps) >= 1
    assert all(0.75 <= t <= 2.1 for t in timestamps)


def test_read_video_local_workspace_containment_and_ssrf_guard(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    outside = _generate_test_mp4(tmp_path / "secret.mp4", duration=1.0)
    symlink_escape = workspace / "escape.mp4"
    symlink_escape.symlink_to(outside)

    backend = FilesystemBackend(root_dir=workspace, virtual_mode=True)
    tool = build_read_video_tool(backend)

    # Path traversal rejected
    res_trav = _invoke_tool(tool, {"source": "../secret.mp4"})
    assert isinstance(res_trav, ToolMessage)
    assert "Permission denied" in str(res_trav.content) or "traversal" in str(res_trav.content)

    # Symlink escaping workspace rejected
    res_sym = _invoke_tool(tool, {"source": "escape.mp4"})
    assert isinstance(res_sym, ToolMessage)
    assert "Permission denied" in str(res_sym.content) or "outside" in str(res_sym.content).lower()

    # Non-http schemes blocked (file://, concat:)
    res_scheme = _invoke_tool(tool, {"source": f"file://{outside}"})
    assert isinstance(res_scheme, ToolMessage)
    assert "Unsupported video source scheme" in str(res_scheme.content)

    # SSRF guard blocks loopback, localhost, and cloud metadata IPs by default
    for blocked_url in (
        "http://127.0.0.1:8000/demo.mp4",
        "http://localhost/demo.mp4",
        "http://169.254.169.254/latest/meta-data/",
    ):
        res_ssrf = _invoke_tool(tool, {"source": blocked_url})
        assert isinstance(res_ssrf, ToolMessage)
        assert "Blocked web video URL" in str(res_ssrf.content)


def test_read_video_web_direct_stream_and_html_embed_extraction(tmp_path: Path) -> None:
    mp4 = _generate_test_mp4(tmp_path / "web_sample.mp4", duration=2.0)
    mp4_bytes = mp4.read_bytes()

    with _VideoHttpServer(mp4_bytes) as srv:
        # Default tool (allow_private_hosts=False) MUST block loopback HTTP server
        strict_tool = build_read_video_tool(workspace_root=tmp_path)
        blocked = _invoke_tool(strict_tool, {"source": f"{srv.base_url}/demo.mp4"})
        assert isinstance(blocked, ToolMessage)
        assert "Blocked web video URL" in str(blocked.content)

        # Test-only loopback opt-in verifies real HTTP streaming + HTML extraction end-to-end
        web_tool = build_read_video_tool(workspace_root=tmp_path, _allow_private_hosts=True)

        # 1. Direct MP4 over HTTP
        direct = _invoke_tool(web_tool, {"source": f"{srv.base_url}/demo.mp4", "max_frames": 3}, call_id="tc_web_1")
        assert isinstance(direct, Command)
        tmsg, hmsg = direct.update["messages"]
        assert tmsg.artifact["source_kind"] == "web"
        assert tmsg.artifact["metadata"]["width"] == 320
        assert tmsg.artifact["frame_count"] >= 1
        assert any(isinstance(b, dict) and b.get("type") == "image" for b in hmsg.content)

        # 2. HTML page with <video><source src="/demo.mp4">
        html_tag = _invoke_tool(web_tool, {"source": f"{srv.base_url}/watch-tag", "max_frames": 2}, call_id="tc_web_2")
        assert isinstance(html_tag, Command)
        tmsg2 = html_tag.update["messages"][0]
        assert tmsg2.artifact["page_title"] == "Embedded Video Demo"
        assert tmsg2.artifact["resolved_stream_url"] == f"{srv.base_url}/demo.mp4"
        assert tmsg2.artifact["frame_count"] >= 1

        # 3. HTML page with <meta property="og:video:secure_url">
        html_og = _invoke_tool(web_tool, {"source": f"{srv.base_url}/watch-og", "extract_frames": False}, call_id="tc_web_3")
        assert isinstance(html_og, Command)
        tmsg3 = html_og.update["messages"][0]
        assert tmsg3.artifact["page_title"] == "OG Video Page"
        assert tmsg3.artifact["metadata"]["has_video"] is True

        # 4. Malicious HLS playlist referencing file:///etc/passwd is rejected BEFORE ffmpeg runs
        evil_hls = _invoke_tool(web_tool, {"source": f"{srv.base_url}/evil.m3u8"}, call_id="tc_web_hls")
        assert isinstance(evil_hls, ToolMessage)
        assert "http://" in str(evil_hls.content) or "https://" in str(evil_hls.content)


def test_read_video_event_projection_and_approval_summaries(tmp_path: Path) -> None:
    assert approval_summary({"name": "read_video", "args": {"source": "/workspace/clip.mp4"}}) == "读取视频文件"
    assert approval_summary({"name": "read_video", "args": {"source": "https://cdn.example.com/a.mp4"}}) == "读取网页视频流"
    assert approval_risk_level({"name": "read_video", "args": {"source": "/workspace/clip.mp4"}}) == "standard"

    scope = RuntimeScope(
        tenant_id="ten_v",
        principal_id="usr_v",
        workspace_id="ws_v",
        conversation_id="conv_v",
        branch_id="br_v",
        run_id="run_v",
        runtime_thread_id="thr_v",
        workspace_root=tmp_path,
    )
    proj = PresentationProjector(scope)
    e1 = proj.on_event(
        RunEvent(type="tool_started", tool_call_id="v1", name="read_video", arguments={"source": "/workspace/demo.mp4"})
    )
    e2 = proj.on_event(RunEvent(type="tool_completed", tool_call_id="v1", name="read_video", result="ok"))
    # Consecutive video read merges into 2-video summary.
    e3 = proj.on_event(
        RunEvent(
            type="tool_started",
            tool_call_id="v2",
            name="read_video",
            arguments={"source": "https://cdn.example.com/demo.mp4"},
        )
    )
    e4 = proj.on_event(RunEvent(type="tool_completed", tool_call_id="v2", name="read_video", result="ok"))

    assert e1 is not None and e1.payload["summary"] == "正在读取视频 demo.mp4"
    assert e2 is not None and e2.payload["summary"] == "已读取视频 demo.mp4"
    assert e3 is not None and e3.payload["summary"] == "正在读取 2 个视频"
    assert e4 is not None and e4.payload["summary"] == "已读取 2 个视频"

    # Standalone web video on a new turn shows web video summary.
    proj_web = PresentationProjector(scope)
    w1 = proj_web.on_event(
        RunEvent(
            type="tool_started",
            tool_call_id="v3",
            name="read_video",
            arguments={"source": "https://cdn.example.com/demo.mp4"},
        )
    )
    w2 = proj_web.on_event(RunEvent(type="tool_completed", tool_call_id="v3", name="read_video", result="ok"))
    assert w1 is not None and w1.payload["summary"] == "正在读取网页视频"
    assert w2 is not None and w2.payload["summary"] == "已读取网页视频"
