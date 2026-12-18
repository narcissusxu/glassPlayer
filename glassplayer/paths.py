"""Path resolution for development runs and the packaged green build."""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

from . import __app_name__


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def project_root() -> Path:
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def resource_root() -> Path:
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return project_root()


def asset_path(*parts: str) -> Path:
    """Assets live in ``assets/`` beside the package (or inside the bundle)."""
    candidate = resource_root() / "assets" / Path(*parts)
    if candidate.exists():
        return candidate
    fallback = project_root() / "assets" / Path(*parts)
    return fallback


def _writable_dir(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / f".write_probe_{os.getpid()}"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def resolve_data_dir() -> Path:
    """Follow the green-build data directory policy from the brief.

    Explicit override (used by tests) -> ``data`` beside the executable when
    writable -> ``%LOCALAPPDATA%/GlassPlayer``.  Source runs use ``data/`` in
    the project directory, which can be redirected with GLASSPLAYER_DATA_DIR.
    """
    override = os.environ.get("GLASSPLAYER_DATA_DIR")
    if override:
        path = Path(override).expanduser().resolve()
        path.mkdir(parents=True, exist_ok=True)
        return path
    if is_frozen():
        green = project_root() / "data"
        if _writable_dir(green):
            return green
    else:
        green = project_root() / "data"
        if _writable_dir(green):
            return green
    local = Path(os.environ.get("LOCALAPPDATA", tempfile.gettempdir())) / __app_name__
    local.mkdir(parents=True, exist_ok=True)
    return local


def find_tool(name: str) -> str | None:
    """Locate ffmpeg/ffprobe: bundled runtime first, then PATH."""
    exe = f"{name}.exe" if os.name == "nt" else name
    candidates: list[Path] = [
        project_root() / "bin" / exe,
        project_root() / "runtime" / "bin" / exe,
        project_root() / "_internal" / "bin" / exe,
        resource_root() / "bin" / exe,
        resource_root() / "_internal" / "bin" / exe,
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return shutil.which(name)


def open_in_explorer_select(path: str) -> bool:
    """Reveal a file in Windows Explorer, or its folder elsewhere."""
    p = Path(path)
    if os.name == "nt":
        try:
            import subprocess

            if p.exists():
                subprocess.Popen(["explorer", "/select,", os.path.normpath(str(p))],
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                return True
            if p.parent.exists():
                os.startfile(str(p.parent))  # type: ignore[attr-defined]
                return True
        except OSError:
            return False
    return False

