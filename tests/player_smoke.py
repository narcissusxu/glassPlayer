import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QTimer, QEventLoop
from PySide6.QtWidgets import QApplication

from glassplayer.database import Database
from glassplayer.repository import MediaRepository
from glassplayer.settings import SettingsStore
from glassplayer import metadata
from glassplayer.player_page import PlayerPage

ROOT = Path(__file__).resolve().parents[1]
if not (ROOT / "sample_media").is_dir():
    ROOT = ROOT.parent
SAMPLE = ROOT / "sample_media"


def wait(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def main():
    tmp = Path(tempfile.mkdtemp(prefix="glassplayer_test_"))
    db = Database(tmp / "test.db")
    repo = MediaRepository(db)
    settings = SettingsStore(repo)
    app = QApplication(sys.argv)
    page = PlayerPage(repo, settings)
    page.resize(1240, 760)
    page.show()
    wait(100)

    for name in ("city_night.mp4", "animation.gif", "animation.webp"):
        path = SAMPLE / name
        if not path.exists():
            print("MISSING", path)
            continue
        data = metadata.collect_metadata(str(path))
        data["thumb"] = metadata.generate_thumbnail(str(path), tmp / "thumbs" / path.stem, ".webp")
        media_id, _ = repo.insert_or_update_media(data)
        print("\nOPEN", name, "id", media_id, "animated", data.get("is_animated"))
        page.open_media(media_id)
        wait(2800)
        print(" playing", page.is_playing(), "loading", page._loading, "error", page._error_text,
              "pos", page._current_position(), "dur", page._duration_ms,
              "frame", page.stage.frame is not None, "image", page.stage.image is not None)
        out = tmp / f"shot_{path.stem}.png"
        page.grab().save(str(out))
        print(" screenshot", out, out.exists())
    page.shutdown(save=True)
    wait(100)
    print("DONE", tmp)


if __name__ == "__main__":
    main()
