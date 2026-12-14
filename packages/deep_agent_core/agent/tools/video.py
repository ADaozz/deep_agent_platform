"""FFmpeg-backed video stream reader tool for Deep Agent Core.

Supports both:
- Local workspace video files (strictly bounded inside the authorized filesystem backend).
- Public web video streams (direct HTTP/HTTPS video or HLS URLs, plus HTML pages
  exposing ``og:video``, ``<video>``, ``<source>``, or JSON-LD ``contentUrl``),
  protected against SSRF, redirect bypass, and FFmpeg playlist local-file-read attacks.
"""

from __future__ import annotations

import base64
from dataclasses import asdict, dataclass
from html.parser import HTMLParser
import ipaddress
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import socket
import stat
import subprocess
import tempfile
import threading
from typing import Annotated, Any, Literal
from urllib.parse import urljoin, urlsplit

from deepagents.backends import FilesystemBackend
from deepagents.backends.protocol import BackendProtocol
import httpx
from langchain_core.messages import HumanMessage, ToolMessage
from langchain_core.messages.content import create_image_block, create_text_block
from langchain_core.tools import BaseTool, InjectedToolCallId, StructuredTool, ToolException
from langgraph.types import Command
from pydantic import Field

from agent.execution.filesystem import WorkspaceCompositeBackend
from agent.runtime.cancellation import get_cancel_context

READ_VIDEO_TOOL = "read_video"

# Defense-in-depth limits: ffmpeg seeks directly on the stream without loading
# the whole file into Python memory, while capping decode time & emitted payload.
MAX_VIDEO_FILE_BYTES = 2 * 1024 * 1024 * 1024  # 2 GiB
MAX_SAMPLED_FRAMES = 16
DEFAULT_SAMPLED_FRAMES = 6
MIN_FRAME_WIDTH = 160
MAX_FRAME_WIDTH = 1280
DEFAULT_FRAME_WIDTH = 768
MAX_WINDOW_SECONDS = 3600.0
MAX_EMITTED_IMAGE_BYTES = 4 * 1024 * 1024  # 4 MiB across all frames in one call
PROBE_TIMEOUT_SECONDS = 20.0
EXTRACT_TIMEOUT_SECONDS = 35.0
WEB_PREFLIGHT_TIMEOUT_SECONDS = 12.0
MAX_WEB_REDIRECTS = 5
MAX_WEB_HTML_BYTES = 512 * 1024
MAX_WEB_PLAYLIST_BYTES = 512 * 1024
USER_AGENT = "DeepAgent-VideoReader/1.0"
READ_FILE_MEDIA_RESULT_KEY = "read_file_media_result"

_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
_DURATION_RE = re.compile(r"Duration:\s*(\d{2}):(\d{2}):(\d{2}(?:\.\d+)?)")
_BITRATE_RE = re.compile(r"bitrate:\s*(\d+)\s*kb/s")
_INPUT_FORMAT_RE = re.compile(r"Input #0,\s*([^,\n]+(?:,[^,\n]+)*?),\s*from\b")
_VIDEO_STREAM_RE = re.compile(r"Stream #\d+:\d+[^:]*:\s*Video:\s*(.+)")
_AUDIO_STREAM_RE = re.compile(r"Stream #\d+:\d+[^:]*:\s*Audio:\s*(.+)")
_RESOLUTION_RE = re.compile(r"(?<!\d)(\d{2,5})x(\d{2,5})(?!\d)")
_FPS_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:fps|tbr)\b")
_SAMPLE_RATE_RE = re.compile(r"(\d+)\s*Hz\b")
_PTS_TIME_RE = re.compile(r"pts_time:\s*([0-9]+(?:\.[0-9]+)?)")
_M3U8_URI_ATTR_RE = re.compile(r'URI="([^"]+)"')

_VIDEO_URL_EXTS = frozenset({".mp4", ".webm", ".mov", ".mkv", ".m4v", ".avi", ".flv", ".ts", ".m3u8", ".mpd", ".ogv"})
_CHANNEL_MAP = {
    "mono": 1,
    "stereo": 2,
    "2.1": 3,
    "quad": 4,
    "5.0": 5,
    "5.1": 6,
    "7.1": 8,
}


@dataclass(frozen=True)
class VideoStreamInfo:
    """Normalized metadata probed from a video/audio container stream."""

    duration_seconds: float | None = None
    file_size_bytes: int | None = None
    container_format: str | None = None
    bit_rate_kbps: int | None = None
    video_codec: str | None = None
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    pixel_format: str | None = None
    audio_codec: str | None = None
    audio_sample_rate: int | None = None
    audio_channels: int | None = None
    has_video: bool = False
    has_audio: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SampledVideoFrame:
    """One JPEG frame decoded by ffmpeg along with its absolute timestamp."""

    index: int
    timestamp_seconds: float
    jpeg_bytes: bytes


@dataclass(frozen=True)
class _ResolvedVideoTarget:
    kind: Literal["local", "web"]
    ffmpeg_input: str
    display_source: str
    file_size_bytes: int | None = None
    page_title: str | None = None
    resolved_stream_url: str | None = None


class _ProcessCancelAdapter:
    __slots__ = ("_proc", "_lock")

    def __init__(self, proc: subprocess.Popen[bytes]) -> None:
        self._proc = proc
        self._lock = threading.Lock()

    def cancel_execution(self) -> None:
        with self._lock:
            if self._proc.poll() is not None:
                return
            try:
                self._proc.terminate()
            except OSError:
                return
            try:
                self._proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                try:
                    self._proc.kill()
                except OSError:
                    pass


class _HttpCancelAdapter:
    __slots__ = ("_client",)

    def __init__(self, client: httpx.Client) -> None:
        self._client = client

    def cancel_execution(self) -> None:
        try:
            self._client.close()
        except Exception:  # noqa: BLE001
            pass


