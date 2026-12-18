"""Application bootstrap for GlassPlayer."""

from __future__ import annotations

import argparse
import logging
import os
import sys
import traceback
from pathlib import Path

from PySide6.QtCore import QCoreApplication, Qt, QTimer
from PySide6.QtGui import QFont, QGuiApplication
from PySide6.QtWidgets import QApplication, QMessageBox

from . import __version__, icons
from .main_window import MainWindow
from .paths import resolve_data_dir


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="GlassPlayer",
        description="GlassPlayer — 离线玻璃质感桌面视频播放器",
    )
    parser.add_argument("paths", nargs="*", help="启动后导入或播放的视频 / 文件夹")
    parser.add_argument("--data-dir", default="", help="覆盖数据目录（媒体库与封面缓存）")
    parser.add_argument("--no-autoscan", action="store_true", help="启动时不自动扫描媒体库")
    parser.add_argument("--version", action="store_true", help="显示版本号并退出")
    return parser.parse_args(argv)


def _configure_logging(data_dir: Path) -> None:
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        log_file = data_dir / "glassplayer.log"
        if log_file.exists() and log_file.stat().st_size > 2 * 1024 * 1024:
            backup = log_file.with_suffix(".log.old")
            try:
                if backup.exists():
                    backup.unlink()
                log_file.rename(backup)
            except OSError:
                pass
        handler = logging.FileHandler(log_file, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        root = logging.getLogger()
        root.setLevel(logging.INFO)
        root.addHandler(handler)
    except OSError:
        pass
    logging.info("GlassPlayer %s starting", __version__)


def _excepthook(exc_type, exc, tb) -> None:
    logging.error("Unhandled exception:\n%s", "".join(traceback.format_exception(exc_type, exc, tb)))
    try:
        app = QApplication.instance()
        if app is not None:
            QMessageBox.critical(
                None,
                "GlassPlayer 出错",
                f"程序遇到未处理的错误：\n\n{exc}\n\n详细信息已写入数据目录下的 glassplayer.log。",
            )
    except Exception:
        pass
    sys.__excepthook__(exc_type, exc, tb)


def create_application(argv: list[str]) -> QApplication:
    QCoreApplication.setOrganizationName("GlassPlayer")
    QCoreApplication.setOrganizationDomain("glassplayer.local")
    QCoreApplication.setApplicationName("GlassPlayer")
    QCoreApplication.setApplicationVersion(__version__)
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(argv)
    app.setStyle("Fusion")
    app.setWindowIcon(icons.app_icon())
    app.setFont(QFont("Microsoft YaHei UI", 10))
    return app


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    args = _parse_args(argv)
    if args.version:
        print(f"GlassPlayer {__version__}")
        return 0

    # Both values must be set before the first QMediaPlayer / media backend is created.
    os.environ.setdefault("QT_MEDIA_BACKEND", "ffmpeg")
    os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")

    data_dir = Path(args.data_dir).expanduser().resolve() if args.data_dir else Path(resolve_data_dir())
    _configure_logging(data_dir)
    sys.excepthook = _excepthook

    app = create_application([sys.argv[0]] + argv)
    launch_paths: list[str] = []
    for raw in args.paths:
        try:
            p = Path(raw).expanduser()
        except (TypeError, ValueError):
            continue
        if p.exists():
            launch_paths.append(str(p.resolve()))
        else:
            logging.warning("Launch path does not exist: %s", raw)

    has_file = any(Path(p).is_file() for p in launch_paths)
    window = MainWindow(
        data_dir=data_dir,
        autoscan=not args.no_autoscan and not launch_paths,
    )
    app.aboutToQuit.connect(window.close)
    window.show()
    if launch_paths:
        QTimer.singleShot(120, lambda: window.import_paths(launch_paths, play_first=has_file))
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
