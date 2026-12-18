"""Playback history page."""

from __future__ import annotations

from datetime import datetime, timedelta

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QMessageBox,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .metadata import format_label
from .utils import (
    format_duration,
    format_duration_text,
    relative_time,
    format_size,
)
from .widgets import (
    ChipButton,
    CoverView,
    EmptyState,
    GlassPanel,
    IconButton,
    LoadingBar,
    PillButton,
    make_label,
)


class HistoryRow(GlassPanel):
    """A clickable frosted row for one history entry."""

    continueRequested = Signal(int)
    restartRequested = Signal(int)
    deleteRequested = Signal(int)
    detailsRequested = Signal(int)

    def __init__(self, media: dict, covers, parent=None):
        super().__init__(parent, radius=18, shadow=True, shadow_strength=0.7, margin=0,
                         spacing=0, hoverable=True)
        self.media = media
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(f"播放记录：{media.get('title') or media.get('filename')}")
        row = QHBoxLayout()
        row.setContentsMargins(14, 12, 14, 12)
        row.setSpacing(16)
        self.content_layout().addLayout(row)

        self.cover = CoverView(self, radius=12, placeholder="GlassPlayer")
        self.cover.setFixedSize(164, 92)
        pixmap = covers.get(media)
        self.cover.set_cover(pixmap)
        row.addWidget(self.cover)

        info = QVBoxLayout()
        info.setSpacing(5)
        top = QHBoxLayout()
        top.setSpacing(8)
        title = make_label(str(media.get("title") or media.get("filename") or "未命名视频"),
                           px=16, weight=QFont.Weight.DemiBold)
        title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        top.addWidget(title, 1)
        if media.get("watched"):
            badge = PillButton("已看完", self, variant="glass", height=22)
            badge.setEnabled(False)
            badge.setStyleSheet(badge.styleSheet() + "QPushButton { padding: 0 9px; font-size: 11px; }")
            top.addWidget(badge)
        info.addLayout(top)

        meta_parts = []
        if media.get("author"):
            meta_parts.append(str(media.get("author")))
        if media.get("ext"):
            meta_parts.append(format_label(str(media.get("ext"))))
        if media.get("duration_ms") or media.get("duration"):
            meta_parts.append(format_duration_text(media.get("duration_ms") or media.get("duration")))
        elif media.get("size"):
            meta_parts.append(format_size(media.get("size")))
        meta = make_label("  ·  ".join(meta_parts), role="secondary", px=12)
        info.addWidget(meta)

        duration = float(media.get("duration_ms") or media.get("duration") or 0)
        position = float(media.get("position_ms") or 0)
        watched = bool(media.get("watched"))
        fraction = 1.0 if watched else (min(1.0, position / duration) if duration > 0 else 0.0)
        self.bar = LoadingBar(self, height=4)
        self.bar.setFixedWidth(260)
        self.bar.set_progress(fraction)
        bar_row = QHBoxLayout()
        bar_row.setSpacing(10)
        bar_row.addWidget(self.bar, 1)
        if watched:
            state = "已看完"
        elif position > 0 and duration > 0:
            remaining = max(0.0, duration - position)
            state = f"剩余 {format_duration(remaining)}  ·  看到 {format_duration(position)}"
        else:
            state = "尚未开始"
        state_label = make_label(state, role="secondary", px=11)
        bar_row.addWidget(state_label)
        info.addLayout(bar_row)
        last_label = make_label(f"上次播放：{relative_time(media.get('last_played_at'))}",
                                role="tertiary", px=11)
        info.addWidget(last_label)
        row.addLayout(info, 1)

        actions = QVBoxLayout()
        actions.setSpacing(6)
        play_text = "再次播放" if watched else "继续播放"
        self.continue_btn = PillButton(play_text, self, icon_name="play",
                                       variant="accent", height=34)
        self.continue_btn.clicked.connect(self._emit_continue)
        actions.addWidget(self.continue_btn)
        small = QHBoxLayout()
        small.setSpacing(4)
        small.addStretch(1)
        self.restart_btn = IconButton("restart", self, size=32, tooltip="从头播放", variant="glass")
        self.restart_btn.clicked.connect(lambda: self.restartRequested.emit(int(self.media["id"])))
        small.addWidget(self.restart_btn)
        self.details_btn = IconButton("info", self, size=32, tooltip="查看详情", variant="glass")
        self.details_btn.clicked.connect(lambda: self.detailsRequested.emit(int(self.media["id"])))
        small.addWidget(self.details_btn)
        self.delete_btn = IconButton("delete", self, size=32, tooltip="删除这条播放记录",
                                     variant="plain", icon_role="secondary")
        self.delete_btn.clicked.connect(lambda: self.deleteRequested.emit(int(self.media["id"])))
        small.addWidget(self.delete_btn)
        actions.addLayout(small)
        row.addLayout(actions, 0)

    def _emit_continue(self) -> None:
        self.continueRequested.emit(int(self.media["id"]))

    def mouseReleaseEvent(self, event):
        # Clicks on the embedded buttons are consumed by the buttons themselves.
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self._emit_continue()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.detailsRequested.emit(int(self.media["id"]))
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class HistoryPage(QWidget):
    """List of recently played videos with continue/restart/delete."""

    continueRequested = Signal(int)
    restartRequested = Signal(int)
    detailsRequested = Signal(int)
    historyChanged = Signal()
    notify = Signal(str, str)

    def __init__(self, repo, covers, parent=None):
        super().__init__(parent)
        self.repo = repo
        self.covers = covers
        self._items: list[dict] = []
        self._filter = "all"
        self._row_widgets: list[QWidget] = []
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(26, 46, 26, 16)
        root.setSpacing(12)

        header = QHBoxLayout()
        header.setSpacing(12)
        text_col = QVBoxLayout()
        text_col.setSpacing(3)
        title = make_label("播放历史", px=27, weight=QFont.Weight.Bold)
        title.setStyleSheet("font-weight: 700;")
        text_col.addWidget(title)
        self.subtitle = make_label("最近播放的视频会自动记录在这里。", role="secondary", px=13)
        text_col.addWidget(self.subtitle)
        header.addLayout(text_col)
        header.addStretch(1)
        self.clear_btn = PillButton("清除历史", self, icon_name="delete", variant="glass", height=36)
        self.clear_btn.clicked.connect(self._confirm_clear)
        header.addWidget(self.clear_btn)
        header.addSpacing(104)
        root.addLayout(header)

        filters = QHBoxLayout()
        filters.setSpacing(8)
        self.filter_buttons: dict[str, ChipButton] = {}
        for value, label in (("all", "全部"), ("in_progress", "未看完"), ("watched", "已看完")):
            chip = ChipButton(label, self, height=32)
            chip.clicked.connect(lambda checked=False, v=value: self._set_filter(v))
            self.filter_buttons[value] = chip
            filters.addWidget(chip)
        self.filter_buttons["all"].setChecked(True)
        filters.addStretch(1)
        root.addLayout(filters)

        self.stack = QStackedWidget(self)
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self.scroll.viewport().setAutoFillBackground(False)
        content = QWidget(self.scroll)
        content.setStyleSheet("QWidget { background: transparent; }")
        self.rows_layout = QVBoxLayout(content)
        self.rows_layout.setContentsMargins(0, 2, 6, 8)
        self.rows_layout.setSpacing(10)
        self.rows_layout.addStretch(1)
        self.scroll.setWidget(content)
        self.stack.addWidget(self.scroll)
        self.empty_all = EmptyState(
            self, icon_name="history", title="还没有播放记录",
            description="打开媒体库中的视频开始播放，观看进度会自动保存在这台电脑上。",
        )
        self.stack.addWidget(self.empty_all)
        self.empty_filter = EmptyState(
            self, icon_name="history", title="这个分类下暂无记录",
            description="切换其他分类，或回到“全部”查看所有播放记录。",
            primary_text="查看全部", primary_icon="history",
        )
        self.empty_filter.actionPrimary.connect(lambda: self._set_filter("all"))
        self.stack.addWidget(self.empty_filter)
        root.addWidget(self.stack, 1)
        self.footer = make_label("", role="tertiary", px=11)
        root.addWidget(self.footer)

    def showEvent(self, event):
        super().showEvent(event)
        self.reload()

    def _set_filter(self, value: str) -> None:
        self._filter = value
        self.filter_buttons[value].setChecked(True)
        self._render()

    def reload(self) -> None:
        try:
            self._items = self.repo.recent_history(limit=300)
        except Exception:
            self._items = []
        self._render()

    def _render(self) -> None:
        for row in self._row_widgets:
            row.setParent(None)
            row.deleteLater()
        self._row_widgets.clear()

        items = self._items
        if self._filter == "watched":
            visible = [m for m in items if m.get("watched")]
        elif self._filter == "in_progress":
            visible = [m for m in items if not m.get("watched")]
        else:
            visible = list(items)
        buckets: dict[str, list[dict]] = {}
        for media in visible:
            buckets.setdefault(self._group_label(media.get("last_played_at")), []).append(media)
        for label in ("今天", "昨天", "本周", "更早"):
            group = buckets.get(label)
            if not group:
                continue
            heading = QWidget(self.scroll)
            heading_layout = QHBoxLayout(heading)
            heading_layout.setContentsMargins(2, 4, 2, 0)
            heading_layout.setSpacing(10)
            heading_layout.addWidget(
                make_label(f"{label}  ·  {len(group)}", role="secondary", px=12,
                           weight=QFont.Weight.DemiBold)
            )
            line = QFrame(heading)
            line.setFrameShape(QFrame.Shape.HLine)
            line.setStyleSheet("QFrame { background: transparent; border: none; border-top: 1px solid rgba(127,127,127,0.24); }")
            line.setFixedHeight(1)
            line.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            line.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            heading_layout.addWidget(line, 1)
            self.rows_layout.insertWidget(self.rows_layout.count() - 1, heading)
            self._row_widgets.append(heading)
            for media in group:
                row = HistoryRow(media, self.covers, self)
                row.continueRequested.connect(self.continueRequested.emit)
                row.restartRequested.connect(self.restartRequested.emit)
                row.detailsRequested.connect(self.detailsRequested.emit)
                row.deleteRequested.connect(self._delete_entry)
                self.rows_layout.insertWidget(self.rows_layout.count() - 1, row)
                self._row_widgets.append(row)

        self.clear_btn.setEnabled(bool(items))
        if not items:
            self.stack.setCurrentWidget(self.empty_all)
        elif not visible:
            self.stack.setCurrentWidget(self.empty_filter)
        else:
            self.stack.setCurrentWidget(self.scroll)
        count = len(items)
        if count:
            latest = items[0].get("last_played_at")
            self.subtitle.setText(f"共 {count} 条本地记录  ·  最近一次：{relative_time(latest)}  ·  点击记录即可继续播放")
        else:
            self.subtitle.setText("最近播放的视频会自动记录在这里。")
        self.footer.setText("播放进度保存在本机 · 不会上传任何数据")

    @staticmethod
    def _group_label(value) -> str:
        try:
            played = datetime.fromtimestamp(float(value)).date()
        except (TypeError, ValueError, OSError, OverflowError):
            return "更早"
        today = datetime.now().date()
        if played == today:
            return "今天"
        if played == today - timedelta(days=1):
            return "昨天"
        if played >= today - timedelta(days=today.weekday()):
            return "本周"
        return "更早"

    def _delete_entry(self, media_id: int) -> None:
        try:
            self.repo.delete_history(media_id)
        except Exception as exc:
            self.notify.emit(f"删除记录失败：{exc}", "error")
            return
        self.reload()
        self.historyChanged.emit()

    def _confirm_clear(self) -> None:
        if not self._items:
            return
        box = QMessageBox(self)
        box.setWindowTitle("清除播放历史")
        box.setIcon(QMessageBox.Icon.Warning)
        box.setText("要清除全部播放历史吗？")
        box.setInformativeText("这只会删除观看进度与播放记录，媒体库中的视频和收藏文件夹不会受影响。")
        clear_btn = box.addButton("清除历史", QMessageBox.ButtonRole.DestructiveRole)
        cancel_btn = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel_btn)
        box.setEscapeButton(cancel_btn)
        box.exec()
        if box.clickedButton() is not clear_btn:
            return
        try:
            self.repo.clear_history()
        except Exception as exc:
            self.notify.emit(f"清除历史失败：{exc}", "error")
            return
        self.reload()
        self.historyChanged.emit()
        self.notify.emit("播放历史已清除", "success")

    def refresh_theme(self) -> None:
        self.update()
        # Rebuild rows so covers and their theme-dependent placeholder stay correct.
        self._render()
