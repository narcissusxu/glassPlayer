"""Main window, page navigation, scanning orchestration and window chrome."""

from __future__ import annotations

import base64
import os
from collections import deque
from pathlib import Path
from typing import Any

from PySide6.QtCore import (
    Property,
    QAbstractAnimation,
    QByteArray,
    QEasingCurve,
    QEvent,
    QFile,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QKeySequence,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QButtonGroup,
    QFileDialog,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from . import icons, theme
from .covers import CoverCache
from .database import Database
from .detail_page import DetailPage
from .history_page import HistoryPage
from .library_page import LibraryPage
from .paths import open_in_explorer_select, resolve_data_dir
from .player_page import PlayerPage
from .qss import build_qss
from .repository import MediaRepository
from .scan_service import ScanService, ScanSource
from .settings import (
    DEFAULT_HOTKEYS,
    SettingsStore,
    detect_remote_session,
    extensions_list,
)
from .settings_page import SettingsPage
from .theme import active_theme, blend, motion_enabled, performance_mode, with_alpha
from .utils import format_duration, format_size
from .widgets import Toast


def _css(color: QColor) -> str:
    return f"rgba({color.red()},{color.green()},{color.blue()},{color.alphaF():.3f})"


def _set_text_color(label: QLabel, color: QColor) -> None:
    label.setStyleSheet(
        f"color: {_css(color)}; background: transparent; border: none; padding: 0;"
    )


def _make_label(text: str = "", *, size: int = 12, weight: QFont.Weight = QFont.Weight.Normal,
                color: QColor | None = None, spacing: float = 0.0,
                letter_spacing: float = 0.0) -> QLabel:
    label = QLabel(text)
    label.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
    font = QFont(label.font())
    font.setPixelSize(size)
    font.setWeight(weight)
    if letter_spacing:
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, letter_spacing)
    label.setFont(font)
    label.setContentsMargins(0, 0, 0, 0)
    if spacing:
        label.setStyleSheet(f"padding: {spacing}px 0 0 0; background: transparent; border: none;")
    if color is not None:
        _set_text_color(label, color)
    else:
        label.setStyleSheet("background: transparent; border: none;")
    return label


class _HoverButton(QAbstractButton):
    """Focusable button base with an animated hover value and keyboard focus ring."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._hover = 0.0
        self._keyboard_focus = False
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._hover_anim = QPropertyAnimation(self, b"hoverProgress", self)
        self._hover_anim.setDuration(150)
        self._hover_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    def _get_hover(self) -> float:
        return self._hover

    def _set_hover(self, value: float) -> None:
        self._hover = float(value)
        self.update()

    hoverProgress = Property(float, _get_hover, _set_hover)

    def _animate_hover(self, target: float) -> None:
        self._hover_anim.stop()
        if not motion_enabled() or performance_mode():
            self._set_hover(target)
            return
        self._hover_anim.setStartValue(self._hover)
        self._hover_anim.setEndValue(target)
        self._hover_anim.start()

    def enterEvent(self, event) -> None:  # type: ignore[override]
        self._animate_hover(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # type: ignore[override]
        self._animate_hover(0.0)
        super().leaveEvent(event)

    def focusInEvent(self, event) -> None:  # type: ignore[override]
        self._keyboard_focus = event.reason() in (
            Qt.FocusReason.TabFocusReason,
            Qt.FocusReason.BacktabFocusReason,
            Qt.FocusReason.ShortcutFocusReason,
        )
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event) -> None:  # type: ignore[override]
        self._keyboard_focus = False
        super().focusOutEvent(event)
        self.update()

    def keyPressEvent(self, event) -> None:  # type: ignore[override]
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.isEnabled():
            self.click()
            event.accept()
            return
        super().keyPressEvent(event)

    def _paint_focus_ring(self, painter: QPainter, rect: QRectF, radius: float) -> None:
        if not self.hasFocus() or not self._keyboard_focus:
            return
        t = active_theme()
        pen = QPen(with_alpha(t.accent, 0.95))
        pen.setWidthF(1.7)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect.adjusted(1.0, 1.0, -1.0, -1.0), radius, radius)


class _WindowButton(_HoverButton):
    def __init__(self, icon_name: str, tooltip: str, *, danger: bool = False,
                 parent: QWidget | None = None):
        super().__init__(parent)
        self._icon_name = icon_name
        self._tooltip = tooltip
        self._danger = danger
        self._on_dark = False
        self.setFixedSize(34, 30)
        self.setToolTip(tooltip)
        self.setAccessibleName(tooltip)

    def set_icon(self, icon_name: str) -> None:
        if icon_name != self._icon_name:
            self._icon_name = icon_name
            self.update()

    def set_tooltip(self, tooltip: str) -> None:
        self._tooltip = tooltip
        self.setToolTip(tooltip)
        self.setAccessibleName(tooltip)

    def set_on_dark(self, enabled: bool) -> None:
        if enabled != self._on_dark:
            self._on_dark = enabled
            self.update()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        t = active_theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(2.0, 3.0, -2.0, -3.0)
        h = self._hover
        path = QPainterPath()
        path.addRoundedRect(rect, 10.0, 10.0)
        if self.isDown():
            p.fillPath(path, with_alpha(t.accent, 0.28))
        elif self._danger and h > 0.01:
            p.save()
            p.setOpacity(min(1.0, h))
            p.fillPath(path, QColor(t.danger))
            p.restore()
        elif h > 0.01:
            fill = QColor(255, 255, 255, int(30 * h)) if self._on_dark else with_alpha(t.primary, 0.13 * h)
            p.fillPath(path, fill)
        if self.hasFocus() and self._keyboard_focus:
            p.setPen(QPen(with_alpha(t.accent, 0.9), 1.4))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(rect.adjusted(1.0, 1.0, -1.0, -1.0), 9.0, 9.0)
        if self._danger and h > 0.35:
            color = QColor(255, 255, 255, 244)
        elif self._on_dark:
            base = QColor(242, 243, 245, 210)
            color = QColor(base.red(), base.green(), base.blue(), int(base.alpha() + 40 * h))
        else:
            color = blend(t.secondary, t.primary, 0.25 + 0.75 * h)
        if not self.isEnabled():
            color.setAlpha(90)
        pix = icons.make_pixmap(self._icon_name, color, 16)
        # make_pixmap() returns a high-DPI pixmap: width()/height() are physical
        # pixels while painting (and the hover rect) use logical pixels. Use
        # the device-independent size so the glyph is centred in its hit box.
        icon_size = pix.deviceIndependentSize()
        p.drawPixmap(QPointF(rect.center().x() - icon_size.width() / 2,
                             rect.center().y() - icon_size.height() / 2), pix)
        p.end()


class _DragBar(QWidget):
    """Invisible title-bar drag strip for the frameless window."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self._press_global: QPointF | None = None
        self._press_local = QPointF()
        self._drag_offset = QPointF()
        self._manual = False
        self._restore_drag = False
        self.setCursor(Qt.CursorShape.ArrowCursor)

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        win = self.window()
        if hasattr(win, "is_fullscreen") and win.is_fullscreen():
            event.accept()
            return
        self._press_global = event.globalPosition()
        self._press_local = event.position()
        self._manual = False
        self._restore_drag = bool(getattr(win, "isMaximized", lambda: False)())
        if not self._restore_drag:
            self._manual = True
            self._drag_offset = self._press_global - QPointF(win.frameGeometry().topLeft())
        event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._press_global is None or not (event.buttons() & Qt.MouseButton.LeftButton):
            return
        win = self.window()
        delta = event.globalPosition() - self._press_global
        if self._restore_drag:
            if delta.manhattanLength() < max(4.0, float(QApplication.startDragDistance())):
                return
            ratio = self._press_local.x() / max(1.0, float(win.width()))
            win.showNormal()
            new_x = event.globalPosition().x() - ratio * win.width()
            new_y = event.globalPosition().y() - self._press_local.y()
            win.move(int(round(new_x)), int(round(new_y)))
            self._restore_drag = False
            self._manual = True
            self._drag_offset = self._press_global - QPointF(win.frameGeometry().topLeft())
            event.accept()
            return
        if self._manual:
            win.move(int(round(event.globalPosition().x() - self._drag_offset.x())),
                     int(round(event.globalPosition().y() - self._drag_offset.y())))
            event.accept()

    def mouseReleaseEvent(self, event) -> None:
        self._press_global = None
        self._manual = False
        self._restore_drag = False
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            win = self.window()
            if hasattr(win, "is_fullscreen") and win.is_fullscreen():
                event.accept()
                return
            if hasattr(win, "toggle_maximize"):
                win.toggle_maximize()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class _ResizeGrip(QWidget):
    """Thin transparent edge/corner handle that asks the windowing system to resize."""

    def __init__(self, parent: QWidget, edges: Qt.Edge):
        super().__init__(parent)
        self._edges = edges
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMouseTracking(True)
        left = bool(edges & Qt.Edge.LeftEdge)
        right = bool(edges & Qt.Edge.RightEdge)
        top = bool(edges & Qt.Edge.TopEdge)
        bottom = bool(edges & Qt.Edge.BottomEdge)
        if (left and top) or (right and bottom):
            cursor = Qt.CursorShape.SizeFDiagCursor
        elif (right and top) or (left and bottom):
            cursor = Qt.CursorShape.SizeBDiagCursor
        elif left or right:
            cursor = Qt.CursorShape.SizeHorCursor
        else:
            cursor = Qt.CursorShape.SizeVerCursor
        self.setCursor(cursor)

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        win = self.window()
        if getattr(win, "is_fullscreen", lambda: False)() or win.isMaximized():
            event.ignore()
            return
        handle = win.windowHandle()
        if handle is not None:
            handle.startSystemResize(self._edges)
        event.accept()