class _VideoHtmlExtractor(HTMLParser):
    """Extract direct video stream candidates and page title from HTML."""

    def __init__(self) -> None:
        super().__init__()
        self.og_candidates: list[str] = []
        self.tag_candidates: list[tuple[int, str]] = []
        self.jsonld_chunks: list[str] = []
        self._in_title = False
        self._in_jsonld = False
        self._title_parts: list[str] = []
        self._jsonld_buf: list[str] = []

    @property
    def title(self) -> str | None:
        cleaned = " ".join("".join(self._title_parts).split()).strip()
        return cleaned[:200] if cleaned else None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        low = tag.lower()
        attr_map = {k.lower(): (v or "").strip() for k, v in attrs}
        if low == "title":
            self._in_title = True
            return
        if low == "script" and attr_map.get("type", "").lower().startswith("application/ld+json"):
            self._in_jsonld = True
            self._jsonld_buf = []
            return
        if low == "meta":
            prop = (attr_map.get("property") or attr_map.get("name") or "").lower()
            content = attr_map.get("content", "")
            if content and prop in {"og:video:secure_url", "og:video:url", "og:video", "twitter:player:stream"}:
                self.og_candidates.append(content)
            return
        if low in {"video", "source"}:
            src = attr_map.get("src") or attr_map.get("data-src") or ""
            mime = attr_map.get("type", "").lower()
            if src:
                priority = 0 if (mime.startswith("video/") or "mpegurl" in mime) else 1
                self.tag_candidates.append((priority, src))

    def handle_endtag(self, tag: str) -> None:
        low = tag.lower()
        if low == "title":
            self._in_title = False
        elif low == "script" and self._in_jsonld:
            self._in_jsonld = False
            self.jsonld_chunks.append("".join(self._jsonld_buf))
            self._jsonld_buf = []

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._title_parts.append(data)
        elif self._in_jsonld:
            self._jsonld_buf.append(data)

    def candidates(self) -> list[str]:
        ordered: list[str] = []
        # Prefer explicit <video>/<source> elements, then JSON-LD contentUrl, then og:video meta tags.
        for _prio, src in sorted(self.tag_candidates, key=lambda pair: pair[0]):
            if src not in ordered:
                ordered.append(src)
        for chunk in self.jsonld_chunks:
            try:
                parsed = json.loads(chunk)
            except ValueError:
                continue
            for item in (parsed if isinstance(parsed, list) else [parsed]):
                if not isinstance(item, dict):
                    continue
                for key in ("contentUrl", "contentURL"):
                    val = item.get(key)
                    if isinstance(val, str) and val.strip() and val.strip() not in ordered:
                        ordered.append(val.strip())
        for url in self.og_candidates:
            if url not in ordered:
                ordered.append(url)
        return ordered


def resolve_ffmpeg() -> str | None:
    """Resolve an executable ffmpeg binary: explicit env -> PATH -> bundled imageio-ffmpeg."""
    for env_key in ("DAP_FFMPEG_BIN", "FFMPEG_BIN"):
        configured = (os.environ.get(env_key) or "").strip()
        if configured:
            cand = Path(configured)
            if cand.is_file() and os.access(cand, os.X_OK):
                return str(cand)
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg  # noqa: PLC0415 - lazy import keeps startup lightweight

        bundled = imageio_ffmpeg.get_ffmpeg_exe()
        if bundled and Path(bundled).is_file() and os.access(bundled, os.X_OK):
            return str(bundled)
    except Exception:  # noqa: BLE001
        return None
    return None


def resolve_ffprobe() -> str | None:
    """Resolve an executable ffprobe binary if available (optional; ffmpeg fallback exists)."""
    for env_key in ("DAP_FFPROBE_BIN", "FFPROBE_BIN"):
        configured = (os.environ.get(env_key) or "").strip()
        if configured:
            cand = Path(configured)
            if cand.is_file() and os.access(cand, os.X_OK):
                return str(cand)
    found = shutil.which("ffprobe")
    if found:
        return found
    ffmpeg_bin = resolve_ffmpeg()
    if ffmpeg_bin:
        sibling = Path(ffmpeg_bin).with_name("ffprobe")
        if sibling.is_file() and os.access(sibling, os.X_OK):
            return str(sibling)
    return None


def _is_http_url(raw: str) -> bool:
    low = raw.strip().lower()
    return low.startswith("http://") or low.startswith("https://")


