"""Local metadata probing, sidecar parsing and cover generation."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QSize, Qt
from PySide6.QtGui import QColor, QImage, QImageReader, QImageWriter, QPainter

from .paths import find_tool


IMAGE_EXTS = {"gif", "webp"}
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _run_hidden(args: list[str], timeout: int = 30) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            creationflags=CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def _decode(data: bytes | None) -> str:
    if not data:
        return ""
    for enc in ("utf-8", "gb18030", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


@dataclass
class ProbeResult:
    duration_ms: int = 0
    width: int = 0
    height: int = 0
    vcodec: str = ""
    acodec: str = ""
    title: str = ""
    author: str = ""
    description: str = ""
    tags: str = ""
    is_animated: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


def clean_metadata_text(value: Any, limit: int = 4000) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        value = ", ".join(str(v) for v in value if v)
    text = str(value).replace("\x00", "").strip()
    text = re.sub(r"[\r\n]+", " ", text)
    text = re.sub(r"\s{2,}", " ", text)
    return text[:limit].strip()


def parse_filename(path: str) -> tuple[str, str]:
    """Extract ``title`` and optional ``author`` from a file name.

    The brief asks for the embedded title -> sidecar -> filename order and
    gives "标题 - 作者" as a filename convention.
    """
    stem = Path(path).stem
    title, author = stem.strip(), ""
    if " - " in stem:
        left, right = stem.split(" - ", 1)
        if left.strip() and right.strip():
            title, author = left.strip(), right.strip()
    title = title or stem or "未命名"
    return title, author


def codec_label(codec: str) -> str:
    c = (codec or "").strip().lower()
    mapping = {
        "h264": "H.264", "avc1": "H.264", "avc": "H.264",
        "hevc": "H.265", "h265": "H.265", "hev1": "H.265", "hvc1": "H.265",
        "mpeg4": "MPEG-4", "mpeg2video": "MPEG-2", "mpeg1video": "MPEG-1",
        "flv1": "FLV1", "vp6f": "VP6", "vp8": "VP8", "vp9": "VP9",
        "av1": "AV1", "wmv2": "WMV2", "wmv3": "WMV3", "vc1": "VC-1",
        "gif": "GIF", "webp": "WebP", "theora": "Theora", "mjpeg": "MJPEG",
        "prores": "ProRes", "dnxhd": "DNxHD",
        "aac": "AAC", "mp3": "MP3", "mp2": "MP2", "ac3": "AC3", "eac3": "EAC3",
        "flac": "FLAC", "opus": "Opus", "vorbis": "Vorbis", "wmav2": "WMA",
        "pcm_s16le": "PCM", "pcm_s24le": "PCM",
    }
    if c in mapping:
        return mapping[c]
    return codec.upper() if codec else ""


def format_label(ext: str) -> str:
    e = (ext or "").lower().lstrip(".")
    names = {"mkv": "MKV", "mp4": "MP4", "m4v": "M4V", "mov": "MOV", "avi": "AVI",
             "flv": "FLV", "wmv": "WMV", "asf": "ASF", "ts": "TS", "m2ts": "M2TS",
             "webm": "WebM", "gif": "GIF", "webp": "WebP"}
    return names.get(e, e.upper() if e else "文件")


def _qimage_animation_info(path: str) -> ProbeResult:
    result = ProbeResult(vcodec=Path(path).suffix.lstrip(".").lower())
    reader = QImageReader(path)
    reader.setDecideFormatFromContent(True)
    if not reader.canRead():
        return result
    size = reader.size()
    if size.isValid():
        result.width, result.height = size.width(), size.height()
    count = reader.imageCount()
    result.is_animated = count > 1
    result.extra["frame_count"] = count
    result.extra["loop_count"] = reader.loopCount()
    total_delay = 0
    if count > 0:
        # 12.5 fps is the normal GIF delay; 90 ms is a safer average when the
        # plugin reports zero for intermediate frames.
        limit = min(count, 1500)
        for index in range(limit):
            delay = reader.nextImageDelay()
            total_delay += max(20, int(delay) if delay else 80)
            if index < limit - 1 and not reader.jumpToNextImage():
                break
        # For very long animations, scale the measured prefix to full count.
        if limit < count and limit > 0:
            total_delay = int(total_delay * (count / limit))
    result.duration_ms = total_delay
    if not result.width or not result.height:
        image = reader.read()
        if not image.isNull():
            result.width, result.height = image.width(), image.height()
    return result


def _probe_with_ffprobe(path: str) -> ProbeResult | None:
    ffprobe = find_tool("ffprobe")
    if not ffprobe:
        return None
    proc = _run_hidden(
        [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path],
        timeout=30,
    )
    if proc is None or proc.returncode != 0 or not proc.stdout:
        return None
    try:
        data = json.loads(_decode(proc.stdout))
    except ValueError:
        return None
    result = ProbeResult()
    streams = data.get("streams") or []
    fmt = data.get("format") or {}
    video = next((s for s in streams if s.get("codec_type") == "video"
                  and not (s.get("disposition") or {}).get("attached_pic")), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if video:
        result.width = int(video.get("width") or 0)
        result.height = int(video.get("height") or 0)
        result.vcodec = str(video.get("codec_name") or "")
        # Rotation metadata: a 1920x1080 phone clip rotated 90 degrees should
        # be presented as portrait.
        try:
            rot = int(float((video.get("tags") or {}).get("rotate", 0)))
        except (TypeError, ValueError):
            rot = 0
        if abs(rot) % 180 == 90:
            result.width, result.height = result.height, result.width
    if audio:
        result.acodec = str(audio.get("codec_name") or "")
    tags: dict[str, Any] = {}
    # Format-level tags are richer, stream tags win when format is missing.
    for key, value in (fmt.get("tags") or {}).items():
        tags[str(key).lower()] = value
    if video:
        for key, value in (video.get("tags") or {}).items():
            tags.setdefault(str(key).lower(), value)
    if audio:
        for key, value in (audio.get("tags") or {}).items():
            tags.setdefault(str(key).lower(), value)
    result.title = clean_metadata_text(tags.get("title") or tags.get("name") or "")
    result.author = clean_metadata_text(
        tags.get("artist") or tags.get("author") or tags.get("album_artist")
        or tags.get("performer") or tags.get("composer") or ""
    )
    result.description = clean_metadata_text(
        tags.get("comment") or tags.get("description") or tags.get("synopsis")
        or tags.get("plot") or ""
    )
    result.tags = clean_metadata_text(
        tags.get("tags") or tags.get("genre") or tags.get("keywords") or "", limit=500
    )
    duration = 0.0
    for candidate in (fmt.get("duration"), (video or {}).get("duration"), (audio or {}).get("duration")):
        try:
            if candidate is not None and float(candidate) > 0:
                duration = float(candidate)
                break
        except (TypeError, ValueError):
            continue
    result.duration_ms = int(duration * 1000)
    result.extra["format_name"] = fmt.get("format_name") or ""
    return result


_FFMPEG_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_FFMPEG_VIDEO_RE = re.compile(r"Stream .*?Video:\s*([a-zA-Z0-9_]+).*?(\d{2,5})x(\d{2,5})")
_FFMPEG_AUDIO_RE = re.compile(r"Stream .*?Audio:\s*([a-zA-Z0-9_]+)")


def _probe_with_ffmpeg(path: str) -> ProbeResult:
    """Fallback for packaged builds that ship ffmpeg but not ffprobe."""
    ffmpeg = find_tool("ffmpeg")
    if not ffmpeg:
        return ProbeResult()
    proc = _run_hidden([ffmpeg, "-hide_banner", "-i", path], timeout=20)
    text = _decode(proc.stderr if proc else b"")
    result = ProbeResult()
    m = _FFMPEG_DURATION_RE.search(text)
    if m:
        h, mi, s = int(m.group(1)), int(m.group(2)), float(m.group(3))
        result.duration_ms = int((h * 3600 + mi * 60 + s) * 1000)
    m = _FFMPEG_VIDEO_RE.search(text)
    if m:
        result.vcodec = m.group(1)
        result.width, result.height = int(m.group(2)), int(m.group(3))
    m = _FFMPEG_AUDIO_RE.search(text)
    if m:
        result.acodec = m.group(1)
    tag_map = {"title": "title", "artist": "author", "author": "author", "comment": "description",
               "description": "description"}
    for line in text.splitlines():
        stripped = line.strip()
        if ":" not in stripped:
            continue
        key, value = stripped.split(":", 1)
        key_low = key.strip().lower()
        if key_low in tag_map:
            target = tag_map[key_low]
            if not getattr(result, target):
                setattr(result, target, clean_metadata_text(value))
    return result


def parse_sidecar(path: str) -> dict[str, str]:
    """Read ``<stem>.nfo`` or ``<stem>.json`` metadata next to the media file."""
    base = Path(path).with_suffix("")
    found: dict[str, str] = {}
    nfo = base.with_suffix(".nfo")
    if nfo.is_file():
        try:
            root = ET.parse(nfo).getroot()
        except (ET.ParseError, OSError):
            root = None
        if root is not None:
            def pick(*names: str) -> str:
                for name in names:
                    node = root.find(name)
                    if node is not None and node.text and node.text.strip():
                        return clean_metadata_text(node.text)
                return ""

            title = pick("title")
            author = pick("artist", "author", "credits", "director")
            desc = pick("plot", "outline", "synopsis", "description")
            tags = ",".join(
                clean_metadata_text(node.text)
                for node in root.findall("tag")
                if node.text and node.text.strip()
            ) or pick("genre", "tags")
            if title:
                found["title"] = title
            if author:
                found["author"] = author
            if desc:
                found["description"] = desc
            if tags:
                found["tags"] = tags
    js = base.with_suffix(".json")
    if js.is_file():
        try:
            data = json.loads(js.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            data = None
        if isinstance(data, dict):
            for key in ("title", "name"):
                if data.get(key):
                    found["title"] = clean_metadata_text(data[key])
                    break
            for key in ("author", "artist", "creator"):
                if data.get(key):
                    found["author"] = clean_metadata_text(data[key])
                    break
            for key in ("description", "plot", "comment", "synopsis"):
                if data.get(key):
                    found["description"] = clean_metadata_text(data[key])
                    break
            tags = data.get("tags")
            if tags:
                found["tags"] = clean_metadata_text(tags, limit=500)
    return found


def probe_media(path: str) -> ProbeResult:
    ext = Path(path).suffix.lower().lstrip(".")
    if ext in IMAGE_EXTS:
        result = _qimage_animation_info(path)
        if result.width and result.height:
            result.vcodec = "gif" if ext == "gif" else "webp"
            return result
    result = _probe_with_ffprobe(path)
    if result is None or (not result.duration_ms and not result.width):
        fallback = _probe_with_ffmpeg(path)
        if result is None:
            result = fallback
        else:
            if not result.duration_ms:
                result.duration_ms = fallback.duration_ms
            if not result.width:
                result.width, result.height = fallback.width, fallback.height
            result.vcodec = result.vcodec or fallback.vcodec
            result.acodec = result.acodec or fallback.acodec
            result.title = result.title or fallback.title
            result.author = result.author or fallback.author
            result.description = result.description or fallback.description
    return result


def collect_metadata(path: str) -> dict[str, Any]:
    """Merge embedded, sidecar and filename metadata in PRD priority order."""
    probe = probe_media(path)
    sidecar = parse_sidecar(path)
    fname_title, fname_author = parse_filename(path)
    title = probe.title or sidecar.get("title") or fname_title or Path(path).stem
    author = probe.author or sidecar.get("author") or fname_author or ""
    description = probe.description or sidecar.get("description") or ""
    tags_list: list[str] = []
    for raw in (probe.tags, sidecar.get("tags", "")):
        for part in str(raw or "").replace("，", ",").split(","):
            part = part.strip()
            if part and part not in tags_list:
                tags_list.append(part)
    stat = Path(path).stat()
    ext = Path(path).suffix.lower().lstrip(".")
    return {
        "path": os.path.normpath(os.path.abspath(path)),
        "dir": os.path.normpath(os.path.abspath(os.path.dirname(path))),
        "filename": os.path.basename(path),
        "ext": ext,
        "size": int(stat.st_size),
        "mtime": float(stat.st_mtime),
        "duration": int(probe.duration_ms),
        "width": int(probe.width),
        "height": int(probe.height),
        "vcodec": probe.vcodec,
        "acodec": probe.acodec,
        "title": clean_metadata_text(title, 250),
        "author": clean_metadata_text(author, 120) or "未知作者",
        "description": clean_metadata_text(description, 2000),
        "tags": ", ".join(tags_list)[:500],
        "is_animated": bool(probe.is_animated or ext in IMAGE_EXTS),
    }


# ------------------------------------------------------------------- covers
def _cover_crop(image: QImage, width: int = 480, height: int = 270) -> QImage:
    if image.isNull():
        return image
    scaled = image.scaled(width, height, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                          Qt.TransformationMode.SmoothTransformation)
    x = max(0, (scaled.width() - width) // 2)
    y = max(0, (scaled.height() - height) // 2)
    return scaled.copy(x, y, width, height)


def _write_cover(image: QImage, out_base: Path) -> str:
    """Persist as WebP when Qt can, otherwise JPEG.  Returns the file name."""
    if image.isNull():
        return ""
    formats = {bytes(f).decode("ascii", "ignore") for f in QImageWriter.supportedImageFormats()}
    if "webp" in formats:
        target = out_base.with_suffix(".webp")
        writer = QImageWriter(str(target), b"webp")
        writer.setQuality(82)
        if writer.write(image):
            return target.name
    target = out_base.with_suffix(".jpg")
    if image.save(str(target), "JPG", 85):
        return target.name
    return ""


def _video_cover_image(path: str, position_s: float) -> QImage:
    ffmpeg = find_tool("ffmpeg")
    if not ffmpeg:
        return QImage()
    temp = Path(os.environ.get("TEMP", ".")) / f"glassplayer_thumb_{os.getpid()}_{abs(hash(path)) % 100000}.jpg"
    args = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y"]
    if position_s > 0.01:
        args += ["-ss", f"{position_s:.3f}"]
    args += ["-i", path, "-frames:v", "1", "-an",
             "-vf", "scale=480:270:force_original_aspect_ratio=increase,crop=480:270",
             "-q:v", "4", str(temp)]
    proc = _run_hidden(args, timeout=35)
    image = QImage()
    if proc is not None and proc.returncode == 0 and temp.is_file():
        image = QImage(str(temp))
    try:
        temp.unlink(missing_ok=True)
    except OSError:
        pass
    return image


def _animated_cover_image(path: str, duration_ms: int) -> QImage:
    reader = QImageReader(path)
    reader.setDecideFormatFromContent(True)
    count = max(1, reader.imageCount())
    index = max(0, min(count - 1, int(count * 0.10)))
    if index > 0:
        reader.jumpToImage(index)
    image = reader.read()
    if image.isNull() and index > 0:
        reader = QImageReader(path)
        reader.setDecideFormatFromContent(True)
        image = reader.read()
    return image


def generate_thumbnail(path: str, out_base: Path, ext: str, duration_ms: int = 0) -> str:
    """Create a 480x270 cover at ~10% of the clip and return its file name."""
    out_base.parent.mkdir(parents=True, exist_ok=True)
    ext = ext.lower().lstrip(".")
    image = QImage()
    if ext in IMAGE_EXTS:
        image = _animated_cover_image(path, duration_ms)
    else:
        position = max(0.0, (duration_ms / 1000.0) * 0.10) if duration_ms > 0 else 0.0
        image = _video_cover_image(path, position)
        if image.isNull():
            image = _video_cover_image(path, 0.0)
    if image.isNull():
        return ""
    cover = _cover_crop(image)
    # Remove a previous cover of the other format so only one stays around.
    for suffix in (".webp", ".jpg"):
        other = out_base.with_suffix(suffix)
        if other.exists() and other.name != out_base.name:
            try:
                other.unlink()
            except OSError:
                pass
    return _write_cover(cover, out_base)


def placeholder_cover(width: int = 480, height: int = 270) -> QImage:
    """Deterministic fallback tile used when a file has no usable frame."""
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(QColor(24, 28, 38, 255))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.fillRect(0, 0, width, height, QColor(18, 22, 30, 255))
    # Soft diagonal shapes give the placeholder a little depth.
    for i, color in enumerate((
        QColor(70, 110, 220, 90), QColor(120, 80, 190, 70), QColor(30, 150, 140, 70)
    )):
        painter.setBrush(color)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(int(width * (0.2 + 0.3 * i)), int(height * (0.25 + 0.15 * (i % 2))),
                            int(width * 0.32), int(width * 0.32))
    painter.setPen(QColor(242, 245, 250, 200))
    font = painter.font()
    font.setPixelSize(30)
    font.setBold(True)
    painter.setFont(font)
    painter.drawText(image.rect().adjusted(0, -12, 0, -12), Qt.AlignmentFlag.AlignCenter, "GlassPlayer")
    painter.setPen(QColor(220, 228, 240, 140))
    font.setPixelSize(14)
    font.setBold(False)
    painter.setFont(font)
    painter.drawText(image.rect().adjusted(0, 30, 0, 30), Qt.AlignmentFlag.AlignCenter, "离线视频播放器")
    painter.end()
    return image