class _NavButton(_HoverButton):
    def __init__(self, key: str, label: str, icon_name: str, parent: QWidget | None = None):
        super().__init__(parent)
        self._key = key
        self._label = label
        self._icon_name = icon_name
        self.setCheckable(True)
        self.setFixedHeight(44)
        self.setMinimumWidth(150)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAccessibleName(label)
        self.setToolTip(label)
        self.clicked.connect(lambda: self._on_clicked())

    def _on_clicked(self) -> None:
        self.parent().navigate.emit(self._key)  # type: ignore[union-attr]

    def paintEvent(self, event) -> None:  # type: ignore[override]
        t = active_theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.0, 0.0, 0.0, 0.0)
        path = QPainterPath()
        path.addRoundedRect(rect, 14.0, 14.0)
        checked = self.isChecked()
        h = self._hover
        if checked:
            p.fillPath(path, with_alpha(t.accent, 0.15 + 0.03 * h))
            p.setPen(QPen(with_alpha(t.accent, 0.26), 1.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)
        elif h > 0.01:
            p.fillPath(path, with_alpha(t.primary, 0.07 * h))
        if checked:
            bar = QRectF(7.0, (rect.height() - 18.0) / 2.0, 3.2, 18.0)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(t.accent)
            p.drawRoundedRect(bar, 1.6, 1.6)
        icon_color = t.accent if checked else blend(t.secondary, t.primary, 0.35 + 0.65 * h)
        pix = icons.make_pixmap(self._icon_name, icon_color, 18)
        icon_size = pix.deviceIndependentSize()
        p.drawPixmap(QPointF(22.0, (rect.height() - icon_size.height()) / 2.0), pix)
        font = self.font()
        font.setPixelSize(14)
        font.setWeight(QFont.Weight.DemiBold if checked else QFont.Weight.Medium)
        p.setFont(font)
        p.setPen(t.primary if checked else blend(t.secondary, t.primary, 0.2 + 0.75 * h))
        p.drawText(QRectF(50.0, 0.0, max(1.0, rect.width() - 60.0), rect.height()),
                   int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), self._label)
        self._paint_focus_ring(p, rect, 14.0)
        p.end()


class _NowCard(_HoverButton):
    continueRequested = Signal(int)

    def __init__(self, covers: CoverCache, parent: QWidget | None = None):
        super().__init__(parent)
        self.covers = covers
        self._media: dict[str, Any] | None = None
        self._cover: QPixmap | None = None
        self.setFixedHeight(108)
        self.setMinimumWidth(150)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setEnabled(False)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setAccessibleName("继续播放")
        self.clicked.connect(self._emit_continue)

    def set_media(self, media: dict[str, Any] | None) -> None:
        self._media = dict(media) if media else None
        self._cover = None
        if self._media:
            self._cover = self.covers.get(self._media)
            self.setEnabled(True)
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            title = self._title()
            self.setAccessibleName(f"继续播放 {title}")
            self.setToolTip(title)
        else:
            self.setEnabled(False)
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.setAccessibleName("媒体库尚未开始播放")
            self.setToolTip("")
        self.update()

    def refresh_cover(self) -> None:
        if self._media:
            self._cover = self.covers.get(self._media)
        self.update()

    def _title(self) -> str:
        if not self._media:
            return "准备就绪"
        return str(self._media.get("title") or Path(str(self._media.get("filename") or "")).stem or "未命名视频")

    def _emit_continue(self) -> None:
        if self._media and self._media.get("id") is not None:
            self.continueRequested.emit(int(self._media["id"]))

    def paintEvent(self, event) -> None:  # type: ignore[override]
        t = active_theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        theme.paint_glass(p, rect, 18.0, tokens=t, hover=self._hover, shadow=False)
        if self._media:
            caption = "正在播放" if self._media.get("id") is not None else "继续播放"
            title = self._title()
            duration = int(self._media.get("duration_ms") or self._media.get("duration") or 0)
            position = int(self._media.get("position_ms") or 0)
            if position > 0 and duration > 0:
                sub = f"已播放 {format_duration(position)}"
            elif duration > 0:
                sub = f"时长 {format_duration(duration)}"
            else:
                sub = "点击继续播放"
        else:
            caption = "媒体库"
            title = "准备就绪"
            sub = "导入视频开始播放"
        # Small top caption.
        cap_font = QFont(self.font())
        cap_font.setPixelSize(10)
        cap_font.setWeight(QFont.Weight.DemiBold)
        p.setFont(cap_font)
        p.setPen(with_alpha(t.accent, 0.92) if self._media else t.secondary)
        p.drawText(QRectF(16.0, 11.0, rect.width() - 28.0, 16.0),
                   int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), caption)
        # Thumbnail.
        cover = QRectF(16.0, 38.0, 58.0, 42.0)
        clip = QPainterPath()
        clip.addRoundedRect(cover, 11.0, 11.0)
        p.save()
        p.setClipPath(clip)
        if self._cover is not None and not self._cover.isNull():
            scaled = self._cover.scaled(QSize(int(cover.width() * 2), int(cover.height() * 2)),
                                        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                        Qt.TransformationMode.SmoothTransformation)
            sx = max(0.0, (scaled.width() - cover.width() * 2) / 2.0)
            sy = max(0.0, (scaled.height() - cover.height() * 2) / 2.0)
            p.drawPixmap(cover, scaled, QRectF(sx, sy, cover.width() * 2, cover.height() * 2))
        else:
            grad = QLinearGradient(cover.topLeft(), cover.bottomRight())
            grad.setColorAt(0.0, with_alpha(t.accent, 0.34))
            grad.setColorAt(1.0, with_alpha(t.accent, 0.10))
            p.fillRect(cover, grad)
            icon_pix = icons.make_pixmap("video", QColor(255, 255, 255, 210), 18)
            icon_size = icon_pix.deviceIndependentSize()
            p.drawPixmap(QPointF(cover.center().x() - icon_size.width() / 2,
                                 cover.center().y() - icon_size.height() / 2), icon_pix)
        p.restore()
        # Title and subtitle.
        text_x = 86.0
        text_w = max(24.0, rect.width() - text_x - 12.0)
        title_font = QFont(self.font())
        title_font.setPixelSize(13)
        title_font.setWeight(QFont.Weight.DemiBold)
        p.setFont(title_font)
        p.setPen(t.primary if self._media else blend(t.secondary, t.primary, 0.5))
        elided = QFontMetrics(title_font).elidedText(title, Qt.TextElideMode.ElideRight, int(text_w))
        p.drawText(QRectF(text_x, 34.0, text_w, 22.0),
                   int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), elided)
        sub_font = QFont(self.font())
        sub_font.setPixelSize(10)
        p.setFont(sub_font)
        p.setPen(t.secondary)
        p.drawText(QRectF(text_x, 58.0, text_w, 18.0),
                   int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), sub)
        self._paint_focus_ring(p, rect, 18.0)
        p.end()