def _validate_public_http_url(url: str, *, allow_private_hosts: bool = False) -> str:
    """Validate an HTTP(S) URL and reject private, loopback, or link-local targets (SSRF guard)."""
    cleaned = (url or "").strip()
    if not cleaned or len(cleaned) > 8192:
        raise ToolException("Web video URL is empty or too long.")
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise ToolException("Web video URL contains invalid whitespace or control characters.")
    try:
        parsed = urlsplit(cleaned)
        port = parsed.port
    except ValueError:
        raise ToolException("Invalid web video URL syntax.") from None
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ToolException("Web video URL must use http:// or https:// with a valid host.")
    if parsed.username is not None or parsed.password is not None:
        raise ToolException("Web video URL must not embed credentials.")

    host = parsed.hostname.strip().lower().rstrip(".")
    if not allow_private_hosts and (
        host in {"localhost", "metadata.google.internal", "metadata"}
        or host.endswith((".local", ".internal", ".localhost"))
    ):
        raise ToolException("Blocked web video URL: private, loopback, or internal hostnames are not permitted.")

    target_port = port or (443 if parsed.scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, target_port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ToolException(f"Failed to resolve web video host '{host}': {exc}") from None
    if not infos:
        raise ToolException(f"Web video host '{host}' did not resolve to any IP address.")

    if not allow_private_hosts:
        for info in infos:
            ip_raw = info[4][0]
            try:
                ip_obj = ipaddress.ip_address(ip_raw.split("%", 1)[0])
            except ValueError:
                raise ToolException(f"Blocked web video URL: invalid resolved IP '{ip_raw}'.") from None
            if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
                ip_obj = ip_obj.ipv4_mapped
            if (
                not ip_obj.is_global
                or ip_obj.is_private
                or ip_obj.is_loopback
                or ip_obj.is_link_local
                or ip_obj.is_multicast
                or ip_obj.is_reserved
                or ip_obj.is_unspecified
            ):
                raise ToolException(
                    "Blocked web video URL: resolved IP is private, loopback, or non-public."
                )
    return cleaned


def _validate_hls_playlist_uris(
    playlist_text: str,
    base_url: str,
    *,
    allow_private_hosts: bool = False,
) -> None:
    """Validate every URI inside an HLS (.m3u8) playlist to prevent SSRF or local-file smuggling."""
    for raw_line in playlist_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#"):
            for match in _M3U8_URI_ATTR_RE.finditer(line):
                uri = match.group(1).strip()
                resolved = urljoin(base_url, uri)
                _validate_public_http_url(resolved, allow_private_hosts=allow_private_hosts)
            continue
        resolved = urljoin(base_url, line)
        _validate_public_http_url(resolved, allow_private_hosts=allow_private_hosts)


def _preflight_web_url(
    url: str,
    *,
    trust_env: bool,
    allow_private_hosts: bool,
    depth: int = 0,
) -> _ResolvedVideoTarget:
    """Follow SSRF-validated redirects, extract video stream URLs from HTML if needed, and verify HLS playlists."""
    current = _validate_public_http_url(url, allow_private_hosts=allow_private_hosts)
    cancel_ctx = get_cancel_context()
    if cancel_ctx is not None and cancel_ctx.cancelled:
        raise ToolException("read_video cancelled by user.")

    try:
        with httpx.Client(
            timeout=WEB_PREFLIGHT_TIMEOUT_SECONDS,
            follow_redirects=False,
            trust_env=trust_env,
        ) as client:
            adapter = _HttpCancelAdapter(client)
            if cancel_ctx is not None:
                cancel_ctx.register_process(adapter)
            try:
                for _hop in range(MAX_WEB_REDIRECTS + 1):
                    with client.stream(
                        "GET",
                        current,
                        headers={"User-Agent": USER_AGENT, "Range": "bytes=0-65535"},
                    ) as resp:
                        if resp.status_code in {301, 302, 303, 307, 308}:
                            location = (resp.headers.get("location") or "").strip()
                            if not location:
                                raise ToolException("Web video redirect missing Location header.")
                            current = _validate_public_http_url(
                                urljoin(current, location),
                                allow_private_hosts=allow_private_hosts,
                            )
                            continue

                        if resp.status_code >= 400 and resp.status_code != 416:
                            raise ToolException(f"Web video URL returned HTTP {resp.status_code}.")

                        content_type = (resp.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
                        path_ext = PurePosixPath(urlsplit(current).path).suffix.lower()

                        if content_type in {"text/html", "application/xhtml+xml"}:
                            if depth >= 1:
                                raise ToolException("Web video URL redirected to an HTML page instead of a video stream.")
                            chunks: list[bytes] = []
                            read_bytes = 0
                            for chunk in resp.iter_bytes():
                                read_bytes += len(chunk)
                                chunks.append(chunk)
                                if read_bytes >= MAX_WEB_HTML_BYTES:
                                    break
                            html_text = b"".join(chunks).decode("utf-8", errors="replace")
                            parser = _VideoHtmlExtractor()
                            parser.feed(html_text)
                            candidates = parser.candidates()
                            if not candidates:
                                raise ToolException(
                                    "No direct readable video stream URL found on webpage "
                                    "(the page may require JavaScript, login, or DRM)."
                                )
                            last_err: str | None = None
                            for cand in candidates[:5]:
                                cand_url = urljoin(current, cand)
                                try:
                                    resolved_target = _preflight_web_url(
                                        cand_url,
                                        trust_env=trust_env,
                                        allow_private_hosts=allow_private_hosts,
                                        depth=depth + 1,
                                    )
                                    return _ResolvedVideoTarget(
                                        kind="web",
                                        ffmpeg_input=resolved_target.ffmpeg_input,
                                        display_source=url,
                                        file_size_bytes=resolved_target.file_size_bytes,
                                        page_title=parser.title,
                                        resolved_stream_url=resolved_target.ffmpeg_input,
                                    )
                                except ToolException as exc:
                                    last_err = str(exc)
                            raise ToolException(
                                f"Found webpage video reference(s) but could not open stream: {last_err or 'unavailable'}"
                            )

                        is_hls = (
                            "mpegurl" in content_type
                            or path_ext == ".m3u8"
                        )
                        if is_hls:
                            chunks = []
                            read_bytes = 0
                            for chunk in resp.iter_bytes():
                                read_bytes += len(chunk)
                                chunks.append(chunk)
                                if read_bytes >= MAX_WEB_PLAYLIST_BYTES:
                                    break
                            playlist_text = b"".join(chunks).decode("utf-8", errors="replace")
                            _validate_hls_playlist_uris(
                                playlist_text,
                                current,
                                allow_private_hosts=allow_private_hosts,
                            )

                        content_length: int | None = None
                        cr = resp.headers.get("content-range") or ""
                        if "/" in cr:
                            tail = cr.rsplit("/", 1)[1].strip()
                            if tail.isdigit():
                                content_length = int(tail)
                        elif (cl := (resp.headers.get("content-length") or "").strip()).isdigit():
                            content_length = int(cl)

                        return _ResolvedVideoTarget(
                            kind="web",
                            ffmpeg_input=current,
                            display_source=url,
                            file_size_bytes=content_length,
                            resolved_stream_url=current,
                        )
                raise ToolException(f"Web video URL exceeded maximum redirect limit ({MAX_WEB_REDIRECTS}).")
            finally:
                if cancel_ctx is not None:
                    cancel_ctx.clear_process(adapter)
    except ToolException:
        raise
    except httpx.TimeoutException:
        raise ToolException(f"Web video preflight timed out after {WEB_PREFLIGHT_TIMEOUT_SECONDS:.0f}s.") from None
    except httpx.RequestError as exc:
        if cancel_ctx is not None and cancel_ctx.cancelled:
            raise ToolException("read_video cancelled by user.") from None
        raise ToolException(f"Failed to connect to web video URL ({type(exc).__name__}).") from None


def _wrap_bwrap_unshare_net(
    cmd: list[str],
    *,
    rw_dir: Path | None = None,
    ro_input: Path | None = None,
) -> list[str]:
    """Isolate local FFmpeg/ffprobe execution inside a zero-network Bubblewrap namespace when available."""
    bwrap = shutil.which("bwrap")
    if not bwrap:
        return cmd
    wrapped = [
        bwrap,
        "--die-with-parent",
        "--unshare-net",
        "--ro-bind",
        "/",
        "/",
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--tmpfs",
        "/tmp",
    ]
    if ro_input is not None:
        ro_resolved = str(ro_input.resolve())
        wrapped.extend(["--ro-bind", ro_resolved, ro_resolved])
    if rw_dir is not None:
        resolved = str(rw_dir.resolve())
        wrapped.extend(["--bind", resolved, resolved])
    wrapped.extend(["--", *cmd])
    return wrapped


def _run_subprocess(
    cmd: list[str],
    *,
    timeout: float,
    label: str,
    unshare_net: bool = False,
    rw_dir: Path | None = None,
    ro_input: Path | None = None,
) -> tuple[int, bytes, bytes]:
    cancel_ctx = get_cancel_context()
    if cancel_ctx is not None and cancel_ctx.cancelled:
        raise ToolException(f"{label} cancelled by user.")
    effective_cmd = _wrap_bwrap_unshare_net(cmd, rw_dir=rw_dir, ro_input=ro_input) if unshare_net else cmd
    try:
        proc = subprocess.Popen(
            effective_cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except OSError as exc:
        raise ToolException(f"{label} failed to start ffmpeg: {exc}") from None
    adapter = _ProcessCancelAdapter(proc)
    if cancel_ctx is not None:
        cancel_ctx.register_process(adapter)
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        adapter.cancel_execution()
        try:
            proc.communicate(timeout=2.0)
        except Exception:  # noqa: BLE001
            pass
        raise ToolException(f"{label} timed out after {timeout:.0f}s.") from None
    finally:
        if cancel_ctx is not None:
            cancel_ctx.clear_process(adapter)
    if cancel_ctx is not None and cancel_ctx.cancelled:
        raise ToolException(f"{label} cancelled by user.")
    return proc.returncode, stdout, stderr


def _ffmpeg_input_security_args(kind: Literal["local", "web"]) -> list[str]:
    if kind == "local":
        return ["-protocol_whitelist", "file"]
    # Strictly exclude `file` protocol for web inputs to block HLS local-file-read CVEs.
    return [
        "-protocol_whitelist",
        "http,https,tcp,tls,crypto",
        "-rw_timeout",
        "15000000",
        "-user_agent",
        USER_AGENT,
    ]


def _parse_rational(raw: Any) -> float | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    if "/" in text:
        num_s, den_s = text.split("/", 1)
        try:
            num, den = float(num_s), float(den_s)
            return round(num / den, 3) if den > 0 and num > 0 else None
        except ValueError:
            return None
    try:
        val = float(text)
        return round(val, 3) if val > 0 else None
    except ValueError:
        return None


def _probe_with_ffprobe(
    ffprobe_bin: str,
    target: _ResolvedVideoTarget,
) -> VideoStreamInfo | None:
    rc, stdout, _stderr = _run_subprocess(
        [
            ffprobe_bin,
            "-v",
            "error",
            *_ffmpeg_input_security_args(target.kind),
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            target.ffmpeg_input,
        ],
        timeout=PROBE_TIMEOUT_SECONDS,
        label="read_video probe",
        unshare_net=(target.kind == "local"),
        ro_input=Path(target.ffmpeg_input) if target.kind == "local" else None,
    )
    if rc != 0 or not stdout:
        return None
    try:
        data = json.loads(stdout.decode("utf-8", errors="replace"))
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    fmt = data.get("format") if isinstance(data.get("format"), dict) else {}
    streams = data.get("streams") if isinstance(data.get("streams"), list) else []

    duration: float | None = None
    try:
        if fmt.get("duration") is not None:
            dur = float(fmt["duration"])
            if dur >= 0:
                duration = round(dur, 3)
    except (TypeError, ValueError):
        duration = None

    bit_rate_kbps: int | None = None
    try:
        if fmt.get("bit_rate") is not None:
            bit_rate_kbps = max(0, int(int(fmt["bit_rate"]) / 1000))
    except (TypeError, ValueError):
        bit_rate_kbps = None

    v_stream = next((s for s in streams if isinstance(s, dict) and s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if isinstance(s, dict) and s.get("codec_type") == "audio"), None)

    width = int(v_stream["width"]) if v_stream and isinstance(v_stream.get("width"), int) else None
    height = int(v_stream["height"]) if v_stream and isinstance(v_stream.get("height"), int) else None
    fps = (
        _parse_rational(v_stream.get("avg_frame_rate")) or _parse_rational(v_stream.get("r_frame_rate"))
        if v_stream
        else None
    )
    if duration is None and v_stream and v_stream.get("duration") is not None:
        try:
            duration = round(float(v_stream["duration"]), 3)
        except (TypeError, ValueError):
            pass

    audio_sr: int | None = None
    if a_stream and a_stream.get("sample_rate") is not None:
        try:
            audio_sr = int(a_stream["sample_rate"])
        except (TypeError, ValueError):
            audio_sr = None
    audio_ch = int(a_stream["channels"]) if a_stream and isinstance(a_stream.get("channels"), int) else None

    file_size = target.file_size_bytes
    if file_size is None and fmt.get("size") is not None:
        try:
            file_size = int(fmt["size"])
        except (TypeError, ValueError):
            pass

    return VideoStreamInfo(
        duration_seconds=duration,
        file_size_bytes=file_size,
        container_format=str(fmt.get("format_name") or "").strip() or None,
        bit_rate_kbps=bit_rate_kbps,
        video_codec=str(v_stream.get("codec_name") or "").strip() or None if v_stream else None,
        width=width,
        height=height,
        fps=fps,
        pixel_format=str(v_stream.get("pix_fmt") or "").strip() or None if v_stream else None,
        audio_codec=str(a_stream.get("codec_name") or "").strip() or None if a_stream else None,
        audio_sample_rate=audio_sr,
        audio_channels=audio_ch,
        has_video=v_stream is not None,
        has_audio=a_stream is not None,
    )


def _parse_ffmpeg_probe_stderr(stderr_text: str, file_size: int | None) -> VideoStreamInfo:
    duration: float | None = None
    if m := _DURATION_RE.search(stderr_text):
        duration = round(int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)), 3)

    bit_rate_kbps: int | None = None
    if m := _BITRATE_RE.search(stderr_text):
        bit_rate_kbps = int(m.group(1))

    container_format: str | None = None
    if m := _INPUT_FORMAT_RE.search(stderr_text):
        container_format = m.group(1).strip()

    video_codec = pixel_format = None
    width = height = None
    fps: float | None = None
    has_video = False
    if vm := _VIDEO_STREAM_RE.search(stderr_text):
        has_video = True
        desc = vm.group(1)
        parts = [p.strip() for p in desc.split(",")]
        if parts:
            video_codec = parts[0].split(" ", 1)[0].strip() or None
        if len(parts) >= 2:
            pix = parts[1].split("(", 1)[0].strip()
            if pix and not _RESOLUTION_RE.fullmatch(pix):
                pixel_format = pix
        if rm := _RESOLUTION_RE.search(desc):
            width, height = int(rm.group(1)), int(rm.group(2))
        if fm := _FPS_RE.search(desc):
            try:
                val = float(fm.group(1))
                if val > 0:
                    fps = round(val, 3)
            except ValueError:
                pass

    audio_codec = None
    audio_sr: int | None = None
    audio_ch: int | None = None
    has_audio = False
    if am := _AUDIO_STREAM_RE.search(stderr_text):
        has_audio = True
        desc = am.group(1)
        parts = [p.strip() for p in desc.split(",")]
        if parts:
            audio_codec = parts[0].split(" ", 1)[0].strip() or None
        if sm := _SAMPLE_RATE_RE.search(desc):
            audio_sr = int(sm.group(1))
        for token in parts[1:]:
            low = token.lower().split("(", 1)[0].strip()
            if low in _CHANNEL_MAP:
                audio_ch = _CHANNEL_MAP[low]
                break
            if low.endswith(" channels"):
                try:
                    audio_ch = int(low.split(" ", 1)[0])
                    break
                except ValueError:
                    pass

    return VideoStreamInfo(
        duration_seconds=duration,
        file_size_bytes=file_size,
        container_format=container_format,
        bit_rate_kbps=bit_rate_kbps,
        video_codec=video_codec,
        width=width,
        height=height,
        fps=fps,
        pixel_format=pixel_format,
        audio_codec=audio_codec,
        audio_sample_rate=audio_sr,
        audio_channels=audio_ch,
        has_video=has_video,
        has_audio=has_audio,
    )


def _probe_target(target: _ResolvedVideoTarget, *, ffmpeg_bin: str | None = None) -> VideoStreamInfo:
    ffprobe_bin = resolve_ffprobe()
    if ffprobe_bin is not None:
        probed = _probe_with_ffprobe(ffprobe_bin, target)
        if probed is not None:
            return probed

    ff = ffmpeg_bin or resolve_ffmpeg()
    if ff is None:
        raise ToolException("ffmpeg is not available in this runtime.")
    _rc, _stdout, stderr = _run_subprocess(
        [
            ff,
            "-nostdin",
            "-hide_banner",
            *_ffmpeg_input_security_args(target.kind),
            "-i",
            target.ffmpeg_input,
        ],
        timeout=PROBE_TIMEOUT_SECONDS,
        label="read_video probe",
        unshare_net=(target.kind == "local"),
        ro_input=Path(target.ffmpeg_input) if target.kind == "local" else None,
    )
    stderr_text = stderr.decode("utf-8", errors="replace")
    info = _parse_ffmpeg_probe_stderr(stderr_text, target.file_size_bytes)
    if not info.has_video and not info.has_audio and info.container_format is None:
        detail = _last_error_line(stderr_text)
        raise ToolException(f"Failed to probe media stream: {detail or 'invalid or unsupported media format'}")
    return info


def probe_video_stream(host_path: Path, *, ffmpeg_bin: str | None = None) -> VideoStreamInfo:
    """Probe container, video, and audio stream metadata from a local media file."""
    target = _ResolvedVideoTarget(
        kind="local",
        ffmpeg_input=str(host_path),
        display_source=str(host_path),
        file_size_bytes=host_path.stat().st_size,
    )
    return _probe_target(target, ffmpeg_bin=ffmpeg_bin)


def _last_error_line(stderr_text: str) -> str:
    for line in reversed(stderr_text.splitlines()):
        cleaned = line.strip()
        if cleaned and not cleaned.startswith("At least one output file"):
            return cleaned[:200]
    return ""


def _format_timestamp(seconds: float) -> str:
    if seconds < 0:
        seconds = 0.0
    total_ms = round(seconds * 1000)
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}.{ms:03d}"


