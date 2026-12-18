"""Filesystem scanning for media import."""

from __future__ import annotations

import os
import stat as stat_module
import threading
from dataclasses import dataclass
from typing import Callable, Iterable, Iterator

from .settings import normalize_extensions


SKIP_DIR_NAMES = {
    "$recycle.bin", "system volume information", "recycler", "found.000",
    "__pycache__", "node_modules", ".git", ".svn", ".hg",
}


@dataclass
class ScanFile:
    path: str
    size: int
    mtime: float
    root_path: str


def _is_hidden(path: str, name: str) -> bool:
    if name.startswith("."):
        return True
    if os.name == "nt":
        try:
            st = os.stat(path, follow_symlinks=False)
            attrs = getattr(st, "st_file_attributes", 0)
            file_attribute_hidden = 0x2
            file_attribute_system = 0x4
            return bool(attrs & (file_attribute_hidden | file_attribute_system))
        except OSError:
            return True
    return False


def should_skip_dir(name: str) -> bool:
    return name.lower() in SKIP_DIR_NAMES or name.startswith(".")


def iter_media_files(
    root_path: str,
    depth: int,
    extensions: Iterable[str],
    cancel_event: threading.Event | None = None,
    progress: Callable[[int, str, int], None] | None = None,
) -> Iterator[ScanFile]:
    """Yield matching files under ``root_path``.

    ``depth`` follows the product brief: 0 means no limit, 3 means the root
    plus three nested folder levels.  Directory symlinks/junctions are not
    followed to avoid loops.  The generator is cheap to cancel through
    ``cancel_event`` and calls ``progress(files_seen, current_dir, candidates)``
    periodically, not for every filesystem entry.
    """
    root = os.path.normpath(os.path.abspath(root_path))
    if not os.path.isdir(root):
        return
    allowed = {e.strip().lower().lstrip(".") for e in (extensions or []) if e.strip()}
    if not allowed:
        return
    seen_files = 0
    candidates = 0
    last_report = 0
    stack: list[tuple[str, int]] = [(root, 0)]
    while stack:
        if cancel_event is not None and cancel_event.is_set():
            return
        current, level = stack.pop()
        if progress is not None:
            progress(seen_files, current, candidates)
        try:
            with os.scandir(current) as it:
                entries = list(it)
        except (PermissionError, OSError):
            continue
        for entry in entries:
            if cancel_event is not None and cancel_event.is_set():
                return
            seen_files += 1
            name = entry.name
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
            except OSError:
                continue
            if is_dir:
                if should_skip_dir(name):
                    continue
                if _is_hidden(entry.path, name):
                    continue
                if depth and level + 1 > depth:
                    continue
                stack.append((entry.path, level + 1))
                continue
            try:
                if not entry.is_file(follow_symlinks=False):
                    continue
            except OSError:
                continue
            ext = os.path.splitext(name)[1].lower().lstrip(".")
            if ext not in allowed:
                continue
            if _is_hidden(entry.path, name):
                continue
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            candidates += 1
            yield ScanFile(
                path=os.path.normpath(os.path.abspath(entry.path)),
                size=int(st.st_size),
                mtime=float(st.st_mtime),
                root_path=root,
            )
        if progress is not None and seen_files - last_report > 50:
            last_report = seen_files
            progress(seen_files, current, candidates)


def validate_folder(path: str) -> tuple[bool, str]:
    if not path or not os.path.exists(path):
        return False, "文件夹不存在"
    if not os.path.isdir(path):
        return False, "所选路径不是文件夹"
    if not os.access(path, os.R_OK):
        return False, "文件夹不可读取"
    return True, ""


def validate_extension_setting(text: str) -> tuple[bool, str, str]:
    normalized = normalize_extensions(text)
    if not normalized:
        return False, "请至少保留一种视频格式", normalized
    for ext in normalized.split(","):
        if not ext.isalnum() or len(ext) > 8:
            return False, f"扩展名格式有误：{ext}", normalized
    return True, "", normalized


class ScanCancelled(Exception):
    pass