class _Sidebar(QWidget):
    navigate = Signal(str)
    continueRequested = Signal(int)

    def __init__(self, parent: QWidget, covers: CoverCache):
        super().__init__(parent)
        self._covers = covers
        self.setFixedWidth(224)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._build()

    def _build(self) -> None:
        t = active_theme()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 76, 24, 26)
        layout.setSpacing(0)

        brand = QWidget(self)
        brand.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        bh = QHBoxLayout(brand)
        bh.setContentsMargins(0, 0, 0, 0)
        bh.setSpacing(10)
        self.logo = QLabel()
        self.logo.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.logo.setFixedSize(40, 40)
        self.logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.logo.setPixmap(icons.logo_pixmap(40))
        bh.addWidget(self.logo)
        brand_text = QVBoxLayout()
        brand_text.setContentsMargins(0, 0, 0, 0)
        brand_text.setSpacing(1)
        self.brand_title = _make_label("GlassPlayer", size=16, weight=QFont.Weight.DemiBold, color=t.primary)
        self.brand_sub = _make_label("离线媒体播放器", size=10, color=t.secondary, letter_spacing=0.2)
        brand_text.addWidget(self.brand_title)
        brand_text.addWidget(self.brand_sub)
        bh.addLayout(brand_text)
        bh.addStretch(1)
        layout.addWidget(brand)
        layout.addSpacing(30)

        caption = _make_label("浏览", size=10, weight=QFont.Weight.DemiBold,
                              color=with_alpha(t.secondary, 0.78), letter_spacing=1.2)
        self.caption = caption
        layout.addWidget(caption)
        layout.addSpacing(10)

        nav = QVBoxLayout()
        nav.setContentsMargins(0, 0, 0, 0)
        nav.setSpacing(6)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._nav_buttons: dict[str, _NavButton] = {}
        for key, label, icon_name in (
            ("library", "视频库", "video"),
            ("history", "播放历史", "history"),
            ("settings", "设置", "settings"),
        ):
            button = _NavButton(key, label, icon_name, self)
            self._nav_buttons[key] = button
            self._group.addButton(button)
            nav.addWidget(button)
        layout.addLayout(nav)
        layout.addStretch(1)

        self.stats_label = _make_label("", size=10, color=t.secondary)
        self.stats_label.setMinimumHeight(18)
        layout.addWidget(self.stats_label)
        layout.addSpacing(10)

        self.now_card = _NowCard(self._covers, self)
        self.now_card.continueRequested.connect(self.continueRequested.emit)
        layout.addWidget(self.now_card)

    def set_active(self, key: str) -> None:
        button = self._nav_buttons.get(key)
        if button is not None:
            button.setChecked(True)

    def set_stats(self, stats: dict[str, Any]) -> None:
        count = int(stats.get("media_count") or 0)
        size = format_size(int(stats.get("total_size") or 0))
        text = f"{count} 个视频 · {size}"
        font = QFont(self.stats_label.font())
        font.setPixelSize(10)
        elided = QFontMetrics(font).elidedText(text, Qt.TextElideMode.ElideRight,
                                               max(60, self.width() - 56))
        self.stats_label.setText(elided)
        self.stats_label.setToolTip(text)

    def set_current_media(self, media: dict[str, Any] | None) -> None:
        self.now_card.set_media(media)

    def refresh_cover(self) -> None:
        self.now_card.refresh_cover()

    def refresh_theme(self) -> None:
        t = active_theme()
        self.logo.setPixmap(icons.logo_pixmap(40))
        _set_text_color(self.brand_title, t.primary)
        _set_text_color(self.brand_sub, t.secondary)
        _set_text_color(self.caption, with_alpha(t.secondary, 0.78))
        _set_text_color(self.stats_label, t.secondary)
        for button in self._nav_buttons.values():
            button.update()
        self.now_card.update()
        self.update()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        t = active_theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(12.0, 48.0, max(40.0, self.width() - 20.0), max(40.0, self.height() - 66.0))
        theme.paint_glass(p, rect, 26.0, tokens=t, shadow=True, shadow_strength=0.55,
                          shadow_offset=10.0)
        p.end()