def _extract_target_frames(
    target: _ResolvedVideoTarget,
    *,
    info: VideoStreamInfo,
    start_seconds: float = 0.0,
    duration_seconds: float | None = None,
    max_frames: int = DEFAULT_SAMPLED_FRAMES,
    fps: float | None = None,
    max_width: int = DEFAULT_FRAME_WIDTH,
    ffmpeg_bin: str | None = None,
) -> tuple[list[SampledVideoFrame], bool]:
    ff = ffmpeg_bin or resolve_ffmpeg()
    if ff is None:
        raise ToolException("ffmpeg is not available in this runtime.")

    effective_start = max(0.0, float(start_seconds))
    remaining = (
        max(0.0, info.duration_seconds - effective_start)
        if info.duration_seconds is not None
        else None
    )
    if duration_seconds is not None:
        window = min(MAX_WINDOW_SECONDS, max(0.05, float(duration_seconds)))
        if remaining is not None and remaining > 0:
            window = min(window, remaining)
    elif remaining is not None and remaining > 0:
        window = min(MAX_WINDOW_SECONDS, remaining)
    else:
        window = 60.0

    scale_filter = f"scale='trunc(min({max_width},iw)/2)*2':-2"
    vf_parts: list[str] = []
    if fps is not None:
        clamped_fps = max(0.01, min(10.0, float(fps)))
        vf_parts.append(f"fps={clamped_fps:.6f}")
    elif window > 0 and max_frames > 1:
        auto_fps = max(0.01, min(10.0, max_frames / window))
        vf_parts.append(f"fps={auto_fps:.6f}")
    vf_parts.extend((scale_filter, "showinfo"))

    def _run_extract(vf_chain: str, frame_cap: int) -> tuple[list[SampledVideoFrame], bool, str]:
        with tempfile.TemporaryDirectory(prefix="dap_video_") as tmp_str:
            tmp_dir = Path(tmp_str)
            out_pattern = str(tmp_dir / "frame_%04d.jpg")
            cmd: list[str] = [
                ff,
                "-nostdin",
                "-hide_banner",
                "-loglevel",
                "info",
                *_ffmpeg_input_security_args(target.kind),
            ]
            if effective_start > 0:
                cmd.extend(("-ss", f"{effective_start:.3f}"))
            cmd.extend(("-i", target.ffmpeg_input, "-an", "-sn", "-dn"))
            if window > 0:
                cmd.extend(("-t", f"{window:.3f}"))
            cmd.extend(
                (
                    "-vf",
                    vf_chain,
                    "-frames:v",
                    str(frame_cap),
                    "-q:v",
                    "4",
                    out_pattern,
                )
            )
            rc, _stdout, stderr = _run_subprocess(
                cmd,
                timeout=EXTRACT_TIMEOUT_SECONDS,
                label="read_video decode",
                unshare_net=(target.kind == "local"),
                rw_dir=tmp_dir,
                ro_input=Path(target.ffmpeg_input) if target.kind == "local" else None,
            )
            stderr_text = stderr.decode("utf-8", errors="replace")
            if rc != 0:
                raise ToolException(
                    f"ffmpeg failed to decode video stream: {_last_error_line(stderr_text) or f'exit code {rc}'}"
                )
            pts_values = [float(m.group(1)) for m in _PTS_TIME_RE.finditer(stderr_text)]
            frame_files = sorted(tmp_dir.glob("frame_*.jpg"))
            frames: list[SampledVideoFrame] = []
            total_bytes = 0
            truncated = False
            for idx, frame_file in enumerate(frame_files):
                raw = frame_file.read_bytes()
                if total_bytes + len(raw) > MAX_EMITTED_IMAGE_BYTES and frames:
                    truncated = True
                    break
                total_bytes += len(raw)
                pts = pts_values[idx] if idx < len(pts_values) else (idx * (window / max(1, len(frame_files))))
                frames.append(
                    SampledVideoFrame(
                        index=idx + 1,
                        timestamp_seconds=round(effective_start + pts, 3),
                        jpeg_bytes=raw,
                    )
                )
            return frames, truncated, stderr_text

    frames, truncated, _stderr = _run_extract(",".join(vf_parts), max_frames)
    if not frames and info.has_video and (info.duration_seconds is None or effective_start <= info.duration_seconds):
        frames, truncated, _stderr = _run_extract(f"{scale_filter},showinfo", 1)
    return frames, truncated


