"""Functional checks for resume, history, auto-play, subtitles and hotkeys.

Run with a real Windows QPA for shortcut/fullscreen coverage:
    $env:QT_QPA_PLATFORM='windows'
    & 'D:\code\miniforge\pac\envs\sd310\python.exe' tests/player_features.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("GLASSPLAYER_NO_AUTOSCAN", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QEventLoop, QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu

from glassplayer.main_window import MainWindow


def pump(ms: int = 50) -> None:
    app = QApplication.instance()
    deadline = time.monotonic() + ms / 1000.0
    while time.monotonic() < deadline:
        app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 20)
        time.sleep(0.005)


def wait_until(predicate, timeout: float = 6.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            QApplication.processEvents()
            return True
        pump(25)
    return False


def main() -> int:
    app = QApplication(sys.argv)
    workspace = Path(__file__).resolve().parents[1]
    sample_dir = workspace / "sample_media"
    if not sample_dir.is_dir():
        sample_dir = workspace.parent / "sample_media"
    source_video = sample_dir / "city_night.mp4"
    if not source_video.is_file():
        raise SystemExit(f"sample video not found: {source_video}")

    temp_root = Path(tempfile.mkdtemp(prefix="glassplayer_ft_"))
    media_dir = temp_root / "media"
    media_dir.mkdir()
    demo_video = media_dir / "resume_demo.mp4"
    shutil.copyfile(source_video, demo_video)
    (media_dir / "resume_demo.srt").write_text(
        "1\n00:00:00,000 --> 00:00:05,000\n自动化字幕测试\n\n"
        "2\n00:00:05,000 --> 00:00:30,000\n第二句字幕\n",
        encoding="utf-8",
    )
    data_dir = temp_root / "data"
    print("DATA", temp_root, flush=True)

    win = MainWindow(data_dir=str(data_dir), autoscan=False)
    win.resize(1320, 820)
    win.show()
    win.activateWindow()
    pump(150)
    win.import_paths([str(sample_dir), str(media_dir)])
    ok = wait_until(
        lambda: not win.scan.is_scanning
        and not win._scan_queue
        and win._active_scan_ctx is None
        and len(win.repo.list_media()) >= 8,
        45,
    )
    wait_until(lambda: not win.scan.is_generating_covers, 30)
    pump(250)
    if not ok:
        raise RuntimeError("scan did not finish")
    media = {m["filename"]: m for m in win.repo.list_media()}
    print("SCAN_DONE", len(media), sorted(media), flush=True)
    demo = int(media["resume_demo.mp4"]["id"])
    city = int(media["city_night.mp4"]["id"])
    repo = win.repo
    settings = win.settings
    player = win.player
    settings.set("resume_on_start", True)
    settings.set("save_on_exit", True)
    settings.set("auto_play_next", True)

    def seed(media_id: int, position: int = 2800) -> None:
        duration = int(repo.get_media(media_id).get("duration") or 6000)
        repo.record_play_started(media_id, position, duration)
        repo.save_progress(media_id, position, duration)
        pump(30)

    def back_to_library() -> None:
        if win._current_page == "player":
            win._on_player_back()
            pump(350)

    def wait_playing(timeout: float = 6.0) -> None:
        if not wait_until(player.is_playing, timeout):
            raise AssertionError(f"player never started (page={win._current_page}, "
                                 f"loading={player._loading}, error={player._error_text!r})")

    # 1. A card restart entry clears the stored position and starts at zero.
    seed(demo)
    win._on_library_play_from_start(demo)
    wait_playing()
    pump(450)
    history = repo.get_history(demo) or {}
    pos = player._player.position()
    print("FROM_START", win._current_page, player._resume_active, pos,
          history.get("position_ms"), flush=True)
    assert win._current_page == "player"
    assert not player._resume_active
    assert pos < 1600, pos
    assert int(history.get("position_ms") or 0) == 0, history
    assert history.get("id") or history.get("media_id"), history
    back_to_library()

    # 2. Normal entry shows the prompt; subtitle sidecar is active; clicking the
    #    banner's continue signal seeks to the saved spot; G restarts from zero.
    seed(demo)
    win._on_library_play(demo)
    wait_playing()
    assert wait_until(lambda: player._resume_active, 2), "resume prompt not shown"
    assert player.resume_banner.isVisible()
    assert wait_until(lambda: bool(player._subtitle_text), 3), "sidecar subtitle not shown"
    print("SUBTITLE", player._subtitle_path, repr(player._subtitle_text), flush=True)
    assert player._subtitle_path.lower().endswith("resume_demo.srt")
    assert "自动化字幕测试" in player._subtitle_text or "第二句字幕" in player._subtitle_text
    player.resume_banner.continueRequested.emit()
    assert wait_until(lambda: not player._resume_active and player._player.position() >= 2400, 2.5)
    print("RESUME_CONTINUE", player._player.position(), flush=True)
    win._activate_hotkey("restart")
    pump(300)
    pos = player._player.position()
    history = repo.get_history(demo) or {}
    print("HOTKEY_RESTART_G", pos, history.get("position_ms"), flush=True)
    assert pos < 1600, pos
    assert int(history.get("position_ms") or 0) < 1600, history
    assert history.get("id") or history.get("media_id"), history
    back_to_library()

    # 3. Without a click, the prompt auto-continues after roughly five seconds.
    seed(demo)
    win._on_library_play(demo)
    wait_playing()
    assert wait_until(lambda: player._resume_active, 2), "resume prompt not shown"
    started = time.monotonic()
    assert wait_until(lambda: not player._resume_active, 7), "prompt auto-continue timeout"
    elapsed = time.monotonic() - started
    pos = player._player.position()
    print("AUTO_CONTINUE", round(elapsed, 2), pos, flush=True)
    assert elapsed >= 4.5, elapsed
    assert pos >= 2400, pos
    back_to_library()

    # 4. History entry jumps straight to the saved position; screenshot writes PNG.
    seed(demo, 3100)
    win._on_history_continue(demo)
    wait_playing()
    assert wait_until(lambda: player._player.position() >= 2800, 2.5)
    assert not player._resume_active
    print("HISTORY_CONTINUE", player._player.position(), flush=True)
    notes: list[tuple[str, str]] = []
    player.notify.connect(lambda text, kind: notes.append((text, kind)))
    player.take_screenshot()
    pump(150)
    saved = [text for text, _kind in notes if text.startswith("截图已保存到 ")]
    print("SCREENSHOT_NOTES", notes, flush=True)
    assert saved, notes
    shot_path = Path(saved[-1].split("截图已保存到 ", 1)[1].strip())
    assert shot_path.is_file() and shot_path.stat().st_size > 1000, shot_path
    print("SCREENSHOT", shot_path, shot_path.stat().st_size, flush=True)
    shot_path.unlink()

    # 5. Double-click and F11 both request fullscreen from the player page.
    stage = player.stage
    QTest.mouseDClick(stage, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                      stage.rect().center())
    pump(400)
    print("DBLCLICK_FULLSCREEN", win._fullscreen, win.isFullScreen(), flush=True)
    assert win._fullscreen
    win.set_player_fullscreen(False)
    pump(350)
    win.activateWindow()
    QTest.keyClick(win, Qt.Key.Key_F11)
    pump(400)
    print("F11_FULLSCREEN", win._fullscreen, flush=True)
    assert win._fullscreen
    win.set_player_fullscreen(False)
    pump(350)
    back_to_library()

    # 6. Auto-next: enabled advances to B; disabled stays on A.
    settings.set("auto_play_next", True)
    repo.delete_history(city)
    repo.delete_history(demo)
    win._play_media(city, queue=[city, demo], queue_index=0)
    wait_playing()
    assert player.current_media_id() == city
    pump(300)
    player.seek(max(0, int(player._duration_ms) - 750))
    ok = wait_until(lambda: player.current_media_id() == demo and player.is_playing(), 5)
    print("AUTO_NEXT_ON", ok, player.current_media_id(), demo, flush=True)
    assert ok

    settings.set("auto_play_next", False)
    repo.delete_history(city)
    repo.delete_history(demo)
    win._play_media(city, queue=[city, demo], queue_index=0)
    wait_playing()
    pump(250)
    player.seek(max(0, int(player._duration_ms) - 500))
    assert wait_until(lambda: player._ended, 4), "video did not reach end"
    pump(1600)
    print("AUTO_NEXT_OFF", player.current_media_id(), player.is_playing(),
          player._ended, flush=True)
    assert player.current_media_id() == city
    assert not player.is_playing()
    settings.set("auto_play_next", True)
    back_to_library()

    # 7. Hotkey remapping reaches the window's QShortcut table; then restore.
    settings.set_hotkey("restart", "Ctrl+Alt+R")
    win._on_hotkeys_changed()
    pump(60)
    shortcut = win._hotkeys.get("restart")
    remapped = shortcut.key().toString() if shortcut is not None else ""
    print("HOTKEY_REMAP", repr(remapped), flush=True)
    assert remapped == "Ctrl+Alt+R", remapped
    settings.reset_hotkeys()
    win._on_hotkeys_changed()
    pump(60)

    # 8. Clicking the audio button builds and opens the track menu (regression:
    #    PySide6 cannot convert QMediaFormat::AudioCodec through value()).
    win._play_media(city, queue=[city], queue_index=0)
    wait_playing()
    pump(250)
    labels: list[str] = []

    def inspect_audio_menu() -> None:
        popup = QApplication.activePopupWidget()
        if isinstance(popup, QMenu):
            labels.extend(action.text() for action in popup.actions())
            popup.close()

    QTimer.singleShot(200, inspect_audio_menu)
    QTest.mouseClick(player.control_bar.audio_btn, Qt.MouseButton.LeftButton)
    pump(150)
    print("AUDIO_MENU", labels, flush=True)
    assert labels and labels[0].startswith("音轨 1"), labels
    assert "AAC" in labels[0], labels
    back_to_library()

    win.close()
    pump(200)
    print("FEATURE_TESTS_OK", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
