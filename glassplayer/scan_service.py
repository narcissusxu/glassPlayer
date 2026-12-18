"""Background media scanning and cover extraction.

Scanning metadata and drawing thumbnails are deliberately separate jobs:
the scan banner closes as soon as the library index is up to date, while
covers are produced by a small thread pool afterwards.  This keeps adding a
folder reasonably fast even when the folder holds hundreds of videos.
"""

from __future__ import annotations

import hashlib
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QThread, QThreadPool, QTimer, Signal

from .metadata import collect_metadata, generate_thumbnail
from .scanner import ScanFile, iter_media_files, validate_extension_setting


def cover_base_name(path: str) -> str:
    """Stable thumbnail stem for a media path."""
    return hashlib.sha1(os.path.normcase(os.path.abspath(path)).encode("utf-8")).hexdigest()[:24]


@dataclass
class ScanSource:
    path: str
    depth: int = 3
    is_file: bool = False
    title: str = ""


class _CoverSignals(QObject):
    done = Signal(int, str)


class _CoverTask(QRunnable):
    def __init__(self, repo, media_id: int, path: str, base: Path, ext: str,
                 duration: int, signals: _CoverSignals):
        super().__init__()
        self.repo = repo
        self.media_id = int(media_id)
        self.path = path
        self.base = base
        self.ext = ext
        self.duration = int(duration or 0)
        self.signals = signals
        self.setAutoDelete(True)

    def run(self) -> None:
        thumb = ""
        try:
            thumb = generate_thumbnail(self.path, self.base, self.ext, self.duration)
            if thumb:
                self.repo.update_media(self.media_id, thumb=thumb)
        except Exception:
            thumb = ""
        try:
            self.signals.done.emit(self.media_id, thumb)
        except RuntimeError:
            pass