def extract_video_stream_frames(
    host_path: Path,
    *,
    info: VideoStreamInfo,
    start_seconds: float = 0.0,
    duration_seconds: float | None = None,
    max_frames: int = DEFAULT_SAMPLED_FRAMES,
    fps: float | None = None,
    max_width: int = DEFAULT_FRAME_WIDTH,
    ffmpeg_bin: str | None = None,
) -> tuple[list[SampledVideoFrame], bool]:
    """Decode sampled JPEG frames directly from a local video file via ffmpeg."""
    target = _ResolvedVideoTarget(
        kind="local",
        ffmpeg_input=str(host_path),
        display_source=str(host_path),
        file_size_bytes=host_path.stat().st_size,
    )
    return _extract_target_frames(
        target,
        info=info,
        start_seconds=start_seconds,
        duration_seconds=duration_seconds,
        max_frames=max_frames,
        fps=fps,
        max_width=max_width,
        ffmpeg_bin=ffmpeg_bin,
    )


def _resolve_local_video_target(
    raw: str,
    *,
    backend: BackendProtocol | None,
    workspace_root: Path | None,
) -> _ResolvedVideoTarget:
    if _SCHEME_RE.match(raw):
        raise ToolException(
            "Unsupported video source scheme. Provide a local workspace path or an http:// / https:// URL."
        )

    display_path = raw
    host_path: Path
    root_boundary: Path | None = None

    if isinstance(backend, WorkspaceCompositeBackend):
        if raw.startswith("/"):
            virtual = raw
        else:
            virtual = f"{backend.workspace_root.rstrip('/')}/{raw.lstrip('/')}"
        if ".." in PurePosixPath(virtual).parts:
            raise ToolException("Permission denied: path traversal ('..') is not allowed.")
        if (prot := backend._protection_error(virtual, write=False)) is not None:
            raise ToolException(prot)
        try:
            leaf, stripped = backend._get_backend_and_key(virtual)
        except ValueError:
            raise ToolException("Permission denied: path escapes authorized workspace mounts.") from None
        resolve_fn = getattr(leaf, "_resolve_path", None)
        if resolve_fn is None:
            denied = getattr(leaf, "denied", None)
            raise ToolException(
                str(denied) if denied else "read_video requires a local workspace file."
            )
        try:
            host_path = Path(resolve_fn(stripped))
        except (ValueError, OSError, RuntimeError) as exc:
            raise ToolException(f"Permission denied or invalid path '{raw}': {exc}") from None
        leaf_cwd = getattr(leaf, "cwd", None)
        if isinstance(leaf_cwd, Path):
            root_boundary = leaf_cwd.resolve()
        display_path = virtual
    elif isinstance(backend, FilesystemBackend):
        if ".." in PurePosixPath(raw.replace("\\", "/")).parts:
            raise ToolException("Permission denied: path traversal ('..') is not allowed.")
        try:
            host_path = Path(backend._resolve_path(raw))
        except (ValueError, OSError, RuntimeError) as exc:
            raise ToolException(f"Permission denied or invalid path '{raw}': {exc}") from None
        root_boundary = backend.cwd.resolve()
    elif workspace_root is not None:
        base = workspace_root.resolve()
        root_boundary = base
        if ".." in PurePosixPath(raw.replace("\\", "/")).parts:
            raise ToolException("Permission denied: path traversal ('..') is not allowed.")
        candidate = Path(raw)
        if candidate.is_absolute():
            resolved_cand = candidate.resolve()
            if resolved_cand == base or resolved_cand.is_relative_to(base):
                host_path = resolved_cand
            else:
                host_path = (base / raw.lstrip("/")).resolve()
        else:
            host_path = (base / raw).resolve()
    else:
        raise ToolException("read_video has no configured local workspace.")

    try:
        resolved = host_path.resolve(strict=True)
    except FileNotFoundError:
        raise ToolException(f"Video file '{raw}' not found.") from None
    except OSError as exc:
        raise ToolException(f"Cannot access video file '{raw}': {exc}") from None

    if root_boundary is not None and not (resolved == root_boundary or resolved.is_relative_to(root_boundary)):
        raise ToolException("Permission denied: path escapes authorized workspace root.")

    st = resolved.stat()
    if not stat.S_ISREG(st.st_mode):
        raise ToolException(f"'{raw}' is not a regular file.")
    if st.st_size <= 0:
        raise ToolException(f"Video file '{raw}' is empty.")
    if st.st_size > MAX_VIDEO_FILE_BYTES:
        raise ToolException(
            f"Video file '{raw}' exceeds maximum supported size ({MAX_VIDEO_FILE_BYTES // (1024 * 1024)} MiB)."
        )
    return _ResolvedVideoTarget(
        kind="local",
        ffmpeg_input=str(resolved),
        display_source=display_path,
        file_size_bytes=st.st_size,
    )


