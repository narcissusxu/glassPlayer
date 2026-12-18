"""Verify three-theme switching on the library and while video is playing."""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "windows")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QEventLoop
from PySide6.QtWidgets import QApplication

from glassplayer import theme
from glassplayer.app import create_application
from glassplayer.main_window import MainWindow


def pump(ms: int = 50) -> None:
    app = QApplication.instance()
    deadline = time.monotonic() + ms / 1000.0
    while time.monotonic() < deadline:
        app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 20)
        time.sleep(0.005)


def wait_until(predicate, timeout: float = 30.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            QApplication.processEvents()
            return True
        pump(30)
    return False


def main() -> int:
    app = create_application(sys.argv[:1])
    sample = ROOT / "sample_media"
    if not sample.is_dir():
        sample = ROOT.parent / "sample_media"
    tmp = Path(tempfile.mkdtemp(prefix="glassplayer_theme_"))
    win = MainWindow(data_dir=str(tmp), autoscan=False)
    win.resize(1320, 820)
    win.show()
    pump(120)
    win.import_paths([str(sample)])
    ok = wait_until(lambda: not win.scan.is_scanning and not win._scan_queue
                    and win._active_scan_ctx is None and bool(win.repo.list_media()), 40)
    if not ok:
        raise RuntimeError("Scan did not finish")
    wait_until(lambda: not win.scan.is_generating_covers, 30)
    win.library.reload()
    pump(120)

    # Library screenshots in night and forest themes.
    win.settings_page._select_theme("night")
    pump(180)
    assert theme.active_theme_key() == "night"
    win.grab().save(str(tmp / "library_night.png"))
    win.settings_page._select_theme("forest")
    pump(180)
    assert theme.active_theme_key() == "forest"
    win.grab().save(str(tmp / "library_forest.png"))
    win.settings_page._select_theme("day")
    pump(120)

    # Playback must continue uninterrupted across theme switches.
    video = next(m for m in win.repo.list_media()
                 if "city" in m["filename"].lower())
    win._on_library_play(int(video["id"]))
    pump(900)
    assert win.player.is_playing(), "video did not start"
    before = win.player._current_position()
    for key in ("night", "forest", "day", "night"):
        win.settings_page._select_theme(key)
        pump(260)
        assert theme.active_theme_key() == key
        assert win.player.is_playing(), f"playback stopped after switching to {key}"
        assert win.player._current_position() >= before, "playback position went backwards"
        before = win.player._current_position()
        win.player._show_controls()
        pump(60)
        if key == "night":
            win.grab().save(str(tmp / "player_night.png"))
        elif key == "forest":
            win.grab().save(str(tmp / "player_forest.png"))
    print("THEME_SWITCH_OK", "pos", before, "duration", win.player._duration_ms)
    win.player.shutdown(save=False)
    win._show_simple_page("library")
    pump(120)
    win.close()
    pump(120)
    print("SHOTS", tmp)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