class MainWindow(QWidget):
    def __init__(self, *, data_dir: str | Path | None = None, autoscan: bool = True,
                 parent: QWidget | None = None):
        super().__init__(parent)
        self._autoscan = bool(autoscan)
        self._current_page = "library"
        self._detail_origin = "library"
        self._fullscreen = False
        self._maximized = False
        self._maximized_before_fullscreen = False
        self._phase = 0.0
        self._shutting_down = False
        self._now_media_id: int | None = None
        self._fade_anim: QPropertyAnimation | None = None
        self._fading_page: QWidget | None = None
        self._scan_queue: deque[dict[str, Any]] = deque()
        self._active_scan_ctx: dict[str, Any] | None = None
        self._rescan_timer: QTimer | None = None
        self._grips: list[_ResizeGrip] = []
        self._hotkeys: dict[str, QShortcut] = {}
        self._hotkey_capture_active = False

        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setWindowTitle("GlassPlayer")
        self.setWindowIcon(icons.app_icon())
        self.setMinimumSize(1080, 690)
        self.resize(1380, 860)

        self.data_dir = Path(data_dir).resolve() if data_dir is not None else Path(resolve_data_dir())
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db = Database(self.data_dir / "glassplayer.db")
        self.repo = MediaRepository(self.db)
        self.settings = SettingsStore(self.repo)
        self.settings.apply_runtime()
        self._configure_environment()
        theme.set_performance_mode(detect_remote_session())

        app = QApplication.instance()
        if app is not None:
            app.setFont(QFont("Microsoft YaHei UI", 10))
            app.setStyleSheet(build_qss())

        base_dir = self.data_dir.parent if self.data_dir.name.lower() == "data" else self.data_dir
        self.thumbs_dir = base_dir / "thumbs"
        self.thumbs_dir.mkdir(parents=True, exist_ok=True)
        self.covers = CoverCache(self.thumbs_dir)
        self.scan = ScanService(self.repo, self.thumbs_dir, self)
        self._volume = self._clamp_volume(self.settings.get("volume", 80))

        self._bg_timer = QTimer(self)
        self._bg_timer.setInterval(80)
        self._bg_timer.timeout.connect(self._on_bg_tick)

        self._build_ui()
        self._build_hotkeys()
        self._connect_signals()
        self._restore_window()
        self._update_window_chrome()
        self._show_simple_page("library", initial=True)
        self._refresh_sidebar_stats()
        if self._autoscan and not os.environ.get("GLASSPLAYER_NO_AUTOSCAN"):
            QTimer.singleShot(450, self._auto_scan)

    # ------------------------------------------------------------------ setup
    def _configure_environment(self) -> None:
        os.environ.setdefault("QT_MEDIA_BACKEND", "ffmpeg")
        if bool(self.settings.get("hw_decode", True)):
            os.environ.pop("QT_FFMPEG_DECODING_HW_DEVICE_TYPES", None)
        else:
            os.environ["QT_FFMPEG_DECODING_HW_DEVICE_TYPES"] = ","

    @staticmethod
    def _clamp_volume(value: Any) -> int:
        try:
            v = int(value)
        except (TypeError, ValueError):
            v = 80
        return max(0, min(100, v))

    def _build_ui(self) -> None:
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.sidebar = _Sidebar(self, self.covers)
        layout.addWidget(self.sidebar)

        self.stack = QStackedWidget(self)
        self.stack.setFrameShape(QFrame.Shape.NoFrame)
        self.stack.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.stack.setStyleSheet("QStackedWidget { background: transparent; border: none; }")
        layout.addWidget(self.stack, 1)

        self.library = LibraryPage(self.repo, self.settings, self.covers, self.stack)
        self.history = HistoryPage(self.repo, self.covers, self.stack)
        self.settings_page = SettingsPage(self.repo, self.settings, self.covers, self.stack)
        self.detail = DetailPage(self.repo, self.covers, self.stack)
        self.player = PlayerPage(self.repo, self.settings, self.stack)
        self.library.detail_page = self.detail
        for page in (self.library, self.history, self.settings_page, self.detail, self.player):
            self.stack.addWidget(page)

        self.drag_bar = _DragBar(self)
        grip_specs = (
            Qt.Edge.LeftEdge | Qt.Edge.TopEdge,
            Qt.Edge.RightEdge | Qt.Edge.TopEdge,
            Qt.Edge.LeftEdge | Qt.Edge.BottomEdge,
            Qt.Edge.RightEdge | Qt.Edge.BottomEdge,
            Qt.Edge.LeftEdge,
            Qt.Edge.RightEdge,
            Qt.Edge.TopEdge,
            Qt.Edge.BottomEdge,
        )
        for edges in grip_specs:
            self._grips.append(_ResizeGrip(self, edges))

        self.window_controls = QWidget(self)
        self.window_controls.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.window_controls.setStyleSheet("background: transparent;")
        controls_layout = QHBoxLayout(self.window_controls)
        controls_layout.setContentsMargins(0, 5, 0, 5)
        controls_layout.setSpacing(2)
        self.min_btn = _WindowButton("minimize", "最小化", parent=self.window_controls)
        self.max_btn = _WindowButton("maximize", "最大化", parent=self.window_controls)
        self.close_btn = _WindowButton("close", "关闭", danger=True, parent=self.window_controls)
        controls_layout.addWidget(self.min_btn)
        controls_layout.addWidget(self.max_btn)
        controls_layout.addWidget(self.close_btn)
        self.window_controls.setFixedSize(106, 40)

        self.min_btn.clicked.connect(lambda *_: self.showMinimized())
        self.max_btn.clicked.connect(lambda *_: self.toggle_maximize())
        self.close_btn.clicked.connect(lambda *_: self.close())

        self.toast = Toast(self)

    def _connect_signals(self) -> None:
        self.sidebar.navigate.connect(self._navigate)
        self.sidebar.continueRequested.connect(self._continue_from_sidebar)

        self.library.openFileRequested.connect(self.open_files_dialog)
        self.library.addFolderRequested.connect(self.add_folder_dialog)
        self.library.rescanRequested.connect(self._rescan_interactive)
        self.library.cancelScanRequested.connect(self._cancel_scan)
        self.library.filesDropped.connect(self._on_files_dropped)
        self.library.playRequested.connect(self._on_library_play)
        self.library.playFromStartRequested.connect(self._on_library_play_from_start)
        self.library.detailsRequested.connect(lambda mid: self._open_detail(mid, "library"))
        self.library.revealRequested.connect(self._reveal_media)
        self.library.regenerateCoverRequested.connect(self._regenerate_cover)
        self.library.removeFromLibraryRequested.connect(self._remove_from_library)
        self.library.deleteSourceRequested.connect(self._delete_source)

        self.history.continueRequested.connect(self._on_history_continue)
        self.history.restartRequested.connect(self._on_history_restart)
        self.history.detailsRequested.connect(lambda mid: self._open_detail(mid, "history"))
        self.history.historyChanged.connect(self._refresh_sidebar_stats)
        self.history.notify.connect(self._notify)

        self.detail.backRequested.connect(self._on_detail_back)
        self.detail.playRequested.connect(self._on_detail_play)
        self.detail.playFromStartRequested.connect(self._on_detail_play_from_start)
        self.detail.regenerateCoverRequested.connect(self._regenerate_cover)
        self.detail.revealRequested.connect(self._reveal_media)
        self.detail.mediaUpdated.connect(self._on_detail_updated)
        self.detail.notify.connect(self._notify)

        self.settings_page.themeChanged.connect(self._on_theme_changed)
        self.settings_page.glassChanged.connect(self._on_glass_changed)
        self.settings_page.playerSettingsChanged.connect(self._on_player_settings_changed)
        self.settings_page.preferencesChanged.connect(self._on_preferences_changed)
        self.settings_page.rootsChanged.connect(self._on_roots_changed)
        self.settings_page.extensionsChanged.connect(self._on_extensions_changed)
        self.settings_page.addFolderRequested.connect(self.add_folder_dialog)
        self.settings_page.hotkeysChanged.connect(self._on_hotkeys_changed)
        self.settings_page.hotkeyCaptureStarted.connect(self._on_hotkey_capture_started)
        self.settings_page.hotkeyCaptureFinished.connect(self._on_hotkey_capture_finished)
        self.settings_page.notify.connect(self._notify)

        self.player.backRequested.connect(self._on_player_back)
        self.player.historyRequested.connect(self._on_player_history)
        self.player.fullscreenRequested.connect(self.toggle_fullscreen)
        self.player.alwaysOnTopChanged.connect(self._on_always_on_top_changed)
        self.player.notify.connect(self._notify)
        self.player.mediaChanged.connect(self._on_player_media_changed)

        self.scan.progress.connect(self._on_scan_progress)
        self.scan.finished.connect(self._on_scan_finished)
        self.scan.coversChanged.connect(self._on_covers_changed)

        if self._rescan_timer is None:
            self._rescan_timer = QTimer(self)
            self._rescan_timer.setSingleShot(True)
            self._rescan_timer.setInterval(240)
            self._rescan_timer.timeout.connect(self._run_queued_rescan)

    def _build_hotkeys(self) -> None:
        self._hotkeys.clear()
        for action in DEFAULT_HOTKEYS:
            shortcut = QShortcut(self)
            shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
            shortcut.activated.connect(lambda a=action: self._activate_hotkey(a))
            self._hotkeys[action] = shortcut
        # F11 is a fixed full-screen convention in addition to the remappable
        # player action.  It is disabled while capturing a new hotkey.
        self._fullscreen_f11 = QShortcut(QKeySequence("F11"), self)
        self._fullscreen_f11.setContext(Qt.ShortcutContext.WindowShortcut)
        self._fullscreen_f11.activated.connect(self.toggle_fullscreen)
        self._sync_hotkeys()

    def _sync_hotkeys(self) -> None:
        keys = self.settings.hotkeys()
        for action, shortcut in self._hotkeys.items():
            sequence = str(keys.get(action) or DEFAULT_HOTKEYS.get(action) or "")
            shortcut.setKey(QKeySequence(sequence))
        self._update_hotkey_enabled()

    def _update_hotkey_enabled(self) -> None:
        if self._hotkey_capture_active:
            for shortcut in self._hotkeys.values():
                shortcut.setEnabled(False)
            self._fullscreen_f11.setEnabled(False)
            return
        self._fullscreen_f11.setEnabled(True)
        playing = self._current_page == "player"
        for action, shortcut in self._hotkeys.items():
            if action in ("open_file", "history"):
                shortcut.setEnabled(True)
            else:
                shortcut.setEnabled(playing)

    def _on_hotkeys_changed(self) -> None:
        self._sync_hotkeys()

    def _on_hotkey_capture_started(self) -> None:
        self._hotkey_capture_active = True
        self._update_hotkey_enabled()

    def _on_hotkey_capture_finished(self) -> None:
        self._hotkey_capture_active = False
        self._update_hotkey_enabled()

    # ----------------------------------------------------------- background
    def _sync_bg_timer(self) -> None:
        if not hasattr(self, "_bg_timer"):
            return
        should = (self.isVisible() and self._current_page != "player"
                  and motion_enabled() and not performance_mode())
        if should and not self._bg_timer.isActive():
            self._bg_timer.start()
        elif not should and self._bg_timer.isActive():
            self._bg_timer.stop()

    def _on_bg_tick(self) -> None:
        self._phase += 0.012
        self.update()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        t = active_theme()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        maxed = bool(self._maximized or self.isMaximized() or self._fullscreen or self.isFullScreen())
        radius = 0.0 if maxed else 22.0
        rect = QRectF(self.rect())
        theme.paint_aurora(p, rect, radius=radius, phase=self._phase, tokens=t)
        if radius > 0:
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(with_alpha(t.primary, 0.24), 1.0))
            p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
        p.end()

    # --------------------------------------------------------------- chrome
    def is_fullscreen(self) -> bool:
        return bool(self._fullscreen or self.isFullScreen())

    def toggle_maximize(self) -> None:
        if self.is_fullscreen():
            return
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    def toggle_fullscreen(self) -> None:
        if self._current_page != "player":
            return
        self.set_player_fullscreen(not self._fullscreen)

    def set_player_fullscreen(self, enabled: bool) -> None:
        if enabled == self._fullscreen:
            return
        if enabled:
            self._maximized_before_fullscreen = bool(self._maximized or self.isMaximized())
            self._fullscreen = True
            self.player.set_fullscreen_mode(True)
            self.showFullScreen()
        else:
            self._fullscreen = False
            self.player.set_fullscreen_mode(False)
            if self.isFullScreen() or bool(self.windowState() & Qt.WindowState.WindowFullScreen):
                if self._maximized_before_fullscreen:
                    self.showMaximized()
                else:
                    self.showNormal()
        self._update_window_chrome()
        QTimer.singleShot(0, self._layout_chrome)

    def _update_window_chrome(self) -> None:
        if not hasattr(self, "sidebar"):
            return
        show_sidebar = self._current_page in ("library", "history", "settings")
        self.sidebar.setVisible(show_sidebar)
        fullscreen = self.is_fullscreen()
        if hasattr(self, "window_controls"):
            self.window_controls.setVisible(not fullscreen)
        if hasattr(self, "drag_bar"):
            self.drag_bar.setVisible(not fullscreen)
        if hasattr(self, "max_btn"):
            maxed = bool(self._maximized or self.isMaximized())
            self.max_btn.set_icon("restore" if maxed else "maximize")
            self.max_btn.set_tooltip("还原" if maxed else "最大化")
        on_dark = self._current_page == "player"
        for button in getattr(self, "window_controls", QWidget()).findChildren(_WindowButton):
            button.set_on_dark(on_dark)
        self._layout_chrome()
        self._sync_bg_timer()

    def _layout_chrome(self) -> None:
        if not hasattr(self, "drag_bar"):
            return
        w = max(1, self.width())
        h = max(1, self.height())
        self.drag_bar.setGeometry(0, 0, w, 38)
        fullscreen = self.is_fullscreen()
        maxed = bool(self._maximized or self.isMaximized()) and not fullscreen
        visible_grips = not fullscreen and not maxed
        for grip in self._grips:
            grip.setVisible(visible_grips)
        if not fullscreen:
            self.drag_bar.show()
            self.drag_bar.raise_()
            self.window_controls.move(w - self.window_controls.width() - 12, 6)
            self.window_controls.show()
        else:
            self.drag_bar.hide()
            self.window_controls.hide()
        if visible_grips:
            g = 6
            r = 22
            c = 18
            left = w - g
            top = 0
            right = w - g
            bottom = h - g
            # corners
            self._grips[0].setGeometry(0, 0, c, c)
            self._grips[1].setGeometry(right, 0, c, c)
            self._grips[2].setGeometry(0, bottom, c, c)
            self._grips[3].setGeometry(right, bottom, c, c)
            # edges
            self._grips[4].setGeometry(0, r, g, max(0, h - 2 * r))
            self._grips[5].setGeometry(left, r, g, max(0, h - 2 * r))
            self._grips[6].setGeometry(r, 0, max(0, w - 2 * r), g)
            self._grips[7].setGeometry(r, bottom, max(0, w - 2 * r), g)
            for grip in self._grips:
                grip.raise_()
        if self.window_controls.isVisible():
            self.window_controls.raise_()
        if hasattr(self, "toast") and self.toast.isVisible():
            self.toast._reposition()

    def _restore_window(self) -> None:
        saved = str(self.settings.get("window_geometry", "") or "")
        restored = False
        if saved:
            try:
                raw = base64.b64decode(saved.encode("ascii"), validate=True)
                if raw:
                    restored = bool(self.restoreGeometry(QByteArray(raw)))
            except Exception:
                restored = False
        primary = QGuiApplication.primaryScreen()
        available = primary.availableGeometry() if primary is not None else QRect(0, 40, 1380, 860)
        if restored:
            frame = self.frameGeometry()
            visible = False
            for screen in QGuiApplication.screens():
                inter = screen.availableGeometry().intersected(frame)
                if inter.width() >= 160 and inter.height() >= 120:
                    visible = True
                    break
            if not visible:
                self._center_on(available)
        else:
            self._center_on(available)
        self._maximized = bool(self.settings.get("window_maximized", False))
        if self._maximized:
            self.setWindowState(self.windowState() | Qt.WindowState.WindowMaximized)

    def _center_on(self, available: QRect) -> None:
        width = min(1380, max(self.minimumWidth(), available.width() - 80))
        height = min(860, max(self.minimumHeight(), available.height() - 80))
        self.resize(width, height)
        self.move(available.x() + max(0, (available.width() - width) // 2),
                  available.y() + max(0, (available.height() - height) // 2))

    def changeEvent(self, event) -> None:  # type: ignore[override]
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and hasattr(self, "window_controls"):
            maximized = bool(self.windowState() & Qt.WindowState.WindowMaximized)
            if maximized != self._maximized:
                self._maximized = maximized
            self._update_window_chrome()

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        self._update_window_chrome()
        self._sync_bg_timer()
        QTimer.singleShot(0, self._layout_chrome)

    def hideEvent(self, event) -> None:  # type: ignore[override]
        if hasattr(self, "_bg_timer"):
            self._bg_timer.stop()
        super().hideEvent(event)

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        self._layout_chrome()

    # ----------------------------------------------------------- navigation
    def _clear_fade(self) -> None:
        if self._fade_anim is not None:
            try:
                self._fade_anim.stop()
            except RuntimeError:
                pass
        if self._fading_page is not None:
            try:
                self._fading_page.setGraphicsEffect(None)
            except RuntimeError:
                pass
        self._fade_anim = None
        self._fading_page = None

    def _fade_to_page(self, page: QWidget) -> None:
        if self.stack.currentWidget() is page:
            return
        self.stack.setCurrentWidget(page)
        if (not self.isVisible() or page is self.player
                or not motion_enabled() or performance_mode()):
            return
        self._clear_fade()
        effect = QGraphicsOpacityEffect(page)
        effect.setOpacity(0.0)
        page.setGraphicsEffect(effect)
        anim = QPropertyAnimation(effect, b"opacity", self)
        anim.setDuration(200)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        def finish(p: QWidget = page) -> None:
            if self._fading_page is p:
                try:
                    p.setGraphicsEffect(None)
                except RuntimeError:
                    pass
                self._fading_page = None
                self._fade_anim = None

        anim.finished.connect(finish)
        self._fade_anim = anim
        self._fading_page = page
        anim.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)

    def _show_simple_page(self, key: str, *, initial: bool = False) -> None:
        if key not in ("library", "history", "settings"):
            return
        if self._current_page == "player":
            self.player.shutdown(save=True)
        if self._fullscreen:
            self.set_player_fullscreen(False)
        self._current_page = key
        target = {"library": self.library, "history": self.history,
                  "settings": self.settings_page}[key]
        if key == "library":
            self.library.reload(preserve_scroll=not initial)
        elif key == "history":
            self.history.reload()
        elif key == "settings":
            self.settings_page.reload()
        self.sidebar.set_active(key)
        self._update_window_chrome()
        self._fade_to_page(target)
        self._update_hotkey_enabled()
        self._refresh_sidebar_stats()

    def _navigate(self, key: str) -> None:
        if key not in ("library", "history", "settings"):
            return
        if self._current_page == "detail" and self.detail.is_dirty():
            self.detail.request_back()
            return
        self._show_simple_page(key)

    def _open_detail(self, media_id: int, origin: str) -> None:
        if not self.detail.set_media(int(media_id)):
            return
        self._detail_origin = "history" if origin == "history" else "library"
        if self._fullscreen:
            self.set_player_fullscreen(False)
        self._current_page = "detail"
        self._update_window_chrome()
        self._fade_to_page(self.detail)
        self._update_hotkey_enabled()

    def _on_detail_back(self) -> None:
        self._show_simple_page(self._detail_origin if self._detail_origin in ("library", "history")
                               else "library")

    def _on_detail_updated(self) -> None:
        self.library.reload(preserve_scroll=True)
        self._refresh_sidebar_stats()
        if self._now_media_id is not None:
            media = self.repo.get_media(self._now_media_id)
            self.sidebar.set_current_media(media)

    def _open_detail_play_context(self) -> str:
        return self._detail_origin if self._detail_origin in ("library", "history") else "library"

    def _on_detail_play(self, media_id: int) -> None:
        queue, index = self._queue_for(int(media_id), self._open_detail_play_context())
        self._play_media(int(media_id), queue=queue, queue_index=index)

    def _on_detail_play_from_start(self, media_id: int) -> None:
        queue, index = self._queue_for(int(media_id), self._open_detail_play_context())
        self._play_media(int(media_id), from_start=True, queue=queue, queue_index=index)

    def _queue_for(self, media_id: int, source: str | None = None) -> tuple[list[int], int]:
        source = source or self._current_page
        ids: list[int] = []
        if source in ("library", "detail"):
            for item in getattr(self.library, "_items", []) or []:
                try:
                    ids.append(int(item["id"]))
                except (KeyError, TypeError, ValueError):
                    continue
        elif source == "history":
            for item in self.repo.recent_history(limit=300):
                try:
                    ids.append(int(item["id"]))
                except (KeyError, TypeError, ValueError):
                    continue
        if media_id in ids:
            return ids, ids.index(media_id)
        if source == "history":
            for item in self.repo.recent_history(limit=300):
                if int(item.get("id", -1)) == media_id:
                    return [media_id], 0
        return [media_id], 0

    def _play_media(self, media_id: int, *, direct_resume: bool = False,
                    from_start: bool = False, queue: list[int] | None = None,
                    queue_index: int | None = None) -> None:
        media = self.repo.get_media(int(media_id))
        if not media:
            self._notify("视频不存在或已从媒体库移除", "error")
            return
        if queue is None:
            queue, index = self._queue_for(int(media_id), None)
            queue_index = index
        if queue_index is None:
            try:
                queue_index = queue.index(int(media_id))
            except ValueError:
                queue_index = 0
        self._current_page = "player"
        self._update_window_chrome()
        self._fade_to_page(self.player)
        self._update_hotkey_enabled()
        self.player.open_media(int(media_id), direct_resume=direct_resume, from_start=from_start,
                               queue=queue, queue_index=queue_index)

    def _on_library_play(self, media_id: int) -> None:
        queue, index = self._queue_for(int(media_id), "library")
        self._play_media(int(media_id), queue=queue, queue_index=index)

    def _on_library_play_from_start(self, media_id: int) -> None:
        queue, index = self._queue_for(int(media_id), "library")
        self._play_media(int(media_id), from_start=True, queue=queue, queue_index=index)

    def _on_history_continue(self, media_id: int) -> None:
        queue, index = self._queue_for(int(media_id), "history")
        self._play_media(int(media_id), direct_resume=True, queue=queue, queue_index=index)

    def _on_history_restart(self, media_id: int) -> None:
        queue, index = self._queue_for(int(media_id), "history")
        self._play_media(int(media_id), from_start=True, queue=queue, queue_index=index)

    def _continue_from_sidebar(self, media_id: int) -> None:
        if not self.repo.get_media(int(media_id)):
            self._notify("视频已不在媒体库中", "error")
            return
        if self._now_media_id is not None:
            queue, index = self._queue_for(self._now_media_id, "history")
            if self._now_media_id in queue:
                self._play_media(self._now_media_id, direct_resume=True, queue=queue, queue_index=index)
                return
        self._play_media(int(media_id), direct_resume=True)

    def _on_player_back(self) -> None:
        if self._fullscreen:
            self.set_player_fullscreen(False)
        self.player.shutdown(save=True)
        self._show_simple_page("library")

    def _on_player_history(self) -> None:
        if self._fullscreen:
            self.set_player_fullscreen(False)
        self.player.shutdown(save=True)
        self._show_simple_page("history")

    def _on_player_media_changed(self, media_id: int) -> None:
        try:
            mid = int(media_id)
        except (TypeError, ValueError):
            mid = 0
        media = self.repo.get_media(mid) if mid > 0 else None
        self._now_media_id = int(media["id"]) if media else None
        self.sidebar.set_current_media(media)

    def _on_always_on_top_changed(self, checked: bool) -> None:
        self.settings.set("always_on_top", bool(checked))

    # -------------------------------------------------------------- hotkeys
    def _activate_hotkey(self, action: str) -> None:
        if self._current_page == "detail" and action not in ("open_file", "history"):
            return
        if action == "open_file":
            self.open_files_dialog()
            return
        if action == "history":
            if self._current_page == "detail":
                self._notify("请先保存或返回，再打开播放历史", "info")
                return
            if self._current_page == "player":
                if self._fullscreen:
                    self.set_player_fullscreen(False)
                self.player.shutdown(save=True)
                self._show_simple_page("history")
            elif self._current_page != "history":
                self._show_simple_page("history")
            return
        if self._current_page != "player":
            return
        p = self.player
        if action == "play_pause":
            p.toggle_play()
        elif action == "seek_back_5":
            p.seek_relative(-5000)
        elif action == "seek_forward_5":
            p.seek_relative(5000)
        elif action == "seek_back_30":
            p.seek_relative(-30000)
        elif action == "seek_forward_30":
            p.seek_relative(30000)
        elif action == "volume_up":
            p.adjust_volume(5)
        elif action == "volume_down":
            p.adjust_volume(-5)
        elif action == "mute":
            p.toggle_mute()
        elif action == "fullscreen":
            self.toggle_fullscreen()
        elif action == "exit_fullscreen":
            if self._fullscreen:
                self.set_player_fullscreen(False)
            else:
                self._on_player_back()
        elif action == "screenshot":
            p.take_screenshot()
        elif action == "speed_down":
            p.speed_step(-1)
        elif action == "speed_up":
            p.speed_step(1)
        elif action == "restart":
            p.restart()

    # -------------------------------------------------------------- settings
    def _on_theme_changed(self, key: str) -> None:
        self._refresh_all()

    def _on_glass_changed(self, *_args) -> None:
        self._refresh_all()

    def _refresh_all(self) -> None:
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(build_qss())
        for widget in (self.library, self.history, self.detail, self.settings_page,
                       self.player, self.sidebar, self.toast):
            refresher = getattr(widget, "refresh_theme", None)
            if callable(refresher):
                refresher()
        for button in self.findChildren(_WindowButton):
            button.update()
        self.update()
        self._sync_bg_timer()

    def _on_preferences_changed(self) -> None:
        self.settings.apply_runtime()
        self.player.apply_settings()
        self._sync_hotkeys()
        self._sync_bg_timer()
        self.update()

    def _on_player_settings_changed(self) -> None:
        self.player.apply_settings()
        new_volume = self._clamp_volume(self.settings.get("volume", self._volume))
        if new_volume != self._volume:
            self._volume = new_volume
            self.player.set_volume_from_ui(new_volume)

    def _on_roots_changed(self) -> None:
        if self._rescan_timer is not None:
            self._rescan_timer.start()

    def _on_extensions_changed(self) -> None:
        self._rescan_interactive()

    def _run_queued_rescan(self) -> None:
        self._request_full_scan(mode="full", title="正在同步媒体库", silent=False)

    # ------------------------------------------------------------------ scan
    def _full_scan_sources(self) -> list[ScanSource]:
        sources: list[ScanSource] = []
        seen: set[str] = set()
        for root in self.repo.list_roots():
            path = str(root.get("path") or "")
            if not path or not os.path.isdir(path):
                continue
            key = os.path.normcase(os.path.normpath(os.path.abspath(path)))
            if key in seen:
                continue
            seen.add(key)
            try:
                depth = int(root.get("depth") if root.get("depth") is not None else 3)
            except (TypeError, ValueError):
                depth = 3
            sources.append(ScanSource(path, depth=depth, title=Path(path).name))
        for media in self.repo.list_media():
            if str(media.get("scan_root") or ""):
                continue
            path = str(media.get("path") or "")
            if not path or not os.path.isfile(path):
                continue
            key = os.path.normcase(os.path.normpath(os.path.abspath(path)))
            if key in seen:
                continue
            seen.add(key)
            sources.append(ScanSource(path, depth=1, is_file=True))
        return sources

    def _auto_scan(self) -> None:
        if self._shutting_down or self.scan.is_scanning or self._scan_queue:
            return
        roots = self.repo.list_roots()
        media = self.repo.list_media()
        if not roots and not media:
            return
        self._enqueue_scan(self._full_scan_sources(), prune=True, title="正在同步媒体库",
                           mode="auto", silent=True)

    def _rescan_interactive(self) -> None:
        self._request_full_scan(mode="full", title="正在重新扫描媒体库", silent=False)

    def _request_full_scan(self, *, mode: str = "full", title: str = "正在重新扫描媒体库",
                           silent: bool = False) -> None:
        roots = self.repo.list_roots()
        media = self.repo.list_media()
        if not roots and not media:
            if not silent:
                self._notify("媒体库为空，请先添加文件夹或导入视频", "info")
            self.library.set_scanning(False)
            return
        self._enqueue_scan(self._full_scan_sources(), prune=True, title=title,
                           mode=mode, silent=silent, replace=True)

    def _enqueue_scan(self, sources: list[ScanSource], *, prune: bool, title: str,
                      mode: str, silent: bool = False, replace: bool = False,
                      play_path: str | None = None) -> None:
        if replace:
            self._scan_queue.clear()
            if self.scan.is_scanning:
                self.scan.cancel()
        self._scan_queue.append({
            "sources": list(sources), "prune": bool(prune), "title": title,
            "mode": mode, "silent": bool(silent), "play_path": play_path,
        })
        if not self.scan.is_scanning:
            self._start_next_scan()

    def _start_next_scan(self) -> None:
        if self.scan.is_scanning:
            return
        exts = extensions_list(str(self.settings.get("extensions", "")))
        while self._scan_queue:
            ctx = self._scan_queue.popleft()
            if not ctx["sources"] and not ctx["prune"]:
                continue
            if not self.scan.start_scan(ctx["sources"], exts, title=ctx["title"], prune=ctx["prune"]):
                continue
            self._active_scan_ctx = ctx
            self.library.set_scanning(True, {
                "title": ctx["title"], "processed": 0, "discovered": 0,
                "added": 0, "removed": 0, "current": "", "fraction": 0.0,
            })
            return
        self.library.set_scanning(False)

    def _cancel_scan(self) -> None:
        self._scan_queue.clear()
        if self.scan.is_scanning:
            self.scan.cancel()
            self._notify("正在取消扫描…", "info")
        else:
            self.library.set_scanning(False)

    def _on_scan_progress(self, info: dict) -> None:
        if self._active_scan_ctx is not None:
            self.library.update_scan(info)

    def _on_scan_finished(self, result: dict) -> None:
        ctx = self._active_scan_ctx or {}
        self._active_scan_ctx = None
        self.library.set_scanning(False)
        self.library.reload(preserve_scroll=True)
        if hasattr(self, "settings_page"):
            self.settings_page.enforce_cache_limit(notify=False)
        self._refresh_sidebar_stats()

        cancelled = bool(result.get("cancelled"))
        error = str(result.get("error") or "")
        added = int(result.get("added") or 0)
        updated = int(result.get("updated") or 0)
        removed = int(result.get("removed") or 0)
        failed = int(result.get("failed") or 0)
        discovered = int(result.get("discovered") or 0)
        changed = bool(added or updated or removed)
        silent = bool(ctx.get("silent"))
        mode = str(ctx.get("mode") or "import")
        has_next = bool(self._scan_queue)

        if has_next:
            self._start_next_scan()

        if not cancelled and not error:
            play_path = ctx.get("play_path")
            if play_path:
                found = self.repo.get_media_by_path(os.path.normpath(os.path.abspath(str(play_path))))
                if found:
                    self._play_media(int(found["id"]))
                else:
                    self._notify("未能打开所选视频", "error")

        if not silent:
            if cancelled:
                if not has_next:
                    self._notify("已取消扫描", "info")
            elif error:
                self._notify(f"扫描失败：{error}", "error")
            elif changed:
                parts = []
                if added:
                    parts.append(f"新增 {added} 个")
                if updated:
                    parts.append(f"更新 {updated} 个")
                if removed:
                    parts.append(f"移除 {removed} 个")
                if failed:
                    parts.append(f"失败 {failed} 个")
                kind = "warning" if failed and not (added or updated or removed) else "success"
                self._notify("媒体库已更新：" + " · ".join(parts), kind)
            elif failed and not discovered:
                self._notify("扫描未能读取任何媒体文件", "warning")
            elif not ctx.get("play_path"):
                if mode == "full":
                    self._notify("媒体库已是最新", "info")
                elif mode == "import":
                    if discovered == 0:
                        self._notify("所选位置没有找到支持的视频", "info")
                    else:
                        self._notify("所选视频已在媒体库中", "info")

    def _on_covers_changed(self, ids: list) -> None:
        for raw_id in ids or []:
            try:
                media_id = int(raw_id)
            except (TypeError, ValueError):
                continue
            media = self.repo.get_media(media_id)
            if not media:
                continue
            self.covers.invalidate(media.get("thumb"))
            if (self.detail.media is not None
                    and int(self.detail.media.get("id", -1)) == media_id
                    and not self.detail.is_dirty()):
                self.detail.reload_after_cover()
        self.library.grid.update()
        self.sidebar.refresh_cover()

    def _refresh_sidebar_stats(self) -> None:
        try:
            self.sidebar.set_stats(self.repo.stats())
        except Exception:
            pass

    # ------------------------------------------------------------ file actions
    def _media_filter(self) -> str:
        exts = extensions_list(str(self.settings.get("extensions", "")))
        patterns = " ".join(f"*.{e}" for e in exts)
        return f"视频与动图 ({patterns});;所有文件 (*)"

    def _last_dir(self) -> str:
        last = str(self.settings.get("last_dir", "") or "")
        if last and os.path.isdir(last):
            return last
        return str(Path.home())

    def open_files_dialog(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, "打开视频", self._last_dir(), self._media_filter())
        if not files:
            return
        self.settings.set("last_dir", str(Path(files[0]).parent))
        self.import_paths(files, play_first=True)

    def add_folder_dialog(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "添加文件夹", self._last_dir(),
                                                  QFileDialog.Option.ShowDirsOnly)
        if not folder:
            return
        self.settings.set("last_dir", str(Path(folder).parent))
        if self.repo.root_exists(folder):
            self._notify("该文件夹已在媒体库中", "info")
            return
        depth = self._scan_depth_setting()
        self.repo.add_root(folder, depth)
        self.settings_page.reload()
        if self._current_page == "settings":
            self.settings_page.reload()
        self._enqueue_scan([ScanSource(folder, depth=depth, title=Path(folder).name)],
                           prune=False, title="正在扫描添加的文件夹", mode="import")
        if self.scan.is_scanning and self._active_scan_ctx is not None:
            self._notify("已加入扫描队列", "info")

    def _scan_depth_setting(self) -> int:
        try:
            depth = int(self.settings.get("scan_depth", 3) or 3)
        except (TypeError, ValueError):
            depth = 3
        return max(0, min(10, depth))

    def _on_files_dropped(self, paths: list) -> None:
        self.import_paths(paths)

    def import_paths(self, paths: list, *, play_first: bool = False) -> None:
        exts = set(extensions_list(str(self.settings.get("extensions", ""))))
        files: list[str] = []
        dirs: list[str] = []
        unsupported = 0
        seen_files: set[str] = set()
        for raw in paths or []:
            try:
                p = Path(str(raw)).expanduser()
            except (TypeError, ValueError):
                unsupported += 1
                continue
            if p.is_dir():
                dirs.append(os.path.normpath(str(p.resolve())))
            elif p.is_file():
                ext = p.suffix.lower().lstrip(".")
                if ext in exts:
                    norm = os.path.normpath(str(p.resolve()))
                    key = os.path.normcase(norm)
                    if key not in seen_files:
                        seen_files.add(key)
                        files.append(norm)
                else:
                    unsupported += 1
            else:
                unsupported += 1

        new_dirs: list[str] = []
        seen_dirs: set[str] = set()
        depth = self._scan_depth_setting()
        for folder in dirs:
            key = os.path.normcase(folder)
            if key in seen_dirs:
                continue
            seen_dirs.add(key)
            if self.repo.root_exists(folder):
                continue
            self.repo.add_root(folder, depth)
            new_dirs.append(folder)
        if new_dirs:
            self.settings_page.reload()
        if not files and not new_dirs:
            if unsupported:
                self._notify("没有找到支持的视频文件", "warning")
            else:
                self._notify("所选内容已在媒体库中", "info")
            return
        sources: list[ScanSource] = [ScanSource(folder, depth=depth, title=Path(folder).name)
                                    for folder in new_dirs]
        sources.extend(ScanSource(f, depth=1, is_file=True) for f in files)
        play_path = files[0] if play_first and files else None
        self._enqueue_scan(sources, prune=False, title="正在导入视频", mode="import",
                           play_path=play_path)
        if self.scan.is_scanning and self._active_scan_ctx is not None:
            # The newly queued batch may not be the one currently running.
            self._notify("已加入扫描队列", "info")

    # ----------------------------------------------------------- media actions
    def _reveal_media(self, media_id: int) -> None:
        media = self.repo.get_media(int(media_id))
        if not media:
            self._notify("视频记录不存在", "error")
            return
        if not open_in_explorer_select(str(media.get("path") or "")):
            self._notify("无法在资源管理器中显示该文件", "error")

    def _regenerate_cover(self, media_id: int) -> None:
        media = self.repo.get_media(int(media_id))
        if not media:
            self._notify("视频记录不存在", "error")
            return
        self.covers.invalidate(media.get("thumb"))
        self.scan.request_cover(media)
        self.library.grid.update()
        self._notify("正在重新生成封面", "info")

    def _remove_from_library(self, media_id: int) -> None:
        media = self.repo.get_media(int(media_id))
        if not media:
            return
        box = QMessageBox(self)
        box.setWindowTitle("从媒体库移除")
        box.setIcon(QMessageBox.Icon.Question)
        box.setText("要从媒体库移除这个视频吗？")
        box.setInformativeText("只会移除媒体库记录与封面，不会删除源文件。")
        remove_btn = box.addButton("移除", QMessageBox.ButtonRole.DestructiveRole)
        cancel_btn = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel_btn)
        box.setEscapeButton(cancel_btn)
        box.exec()
        if box.clickedButton() is not remove_btn:
            return
        thumb = str(media.get("thumb") or "")
        self.repo.delete_media(int(media_id))
        self.covers.invalidate(thumb)
        if thumb:
            for suffix in (".webp", ".jpg"):
                try:
                    (self.thumbs_dir / (Path(thumb).stem + suffix)).unlink(missing_ok=True)
                except OSError:
                    pass
        if self._now_media_id == int(media_id):
            self._now_media_id = None
            self.sidebar.set_current_media(None)
        self.library.reload(preserve_scroll=True)
        self._refresh_sidebar_stats()
        self._notify("已从媒体库移除", "success")

    def _delete_source(self, media_id: int) -> None:
        media = self.repo.get_media(int(media_id))
        if not media:
            return
        path = str(media.get("path") or "")
        if not path or not os.path.isfile(path):
            self._notify("源文件不存在，无法移入回收站", "warning")
            return
        box = QMessageBox(self)
        box.setWindowTitle("删除源文件")
        box.setIcon(QMessageBox.Icon.Warning)
        box.setText("要把源文件移入系统回收站吗？")
        box.setInformativeText("可在系统回收站中恢复。此操作会同时移除媒体库记录。")
        delete_btn = box.addButton("移入回收站", QMessageBox.ButtonRole.DestructiveRole)
        cancel_btn = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel_btn)
        box.setEscapeButton(cancel_btn)
        box.exec()
        if box.clickedButton() is not delete_btn:
            return
        ok, message = QFile.moveToTrash(path)
        if not ok:
            self._notify(f"无法移入回收站：{message or '未知错误'}", "error")
            return
        thumb = str(media.get("thumb") or "")
        self.repo.delete_media(int(media_id))
        self.covers.invalidate(thumb)
        if thumb:
            for suffix in (".webp", ".jpg"):
                try:
                    (self.thumbs_dir / (Path(thumb).stem + suffix)).unlink(missing_ok=True)
                except OSError:
                    pass
        if self._now_media_id == int(media_id):
            self._now_media_id = None
            self.sidebar.set_current_media(None)
        self.library.reload(preserve_scroll=True)
        self._refresh_sidebar_stats()
        self._notify("源文件已移入回收站", "success")

    # --------------------------------------------------------------- helpers
    def _notify(self, text: str, kind: str = "info") -> None:
        payload = str(text or "")
        if not payload:
            return
        if kind not in ("success", "error", "info", "warning"):
            kind = "info"
        self.toast.show_message(payload, 2600, kind)

    # ------------------------------------------------------------- lifecycle
    def closeEvent(self, event) -> None:  # type: ignore[override]
        if self._shutting_down:
            event.accept()
            return
        if hasattr(self, "detail") and self.detail.media is not None and self.detail.is_dirty():
            box = QMessageBox(self)
            box.setWindowTitle("尚未保存")
            box.setIcon(QMessageBox.Icon.Question)
            box.setText("当前视频信息有未保存的修改。")
            box.setInformativeText("关闭窗口前要保存这些修改吗？")
            save_btn = box.addButton("保存修改", QMessageBox.ButtonRole.AcceptRole)
            discard_btn = box.addButton("放弃修改", QMessageBox.ButtonRole.DestructiveRole)
            cancel_btn = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(save_btn)
            box.setEscapeButton(cancel_btn)
            box.exec()
            clicked = box.clickedButton()
            if clicked is cancel_btn:
                event.ignore()
                return
            if clicked is save_btn and not self.detail.save():
                event.ignore()
                return
            if clicked is discard_btn:
                discard = getattr(self.detail, "_discard_changes", None)
                if callable(discard):
                    discard()
        if not self._fullscreen and not self.isFullScreen():
            try:
                geometry = bytes(self.saveGeometry())
                self.settings.set("window_geometry", base64.b64encode(geometry).decode("ascii"))
                self.settings.set("window_maximized", bool(self._maximized or self.isMaximized()))
            except Exception:
                pass
        self._shutting_down = True
        self._scan_queue.clear()
        if self._rescan_timer is not None:
            self._rescan_timer.stop()
        self._bg_timer.stop()
        try:
            self.player.shutdown(save=bool(self.settings.get("save_on_exit", True)))
        except Exception:
            pass
        try:
            self.scan.shutdown()
        except Exception:
            pass
        try:
            self.db.close()
        except Exception:
            pass
        event.accept()