def _resolve_video_target(
    source: str,
    *,
    backend: BackendProtocol | None,
    workspace_root: Path | None,
    trust_env: bool,
    allow_private_hosts: bool,
) -> _ResolvedVideoTarget:
    raw = (source or "").strip()
    if not raw:
        raise ToolException("source must not be empty.")
    if "\x00" in raw:
        raise ToolException("Invalid source: null byte is not allowed.")
    if _is_http_url(raw):
        return _preflight_web_url(
            raw,
            trust_env=trust_env,
            allow_private_hosts=allow_private_hosts,
        )
    return _resolve_local_video_target(raw, backend=backend, workspace_root=workspace_root)


def _format_metadata_summary(
    target: _ResolvedVideoTarget,
    info: VideoStreamInfo,
    frames: list[SampledVideoFrame],
) -> str:
    label = "Web video stream" if target.kind == "web" else "Video stream"
    parts = [f"{label}: {target.display_source}"]
    if target.page_title:
        parts.append(f"Page title: {target.page_title}")
    if target.resolved_stream_url and target.resolved_stream_url != target.display_source:
        parts.append(f"Resolved stream: {target.resolved_stream_url}")
    meta: list[str] = []
    if info.duration_seconds is not None:
        meta.append(f"duration={info.duration_seconds:.2f}s ({_format_timestamp(info.duration_seconds)})")
    if info.width and info.height:
        res = f"{info.width}x{info.height}"
        if info.fps:
            res += f"@{info.fps:g}fps"
        meta.append(res)
    if info.video_codec:
        meta.append(f"video={info.video_codec}")
    if info.has_audio:
        audio_desc = info.audio_codec or "audio"
        if info.audio_sample_rate:
            audio_desc += f"/{info.audio_sample_rate}Hz"
        if info.audio_channels:
            audio_desc += f"/{info.audio_channels}ch"
        meta.append(f"audio={audio_desc}")
    else:
        meta.append("audio=none")
    if info.bit_rate_kbps:
        meta.append(f"bitrate={info.bit_rate_kbps}kbps")
    if info.file_size_bytes is not None:
        meta.append(f"size={info.file_size_bytes}B")
    parts.append("Metadata: " + ", ".join(meta))
    if frames:
        ts_list = ", ".join(f"#{f.index}@{_format_timestamp(f.timestamp_seconds)}" for f in frames)
        parts.append(f"Sampled {len(frames)} frame(s): {ts_list}. Frames are attached in the following message.")
    elif not info.has_video:
        parts.append("No video stream detected in this media source (audio-only container).")
    return "\n".join(parts)