class ScanWorker(QThread):
    """One scan batch.  All repository writes happen on this thread."""

    progress = Signal(dict)
    coverRequested = Signal(int, str, str, str, int)

    def __init__(self, repo, thumbs_dir: Path, sources: list[ScanSource],
                 extensions: list[str], *, title: str = "",
                 prune: bool = False, parent=None):
        super().__init__(parent)
        self.repo = repo
        self.thumbs_dir = Path(thumbs_dir)
        self.sources = list(sources)
        self.extensions = list(extensions)
        self.title = title or "正在扫描新媒体文件"
        self.prune = bool(prune)
        self._cancel = threading.Event()
        self.result: dict = {}
        self._last_emit = 0.0
        self._emitted_counts = 0

    def request_cancel(self) -> None:
        self._cancel.set()
        self.requestInterruption()

    # ------------------------------------------------------------------ progress
    def _emit(self, *, processed: int, discovered: int, added: int, removed: int,
              current: str = "", fraction: float | None = None, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._last_emit < 0.045:
            return
        self._last_emit = now
        self.progress.emit({
            "title": self.title,
            "processed": processed,
            "discovered": discovered,
            "added": added,
            "removed": removed,
            "current": current,
            "fraction": fraction,
        })

    # ---------------------------------------------------------------------- run
    def run(self) -> None:
        started = time.monotonic()
        added = updated = removed = skipped = processed = failed = 0
        errors: list[str] = []
        scanned_roots: set[str] = set()
        seen_paths: set[str] = set()
        log_ids: dict[str, int] = {}
        root_counts: dict[str, dict[str, int]] = {}
        cancelled = False

        try:
            ext_ok, ext_message, normalized = validate_extension_setting(",".join(self.extensions))
            if not ext_ok:
                raise ValueError(ext_message)
            allowed = [x for x in normalized.split(",") if x]
        except Exception as exc:
            self.result = self._summary(started, 0, 0, 0, 0, 0, 0, [str(exc)],
                                        extracted=False, title=self.title, error=str(exc))
            return

        # ---------------------------------------------------------------- gather
        candidates: dict[str, ScanFile] = {}
        try:
            for source in self.sources:
                if self._cancel.is_set():
                    cancelled = True
                    break
                path = os.path.normpath(os.path.abspath(source.path))
                if source.is_file or os.path.isfile(path):
                    if not os.path.isfile(path):
                        continue
                    ext = os.path.splitext(path)[1].lower().lstrip(".")
                    if ext not in allowed:
                        skipped += 1
                        continue
                    try:
                        st = os.stat(path)
                    except OSError as exc:
                        failed += 1
                        errors.append(f"{path}: {exc}")
                        continue
                    previous = candidates.get(path)
                    if previous is None:
                        candidates[path] = ScanFile(path, int(st.st_size), float(st.st_mtime), "")
                    continue
                if not os.path.isdir(path):
                    failed += 1
                    errors.append(f"文件夹不存在：{path}")
                    continue
                root = os.path.normpath(os.path.abspath(path))
                scanned_roots.add(root)
                if path not in log_ids:
                    try:
                        log_ids[root] = self.repo.start_scan_log(root)
                    except Exception:
                        pass
                root_counts.setdefault(root, {"added": 0, "updated": 0, "removed": 0,
                                              "skipped": 0})

                def on_walk(seen: int, current: str, found: int) -> None:
                    if self._cancel.is_set():
                        return
                    self._emit(processed=processed, discovered=found, added=added,
                               removed=removed, current=current, fraction=None)

                for entry in iter_media_files(root, int(source.depth), allowed,
                                              cancel_event=self._cancel, progress=on_walk):
                    if entry.path in seen_paths:
                        continue
                    seen_paths.add(entry.path)
                    # A file found both manually and through a root is owned by
                    # the root so rescanning can maintain it.
                    candidates[entry.path] = ScanFile(entry.path, entry.size, entry.mtime, root)
                if self._cancel.is_set():
                    cancelled = True
                    break

            if not cancelled:
                total = len(candidates)
                processed = 0
                self._emit(processed=0, discovered=total, added=0, removed=0,
                           fraction=0.0, force=True)
                for path, entry in candidates.items():
                    if self._cancel.is_set():
                        cancelled = True
                        break
                    try:
                        existing = self.repo.get_media_by_path(path)
                        unchanged = False
                        if existing is not None:
                            try:
                                unchanged = (
                                    int(existing.get("size") or 0) == int(entry.size)
                                    and abs(float(existing.get("mtime") or 0.0) - float(entry.mtime)) < 0.002
                                )
                            except (TypeError, ValueError):
                                unchanged = False
                        if unchanged:
                            skipped += 1
                            # Repair a missing cover for an unchanged entry.
                            thumb = str(existing.get("thumb") or "")
                            if not thumb or not (self.thumbs_dir / Path(thumb).name).is_file():
                                if thumb:
                                    try:
                                        self.repo.update_media(int(existing["id"]), thumb="")
                                    except Exception:
                                        pass
                                self.coverRequested.emit(
                                    int(existing["id"]), path,
                                    str(existing.get("ext") or Path(path).suffix.lstrip(".")),
                                    cover_base_name(path),
                                    int(existing.get("duration") or 0),
                                )
                        else:
                            meta = collect_metadata(path)
                            # Manual imports keep "no root"; files discovered in
                            # a folder always belong to that folder.
                            meta["scan_root"] = entry.root_path
                            if existing is not None and not entry.root_path:
                                # A manually opened file inside a root should not
                                # silently lose its root ownership.
                                old_root = str(existing.get("scan_root") or "")
                                if old_root:
                                    meta["scan_root"] = old_root
                            if existing is not None:
                                meta["thumb"] = ""
                            media_id, created = self.repo.insert_or_update_media(meta)
                            if created:
                                added += 1
                            else:
                                updated += 1
                            counts = root_counts.setdefault(
                                entry.root_path, {"added": 0, "updated": 0, "removed": 0, "skipped": 0}
                            )
                            counts["added" if created else "updated"] += 1
                            self.coverRequested.emit(
                                int(media_id), path, str(meta.get("ext") or ""),
                                cover_base_name(path), int(meta.get("duration") or 0),
                            )
                    except Exception as exc:
                        failed += 1
                        if len(errors) < 30:
                            errors.append(f"{os.path.basename(path)}: {exc}")
                    processed += 1
                    self._emit(processed=processed, discovered=total, added=added,
                               removed=removed, current=path,
                               fraction=(processed / total) if total else 1.0)

            # --------------------------------------------------------------- prune
            if self.prune and not cancelled:
                try:
                    active_roots = {
                        os.path.normpath(os.path.abspath(str(r.get("path") or "")))
                        for r in self.repo.list_roots()
                    }
                    all_media = self.repo.list_media()
                    for media in all_media:
                        if self._cancel.is_set():
                            cancelled = True
                            break
                        path = str(media.get("path") or "")
                        root = os.path.normpath(os.path.abspath(str(media.get("scan_root") or ""))) \
                            if media.get("scan_root") else ""
                        remove = False
                        if root:
                            if root not in active_roots:
                                remove = True
                            elif root in scanned_roots and path not in seen_paths:
                                remove = True
                        elif path not in seen_paths and not os.path.isfile(path):
                            remove = True
                        if not remove:
                            continue
                        media_id = int(media["id"])
                        thumb = str(media.get("thumb") or "")
                        self.repo.delete_media(media_id)
                        removed += 1
                        if root in root_counts:
                            root_counts[root]["removed"] += 1
                        if thumb:
                            for suffix in (".webp", ".jpg"):
                                try:
                                    (self.thumbs_dir / (Path(thumb).stem + suffix)).unlink(missing_ok=True)
                                except OSError:
                                    pass
                except Exception as exc:
                    failed += 1
                    if len(errors) < 30:
                        errors.append(f"清理已移除文件失败：{exc}")

            self._emit(processed=processed, discovered=len(candidates), added=added,
                       removed=removed, fraction=1.0 if not cancelled else None, force=True)
        except Exception as exc:
            failed += 1
            errors.append(str(exc))
        finally:
            for root, log_id in log_ids.items():
                try:
                    counts = root_counts.get(root, {})
                    self.repo.finish_scan_log(
                        log_id, counts.get("added", added), counts.get("updated", updated),
                        counts.get("removed", removed), skipped + failed, "; ".join(errors[:3]),
                    )
                    row = self.repo.db.query_one("SELECT id FROM root WHERE path=?", (root,))
                    if row is not None:
                        self.repo.touch_root_scan(int(row["id"]))
                except Exception:
                    pass
            self.result = self._summary(
                started, len(candidates), processed, added, updated, removed, skipped,
                errors, extracted=True, title=self.title, failed=failed,
                cancelled=cancelled,
            )

    @staticmethod
    def _summary(started: float, discovered: int, processed: int, added: int,
                 updated: int, removed: int, skipped: int, errors: list[str], *,
                 extracted: bool, title: str, failed: int = 0, cancelled: bool = False,
                 error: str = "") -> dict:
        return {
            "title": title,
            "discovered": int(discovered),
            "processed": int(processed),
            "added": int(added),
            "updated": int(updated),
            "removed": int(removed),
            "skipped": int(skipped),
            "failed": int(failed),
            "errors": list(errors),
            "seconds": round(max(0.0, time.monotonic() - started), 2),
            "cancelled": bool(cancelled),
            "extracted": bool(extracted),
            "error": error,
        }


class ScanService(QObject):
    """Owns the current scan worker and the cover-generation thread pool."""

    progress = Signal(dict)
    finished = Signal(dict)
    coversChanged = Signal(list)
    coversIdle = Signal()

    def __init__(self, repo, thumbs_dir: str | Path, parent=None):
        super().__init__(parent)
        self.repo = repo
        self.thumbs_dir = Path(thumbs_dir)
        self.thumbs_dir.mkdir(parents=True, exist_ok=True)
        self._worker: ScanWorker | None = None
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(max(2, min(4, os.cpu_count() or 2)))
        self._signals = _CoverSignals(self)
        self._signals.done.connect(self._on_cover_done)
        self._cover_timer = QTimer(self)
        self._cover_timer.setSingleShot(True)
        self._cover_timer.setInterval(350)
        self._cover_timer.timeout.connect(self._flush_covers)
        self._queued_covers: set[int] = set()
        self._pending_covers = 0
        self._cover_dirty = False
        self._cover_done_ids: set[int] = set()

    # ------------------------------------------------------------------- scan
    @property
    def is_scanning(self) -> bool:
        return self._worker is not None and self._worker.isRunning()

    @property
    def is_generating_covers(self) -> bool:
        return self._pending_covers > 0

    def start_scan(self, sources: list[ScanSource], extensions: list[str], *,
                   title: str = "", prune: bool = False) -> bool:
        if self.is_scanning:
            return False
        if not sources and not prune:
            return False
        worker = ScanWorker(self.repo, self.thumbs_dir, sources, extensions,
                            title=title, prune=prune, parent=self)
        self._worker = worker
        worker.progress.connect(self.progress)
        worker.coverRequested.connect(self._enqueue_cover)
        worker.finished.connect(self._on_worker_finished)
        worker.start()
        return True

    def cancel(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._worker.request_cancel()

    def _on_worker_finished(self) -> None:
        worker = self._worker
        self._worker = None
        if worker is None:
            return
        result = dict(worker.result or {})
        worker.deleteLater()
        self.finished.emit(result)

    def wait_for_scan(self, timeout_ms: int = 5000) -> bool:
        worker = self._worker
        if worker is None:
            return True
        return worker.wait(timeout_ms)

    # ------------------------------------------------------------------ covers
    def _enqueue_cover(self, media_id: int, path: str, ext: str, base_name: str,
                       duration: int) -> None:
        if media_id in self._queued_covers:
            return
        base = self.thumbs_dir / Path(base_name).name
        self._queued_covers.add(media_id)
        self._pending_covers += 1
        task = _CoverTask(self.repo, media_id, path, base, ext, duration, self._signals)
        self._pool.start(task)

    def request_cover(self, media: dict) -> None:
        """Regenerate a cover now, regardless of whether one already exists."""
        try:
            media_id = int(media["id"])
        except (KeyError, TypeError, ValueError):
            return
        self._enqueue_cover(
            media_id, str(media.get("path") or ""), str(media.get("ext") or ""),
            cover_base_name(str(media.get("path") or "")), int(media.get("duration") or 0),
        )

    def _on_cover_done(self, media_id: int, thumb: str) -> None:
        self._queued_covers.discard(media_id)
        self._pending_covers = max(0, self._pending_covers - 1)
        self._cover_dirty = True
        self._cover_done_ids.add(int(media_id))
        if self._pending_covers <= 0:
            self._cover_timer.stop()
            self._flush_covers()
            self.coversIdle.emit()
        elif not self._cover_timer.isActive():
            self._cover_timer.start()

    def _flush_covers(self) -> None:
        if not self._cover_dirty:
            return
        self._cover_dirty = False
        ids = sorted(self._cover_done_ids)
        self._cover_done_ids.clear()
        self.coversChanged.emit(ids)

    def shutdown(self) -> None:
        if self._worker is not None:
            self._worker.request_cancel()
            self._worker.wait(3000)
        self._pool.clear()
        self._pool.waitForDone(2000)
