"""Settings page: appearance, library, playback, hotkeys and about."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

from PySide6 import __version__ as pyside_version
from PySide6.QtCore import (
    QEasingCurve,
    QPointF,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QUrl,
    Signal,
    Property,
    qVersion,
)
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QFont,
    QFontMetrics,
    QKeySequence,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .anim import animate_property
from .icons import make_pixmap
from . import __version__
from .paths import find_tool
from .scanner import validate_extension_setting
from .settings import (
    DEFAULTS,
    DEFAULT_HOTKEYS,
    EXTENSION_DEFAULTS,
    HOTKEY_LABELS,
)
from .theme import (
    GLASS_LEVELS,
    THEME_ORDER,
    active_theme,
    active_theme_key,
    set_active_theme,
    theme_by_key,
    with_alpha,
    motion_enabled,
)
from .utils import format_size, middle_elide
from .widgets import (
    ChipButton,
    GlassPanel,
    IconButton,
    PillButton,
    ToggleSwitch,
    make_label,
    set_font,
)


THEME_DESCRIPTIONS = {
    "day": "明亮通透",
    "night": "深夜沉浸",
    "forest": "静谧自然",
}

ROOT_DEPTH_OPTIONS: list[tuple[int, str]] = [
    *[(depth, f"{depth} 层子目录") for depth in range(1, 11)],
    (0, "全部子目录"),
]


def _portable_sequence(sequence: str) -> str:
    return QKeySequence(sequence).toString(QKeySequence.SequenceFormat.PortableText)


class HotkeyButton(PillButton):
    """Small pill that records one key sequence when clicked.

    While capturing, keyboard input is consumed by the button's ``keyPressEvent``
    (not by a QKeySequenceEdit), so global ``QShortcut`` objects must be paused
    by the owner via the captureStarted/captureFinished signals.
    """

    captured = Signal(str)
    captureStarted = Signal()
    captureFinished = Signal()

    _MODIFIER_KEYS = {
        Qt.Key.Key_Shift,
        Qt.Key.Key_Control,
        Qt.Key.Key_Alt,
        Qt.Key.Key_Meta,
        Qt.Key.Key_AltGr,
        Qt.Key.Key_CapsLock,
        Qt.Key.Key_NumLock,
        Qt.Key.Key_ScrollLock,
    }

    def __init__(self, sequence: str, parent=None, *, tooltip: str = "点击后按下新的快捷键"):
        super().__init__(sequence or "未设置", parent, variant="glass", height=30, min_width=122,
                         tooltip=tooltip)
        self._capturing = False
        self._before = sequence
        self._default_tooltip = tooltip
        self.setAccessibleName(f"快捷键：{sequence}")
        self.clicked.connect(self._toggle_capture)

    def isCapturing(self) -> bool:
        return self._capturing

    def _toggle_capture(self) -> None:
        if self._capturing:
            self._finish_capture()
        else:
            self._begin_capture()

    def _begin_capture(self) -> None:
        self._capturing = True
        self._before = self.text()
        self.setText("按下快捷键…")
        self.set_variant("accent")
        self.setToolTip("按下新的快捷键，Esc 取消，点击按钮也可取消")
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        self.captureStarted.emit()

    def _finish_capture(self, sequence: str | None = None) -> None:
        if not self._capturing:
            return
        self._capturing = False
        self.set_variant("glass")
        self.setToolTip(self._default_tooltip)
        self.setText(sequence if sequence else self._before)
        self.captureFinished.emit()
        if sequence:
            self.captured.emit(sequence)

    def keyPressEvent(self, event) -> None:
        if not self._capturing:
            super().keyPressEvent(event)
            return
        key = event.key()
        modifiers = event.modifiers()
        event.accept()
        if key == Qt.Key.Key_Escape and modifiers == Qt.KeyboardModifier.NoModifier:
            self._finish_capture()
            return
        if key in self._MODIFIER_KEYS:
            return
        if key == Qt.Key.Key_unknown:
            return
        if key in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            return
        if modifiers & Qt.KeyboardModifier.KeypadModifier:
            return
        sequence = QKeySequence(event.keyCombination()).toString(
            QKeySequence.SequenceFormat.PortableText
        )
        if sequence:
            self._finish_capture(sequence)

    def focusOutEvent(self, event) -> None:
        if self._capturing:
            self._finish_capture()
        super().focusOutEvent(event)


class ThemeCard(QAbstractButton):
    """Clickable theme swatch with a miniature preview of the material."""

    def __init__(self, key: str, parent=None):
        super().__init__(parent)
        self.key = key
        self._hover = 0.0
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFixedHeight(132)
        self.setMinimumWidth(160)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setAccessibleName(f"{theme_by_key(key).label}主题")
        self._label = theme_by_key(key).label

    def _get_hover(self) -> float:
        return self._hover

    def _set_hover(self, value: float) -> None:
        self._hover = float(value)
        self.update()

    hoverProgress = Property(float, _get_hover, _set_hover)

    def enterEvent(self, event):
        animate_property(self, b"hoverProgress", 1.0, 150)
        super().enterEvent(event)

    def leaveEvent(self, event):
        animate_property(self, b"hoverProgress", 0.0, 170)
        super().leaveEvent(event)

    def sizeHint(self) -> QSize:
        return QSize(196, 132)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        theme = theme_by_key(self.key)
        current = active_theme()
        rect = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
        path = QPainterPath()
        path.addRoundedRect(rect, 16, 16)
        painter.fillPath(path, with_alpha(current.glass, 0.52 + 0.12 * self._hover))
        border = current.accent if self.isChecked() else with_alpha(current.secondary, 0.28 + 0.2 * self._hover)
        painter.setPen(QPen(border, 2.0 if self.isChecked() else 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)

        # Miniature scene.
        preview = QRectF(rect.left() + 12, rect.top() + 10, rect.width() - 24, 72)
        ppath = QPainterPath()
        ppath.addRoundedRect(preview, 11, 11)
        painter.save()
        painter.setClipPath(ppath)
        grad = QLinearGradient(preview.topLeft(), preview.bottomRight())
        grad.setColorAt(0.0, theme.bg_start)
        grad.setColorAt(1.0, theme.bg_end)
        painter.fillRect(preview, grad)
        for i, blob in enumerate(theme.blobs):
            col = QColor(blob)
            col.setAlpha(min(255, int(col.alpha() * 0.95)))
            cx = preview.left() + preview.width() * (0.2 + 0.36 * i)
            cy = preview.top() + preview.height() * (0.26 + 0.22 * i)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(col)
            painter.drawEllipse(QPointF(cx, cy), preview.height() * 0.36, preview.height() * 0.36)
        # Tiny glass pane with a play glyph.
        pane = QRectF(preview.left() + 12, preview.top() + 16, preview.width() - 24, preview.height() - 32)
        painter.setPen(QPen(with_alpha(theme.glass_border, 0.8), 1.0))
        painter.setBrush(with_alpha(theme.glass, 0.70))
        painter.drawRoundedRect(pane, 9, 9)
        radius = 9.0
        center = QPointF(pane.center().x(), pane.center().y())
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(theme.accent)
        painter.drawEllipse(center, radius, radius)
        play = make_pixmap("play", theme.on_accent, 9)
        painter.drawPixmap(center - QPointF(4.5, 4.5), play)
        painter.restore()

        # Name + description.
        name_font = painter.font()
        name_font.setPixelSize(13)
        name_font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(name_font)
        painter.setPen(current.primary)
        painter.drawText(QRectF(rect.left() + 14, preview.bottom() + 8, rect.width() - 50, 20),
                         Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, theme.label)
        desc_font = painter.font()
        desc_font.setPixelSize(11)
        desc_font.setWeight(QFont.Weight.Normal)
        painter.setFont(desc_font)
        painter.setPen(current.secondary)
        painter.drawText(QRectF(rect.left() + 14, preview.bottom() + 26, rect.width() - 50, 16),
                         Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                         THEME_DESCRIPTIONS.get(self.key, ""))
        # Selection check circle.
        circle = QRectF(rect.right() - 30, preview.bottom() + 11, 18, 18)
        painter.setPen(QPen(current.accent if self.isChecked() else with_alpha(current.secondary, 0.45), 1.4))
        painter.setBrush(with_alpha(current.accent, 0.95) if self.isChecked() else Qt.BrushStyle.NoBrush)
        painter.drawEllipse(circle)
        if self.isChecked():
            check = make_pixmap("check", current.on_accent, 10)
            painter.drawPixmap(circle.center() - QPointF(5, 5), check)
        if self.hasFocus():
            painter.setPen(QPen(current.accent, 2.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            fpath = QPainterPath()
            fpath.addRoundedRect(rect.adjusted(2, 2, -2, -2), 14, 14)
            painter.drawPath(fpath)


_FFMPEG_SUMMARY: str | None = None


def _ffmpeg_summary() -> str:
    """Version of the bundled/optional CLI FFmpeg, queried once."""
    global _FFMPEG_SUMMARY
    if _FFMPEG_SUMMARY is not None:
        return _FFMPEG_SUMMARY
    exe = find_tool("ffmpeg")
    if not exe:
        _FFMPEG_SUMMARY = "未检测到 ffmpeg（封面生成可能受限）"
        return _FFMPEG_SUMMARY
    try:
        result = subprocess.run(
            [str(exe), "-version"],
            capture_output=True,
            text=True,
            timeout=4,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )
        first = (result.stdout or "").splitlines()[0] if (result.stdout or "").strip() else ""
        first = first.split(" Copyright")[0].strip()
        _FFMPEG_SUMMARY = first or f"已检测到：{Path(exe).name}"
    except (OSError, subprocess.SubprocessError):
        _FFMPEG_SUMMARY = f"已检测到：{Path(exe).name}"
    return _FFMPEG_SUMMARY


class SettingsPage(QWidget):
    """All local settings, stored in the SQLite settings table."""

    themeChanged = Signal(str)
    glassChanged = Signal()
    playerSettingsChanged = Signal()
    preferencesChanged = Signal()
    rootsChanged = Signal()
    extensionsChanged = Signal()
    addFolderRequested = Signal()
    hotkeysChanged = Signal()
    hotkeyCaptureStarted = Signal()
    hotkeyCaptureFinished = Signal()
    notify = Signal(str, str)

    def __init__(self, repo, settings, covers, parent=None):
        super().__init__(parent)
        self.repo = repo
        self.settings = settings
        self.covers = covers
        self._loading = False
        self._scan_depth_remember = 3
        self.theme_cards: dict[str, ThemeCard] = {}
        self.glass_buttons: dict[str, ChipButton] = {}
        self.behavior_buttons: dict[str, ChipButton] = {}
        self.hotkey_buttons: dict[str, HotkeyButton] = {}
        self.root_rows: list[QWidget] = []
        self._data_dir = Path(self.repo.db.path).resolve().parent
        self._volume_timer = QTimer(self)
        self._volume_timer.setSingleShot(True)
        self._volume_timer.setInterval(120)
        self._volume_timer.timeout.connect(self._commit_volume)
        self._cache_limit_timer = QTimer(self)
        self._cache_limit_timer.setSingleShot(True)
        self._cache_limit_timer.setInterval(350)
        self._cache_limit_timer.timeout.connect(self._apply_cache_limit)
        self._build_ui()

    # ------------------------------------------------------------------ UI
    def _section(self, title: str, subtitle: str = "") -> tuple[GlassPanel, QVBoxLayout]:
        panel = GlassPanel(self, radius=20, shadow=True, shadow_strength=0.7, margin=20, spacing=10)
        layout = panel.content_layout()
        layout.addWidget(make_label(title, px=15, weight=QFont.Weight.DemiBold))
        if subtitle:
            desc = make_label(subtitle, role="secondary", px=12)
            desc.setWordWrap(True)
            layout.addWidget(desc)
        return panel, layout

    def _row(self, title: str, desc: str, control: QWidget | None = None) -> QWidget:
        row = QWidget(self)
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 2, 0, 2)
        h.setSpacing(16)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        texts.addWidget(make_label(title, px=13, weight=QFont.Weight.Medium))
        if desc:
            d = make_label(desc, role="secondary", px=11)
            d.setWordWrap(True)
            texts.addWidget(d)
        h.addLayout(texts, 1)
        if control is not None:
            h.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
        return row

    def _segmented(self, options: list[tuple[str, str]]) -> tuple[QWidget, dict[str, ChipButton]]:
        host = QWidget(self)
        h = QHBoxLayout(host)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(2)
        buttons: dict[str, ChipButton] = {}
        for value, label in options:
            btn = ChipButton(label, host, height=30)
            buttons[value] = btn
            h.addWidget(btn)
        return host, buttons

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(26, 46, 26, 12)
        root.setSpacing(10)
        header = QHBoxLayout()
        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        title = make_label("设置", px=27, weight=QFont.Weight.Bold)
        title.setStyleSheet("font-weight: 700;")
        text_col.addWidget(title)
        text_col.addWidget(make_label("所有偏好仅保存在本机，不需要联网。", role="secondary", px=13))
        header.addLayout(text_col)
        header.addStretch(1)
        header.addSpacing(100)
        root.addLayout(header)

        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self.scroll.viewport().setAutoFillBackground(False)
        body = QWidget(self.scroll)
        body.setObjectName("SettingsBody")
        body.setStyleSheet("QWidget#SettingsBody { background: transparent; }")
        self.scroll.setWidget(body)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 4, 8, 14)
        layout.setSpacing(14)

        # ---------------- Appearance
        panel, col = self._section("外观", "主题切换即时生效；玻璃材质只影响面板透明度，不影响功能。")
        cards = QHBoxLayout()
        cards.setSpacing(10)
        for key in THEME_ORDER:
            card = ThemeCard(key, panel)
            card.clicked.connect(lambda checked=False, k=key: self._select_theme(k))
            cards.addWidget(card)
            self.theme_cards[key] = card
        col.addLayout(cards)
        glass_host, self.glass_buttons = self._segmented(
            [(key, value[0]) for key, value in GLASS_LEVELS.items()]
        )
        for key, btn in self.glass_buttons.items():
            btn.clicked.connect(lambda checked=False, k=key: self._select_glass(k))
        col.addWidget(self._row("玻璃不透明度", "清透更轻盈，浓郁更沉稳。", glass_host))
        self.anim_switch = ToggleSwitch(panel, tooltip="开启或关闭界面过渡动画")
        self.anim_switch.toggled.connect(self._set_animations)
        col.addWidget(self._row("界面动画", "关闭后光效、位移与缩放会立即停止，跨主题切换没有过渡动画；系统“减少动画”设置优先。",
                                self.anim_switch))
        layout.addWidget(panel)

        # ---------------- Library, scanning, cache
        panel, col = self._section("媒体库", "新添加的媒体会保存在本机数据库；封面由本机生成。")
        scan_host = QWidget(panel)
        scan_h = QHBoxLayout(scan_host)
        scan_h.setContentsMargins(0, 0, 0, 0)
        scan_h.setSpacing(8)
        self.scan_depth_spin = QSpinBox(scan_host)
        self.scan_depth_spin.setRange(1, 10)
        self.scan_depth_spin.setSuffix(" 层")
        self.scan_depth_spin.setFixedWidth(96)
        self.scan_depth_spin.valueChanged.connect(self._scan_depth_changed)
        scan_h.addWidget(self.scan_depth_spin)
        self.unlimited_depth_switch = ToggleSwitch(scan_host, tooltip="扫描所有子目录，不限制深度")
        self.unlimited_depth_switch.toggled.connect(self._unlimited_depth_toggled)
        scan_h.addWidget(self.unlimited_depth_switch)
        scan_h.addWidget(make_label("不限深度", role="secondary", px=11))
        col.addWidget(self._row("新增目录的默认扫描深度", "深度越大扫描时间越长；每个已添加的目录可在下方单独调整。", scan_host))

        self.ext_edit = QLineEdit(panel)
        self.ext_edit.setPlaceholderText("mp4, mkv, webm …")
        self.ext_edit.setAccessibleName("支持的视频扩展名")
        self.ext_edit.setMinimumWidth(300)
        self.ext_edit.editingFinished.connect(self._extensions_edited)
        self.ext_error = make_label("", role="danger", px=11)
        self.ext_reset_btn = PillButton("恢复默认", panel, variant="glass", height=32)
        self.ext_reset_btn.clicked.connect(self._reset_extensions)
        ext_controls = QWidget(panel)
        ext_h = QHBoxLayout(ext_controls)
        ext_h.setContentsMargins(0, 0, 0, 0)
        ext_h.setSpacing(6)
        ext_h.addWidget(self.ext_edit)
        ext_h.addWidget(self.ext_reset_btn)
        col.addWidget(self._row("支持的视频扩展名", "用逗号分隔、不需要点号；保存后会自动重新扫描已添加的目录。", ext_controls))
        col.addWidget(self.ext_error)

        # Watch folders live inside the media-library card.
        col.addWidget(make_label("扫描目录", px=13, weight=QFont.Weight.DemiBold))
        roots_desc = make_label("每个目录独立保存递归深度；移除目录不会删除源文件。", role="secondary", px=11)
        roots_desc.setWordWrap(True)
        col.addWidget(roots_desc)
        head_row = QHBoxLayout()
        head_row.addStretch(1)
        self.add_folder_btn = PillButton("添加文件夹", panel, icon_name="folder_add", variant="accent", height=32)
        self.add_folder_btn.clicked.connect(self.addFolderRequested.emit)
        head_row.addWidget(self.add_folder_btn)
        col.addLayout(head_row)
        self.roots_host = QWidget(panel)
        self.roots_layout = QVBoxLayout(self.roots_host)
        self.roots_layout.setContentsMargins(0, 0, 0, 0)
        self.roots_layout.setSpacing(6)
        col.addWidget(self.roots_host)

        self.cache_spin = QSpinBox(panel)
        self.cache_spin.setRange(1, 50)
        self.cache_spin.setSuffix(" GB")
        self.cache_spin.setFixedWidth(110)
        self.cache_spin.valueChanged.connect(self._cache_limit_changed)
        col.addWidget(self._row("封面缓存上限", "仅限制自动生成的缩略图占用空间，不会删除视频文件。", self.cache_spin))
        cache_row = QWidget(panel)
        cache_h = QHBoxLayout(cache_row)
        cache_h.setContentsMargins(0, 0, 0, 0)
        cache_h.setSpacing(12)
        self.cache_usage_label = make_label("", role="secondary", px=12)
        cache_h.addWidget(self.cache_usage_label)
        cache_h.addStretch(1)
        self.clean_cache_btn = PillButton("清理封面缓存", panel, icon_name="delete", variant="glass", height=32)
        self.clean_cache_btn.clicked.connect(self._clean_cache)
        cache_h.addWidget(self.clean_cache_btn)
        col.addWidget(self._row("当前缓存占用", "清理先移除不再引用的旧封面；超过上限时再淘汰最久未使用的封面，不会删除视频文件。", cache_row))
        layout.addWidget(panel)

        # ---------------- Playback
        panel, col = self._section("播放", "大部分设置会立即生效；硬件解码开关从下一次播放开始生效。")
        behavior_host, self.behavior_buttons = self._segmented([
            ("play", "单击卡片直接播放"),
            ("details", "单击卡片打开详情"),
        ])
        for key, btn in self.behavior_buttons.items():
            btn.clicked.connect(lambda checked=False, k=key: self._select_behavior(k))
        col.addWidget(self._row("单击媒体卡片时", "双击详情页中的记录仍可返回查看；键盘 Enter 同样遵循此设置。", behavior_host))

        vol_host = QWidget(panel)
        vol_h = QHBoxLayout(vol_host)
        vol_h.setContentsMargins(0, 0, 0, 0)
        vol_h.setSpacing(10)
        self.volume_slider = QSlider(Qt.Orientation.Horizontal, vol_host)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setFixedWidth(200)
        self.volume_slider.setAccessibleName("默认音量")
        self.volume_slider.valueChanged.connect(self._volume_changed)
        self.volume_value = make_label("80%", role="secondary", px=12)
        self.volume_value.setMinimumWidth(38)
        self.volume_value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        vol_h.addWidget(self.volume_slider)
        vol_h.addWidget(self.volume_value)
        col.addWidget(self._row("默认音量", "同时会应用到当前正在播放的视频。", vol_host))

        self.resume_switch = ToggleSwitch(panel, tooltip="再次打开同一个视频时，从上次停下的位置继续")
        self.resume_switch.toggled.connect(lambda checked: self._set_player_bool("resume_on_start", checked))
        col.addWidget(self._row("恢复上次播放位置", "重新打开视频时从上次停下的地方继续。", self.resume_switch))
        self.save_on_exit_switch = ToggleSwitch(panel, tooltip="退出或切换视频时保存进度")
        self.save_on_exit_switch.toggled.connect(lambda checked: self._set_player_bool("save_on_exit", checked))
        col.addWidget(self._row("退出时保存播放进度", "关闭软件、切换视频或返回媒体库时自动记住进度。", self.save_on_exit_switch))
        self.auto_play_switch = ToggleSwitch(panel, tooltip="播放结束后自动播放下一个视频")
        self.auto_play_switch.toggled.connect(lambda checked: self._set_player_bool("auto_play_next", checked))
        col.addWidget(self._row("自动播放下一个", "当前视频自然播放结束后，自动播放媒体库中的下一个视频。", self.auto_play_switch))
        self.hw_switch = ToggleSwitch(panel, tooltip="从下一次播放开始生效")
        self.hw_switch.toggled.connect(lambda checked: self._set_player_bool("hw_decode", checked))
        col.addWidget(self._row("硬件解码", "默认开启。关闭后从下一次播放开始使用软件解码，不会中断当前正在播放的视频。", self.hw_switch))
        layout.addWidget(panel)

        # ---------------- Hotkeys (editable)
        panel, col = self._section(
            "快捷键",
            "点击快捷键即可重新录制；与其他动作冲突时会自动交换。录制期间全局快捷键会暂时停用，Esc 或点击别处可取消。",
        )
        hotkey_head = QHBoxLayout()
        hotkey_head.addStretch(1)
        self.hotkey_reset_btn = PillButton("恢复默认", panel, icon_name="restart", variant="glass", height=30)
        self.hotkey_reset_btn.clicked.connect(self._reset_hotkeys)
        hotkey_head.addWidget(self.hotkey_reset_btn)
        col.addLayout(hotkey_head)
        self.hotkeys_grid = QGridLayout()
        self.hotkeys_grid.setHorizontalSpacing(10)
        self.hotkeys_grid.setVerticalSpacing(7)
        self.hotkeys_grid.setColumnStretch(1, 1)
        self.hotkeys_grid.setColumnStretch(3, 1)
        col.addLayout(self.hotkeys_grid)
        layout.addWidget(panel)

        # ---------------- About
        panel, col = self._section("关于", "完全离线运行：播放记录、设置与封面只保存在本机。")
        version_label = make_label(f"GlassPlayer {__version__}", px=12)
        version_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        version_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        col.addWidget(self._row("版本", "本地优先、无网络功能的玻璃质感桌面视频播放器。", version_label))
        self.components_label = make_label("", role="secondary", px=11, wrap=True, selectable=True)
        self.components_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.components_label.setMinimumWidth(360)
        col.addWidget(self._row("组件版本", "界面框架、播放后端及本机 FFmpeg。", self.components_label))
        log_row = QWidget(panel)
        log_h = QHBoxLayout(log_row)
        log_h.setContentsMargins(0, 0, 0, 0)
        log_h.setSpacing(10)
        self.log_dir_label = make_label("", role="secondary", px=11, selectable=True)
        self.log_dir_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        log_h.addWidget(self.log_dir_label)
        self.open_log_btn = PillButton("打开日志目录", panel, icon_name="folder", variant="glass", height=30)
        self.open_log_btn.clicked.connect(self._open_log_directory)
        log_h.addWidget(self.open_log_btn)
        col.addWidget(self._row("日志目录", "遇到问题时可以打开该目录；glassplayer.log 中记录了启动与异常信息。", log_row))
        layout.addWidget(panel)
        layout.addStretch(1)

        root.addWidget(self.scroll, 1)

    # ------------------------------------------------------------- syncing
    def showEvent(self, event):
        super().showEvent(event)
        self.reload()

    def reload(self) -> None:
        self._loading = True
        try:
            s = self.settings
            theme_key = str(s.get("theme", "day"))
            if theme_key not in self.theme_cards:
                theme_key = "day"
            for key, card in self.theme_cards.items():
                card.setChecked(key == theme_key)
            glass = str(s.get("glass_level", "standard"))
            if glass not in self.glass_buttons:
                glass = "standard"
            for key, btn in self.glass_buttons.items():
                btn.setChecked(key == glass)
            self.anim_switch.setChecked(bool(s.get("animations", True)))
            self.anim_switch.setEnabled(motion_enabled() or not bool(s.get("animations", True)))
            behavior = str(s.get("click_behavior", "play"))
            if behavior not in self.behavior_buttons:
                behavior = "play"
            for key, btn in self.behavior_buttons.items():
                btn.setChecked(key == behavior)

            depth = int(s.get("scan_depth", 3) or 0)
            if depth <= 0:
                self.unlimited_depth_switch.setChecked(True)
                self.scan_depth_spin.setValue(max(1, self._scan_depth_remember))
                self.scan_depth_spin.setEnabled(False)
            else:
                self._scan_depth_remember = depth
                self.unlimited_depth_switch.setChecked(False)
                self.scan_depth_spin.setValue(depth)
                self.scan_depth_spin.setEnabled(True)

            self.ext_edit.setText(str(s.get("extensions", EXTENSION_DEFAULTS)))
            self.ext_error.setText("")

            self.volume_slider.setValue(max(0, min(100, int(s.get("volume", 80) or 0))))
            self.volume_value.setText(f"{self.volume_slider.value()}%")
            self.resume_switch.setChecked(bool(s.get("resume_on_start", True)))
            self.save_on_exit_switch.setChecked(bool(s.get("save_on_exit", True)))
            self.auto_play_switch.setChecked(bool(s.get("auto_play_next", True)))
            self.hw_switch.setChecked(bool(s.get("hw_decode", True)))
            self.cache_spin.setValue(max(1, min(50, int(s.get("cache_limit_gb", 2) or 2))))
        finally:
            self._loading = False
        self._load_roots()
        self._load_hotkeys()
        self._update_cache_usage()
        self._update_about()

    def _load_roots(self) -> None:
        for row in self.root_rows:
            row.setParent(None)
            row.deleteLater()
        self.root_rows.clear()
        try:
            roots = self.repo.list_roots()
        except Exception:
            roots = []
        if not roots:
            empty = make_label("还没有扫描目录。点击右上角“添加文件夹”开始建立本地媒体库。",
                               role="secondary", px=12)
            empty.setWordWrap(True)
            self.roots_layout.addWidget(empty)
            self.root_rows.append(empty)
            return
        for root in roots:
            container = GlassPanel(self.roots_host, radius=12, shadow=False, margin=0, spacing=0)
            container.setFixedHeight(50)
            h = QHBoxLayout()
            h.setContentsMargins(12, 6, 8, 6)
            h.setSpacing(8)
            container.content_layout().addLayout(h)
            path = str(root.get("path") or "")
            label = make_label(middle_elide(path, 58), px=12, weight=QFont.Weight.Medium)
            label.setToolTip(path)
            h.addWidget(label, 1)
            combo = QComboBox(container)
            combo.setFixedWidth(140)
            combo.setAccessibleName("递归深度")
            for value, text in ROOT_DEPTH_OPTIONS:
                combo.addItem(text, value)
            depth = int(root.get("depth", 3) or 0)
            index = combo.findData(depth)
            if index < 0:
                index = combo.findData(3)
            combo.setCurrentIndex(index)
            root_id = int(root["id"])
            combo.currentIndexChanged.connect(
                lambda _=0, rid=root_id, c=combo: self._root_depth_changed(rid, int(c.currentData() or 0))
            )
            h.addWidget(combo)
            remove = IconButton("delete", container, size=30, tooltip="移除这个扫描目录",
                                variant="plain", icon_role="secondary")
            remove.clicked.connect(lambda checked=False, rid=root_id, p=path: self._remove_root(rid, p))
            h.addWidget(remove)
            self.roots_layout.addWidget(container)
            self.root_rows.append(container)

    def _load_hotkeys(self) -> None:
        while self.hotkeys_grid.count():
            item = self.hotkeys_grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                # deleteLater() alone leaves the removed pill visible at its
                # former geometry until the next deferred-delete pass.  Hide
                # and detach it now so a reload can never paint a stale
                # shortcut over the card header.
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        self.hotkey_buttons.clear()
        hotkeys = self.settings.hotkeys()
        for i, action in enumerate(DEFAULT_HOTKEYS):
            label = HOTKEY_LABELS.get(action, action)
            row = i // 2
            pair = i % 2
            name = make_label(label, role="secondary", px=12)
            button = HotkeyButton(
                str(hotkeys.get(action, DEFAULT_HOTKEYS[action])),
                self,
                tooltip=f"点击修改“{label}”的快捷键",
            )
            button.captured.connect(lambda sequence, a=action: self._hotkey_captured(a, sequence))
            button.captureStarted.connect(self.hotkeyCaptureStarted.emit)
            button.captureFinished.connect(self.hotkeyCaptureFinished.emit)
            self.hotkey_buttons[action] = button
            self.hotkeys_grid.addWidget(name, row, pair * 2)
            self.hotkeys_grid.addWidget(button, row, pair * 2 + 1)

    def _update_cache_usage(self) -> None:
        directory = Path(self.covers.thumbs_dir)
        total = 0
        count = 0
        try:
            for file in directory.iterdir():
                if file.is_file():
                    total += file.stat().st_size
                    count += 1
        except OSError:
            pass
        self.cache_usage_label.setText(f"{format_size(total)}  ·  {count} 个封面文件")

    def _update_about(self) -> None:
        self.components_label.setText(
            f"Python {sys.version.split()[0]} · PySide6 {pyside_version} · Qt {qVersion()}\n"
            f"Qt Multimedia (FFmpeg) · {_ffmpeg_summary()}"
        )
        self.log_dir_label.setText(middle_elide(str(self._data_dir), 46))
        self.log_dir_label.setToolTip(str(self._data_dir))

    # -------------------------------------------------------------- handlers
    def _select_theme(self, key: str) -> None:
        if key not in self.theme_cards:
            return
        for k, card in self.theme_cards.items():
            card.setChecked(k == key)
        self.settings.set("theme", key)
        self.settings.apply_runtime()
        self.themeChanged.emit(key)

    def _select_glass(self, key: str) -> None:
        if key not in self.glass_buttons:
            return
        for k, btn in self.glass_buttons.items():
            btn.setChecked(k == key)
        self.settings.set("glass_level", key)
        self.settings.apply_runtime()
        self.glassChanged.emit()

    def _set_animations(self, checked: bool) -> None:
        if self._loading:
            return
        self.settings.set("animations", bool(checked))
        self.settings.apply_runtime()
        self.preferencesChanged.emit()

    def _select_behavior(self, key: str) -> None:
        for k, btn in self.behavior_buttons.items():
            btn.setChecked(k == key)
        self.settings.set("click_behavior", key)
        self.preferencesChanged.emit()

    def _scan_depth_changed(self, value: int) -> None:
        if self._loading:
            return
        self._scan_depth_remember = value
        if not self.unlimited_depth_switch.isChecked():
            self.settings.set("scan_depth", int(value))

    def _unlimited_depth_toggled(self, checked: bool) -> None:
        if self._loading:
            return
        self.scan_depth_spin.setEnabled(not checked)
        self.settings.set("scan_depth", 0 if checked else max(1, int(self.scan_depth_spin.value())))

    def _extensions_edited(self) -> None:
        if self._loading:
            return
        ok, error, normalized = validate_extension_setting(self.ext_edit.text())
        if not ok:
            self.ext_error.setText(error)
            return
        self.ext_error.setText("")
        if self.ext_edit.text() != normalized:
            self.ext_edit.blockSignals(True)
            self.ext_edit.setText(normalized)
            self.ext_edit.blockSignals(False)
        previous = str(self.settings.get("extensions", EXTENSION_DEFAULTS))
        self.settings.set("extensions", normalized)
        if normalized != previous:
            self.notify.emit("视频格式已更新，正在重新扫描媒体库", "info")
            self.extensionsChanged.emit()

    def _reset_extensions(self) -> None:
        previous = str(self.settings.get("extensions", EXTENSION_DEFAULTS))
        self.ext_edit.setText(EXTENSION_DEFAULTS)
        self.ext_error.setText("")
        self.settings.set("extensions", EXTENSION_DEFAULTS)
        if EXTENSION_DEFAULTS != previous:
            self.notify.emit("已恢复默认视频格式，正在重新扫描媒体库", "info")
            self.extensionsChanged.emit()

    def _root_depth_changed(self, root_id: int, depth: int) -> None:
        if self._loading:
            return
        try:
            self.repo.set_root_depth(root_id, int(depth))
        except Exception as exc:
            self.notify.emit(f"更新扫描深度失败：{exc}", "error")
            return
        self.rootsChanged.emit()

    def _remove_root(self, root_id: int, path: str) -> None:
        box = QMessageBox(self)
        box.setWindowTitle("移除扫描目录")
        box.setIcon(QMessageBox.Icon.Question)
        box.setText("要从媒体库中移除这个扫描目录吗？")
        box.setInformativeText(f"{path}\n\n只移除目录与媒体库记录的关联，不会删除源文件。")
        remove_btn = box.addButton("移除目录", QMessageBox.ButtonRole.DestructiveRole)
        cancel_btn = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel_btn)
        box.setEscapeButton(cancel_btn)
        box.exec()
        if box.clickedButton() is not remove_btn:
            return
        try:
            self.repo.remove_root(root_id)
        except Exception as exc:
            self.notify.emit(f"移除目录失败：{exc}", "error")
            return
        self._load_roots()
        self.rootsChanged.emit()
        self.notify.emit("已移除扫描目录", "success")

    def _volume_changed(self, value: int) -> None:
        self.volume_value.setText(f"{value}%")
        if self._loading:
            return
        self._volume_timer.start()

    def _commit_volume(self) -> None:
        self.settings.set("volume", int(self.volume_slider.value()))
        self.playerSettingsChanged.emit()

    def _set_player_bool(self, key: str, checked: bool) -> None:
        if self._loading:
            return
        self.settings.set(key, bool(checked))
        self.playerSettingsChanged.emit()

    def _cache_limit_changed(self, value: int) -> None:
        if self._loading:
            return
        self.settings.set("cache_limit_gb", int(value))
        self._cache_limit_timer.start()

    def _apply_cache_limit(self) -> None:
        self.enforce_cache_limit(notify=True)

    def enforce_cache_limit(self, *, notify: bool = False) -> tuple[int, int]:
        """Trim the thumbnail cache to the configured gigabyte limit.

        Unreferenced files go first; if those are not enough, the oldest
        referenced thumbnails are removed and their media rows fall back to
        generated placeholders.  Video files and history are never touched.
        """
        limit_bytes = max(1, int(self.settings.get("cache_limit_gb", 2) or 2)) * 1024**3
        directory = Path(self.covers.thumbs_dir)
        entries: list[tuple[float, int, Path]] = []
        try:
            for file in directory.iterdir():
                if not file.is_file():
                    continue
                try:
                    stat = file.stat()
                except OSError:
                    continue
                entries.append((stat.st_mtime, stat.st_size, file))
        except OSError:
            return 0, 0
        if not entries:
            if notify:
                self._update_cache_usage()
            return 0, 0

        entries.sort(key=lambda item: item[0])
        try:
            media = self.repo.list_media()
        except Exception:
            media = []
        stems: dict[str, list[int]] = {}
        for item in media:
            thumb = str(item.get("thumb") or "")
            if not thumb:
                continue
            try:
                media_id = int(item["id"])
            except (KeyError, TypeError, ValueError):
                continue
            stems.setdefault(Path(thumb).stem, []).append(media_id)

        total = sum(item[1] for item in entries)
        removed = 0
        freed = 0
        for _mtime, size, file in entries:
            if total <= limit_bytes:
                break
            for media_id in stems.pop(file.stem, []):
                try:
                    self.repo.update_media(media_id, thumb="")
                except Exception:
                    continue
            try:
                file.unlink()
            except OSError:
                continue
            removed += 1
            freed += size
            total -= size

        if removed:
            self.covers.clear()
            self._update_cache_usage()
        elif notify:
            self._update_cache_usage()
        if removed and notify:
            self.notify.emit(f"封面缓存已压缩到上限内，释放 {format_size(freed)}", "success")
        elif not removed and notify:
            self.notify.emit("封面缓存未超过当前上限", "info")
        return removed, freed

    def _remove_unreferenced_thumbs(self) -> tuple[int, int]:
        directory = Path(self.covers.thumbs_dir)
        try:
            referenced = {
                Path(str(m.get("thumb") or "")).stem
                for m in self.repo.list_media()
                if m.get("thumb")
            }
        except Exception:
            referenced = set()
        removed = 0
        freed = 0
        try:
            for file in directory.iterdir():
                if not file.is_file() or file.stem in referenced:
                    continue
                try:
                    size = file.stat().st_size
                    file.unlink()
                except OSError:
                    continue
                removed += 1
                freed += size
        except OSError:
            pass
        return removed, freed

    def _clean_cache(self) -> None:
        removed, freed = self._remove_unreferenced_thumbs()
        extra_removed, extra_freed = self.enforce_cache_limit(notify=False)
        removed += extra_removed
        freed += extra_freed
        self.covers.clear()
        self._update_cache_usage()
        if removed:
            self.notify.emit(f"已清理 {removed} 个旧封面，释放 {format_size(freed)}", "success")
        else:
            self.notify.emit("封面缓存已经是整洁的", "info")

    def _reset_hotkeys(self) -> None:
        self.settings.reset_hotkeys()
        self._load_hotkeys()
        self.hotkeysChanged.emit()
        self.notify.emit("快捷键已恢复默认", "success")

    def _hotkey_captured(self, action: str, sequence: str) -> None:
        new_sequence = _portable_sequence(sequence)
        if not new_sequence:
            self._load_hotkeys()
            return
        keys = self.settings.hotkeys()
        old_sequence = _portable_sequence(str(keys.get(action, DEFAULT_HOTKEYS.get(action, ""))))
        if new_sequence == old_sequence:
            return
        conflict = next(
            (
                other
                for other, value in keys.items()
                if other != action and _portable_sequence(str(value)) == new_sequence
            ),
            None,
        )
        if conflict is not None and old_sequence:
            self.settings.set_hotkey(conflict, old_sequence)
            self.settings.set_hotkey(action, new_sequence)
            self.notify.emit(
                f"“{HOTKEY_LABELS.get(conflict, conflict)}”与原快捷键已自动交换",
                "info",
            )
        else:
            self.settings.set_hotkey(action, new_sequence)
            self.notify.emit(f"已更新“{HOTKEY_LABELS.get(action, action)}”的快捷键", "success")
        self._load_hotkeys()
        self.hotkeysChanged.emit()

    def _open_log_directory(self) -> None:
        try:
            self._data_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self.notify.emit(f"无法创建日志目录：{exc}", "error")
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._data_dir))):
            self.notify.emit("无法打开日志目录", "error")

    def refresh_theme(self) -> None:
        for card in self.theme_cards.values():
            card.update()
        for child in self.findChildren(QWidget):
            if hasattr(child, "refresh_theme"):
                try:
                    child.refresh_theme()
                except Exception:
                    pass
        self._load_hotkeys()
        self.update()
