"""Default application settings and their typed accessors."""

from __future__ import annotations

import json
from typing import Any, Callable

from .theme import active_theme_key, set_active_theme, set_glass_level, set_motion_enabled


DEFAULT_HOTKEYS: dict[str, str] = {
    "play_pause": "Space",
    "seek_back_5": "Left",
    "seek_forward_5": "Right",
    "seek_back_30": "Shift+Left",
    "seek_forward_30": "Shift+Right",
    "volume_up": "Up",
    "volume_down": "Down",
    "mute": "M",
    "fullscreen": "F",
    "exit_fullscreen": "Esc",
    "screenshot": "S",
    "speed_down": "[",
    "speed_up": "]",
    "restart": "G",
    "history": "Ctrl+H",
    "open_file": "Ctrl+O",
}

HOTKEY_LABELS: dict[str, str] = {
    "play_pause": "播放 / 暂停",
    "seek_back_5": "后退 5 秒",
    "seek_forward_5": "前进 5 秒",
    "seek_back_30": "后退 30 秒",
    "seek_forward_30": "前进 30 秒",
    "volume_up": "音量 +",
    "volume_down": "音量 −",
    "mute": "静音",
    "fullscreen": "进入 / 退出全屏",
    "exit_fullscreen": "退出全屏",
    "screenshot": "截图",
    "speed_down": "减速",
    "speed_up": "加速",
    "restart": "从头播放",
    "history": "打开播放历史",
    "open_file": "打开文件",
}

EXTENSION_DEFAULTS = "mp4,m4v,mov,avi,flv,wmv,asf,mkv,ts,m2ts,webm,gif,webp"

DEFAULTS: dict[str, Any] = {
    "theme": "day",
    "glass_level": "standard",
    "animations": True,
    "click_behavior": "play",       # play | details
    "save_on_exit": True,
    "hw_decode": True,
    "scan_depth": 3,                 # 0 means unlimited
    "extensions": EXTENSION_DEFAULTS,
    "cache_limit_gb": 2,
    "volume": 80,
    "muted": False,
    "last_volume": 80,
    "window_geometry": "",
    "window_maximized": False,
    "hotkeys": DEFAULT_HOTKEYS,
}


def normalize_extensions(text: str) -> str:
    parts: list[str] = []
    seen: set[str] = set()
    for raw in text.replace("，", ",").replace(";", ",").split(","):
        ext = raw.strip().lower().lstrip(".")
        if ext and ext not in seen:
            seen.add(ext)
            parts.append(ext)
    return ",".join(parts)


def extensions_list(text: str) -> list[str]:
    normalized = normalize_extensions(text)
    return [x for x in normalized.split(",") if x] or EXTENSION_DEFAULTS.split(",")


class SettingsStore:
    """Small JSON-backed settings layer on top of the settings table."""

    def __init__(self, repository: Any):
        self.repo = repository
        self._cache: dict[str, Any] = {}
        self._load_all()

    def _load_all(self) -> None:
        for key, raw in self.repo.get_all_settings().items():
            try:
                self._cache[key] = json.loads(raw)
            except (ValueError, TypeError):
                self._cache[key] = raw

    def get(self, key: str, default: Any = None) -> Any:
        if key in self._cache:
            return self._cache[key]
        return DEFAULTS.get(key, default)

    def set(self, key: str, value: Any) -> None:
        self._cache[key] = value
        self.repo.set_setting(key, json.dumps(value, ensure_ascii=False))

    def reset(self, key: str) -> None:
        self.set(key, DEFAULTS.get(key))

    def hotkeys(self) -> dict[str, str]:
        stored = self.get("hotkeys", {})
        if not isinstance(stored, dict):
            stored = {}
        merged = dict(DEFAULT_HOTKEYS)
        merged.update({k: str(v) for k, v in stored.items() if k in DEFAULT_HOTKEYS and v})
        return merged

    def set_hotkey(self, action: str, sequence: str) -> None:
        keys = self.hotkeys()
        keys[action] = sequence
        self.set("hotkeys", keys)

    def reset_hotkeys(self) -> None:
        self.set("hotkeys", dict(DEFAULT_HOTKEYS))

    def apply_runtime(self) -> None:
        """Apply settings that affect paint-time behaviour."""
        set_active_theme(str(self.get("theme", "day")))
        set_glass_level(str(self.get("glass_level", "standard")))
        animations = bool(self.get("animations", True))
        set_motion_enabled(animations and not os_reduce_motion())


def os_reduce_motion() -> bool:
    """Read the Windows "reduce animations" preference (SPI_GETCLIENTAREAANIMATION)."""
    if not sys.platform.startswith("win"):
        return False
    try:
        import ctypes

        enabled = ctypes.c_int(1)
        # SPI_GETCLIENTAREAANIMATION = 0x1042
        ok = ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0)
        if ok:
            return not bool(enabled.value)
    except Exception:
        pass
    return False


def detect_remote_session() -> bool:
    """Remote desktop sessions cannot afford live glass and may run software only."""
    if not sys.platform.startswith("win"):
        return False
    try:
        import ctypes

        SM_REMOTESESSION = 0x1000
        return bool(ctypes.windll.user32.GetSystemMetrics(SM_REMOTESESSION))
    except Exception:
        return False


import sys  # noqa: E402  (kept at the bottom to keep the public API compact)

