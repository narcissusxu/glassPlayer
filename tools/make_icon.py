"""Generate the multi-resolution Windows icon from the in-code GlassPlayer logo."""

from __future__ import annotations

import os
import struct
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PySide6.QtGui import QGuiApplication

from glassplayer import icons


def png_bytes(image) -> bytes:
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, "PNG"):
        raise RuntimeError("Failed to encode PNG icon")
    buffer.close()
    return bytes(data)


def main() -> int:
    app = QGuiApplication(sys.argv[:1])
    sizes = (16, 24, 32, 48, 64, 128, 256)
    images: list[tuple[int, bytes]] = []
    for size in sizes:
        # The logo factory renders at 2x for sharpness; produce exactly `size` pixels.
        pixmap = icons._logo_cached("day", max(size // 2, 8))
        image = pixmap.toImage().scaled(
            size, size,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        images.append((size, png_bytes(image)))

    assets = ROOT / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries = bytearray()
    for size, data in images:
        dimension = 0 if size == 256 else size
        entries.extend(struct.pack("<BBBBHHII", dimension, dimension, 0, 0, 1, 32,
                                   len(data), offset))
        offset += len(data)
    (assets / "glassplayer.ico").write_bytes(header + bytes(entries) + b"".join(d for _, d in images))
    (assets / "glassplayer.png").write_bytes(images[-1][1])
    print("ICON", assets / "glassplayer.ico", "sizes", sizes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
