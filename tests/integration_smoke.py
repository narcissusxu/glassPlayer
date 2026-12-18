"""Offscreen end-to-end smoke test (no pytest required)."""

from __future__ import annotations

import os
import sys
import tempfile
import time
import traceback
from datetime import datetime, timedelta
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("GLASSPLAYER_NO_AUTOSCAN", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QEventLoop, QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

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
    app = QApplication([])
    root = Path(__file__).resolve().parents[1]
    sample_dir = root / "sample_media"
    if not sample_dir.is_dir():
        sample_dir = root.parent / "sample_media"
    if not sample_dir.is_dir():
        raise SystemExit(f"sample_media not found: {sample_dir}")
    tmp = tempfile.mkdtemp(prefix="glassplayer_it_")
    print("DATA", tmp)
    win = MainWindow(data_dir=tmp, autoscan=False)
    win.resize(1320, 820)
    win.show()
    pump(100)

    win.import_paths([str(sample_dir)])
    ok = wait_until(lambda: not win.scan.is_scanning and not win._scan_queue and
                    win._active_scan_ctx is None and bool(win.repo.list_media()), 40)
    print("SCAN_DONE", ok, "items", len(win.repo.list_media()))
    if not ok:
        raise RuntimeError("scan did not finish")
    wait_until(lambda: not win.scan.is_generating_covers, 30)
    pump(400)

    media = win.repo.list_media()
    print("MEDIA", [(m["id"], m["filename"], m["ext"], m["duration"], bool(m["thumb"])) for m in media])
    win.library.reload()
    pump(150)
    print("LIBRARY_ITEMS", len(win.library._items), "ROOTS", win.repo.list_roots())
    shot_dir = Path(tmp)
    win.grab().save(str(shot_dir / "library.png"))

    # Detail -> back
    mid = int(media[0]["id"])
    win._open_detail(mid, "library")
    pump(120)
    assert win._current_page == "detail"
    win.grab().save(str(shot_dir / "detail.png"))
    win._on_detail_back()
    pump(150)
    assert win._current_page == "library"

    # Settings / history layouts
    win._show_simple_page("settings")
    pump(120)
    win.grab().save(str(shot_dir / "settings.png"))
    settings = win.settings_page
    settings.scroll.ensureWidgetVisible(settings.hotkey_buttons["play_pause"])
    pump(120)
    win.grab().save(str(shot_dir / "settings_hotkeys.png"))
    settings.scroll.verticalScrollBar().setValue(settings.scroll.verticalScrollBar().maximum())
    pump(120)
    win.grab().save(str(shot_dir / "settings_about.png"))

    # Hotkey capture must pause global QShortcuts and exchange conflicts.
    mute_button = settings.hotkey_buttons["mute"]
    mute_button.click()
    pump(80)
    print("CAPTURE_STARTED", win._hotkey_capture_active, mute_button.isCapturing())
    QTest.keyClick(mute_button, Qt.Key.Key_H, Qt.KeyboardModifier.ControlModifier)
    pump(120)
    captured = win.settings.hotkeys()
    print("HOTKEY_CAPTURE", captured.get("mute"), captured.get("history"),
          win._hotkey_capture_active, win._current_page)
    assert captured.get("mute") == "Ctrl+H" and captured.get("history") == "M"
    assert not win._hotkey_capture_active and win._current_page == "settings"
    settings._reset_hotkeys()
    pump(80)
    assert win.settings.hotkeys()["mute"] == "M"

    win._show_simple_page("history")
    pump(120)
    win.grab().save(str(shot_dir / "history.png"))

    # Seed history across several day groups for layout review.
    now = datetime.now()
    this_week_day = now - timedelta(days=min(2, now.weekday()))
    playable = [m for m in media if int(m["duration"] or 0) > 3000]
    stamps = [
        (playable[0]["id"], 2800, now, False),
        (playable[1]["id"], 1200, now - timedelta(days=1), False),
        (playable[2]["id"], int(playable[2]["duration"]), this_week_day, True),
        (playable[3]["id"], 3400, now - timedelta(days=10), False),
    ]
    for mid, position, stamp, watched in stamps:
        duration = int(next(m for m in media if m["id"] == mid)["duration"] or 6000)
        win.repo.record_play_started(int(mid), 0, duration)
        win.repo.save_progress(int(mid), position if not watched else duration, duration)
        win.db.execute("UPDATE history SET last_played_at=? WHERE media_id=?",
                       (stamp.timestamp(), int(mid)))
    win.history.reload()
    win._show_simple_page("history")
    pump(150)
    print("HISTORY_GROUPS", len(win.history._items))
    win.grab().save(str(shot_dir / "history_groups.png"))

    # Play an ordinary video through the UI route.
    video = next((m for m in media if m["ext"] == "mp4" and "city" in m["filename"]), media[0])
    win._show_simple_page("library")
    pump(80)
    win._on_library_play(int(video["id"]))
    pump(900)
    print("PLAYER", win._current_page, win.player.is_playing(), win.player._current_position(),
          win.player._duration_ms, win.player._error_text)
    win.grab().save(str(shot_dir / "player.png"))
    win.player.toggle_play()
    pump(250)
    print("PAUSED", not win.player.is_playing())
    win._on_player_back()
    pump(150)
    print("AFTER_BACK", win._current_page, "history", len(win.repo.recent_history(10)))

    # Animated image.
    gif = next((m for m in media if m["ext"] in ("gif", "webp")), None)
    if gif:
        win._on_library_play(int(gif["id"]))
        pump(500)
        print("ANIM", gif["filename"], win.player._animated, win.player.is_playing(),
              win.player._duration_ms)
        win.grab().save(str(shot_dir / "player_anim.png"))
        win._on_player_back()
        pump(150)

    # Theme switch and glass level.
    win._show_simple_page("settings")
    pump(70)
    win.settings_page._select_theme("forest")
    pump(120)
    win.grab().save(str(shot_dir / "settings_forest.png"))
    win.settings_page._select_theme("day")
    pump(70)
    win._show_simple_page("library")
    pump(120)
    win.grab().save(str(shot_dir / "library_day.png"))

    print("SHOTS", shot_dir)
    win.close()
    pump(100)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        traceback.print_exc()
        raise SystemExit(1)
