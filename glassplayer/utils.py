"""Small platform/UI utility helpers shared by pages."""

from __future__ import annotations

import ctypes
import os
import sys
import time
from datetime import datetime
from typing import Iterable


def format_duration(ms: int | float | None, *, always_hours: bool = False) -> str:
    if ms is None:
        return "--:--"
    try:
        total = max(0, int(round(float(ms) / 1000.0)))
    except (TypeError, ValueError):
        return "--:--"
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h > 0 or always_hours:
        return f"{h:d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def format_duration_text(ms: int | float | None) -> str:
    """Readable duration for metadata rows, e.g. 1 小时 12 分."""
    if not ms:
        return "—"
    total = max(0, int(round(float(ms) / 1000.0)))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h} 小时 {m:02d} 分"
    if m:
        return f"{m} 分 {s:02d} 秒"
    return f"{s} 秒"


def format_size(num_bytes: int | float | None) -> str:
    if not num_bytes:
        return "0 B"
    value = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.1f} {unit}" if value < 10 else f"{value:.0f} {unit}"
        value /= 1024.0
    return f"{value:.1f} TB"


def format_timestamp(ts: float | None) -> str:
    if not ts:
        return "—"
    try:
        return datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d %H:%M")
    except (ValueError, OSError):
        return "—"


def relative_time(ts: float | None) -> str:
    """Compact Chinese relative timestamp for cards and history rows."""
    if not ts:
        return ""
    now = time.time()
    delta = max(0.0, now - float(ts))
    if delta < 60:
        return "刚刚"
    if delta < 3600:
        return f"{int(delta // 60)} 分钟前"
    if delta < 86400:
        return f"{int(delta // 3600)} 小时前"
    if delta < 86400 * 2:
        return "昨天"
    if delta < 86400 * 7:
        return f"{int(delta // 86400)} 天前"
    return datetime.fromtimestamp(float(ts)).strftime("%m-%d")


def humanize_resolution(width: int | None, height: int | None) -> str:
    if not width or not height:
        return ""
    short = min(int(width), int(height))
    if short >= 4320:
        return "8K"
    if short >= 2160:
        return "4K"
    if short >= 1440:
        return "2K"
    if short >= 1080:
        return "1080P"
    if short >= 720:
        return "720P"
    if short >= 480:
        return "480P"
    return f"{short}P"


def format_names_list() -> str:
    return ("视频文件 (*.mp4 *.m4v *.mov *.avi *.flv *.wmv *.asf *.mkv *.ts *.m2ts "
            "*.webm *.gif *.webp);;所有文件 (*.*)")


def subtitle_file_filter() -> str:
    return "字幕文件 (*.srt *.ass *.vtt);;所有文件 (*.*)"


def screenshot_directory() -> str:
    """Pictures/GlassPlayer when available, otherwise the application data folder."""
    from PySide6.QtCore import QStandardPaths

    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.PicturesLocation)
    if not base:
        base = os.path.join(os.path.expanduser("~"), "Pictures")
    path = os.path.join(base, "GlassPlayer")
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        path = os.path.join(os.environ.get("TEMP", "."), "GlassPlayer")
        os.makedirs(path, exist_ok=True)
    return path


def set_always_on_top(widget, enabled: bool) -> None:
    """Toggle WS_EX_TOPMOST without re-creating the window (avoids flicker)."""
    if sys.platform.startswith("win"):
        try:
            hwnd = int(widget.winId())
            HWND_TOPMOST = -1
            HWND_NOTOPMOST = -2
            SWP_NOMOVE = 0x0002
            SWP_NOSIZE = 0x0001
            SWP_NOACTIVATE = 0x0010
            ctypes.windll.user32.SetWindowPos(
                hwnd, HWND_TOPMOST if enabled else HWND_NOTOPMOST,
                0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
            )
            return
        except Exception:
            pass
    from PySide6.QtCore import Qt

    was_visible = widget.isVisible()
    widget.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, enabled)
    if was_visible:
        widget.show()


def clamp(value, low, high):
    return max(low, min(high, value))


class ElapsedGuard:
    """Tiny helper for coalescing paint updates by milliseconds."""

    def __init__(self, interval_ms: int = 33):
        self.interval = interval_ms / 1000.0
        self.last = 0.0

    def ready(self) -> bool:
        now = time.monotonic()
        if now - self.last >= self.interval:
            self.last = now
            return True
        return False


def normalize_path_for_display(path: str, max_chars: int = 46) -> str:
    if len(path) <= max_chars:
        return path
    keep = max_chars - 3
    head = keep // 3
    return path[:head] + "..." + path[-(keep - head):]


def middle_elide(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    keep = max(1, max_chars - 1)
    return text[: keep // 2] + "…" + text[-(keep - keep // 2):]
