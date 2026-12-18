"""Play every bundled sample format through the real Qt multimedia backend."""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QEventLoop
from PySide6.QtWidgets import QApplication

from glassplayer import metadata
from glassplayer.database import Database
from glassplayer.player_page import PlayerPage
from glassplayer.repository import MediaRepository
from glassplayer.settings import SettingsStore


def pump(ms: int = 25) -> None:
    app = QApplication.instance()
    end = time.monotonic() + ms / 1000.0
    while time.monotonic() < end:
        app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 20)
        time.sleep(0.005)


def wait_until(predicate, timeout: float = 5.0) -> bool:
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
    sample = workspace / "sample_media"
    if not sample.is_dir():
        sample = workspace.parent / "sample_media"
    tmp = Path(tempfile.mkdtemp(prefix="glassplayer_formats_"))
    repo = MediaRepository(Database(tmp / "test.db"))
    settings = SettingsStore(repo)
    settings.set("volume", 0)
    page = PlayerPage(repo, settings)
    page.resize(1000, 640)
    page.show()
    pump(100)
    failed: list[str] = []
    for path in sorted(sample.iterdir()):
        if not path.is_file() or path.suffix.lower() not in {
                ".mp4", ".mkv", ".mov", ".avi", ".flv", ".wmv", ".webm", ".m4v",
                ".gif", ".webp"}:
            continue
        try:
            data = metadata.collect_metadata(str(path))
            media_id, _new = repo.insert_or_update_media(data)
            page.open_media(media_id)
            pump(250)
            if data.get("is_animated"):
                ok = wait_until(lambda: page.stage.image is not None and image_ok(page), 4)
                print("FORMAT", path.name, "animated", ok, "image", page.stage.image is not None,
                      flush=True)
            else:
                start_pos = -1
                ok = wait_until(lambda: page.is_playing()
                                and page.stage.frame is not None
                                and page._current_position() >= 350, 7)
                pump(800)
                start_pos = page._current_position()
                ok = ok and start_pos >= 900 and not page._error_text
                print("FORMAT", path.name, "play", ok, "pos", start_pos,
                      "dur", page._duration_ms, "frame", page.stage.frame is not None,
                      "error", repr(page._error_text), flush=True)
            if not ok:
                failed.append(path.name)
        except Exception as exc:
            print("FORMAT_EXC", path.name, type(exc).__name__, exc, flush=True)
            failed.append(path.name)
        page.shutdown(save=False)
        pump(120)
    page.shutdown(save=False)
    print("FORMAT_RESULT", "FAILED" if failed else "OK", failed, "DATA", tmp, flush=True)
    return 1 if failed else 0


def image_ok(page) -> bool:
    return page.stage.image is not None and not page.stage.image.isNull()


if __name__ == "__main__":
    raise SystemExit(main())
