"""Small main-thread LRU cache for thumbnail pixmaps."""

from __future__ import annotations

from collections import OrderedDict
from pathlib import Path

from PySide6.QtGui import QPixmap


class CoverCache:
    """Caches decoded thumbnail pixmaps keyed by their file name.

    Only the UI thread touches this object.  Thumbnails are small (480x270),
    so a few hundred decoded pixmaps stay comfortably in memory.
    """

    def __init__(self, thumbs_dir: str | Path, max_items: int = 320):
        self.thumbs_dir = Path(thumbs_dir)
        self.max_items = max(16, int(max_items))
        self._cache: OrderedDict[str, QPixmap | None] = OrderedDict()
        self._missing: set[str] = set()
        self.hits = 0
        self.misses = 0

    def get(self, media: dict) -> QPixmap | None:
        thumb = media.get("thumb") or ""
        if not thumb:
            return None
        if thumb in self._cache:
            self.hits += 1
            self._cache.move_to_end(thumb)
            return self._cache[thumb]
        if thumb in self._missing:
            return None
        self.misses += 1
        path = self.thumbs_dir / Path(thumb).name
        pixmap = QPixmap(str(path)) if path.is_file() else QPixmap()
        if pixmap.isNull():
            # Try the other cover format before giving up.
            base = Path(thumb).stem
            found: QPixmap | None = None
            for suffix in (".webp", ".jpg"):
                candidate = self.thumbs_dir / (base + suffix)
                if candidate.is_file():
                    p = QPixmap(str(candidate))
                    if not p.isNull():
                        found = p
                        break
            pixmap = found if found is not None else QPixmap()
        result: QPixmap | None = pixmap if not pixmap.isNull() else None
        self._cache[thumb] = result
        if result is None:
            self._missing.add(thumb)
        while len(self._cache) > self.max_items:
            self._cache.popitem(last=False)
        return result

    def invalidate(self, thumb: str | None = None) -> None:
        if thumb:
            self._cache.pop(thumb, None)
            self._missing.discard(thumb)
            base = Path(thumb).stem
            for suffix in (".webp", ".jpg"):
                candidate = base + suffix
                self._cache.pop(candidate, None)
                self._missing.discard(candidate)
        else:
            self._cache.clear()
            self._missing.clear()

    def clear(self) -> None:
        self._cache.clear()
        self._missing.clear()