def build_read_video_tool(
    backend: BackendProtocol | None = None,
    *,
    workspace_root: Path | None = None,
    trust_env: bool = False,
    _allow_private_hosts: bool = False,
) -> BaseTool:
    """Create the ffmpeg-backed ``read_video`` tool supporting local workspace and web videos."""

    def read_video(
        source: Annotated[
            str,
            Field(
                min_length=1,
                max_length=8192,
                description=(
                    "Local workspace video file path (e.g. '/workspace/demo.mp4' or 'demo.mp4') "
                    "or a public web video / webpage URL (http:// or https://, including direct MP4/WebM/HLS streams or HTML pages with embedded video)."
                ),
            ),
        ],
        start_seconds: Annotated[
            float,
            Field(
                ge=0.0,
                description="Start offset in seconds into the video stream (default 0.0).",
            ),
        ] = 0.0,
        duration_seconds: Annotated[
            float | None,
            Field(
                gt=0.0,
                le=MAX_WINDOW_SECONDS,
                description="Optional window length in seconds to inspect from start_seconds. Omit to cover the remaining duration.",
            ),
        ] = None,
        max_frames: Annotated[
            int,
            Field(
                ge=1,
                le=MAX_SAMPLED_FRAMES,
                description=f"Maximum number of evenly sampled video frames to extract (1-{MAX_SAMPLED_FRAMES}, default {DEFAULT_SAMPLED_FRAMES}).",
            ),
        ] = DEFAULT_SAMPLED_FRAMES,
        fps: Annotated[
            float | None,
            Field(
                gt=0.0,
                le=10.0,
                description="Optional explicit frame sampling rate in frames per second (e.g. 1.0 for 1 frame/sec). Omit for automatic even sampling.",
            ),
        ] = None,
        max_width: Annotated[
            int,
            Field(
                ge=MIN_FRAME_WIDTH,
                le=MAX_FRAME_WIDTH,
                description=f"Maximum pixel width for decoded frames while preserving aspect ratio ({MIN_FRAME_WIDTH}-{MAX_FRAME_WIDTH}, default {DEFAULT_FRAME_WIDTH}).",
            ),
        ] = DEFAULT_FRAME_WIDTH,
        extract_frames: Annotated[
            bool,
            Field(
                description="When true (default), extract sampled video frames for visual inspection; set false to only probe stream metadata.",
            ),
        ] = True,
        tool_call_id: Annotated[str, InjectedToolCallId] = "",
    ) -> Command | ToolMessage:
        """Read a local workspace video file or public web video stream via ffmpeg.

        Probes container, video, and audio stream metadata (duration, resolution,
        fps, codecs, audio tracks) and optionally extracts evenly sampled JPEG
        frames across the requested time window for visual inspection.
        Supports local workspace video files as well as public HTTP/HTTPS direct
        video streams (MP4, WebM, MOV, HLS .m3u8) and webpages containing
        embedded video elements or OpenGraph video tags.
        For long videos, probe metadata or a coarse window first, then zoom into
        a narrower start_seconds/duration_seconds slice when needed.
        """
        target = _resolve_video_target(
            source,
            backend=backend,
            workspace_root=workspace_root,
            trust_env=trust_env,
            allow_private_hosts=_allow_private_hosts,
        )
        ffmpeg_bin = resolve_ffmpeg()
        if ffmpeg_bin is None:
            raise ToolException("ffmpeg binary is not available in this runtime.")

        info = _probe_target(target, ffmpeg_bin=ffmpeg_bin)
        frames: list[SampledVideoFrame] = []
        truncated = False
        if extract_frames and info.has_video:
            frames, truncated = _extract_target_frames(
                target,
                info=info,
                start_seconds=start_seconds,
                duration_seconds=duration_seconds,
                max_frames=max_frames,
                fps=fps,
                max_width=max_width,
                ffmpeg_bin=ffmpeg_bin,
            )

        summary = _format_metadata_summary(target, info, frames)
        if truncated:
            summary += "\nNote: Frame output reached the payload cap; narrow duration_seconds to inspect further."

        artifact: dict[str, Any] = {
            "source_kind": target.kind,
            "source": target.display_source,
            "resolved_stream_url": target.resolved_stream_url,
            "page_title": target.page_title,
            "metadata": info.to_dict(),
            "start_seconds": start_seconds,
            "duration_seconds": duration_seconds,
            "frame_count": len(frames),
            "frame_timestamps": [f.timestamp_seconds for f in frames],
            "truncated": truncated,
        }
        tool_msg = ToolMessage(
            content=summary,
            name=READ_VIDEO_TOOL,
            tool_call_id=tool_call_id or "read_video",
            status="success",
            artifact=artifact,
        )
        if not frames:
            return Command(update={"messages": [tool_msg]}) if tool_call_id else tool_msg

        blocks: list[dict[str, Any]] = [
            create_text_block(
                f"Sampled frames from {target.kind} video {target.display_source} "
                f"(start={_format_timestamp(start_seconds)}, frames={len(frames)}):"
            )
        ]
        for frame in frames:
            blocks.append(
                create_text_block(f"Frame {frame.index}/{len(frames)} at t={_format_timestamp(frame.timestamp_seconds)}")
            )
            b64 = base64.b64encode(frame.jpeg_bytes).decode("ascii")
            blocks.append(create_image_block(base64=b64, mime_type="image/jpeg"))

        media_msg = HumanMessage(
            content=blocks,
            additional_kwargs={
                READ_FILE_MEDIA_RESULT_KEY: True,
                "read_file_path": target.display_source,
                "read_file_tool_call_id": tool_call_id,
                "read_video_frame_count": len(frames),
                "read_video_source_kind": target.kind,
            },
        )
        return Command(update={"messages": [tool_msg, media_msg]})

    return StructuredTool.from_function(
        func=read_video,
        name=READ_VIDEO_TOOL,
        handle_tool_error=True,
        handle_validation_error=True,
    )
