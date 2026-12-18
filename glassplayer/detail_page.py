"""Media detail / edit overlay page."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont, QKeySequence, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .metadata import codec_label, format_label
from .theme import active_theme, with_alpha
from .utils import (
    format_duration,
    format_duration_text,
    format_size,
    format_timestamp,
    humanize_resolution,
)
from .widgets import (
    CoverView,
    FlowLayout,
    GlassPanel,
    PillButton,
    make_label,
    set_font,
)


class DetailPage(QWidget):
    """Frosted sheet with cover, editable metadata, technical info and history."""

    backRequested = Signal()
    playRequested = Signal(int)
    playFromStartRequested = Signal(int)
    regenerateCoverRequested = Signal(int)
    revealRequested = Signal(int)
    mediaUpdated = Signal(int)
    notify = Signal(str, str)

    def __init__(self, repo, covers, parent=None):
        super().__init__(parent)
        self.repo = repo
        self.covers = covers
        self.media: dict | None = None
        self._original: dict[str, str] = {"title": "", "author": "", "tags": "", "description": ""}
        self._loading = False
        self.setAccessibleName("视频详情")
        self._build_ui()

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 48, 28, 22)
        root.setSpacing(12)

        top = QHBoxLayout()
        top.setSpacing(12)
        self.back_btn = PillButton("返回媒体库", self, icon_name="chevron_left", variant="glass", height=38)
        self.back_btn.setToolTip("返回媒体库（Esc）")
        self.back_btn.clicked.connect(self.request_back)
        top.addWidget(self.back_btn)
        top.addStretch(1)
        self.dirty_label = make_label("", role="secondary", px=12)
        top.addWidget(self.dirty_label)
        root.addLayout(top)
        root.addSpacing(2)

        panel_row = QHBoxLayout()
        panel_row.setContentsMargins(0, 0, 0, 0)
        panel_row.addStretch(1)
        self.panel = GlassPanel(self, radius=22, shadow=True, shadow_strength=1.2, margin=0, spacing=0)
        # Keep the detail card wide enough for the cover + metadata header.
        # QBoxLayout sizes a stretched widget near its minimum width when
        # flanking stretches also compete for space, so the minimum width is
        # deliberate: 820 leaves the panel centred at 1080 px window width.
        self.panel.setMaximumWidth(840)
        self.panel.setMinimumWidth(820)
        self.panel.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        panel_row.addWidget(self.panel, 1)
        panel_row.addStretch(1)
        root.addLayout(panel_row, 1)

        outer = QVBoxLayout()
        outer.setContentsMargins(22, 20, 22, 18)
        outer.setSpacing(12)
        self.panel.content_layout().addLayout(outer)

        # Header: cover on the left, title + key facts on the right.
        header = QHBoxLayout()
        header.setSpacing(18)
        cover_col = QVBoxLayout()
        cover_col.setSpacing(8)
        self.cover = CoverView(self, radius=14, placeholder="GlassPlayer")
        self.cover.setFixedSize(270, 152)
        cover_col.addWidget(self.cover)
        self.cover_btn = PillButton("重新生成封面", self, icon_name="refresh", variant="glass", height=30)
        self.cover_btn.setToolTip("从视频画面重新截取封面")
        self.cover_btn.clicked.connect(self._request_regenerate_cover)
        cover_col.addWidget(self.cover_btn)
        header.addLayout(cover_col, 0)

        title_col = QVBoxLayout()
        title_col.setSpacing(6)
        self.title_display = make_label("", px=23, weight=QFont.Weight.Bold)
        self.title_display.setWordWrap(True)
        self.title_display.setStyleSheet("font-weight: 700;")
        title_col.addWidget(self.title_display)
        self.filename_label = make_label("", role="secondary", px=12)
        self.filename_label.setWordWrap(True)
        self.filename_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        title_col.addWidget(self.filename_label)
        self.tags_host = QWidget(self)
        self.tags_layout = FlowLayout(self.tags_host, margin=0, h_spacing=6, v_spacing=6)
        title_col.addWidget(self.tags_host)
        self.facts_label = make_label("", role="secondary", px=12)
        self.facts_label.setWordWrap(True)
        title_col.addWidget(self.facts_label)
        self.path_label = make_label("", role="tertiary", px=11)
        self.path_label.setWordWrap(True)
        self.path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        title_col.addWidget(self.path_label)
        title_col.addStretch(1)
        header.addLayout(title_col, 1)
        outer.addLayout(header)

        separator = QFrame(self)
        separator.setObjectName("HairLine")
        separator.setFixedHeight(1)
        outer.addWidget(separator)

        # Scrollable body.
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self.scroll.viewport().setAutoFillBackground(False)
        body = QWidget(self.scroll)
        body.setObjectName("DetailBody")
        body.setStyleSheet("QWidget#DetailBody { background: transparent; }")
        self.scroll.setWidget(body)
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 2, 8, 4)
        body_layout.setSpacing(14)

        # Editing section.
        body_layout.addWidget(make_label("编辑信息", px=14, weight=QFont.Weight.DemiBold))
        form = QGridLayout()
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(10)
        form.setColumnStretch(1, 1)
        self.title_edit = QLineEdit(self)
        self.title_edit.setMaxLength(120)
        self.title_edit.setPlaceholderText("视频标题")
        self.title_edit.setAccessibleName("标题")
        self.author_edit = QLineEdit(self)
        self.author_edit.setMaxLength(80)
        self.author_edit.setPlaceholderText("作者 / 导演 / 频道")
        self.author_edit.setAccessibleName("作者")
        self.tags_edit = QLineEdit(self)
        self.tags_edit.setMaxLength(200)
        self.tags_edit.setPlaceholderText("用逗号分隔，例如：自然，旅行")
        self.tags_edit.setAccessibleName("标签")
        self.desc_edit = QTextEdit(self)
        self.desc_edit.setAcceptRichText(False)
        self.desc_edit.setPlaceholderText("添加一段简介（最多 500 字）")
        self.desc_edit.setFixedHeight(88)
        self.desc_edit.setAccessibleName("简介")
        self.desc_counter = make_label("0 / 500", role="tertiary", px=11)
        self.desc_counter.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.form_error = make_label("标题不能为空", role="danger", px=11)
        self.form_error.hide()

        def label_for(text: str, buddy: QWidget) -> QLabel:
            lab = make_label(text, role="secondary", px=12)
            lab.setBuddy(buddy)
            lab.setMinimumWidth(64)
            return lab

        form.addWidget(label_for("标题", self.title_edit), 0, 0)
        form.addWidget(self.title_edit, 0, 1)
        form.addWidget(label_for("作者", self.author_edit), 1, 0)
        form.addWidget(self.author_edit, 1, 1)
        form.addWidget(label_for("标签", self.tags_edit), 2, 0)
        form.addWidget(self.tags_edit, 2, 1)
        form.addWidget(label_for("简介", self.desc_edit), 3, 0, Qt.AlignmentFlag.AlignTop)
        form.addWidget(self.desc_edit, 3, 1)
        counter_row = QHBoxLayout()
        counter_row.setContentsMargins(0, 0, 0, 0)
        counter_row.addWidget(self.form_error)
        counter_row.addStretch(1)
        counter_row.addWidget(self.desc_counter)
        form.addLayout(counter_row, 4, 0, 1, 2)
        body_layout.addLayout(form)

        # Technical info.
        body_layout.addWidget(make_label("文件与视频信息", px=14, weight=QFont.Weight.DemiBold))
        self.info_grid = QGridLayout()
        self.info_grid.setHorizontalSpacing(12)
        self.info_grid.setVerticalSpacing(7)
        self.info_grid.setColumnStretch(1, 1)
        self.info_grid.setColumnStretch(3, 1)
        self._info_labels: list[QLabel] = []
        body_layout.addLayout(self.info_grid)

        # Playback history.
        body_layout.addWidget(make_label("播放记录", px=14, weight=QFont.Weight.DemiBold))
        self.history_grid = QGridLayout()
        self.history_grid.setHorizontalSpacing(12)
        self.history_grid.setVerticalSpacing(7)
        self.history_grid.setColumnStretch(1, 1)
        self.history_grid.setColumnStretch(3, 1)
        self._history_labels: list[QLabel] = []
        body_layout.addLayout(self.history_grid)
        body_layout.addStretch(1)
        outer.addWidget(self.scroll, 1)

        # Footer actions.
        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.play_btn = PillButton("播放", self, icon_name="play", variant="accent", height=38)
        self.play_btn.clicked.connect(self._request_play)
        footer.addWidget(self.play_btn)
        self.restart_btn = PillButton("从头播放", self, icon_name="restart", variant="glass", height=38)
        self.restart_btn.clicked.connect(self._request_restart)
        footer.addWidget(self.restart_btn)
        self.reveal_btn = PillButton("在文件夹中显示", self, icon_name="folder", variant="glass", height=38)
        self.reveal_btn.clicked.connect(self._request_reveal)
        footer.addWidget(self.reveal_btn)
        footer.addStretch(1)
        self.discard_btn = PillButton("放弃修改", self, variant="plain", height=38)
        self.discard_btn.clicked.connect(self._discard_changes)
        footer.addWidget(self.discard_btn)
        self.save_btn = PillButton("保存修改", self, icon_name="check", variant="accent", height=38)
        self.save_btn.setToolTip("保存修改（Ctrl+S）")
        self.save_btn.clicked.connect(self.save)
        footer.addWidget(self.save_btn)
        outer.addLayout(footer)

        self.title_edit.textChanged.connect(self._on_field_changed)
        self.author_edit.textChanged.connect(self._on_field_changed)
        self.tags_edit.textChanged.connect(self._on_field_changed)
        self.desc_edit.textChanged.connect(self._on_field_changed)
        self._save_shortcut = QKeySequence("Ctrl+S")
        self._set_buttons_enabled(False)
        self._update_dirty_state()

    # ------------------------------------------------------------- loading
    def set_media(self, media_id: int) -> bool:
        media = self.repo.get_media(media_id)
        if not media:
            self.notify.emit("视频不存在或已从媒体库移除", "error")
            return False
        self.media = media
        self.covers.invalidate(media.get("thumb"))
        self._load_into_ui(media)
        self.scroll.verticalScrollBar().setValue(0)
        return True

    def _load_into_ui(self, media: dict) -> None:
        self._loading = True
        try:
            pixmap = self.covers.get(media)
            if pixmap is not None:
                self.cover.set_cover(pixmap)
            else:
                self.cover.set_cover(QPixmap())
            title = str(media.get("title") or Path(media.get("filename") or "").stem or "未命名视频")
            author = str(media.get("author") or "")
            description = str(media.get("description") or "")
            tags = str(media.get("tags") or "")
            self.title_display.setText(title)
            self.filename_label.setText(str(media.get("filename") or ""))
            self.title_edit.setText(title)
            self.author_edit.setText(author)
            self.tags_edit.setText(tags)
            self.desc_edit.setPlainText(description[:500])
            self._original = {
                "title": title, "author": author, "tags": tags,
                "description": description[:500],
            }
            self.facts_label.setText(self._facts_text(media))
            self.path_label.setText(str(media.get("path") or ""))
            self.path_label.setToolTip(str(media.get("path") or ""))
            self._rebuild_tag_preview(tags)
            self._fill_technical(media)
            self._fill_history(media)
            self.desc_counter.setText(f"{len(self.desc_edit.toPlainText())} / 500")
            self.form_error.hide()
        finally:
            self._loading = False
        self._update_dirty_state()

    @staticmethod
    def _facts_text(media: dict) -> str:
        parts = []
        fmt = format_label(str(media.get("ext") or ""))
        if fmt:
            parts.append(fmt)
        if media.get("width") and media.get("height"):
            parts.append(humanize_resolution(media.get("width"), media.get("height")))
        if media.get("duration_ms") or media.get("duration"):
            parts.append(format_duration_text(media.get("duration_ms") or media.get("duration")))
        if media.get("size"):
            parts.append(format_size(media.get("size")))
        return "  ·  ".join(parts) or "未知规格"

    def _clear_grid(self, grid: QGridLayout, labels: list[QLabel]) -> None:
        while grid.count():
            item = grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        labels.clear()

    def _fill_info(self, grid: QGridLayout, holder: list[QLabel],
                   entries: list[tuple[str, str, bool]]) -> None:
        """entries: (label, value, wide). Wide entries span both key/value pairs."""
        row = 0
        col = 0
        for label, value, wide in entries:
            key = make_label(label, role="secondary", px=12)
            val = make_label(value or "—", px=12)
            val.setWordWrap(wide)
            val.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            holder.extend([key, val])
            if wide:
                if col != 0:
                    row += 1
                    col = 0
                grid.addWidget(key, row, 0)
                grid.addWidget(val, row, 1, 1, 3)
                row += 1
                col = 0
            else:
                grid.addWidget(key, row, col * 2)
                grid.addWidget(val, row, col * 2 + 1)
                col += 1
                if col >= 2:
                    col = 0
                    row += 1
        if col != 0:
            pass

    def _fill_technical(self, media: dict) -> None:
        self._clear_grid(self.info_grid, self._info_labels)
        entries = [
            ("格式", format_label(str(media.get("ext") or "")) or "—", False),
            ("时长", format_duration_text(media.get("duration_ms") or 0)
             if media.get("duration_ms") else "—", False),
            ("分辨率", humanize_resolution(media.get("width"), media.get("height")), False),
            ("文件大小", format_size(media.get("size")), False),
            ("视频编码", codec_label(str(media.get("vcodec") or "")) or "—", False),
            ("音频编码", codec_label(str(media.get("acodec") or "")) or "—", False),
            ("文件名", str(media.get("filename") or "—"), True),
            ("完整路径", str(media.get("path") or "—"), True),
            ("所在目录", str(media.get("dir") or "—"), True),
            ("修改时间", format_timestamp(media.get("mtime")), False),
            ("添加时间", format_timestamp(media.get("created_at")), False),
        ]
        self._fill_info(self.info_grid, self._info_labels, entries)

    def _fill_history(self, media: dict) -> None:
        self._clear_grid(self.history_grid, self._history_labels)
        duration = media.get("duration_ms") or media.get("duration") or 0
        position = media.get("position_ms") or 0
        if media.get("watched"):
            status = "已看完"
        elif position > 0:
            status = "看到一半"
        elif media.get("play_count"):
            status = "未开始"
        else:
            status = "尚未播放"
        progress = "—"
        if duration and position:
            progress = f"{format_duration(position)} / {format_duration(duration)}"
        entries = [
            ("上次播放", format_timestamp(media.get("last_played_at")) if media.get("last_played_at") else "—", False),
            ("播放次数", f"{int(media.get('play_count') or 0)} 次", False),
            ("观看状态", status, False),
            ("播放进度", progress, False),
        ]
        self._fill_info(self.history_grid, self._history_labels, entries)

    def _rebuild_tag_preview(self, tags_text: str) -> None:
        self.tags_layout.clear()
        tokens = active_theme()
        parts = [p.strip() for p in tags_text.replace("，", ",").split(",") if p.strip()]
        if not parts:
            hint = make_label("暂无标签", role="tertiary", px=11)
            self.tags_layout.addWidget(hint)
            return
        for tag in parts[:12]:
            label = QLabel(f"#{tag}" if not tag.startswith("#") else tag, self.tags_host)
            label.setFont(set_font(label, 11, QFont.Weight.Medium))
            label.setStyleSheet(
                f"QLabel {{ color: {tokens.accent.name()}; background: {with_alpha(tokens.accent, 0.10).name(QColor.NameFormat.HexArgb)};"
                " border-radius: 9px; padding: 3px 9px; }"
            )
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            self.tags_layout.addWidget(label)

    # -------------------------------------------------------------- editing
    def _on_field_changed(self) -> None:
        if self._loading or self.media is None:
            return
        text = self.desc_edit.toPlainText()
        if len(text) > 500:
            cursor = self.desc_edit.textCursor()
            pos = min(cursor.position(), 500)
            self.desc_edit.blockSignals(True)
            self.desc_edit.setPlainText(text[:500])
            self.desc_edit.blockSignals(False)
            cursor = self.desc_edit.textCursor()
            cursor.setPosition(pos)
            self.desc_edit.setTextCursor(cursor)
            text = text[:500]
        self.desc_counter.setText(f"{len(text)} / 500")
        self.title_display.setText(self.title_edit.text().strip() or "未命名视频")
        self._rebuild_tag_preview(self.tags_edit.text())
        self._update_dirty_state()

    def _current_values(self) -> dict[str, str]:
        return {
            "title": self.title_edit.text().strip(),
            "author": self.author_edit.text().strip(),
            "tags": ", ".join(p.strip() for p in self.tags_edit.text().replace("，", ",").split(",") if p.strip()),
            "description": self.desc_edit.toPlainText().strip(),
        }

    def _normalized_original(self, key: str) -> str:
        value = self._original.get(key, "")
        if key == "tags":
            return ", ".join(p.strip() for p in value.replace("，", ",").split(",") if p.strip())
        return value

    def is_dirty(self) -> bool:
        if self.media is None:
            return False
        values = self._current_values()
        return any(values[k] != self._normalized_original(k) for k in values)

    def _update_dirty_state(self) -> None:
        has_media = self.media is not None
        valid_title = bool(self.title_edit.text().strip())
        self.form_error.setVisible(has_media and not valid_title)
        dirty = self.is_dirty()
        self.dirty_label.setText("有未保存的修改" if dirty else "")
        self.save_btn.setEnabled(has_media and dirty and valid_title)
        self.discard_btn.setEnabled(has_media and dirty)
        self.play_btn.setEnabled(has_media)
        self.restart_btn.setEnabled(has_media)
        self.reveal_btn.setEnabled(has_media)
        self.cover_btn.setEnabled(has_media)
        self._set_buttons_enabled(has_media)

    def _set_buttons_enabled(self, enabled: bool) -> None:
        self.play_btn.setEnabled(enabled)
        self.restart_btn.setEnabled(enabled)
        self.reveal_btn.setEnabled(enabled)
        self.cover_btn.setEnabled(enabled)
        self.save_btn.setEnabled(enabled and self.is_dirty() and bool(self.title_edit.text().strip()))
        self.discard_btn.setEnabled(enabled and self.is_dirty())
        self.title_edit.setReadOnly(not enabled)
        self.author_edit.setReadOnly(not enabled)
        self.tags_edit.setReadOnly(not enabled)
        self.desc_edit.setReadOnly(not enabled)

    def start_edit(self) -> None:
        self.title_edit.setFocus(Qt.FocusReason.OtherFocusReason)
        self.title_edit.selectAll()
        self.scroll.ensureWidgetVisible(self.title_edit, 0, 20)

    def save(self) -> bool:
        if self.media is None or self.media.get("id") is None:
            return False
        values = self._current_values()
        if not values["title"]:
            self.form_error.show()
            self.title_edit.setFocus()
            return False
        try:
            self.repo.update_manual_metadata(
                int(self.media["id"]), title=values["title"], author=values["author"],
                description=values["description"], tags=values["tags"],
            )
        except Exception as exc:  # pragma: no cover - UI safety
            self.notify.emit(f"保存失败：{exc}", "error")
            return False
        media = self.repo.get_media(int(self.media["id"])) or self.media
        self.media = media
        self._loading = True
        self._original = {
            "title": str(media.get("title") or values["title"]),
            "author": str(media.get("author") or ""),
            "tags": str(media.get("tags") or ""),
            "description": str(media.get("description") or ""),
        }
        self.title_display.setText(values["title"])
        self.desc_counter.setText(f"{len(values['description'])} / 500")
        self._loading = False
        self._rebuild_tag_preview(values["tags"])
        self._update_dirty_state()
        self.mediaUpdated.emit(int(media["id"]))
        self.notify.emit("视频信息已保存", "success")
        return True

    def _discard_changes(self) -> None:
        if self.media is None:
            return
        title = self._original.get("title", "")
        self._loading = True
        self.title_edit.setText(title)
        self.author_edit.setText(self._original.get("author", ""))
        self.tags_edit.setText(self._original.get("tags", ""))
        self.desc_edit.setPlainText(self._original.get("description", ""))
        self._loading = False
        self.desc_counter.setText(f"{len(self.desc_edit.toPlainText())} / 500")
        self.title_display.setText(title or "未命名视频")
        self._rebuild_tag_preview(self._original.get("tags", ""))
        self._update_dirty_state()

    # --------------------------------------------------------------- actions
    def _request_play(self) -> None:
        if self.media:
            self.playRequested.emit(int(self.media["id"]))

    def _request_restart(self) -> None:
        if self.media:
            self.playFromStartRequested.emit(int(self.media["id"]))

    def _request_regenerate_cover(self) -> None:
        if self.media:
            self.regenerateCoverRequested.emit(int(self.media["id"]))

    def _request_reveal(self) -> None:
        if self.media:
            self.revealRequested.emit(int(self.media["id"]))

    def reload_after_cover(self) -> None:
        if self.media:
            media = self.repo.get_media(int(self.media["id"]))
            if media:
                self.media = media
                self.covers.invalidate(media.get("thumb"))
                pixmap = self.covers.get(media)
                self.cover.set_cover(pixmap if pixmap is not None else QPixmap())

    def request_back(self, force: bool = False) -> None:
        if not force and self.is_dirty() and self.media is not None:
            box = QMessageBox(self)
            box.setWindowTitle("尚未保存")
            box.setIcon(QMessageBox.Icon.Question)
            box.setText("当前视频信息有未保存的修改。")
            box.setInformativeText("要保存这些修改吗？")
            save_btn = box.addButton("保存修改", QMessageBox.ButtonRole.AcceptRole)
            discard_btn = box.addButton("放弃修改", QMessageBox.ButtonRole.DestructiveRole)
            cancel_btn = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(save_btn)
            box.setEscapeButton(cancel_btn)
            box.exec()
            clicked = box.clickedButton()
            if clicked is cancel_btn:
                return
            if clicked is save_btn and not self.save():
                return
            if clicked is discard_btn:
                self._discard_changes()
        self.backRequested.emit()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.request_back()
            event.accept()
            return
        if event.matches(QKeySequence.StandardKey.Save):
            self.save()
            event.accept()
            return
        super().keyPressEvent(event)

    # -------------------------------------------------------------- painting
    def paintEvent(self, event):
        from PySide6.QtGui import QColor, QPainter

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        tokens = active_theme()
        tint = QColor(5, 7, 12, 120) if tokens.is_dark else QColor(236, 240, 246, 145)
        painter.fillRect(self.rect(), tint)

    def refresh_theme(self) -> None:
        tokens = active_theme()
        self.panel.refresh_theme()
        if self.media:
            self._rebuild_tag_preview(self.tags_edit.text())
        for child in self.findChildren(QWidget):
            if hasattr(child, "refresh_theme"):
                try:
                    child.refresh_theme()
                except Exception:
                    pass
        self.update()
