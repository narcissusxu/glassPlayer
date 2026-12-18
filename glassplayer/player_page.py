"""Full playback page: normal video through Qt Multimedia and animated images
through QImageReader, with a hand-painted cinematic surface and floating glass
controls.  All colours outside the active theme are fixed dark overlay tokens so
that controls stay readable above any bright video frame.
"""
from __future__ import annotations

import os
import re
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import (
    QEasingCurve, QElapsedTimer, QEvent, QPoint, QPointF, QPropertyAnimation,
    QRect, QRectF, QSize, Qt, QTimer, QUrl, Signal,
)
from PySide6.QtGui import (
    QColor, QCursor, QFont, QFontMetrics, QImage, QImageReader, QLinearGradient,
    QPainter, QPainterPath, QPen, QPixmap, QRadialGradient,
)
from PySide6.QtMultimedia import (
    QAudioOutput, QMediaMetaData, QMediaPlayer, QVideoFrame, QVideoSink,
)
from PySide6.QtWidgets import (
    QFileDialog, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QMenu, QPushButton,
    QSizePolicy, QVBoxLayout, QWidget,
)

from . import icons
from .settings import os_reduce_motion
from .subtitles import active_cue, find_external_subtitles, load_subtitle, subtitle_track_label
from .theme import active_theme, paint_aurora, theme_by_key, with_alpha
from .utils import format_duration, screenshot_directory
from .widgets import IconButton, PillButton


NIGHT = theme_by_key("night")
ACCENT = QColor(NIGHT.accent)
ACCENT_LIGHT = QColor("#8CB4FF")
BODY_FONT = "Microsoft YaHei UI"
MONO_FONT = "Cascadia Mono"


def _font(px: int, weight: QFont.Weight = QFont.Weight.Normal,
          family: str = BODY_FONT) -> QFont:
    f = QFont(family)
    f.setPixelSize(int(px))
    f.setWeight(weight)
    return f


class _ElidedLabel(QWidget):
    """Single-line label with real ellipsis; used over video so its colour never
    depends on the surrounding stylesheet."""

    def __init__(self, text: str = "", *, px: int = 14,
                 color: str = "#F2F3F5", weight: QFont.Weight = QFont.Weight.Normal,
                 parent=None):
        super().__init__(parent)
        self._text = text
        self._px = px
        self._color = QColor(color)
        self._weight = weight
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(max(px + 8, 22))
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def setText(self, text: str) -> None:
        self._text = str(text or "")
        self.setToolTip(self._text)
        self.update()

    def text(self) -> str:
        return self._text

    def sizeHint(self) -> QSize:
        return QSize(120, max(self._px + 8, 22))

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        p.setFont(_font(self._px, self._weight))
        p.setPen(self._color)
        text = self.fontMetrics().elidedText(self._text, Qt.TextElideMode.ElideRight, max(0, self.width()))
        p.drawText(self.rect(), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), text)


class _SeekBar(QWidget):
    """A 4 px progress line that grows on hover, with a time bubble and drag seek."""

    seekRequested = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(32)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("播放进度")
        self._duration = 0
        self._position = 0
        self._buffered = 0.0
        self._hover_x: float | None = None
        self._dragging = False

    def set_duration(self, duration: int) -> None:
        self._duration = max(0, int(duration or 0))
        self._position = min(self._position, self._duration)
        self.update()

    def set_position(self, pos: int) -> None:
        if not self._dragging:
            self._position = max(0, int(pos or 0))
            self.update()

    def set_buffered(self, fraction: float) -> None:
        self._buffered = max(0.0, min(1.0, float(fraction or 0.0)))
        self.update()

    def _track(self) -> tuple[float, float, float]:
        return 6.0, max(6.0, self.width() - 6.0), self.height() - 11.0

    def _ms_at(self, x: float) -> int:
        left, right, _ = self._track()
        if self._duration <= 0 or right <= left:
            return 0
        ratio = max(0.0, min(1.0, (x - left) / (right - left)))
        return int(round(ratio * self._duration))

    def _set_from_x(self, x: float, emit: bool) -> None:
        if self._duration <= 0:
            return
        self._hover_x = max(self._track()[0], min(self._track()[1], x))
        self._position = self._ms_at(self._hover_x)
        self.update()
        if emit:
            self.seekRequested.emit(self._position)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self.setFocus()
            self._set_from_x(event.position().x(), True)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._dragging:
            self._set_from_x(event.position().x(), True)
        else:
            self._hover_x = max(self._track()[0], min(self._track()[1], event.position().x()))
            self.update()
        event.accept()

    def mouseReleaseEvent(self, event):
        if self._dragging and event.button() == Qt.MouseButton.LeftButton:
            self._set_from_x(event.position().x(), True)
            self._dragging = False
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event):
        if not self._dragging:
            self._hover_x = None
        self.update()
        super().leaveEvent(event)

    def wheelEvent(self, event):
        event.ignore()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        left, right, cy = self._track()
        width = right - left
        active = self._hover_x is not None or self._dragging or self.hasFocus()
        height = 7.0 if active else 4.0
        track = QRectF(left, cy - height / 2, width, height)
        path = QPainterPath()
        path.addRoundedRect(track, height / 2, height / 2)
        p.fillPath(path, QColor(255, 255, 255, 56))
        if self._buffered > 0:
            b = QRectF(left, cy - height / 2, width * self._buffered, height)
            bp = QPainterPath()
            bp.addRoundedRect(b, height / 2, height / 2)
            p.fillPath(bp, QColor(255, 255, 255, 38))
        if self._duration > 0:
            ratio = max(0.0, min(1.0, self._position / self._duration))
            played = QRectF(left, cy - height / 2, max(height, width * ratio), height)
            pp = QPainterPath()
            pp.addRoundedRect(played, height / 2, height / 2)
            grad = QLinearGradient(left, 0, left + width, 0)
            grad.setColorAt(0.0, QColor("#4E7BFF"))
            grad.setColorAt(1.0, QColor("#8FB6FF"))
            p.fillPath(pp, grad)
            # White handle on hover/drag, small dot otherwise.
            hx = left + width * ratio
            hr = 6.0 if active else 4.0
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(245, 249, 255))
            p.drawEllipse(QPointF(hx, cy), hr, hr)

        if active and self._hover_x is not None and self._duration > 0:
            text = format_duration(self._ms_at(self._hover_x))
            fm = QFontMetrics(_font(11, QFont.Weight.DemiBold, MONO_FONT))
            bw = fm.horizontalAdvance(text) + 16
            bh = 21.0
            bx = max(2.0, min(self.width() - bw - 2.0, self._hover_x - bw / 2))
            bubble = QRectF(bx, 0.5, bw, bh)
            bp = QPainterPath()
            bp.addRoundedRect(bubble, 7, 7)
            p.fillPath(bp, QColor(10, 14, 22, 238))
            p.setPen(QPen(QColor(255, 255, 255, 36), 1))
            p.drawPath(bp)
            p.setPen(QColor("#F2F3F5"))
            p.setFont(_font(11, QFont.Weight.DemiBold, MONO_FONT))
            p.drawText(bubble, int(Qt.AlignmentFlag.AlignCenter), text)
        p.end()


class _VolumeSlider(QWidget):
    valueChanged = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(64, 24)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("音量")
        self._value = 80
        self._hover = False
        self._dragging = False

    def value(self) -> int:
        return self._value

    def setValue(self, value: int) -> None:
        value = max(0, min(100, int(value)))
        if value != self._value:
            self._value = value
            self.update()
            self.valueChanged.emit(value)
        else:
            self.update()

    def _track(self) -> tuple[float, float, float]:
        return 5.0, max(5.0, self.width() - 5.0), self.height() / 2

    def _set_from_x(self, x: float) -> None:
        left, right, _ = self._track()
        ratio = max(0.0, min(1.0, (x - left) / max(1.0, right - left)))
        self.setValue(int(round(ratio * 100)))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._set_from_x(event.position().x())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._dragging:
            self._set_from_x(event.position().x())
        event.accept()

    def mouseReleaseEvent(self, event):
        self._dragging = False
        super().mouseReleaseEvent(event)

    def enterEvent(self, event):
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if delta:
            self.setValue(self._value + (5 if delta > 0 else -5))
            event.accept()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        left, right, cy = self._track()
        w = right - left
        h = 5.0 if (self._hover or self._dragging) else 4.0
        base = QRectF(left, cy - h / 2, w, h)
        path = QPainterPath()
        path.addRoundedRect(base, h / 2, h / 2)
        p.fillPath(path, QColor(255, 255, 255, 54))
        fw = max(0.0, w * self._value / 100.0)
        if fw > 0:
            fill = QRectF(left, cy - h / 2, max(h, fw), h)
            fp = QPainterPath()
            fp.addRoundedRect(fill, h / 2, h / 2)
            grad = QLinearGradient(left, 0, right, 0)
            grad.setColorAt(0.0, QColor("#5C86FF"))
            grad.setColorAt(1.0, QColor("#A6C4FF"))
            p.fillPath(fp, grad)
        hx = left + w * self._value / 100.0
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#F4F7FF"))
        p.drawEllipse(QPointF(hx, cy), 5.0 if self._hover or self._dragging else 4.0,
                      5.0 if self._hover or self._dragging else 4.0)


class _ResumeBanner(QWidget):
    continueRequested = Signal()
    restartRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(64)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 8, 16, 8)
        lay.setSpacing(10)
        icon = QLabel(self)
        icon.setFixedSize(22, 22)
        icon.setPixmap(icons.make_pixmap("clock", QColor("#B9D0FF"), 20))
        icon.setStyleSheet("background: transparent;")
        lay.addWidget(icon, 0, Qt.AlignmentFlag.AlignVCenter)
        texts = QVBoxLayout()
        texts.setSpacing(0)
        self.title = QLabel("上次看到 00:00", self)
        self.title.setFont(_font(13, QFont.Weight.DemiBold))
        self.title.setStyleSheet("color: #F2F3F5; background: transparent;")
        self.hint = QLabel("5 秒后自动从该位置继续播放", self)
        self.hint.setFont(_font(11))
        self.hint.setStyleSheet("color: rgba(226, 235, 255, 0.62); background: transparent;")
        texts.addWidget(self.title)
        texts.addWidget(self.hint)
        lay.addLayout(texts, 1)
        self.restart_btn = PillButton("从头开始", self, icon_name="restart", height=32,
                                      tokens_key="night", tooltip="从头开始播放")
        self.continue_btn = PillButton("继续播放", self, icon_name="play", variant="accent",
                                       height=32, tokens_key="night", tooltip="从上次位置继续",
                                       glow=False)
        self.restart_btn.clicked.connect(self.restartRequested)
        self.continue_btn.clicked.connect(self.continueRequested)
        lay.addWidget(self.restart_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addWidget(self.continue_btn, 0, Qt.AlignmentFlag.AlignVCenter)

    def set_target(self, ms: int) -> None:
        self.title.setText(f"上次看到 {format_duration(ms)}")

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(r, 18, 18)
        p.fillPath(path, QColor(13, 18, 28, 224))
        grad = QLinearGradient(r.left(), r.top(), r.left(), r.top() + r.height() * 0.65)
        grad.setColorAt(0.0, QColor(255, 255, 255, 20))
        grad.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.fillPath(path, grad)
        p.setPen(QPen(QColor(255, 255, 255, 36), 1))
        p.drawPath(path)


class _ControlBar(QWidget):
    def __init__(self, page: "PlayerPage"):
        super().__init__(page.stage)
        self.page = page
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 5, 16, 10)
        root.setSpacing(0)
        self.seek = _SeekBar(self)
        self.seek.seekRequested.connect(page.seek)
        root.addWidget(self.seek)
        self.seek.setVisible(False)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        root.addLayout(row)

        self.play = IconButton("play", self, size=44, icon_size=19, variant="accent",
                               tokens_key="night", tooltip="播放 (Space)",
                               accessible_name="播放或暂停")
        self.play.clicked.connect(page.toggle_play)
        row.addWidget(self.play)

        self.time = QLabel("00:00 / 00:00", self)
        self.time.setFont(_font(12, QFont.Weight.Medium, MONO_FONT))
        self.time.setStyleSheet("color: rgba(232, 240, 255, 0.88); background: transparent;")
        self.time.setMinimumWidth(96)
        self.time.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.time)
        row.addStretch(1)

        self.loop = PillButton("循环", self, icon_name="loop", height=32, min_width=78,
                               tokens_key="night", tooltip="动图循环次数")
        self.loop.clicked.connect(lambda: page.show_loop_menu(self.loop))
        row.addWidget(self.loop)
        self.loop.setVisible(False)

        self.speed = PillButton("1.0x", self, icon_name="speed", height=32, min_width=72,
                                tokens_key="night", tooltip="播放速度 ([ / ])")
        self.speed.clicked.connect(lambda: page.show_speed_menu(self.speed))
        row.addWidget(self.speed)

        self.subtitle_btn = IconButton("subtitle", self, size=36, tokens_key="night",
                                       tooltip="字幕", accessible_name="字幕设置")
        self.subtitle_btn.clicked.connect(lambda: page.show_subtitle_menu(self.subtitle_btn))
        row.addWidget(self.subtitle_btn)

        self.audio_btn = IconButton("audio", self, size=36, tokens_key="night",
                                    tooltip="音轨", accessible_name="音轨")
        self.audio_btn.clicked.connect(lambda: page.show_audio_menu(self.audio_btn))
        row.addWidget(self.audio_btn)

        self.aspect_btn = PillButton("原始", self, icon_name="video", height=32, min_width=78,
                                     tokens_key="night", tooltip="画面比例")
        self.aspect_btn.clicked.connect(lambda: page.show_aspect_menu(self.aspect_btn))
        row.addWidget(self.aspect_btn)

        self.volume_btn = IconButton("volume", self, size=36, tokens_key="night",
                                     tooltip="静音 (M)", accessible_name="静音")
        self.volume_btn.clicked.connect(page.toggle_mute)
        row.addWidget(self.volume_btn)
        self.volume_slider = _VolumeSlider(self)
        self.volume_slider.valueChanged.connect(page.set_volume_from_ui)
        row.addWidget(self.volume_slider)

        self.screenshot_btn = IconButton("screenshot", self, size=36, tokens_key="night",
                                         tooltip="截图 (S)", accessible_name="截图")
        self.screenshot_btn.clicked.connect(page.take_screenshot)
        row.addWidget(self.screenshot_btn)

        self.fullscreen_btn = IconButton("fullscreen", self, size=36, tokens_key="night",
                                         tooltip="全屏 (F / 双击画面)", accessible_name="全屏")
        self.fullscreen_btn.clicked.connect(page.fullscreenRequested.emit)
        row.addWidget(self.fullscreen_btn)

    def video_widgets(self) -> list[QWidget]:
        return [self.seek, self.time, self.subtitle_btn, self.audio_btn, self.aspect_btn,
                self.volume_btn, self.volume_slider, self.screenshot_btn, self.fullscreen_btn]

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(r, 22, 22)
        p.fillPath(path, QColor(12, 17, 27, 204))
        grad = QLinearGradient(r.left(), r.top(), r.left(), r.top() + r.height() * 0.7)
        grad.setColorAt(0.0, QColor(255, 255, 255, 24))
        grad.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.fillPath(path, grad)
        p.setPen(QPen(QColor(255, 255, 255, 32), 1))
        p.drawPath(path)


class PlayerStage(QWidget):
    def __init__(self, page: "PlayerPage"):
        super().__init__(page)
        self.page = page
        self.frame: QVideoFrame | None = None
        self.image: QImage | None = None
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setMinimumSize(320, 240)

    def set_frame(self, frame: QVideoFrame) -> None:
        self.frame = frame
        self.image = None
        self.update()

    def set_image(self, image: QImage) -> None:
        self.image = image
        self.frame = None
        self.update()

    def clear_visual(self) -> None:
        self.frame = None
        self.image = None
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.page._arrange_stage()

    def _fit(self, ar: float, area: QRectF) -> QRectF:
        if ar <= 0:
            ar = 16 / 9
        if area.width() / max(1.0, area.height()) > ar:
            h = area.height()
            w = h * ar
        else:
            w = area.width()
            h = w / ar
        return QRectF(area.center().x() - w / 2, area.center().y() - h / 2, w, h)

    def _video_target(self, ar: float, area: QRectF) -> QRectF:
        mode = self.page._aspect
        if mode == "填充":
            return area
        if mode == "裁剪":
            sw = max(area.width() / max(0.001, ar), area.height())
            sh = sw / max(0.001, ar)
            if sh < area.height():
                sh = area.height()
                sw = sh * ar
            return QRectF(area.center().x() - sw / 2, area.center().y() - sh / 2, sw, sh)
        if mode == "16:9":
            return self._fit(16 / 9, area)
        if mode == "4:3":
            return self._fit(4 / 3, area)
        return self._fit(ar, area)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        w, h = max(1, self.width()), max(1, self.height())
        radius = 0.0 if self.page._fullscreen else 22.0
        path = QPainterPath()
        path.addRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), radius, radius)
        p.setClipPath(path)

        # Cinematic backdrop.
        bg = QLinearGradient(0, 0, w, h)
        bg.setColorAt(0.0, QColor("#111927"))
        bg.setColorAt(0.55, QColor("#080C14"))
        bg.setColorAt(1.0, QColor("#030508"))
        p.fillRect(QRectF(0, 0, w, h), bg)
        if self.page._media is None:
            # Soft aurora blooms behind the idle/error message.
            for cx, cy, rad, col in (
                (w * 0.18, h * 0.22, w * 0.42, QColor(63, 105, 255, 70)),
                (w * 0.84, h * 0.76, w * 0.40, QColor(112, 79, 220, 58)),
                (w * 0.62, h * 0.10, w * 0.3, QColor(61, 170, 232, 38)),
            ):
                g = QRadialGradient(QPointF(cx, cy), rad)
                g.setColorAt(0.0, col)
                g.setColorAt(1.0, QColor(col.red(), col.green(), col.blue(), 0))
                p.fillRect(QRectF(0, 0, w, h), g)

        area = QRectF(0, 0, w, h)
        has_visual = False
        if self.frame is not None and self.frame.isValid():
            fw, fh = self.frame.width(), self.frame.height()
            if fw > 0 and fh > 0:
                target = self._video_target(fw / fh, area)
                try:
                    self.frame.paint(p, target, QVideoFrame.PaintOptions())
                    has_visual = True
                except Exception:
                    pass
        elif self.image is not None and not self.image.isNull():
            iw, ih = self.image.width(), self.image.height()
            target = self._video_target(iw / max(1, ih), area)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            p.drawImage(target, self.image)
            has_visual = True

        page = self.page
        if has_visual:
            if page._controls_visible or page._resume_active:
                top_h = min(150.0, h * 0.34)
                g = QLinearGradient(0, 0, 0, top_h)
                g.setColorAt(0.0, QColor(0, 0, 0, 158))
                g.setColorAt(1.0, QColor(0, 0, 0, 0))
                p.fillRect(QRectF(0, 0, w, top_h), g)
                bot_h = min(260.0, h * 0.45)
                g = QLinearGradient(0, h - bot_h, 0, h)
                g.setColorAt(0.0, QColor(0, 0, 0, 0))
                g.setColorAt(1.0, QColor(0, 0, 0, 206))
                p.fillRect(QRectF(0, h - bot_h, w, bot_h), g)
            page._paint_subtitle(p, w, h)
        elif page._media is None:
            # Idle invitation.
            ico = icons.make_pixmap("film", QColor("#AFC2DE"), 64)
            p.drawPixmap(int((w - 64) / 2), int(h * 0.34), ico)
            p.setPen(QColor("#F2F3F5"))
            p.setFont(_font(20, QFont.Weight.DemiBold))
            p.drawText(QRectF(0, h * 0.34 + 82, w, 34), int(Qt.AlignmentFlag.AlignCenter), "准备播放")
            p.setPen(QColor(216, 227, 244, 168))
            p.setFont(_font(13))
            p.drawText(QRectF(20, h * 0.34 + 122, w - 40, 28), int(Qt.AlignmentFlag.AlignCenter),
                       "在媒体库选择一个视频，或把文件直接拖入窗口")
        elif page._error_text:
            ico = icons.make_pixmap("warning", QColor("#FF9E92"), 52)
            p.drawPixmap(int((w - 52) / 2), int(h * 0.32), ico)
            p.setPen(QColor("#F2F3F5"))
            p.setFont(_font(18, QFont.Weight.DemiBold))
            p.drawText(QRectF(24, h * 0.32 + 66, w - 48, 32), int(Qt.AlignmentFlag.AlignCenter),
                       "无法播放此视频")
            p.setPen(QColor(216, 227, 244, 170))
            p.setFont(_font(12))
            rect = QRectF(w * 0.14, h * 0.32 + 104, w * 0.72, 70)
            p.drawText(rect, int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop |
                                Qt.TextFlag.TextWordWrap), page._error_text)
        elif page._loading:
            # Spinner + caption.
            rect = QRectF((w - 38) / 2, (h - 38) / 2 - 12, 38, 38)
            pen = QPen(QColor(255, 255, 255, 50), 3.5)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(rect)
            pen.setColor(ACCENT_LIGHT)
            p.setPen(pen)
            p.drawArc(rect, int(page._spinner_angle * 16), 100 * 16)
            p.setPen(QColor(220, 231, 249, 180))
            p.setFont(_font(12))
            p.drawText(QRectF(0, h / 2 + 24, w, 26), int(Qt.AlignmentFlag.AlignCenter), "正在打开…")

        osd = getattr(page, "_osd_text", "")
        if osd:
            fm = QFontMetrics(_font(13, QFont.Weight.DemiBold))
            bw = min(w - 40, fm.horizontalAdvance(osd) + 34)
            bh = 34.0
            bx = (w - bw) / 2
            by = 78.0 if page._controls_visible else 26.0
            bubble = QRectF(bx, by, bw, bh)
            bp = QPainterPath()
            bp.addRoundedRect(bubble, 12, 12)
            p.fillPath(bp, QColor(10, 14, 22, 226))
            p.setPen(QPen(QColor(255, 255, 255, 34), 1))
            p.drawPath(bp)
            p.setFont(_font(13, QFont.Weight.DemiBold))
            p.setPen(QColor("#F2F3F5"))
            p.drawText(bubble, int(Qt.AlignmentFlag.AlignCenter), fm.elidedText(osd, Qt.TextElideMode.ElideRight, int(bw - 20)))

        p.setClipping(False)
        p.setPen(QPen(QColor(255, 255, 255, 24), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)
        p.end()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.page._on_stage_mouse_press()
            self.page._show_controls()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.page._on_stage_mouse_release()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.page._cancel_stage_click()
            self.page.fullscreenRequested.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event):
        self.page._on_stage_mouse_move()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self.page._on_stage_leave()
        super().leaveEvent(event)

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if delta:
            self.page.adjust_volume(5 if delta > 0 else -5)
            event.accept()
            return
        super().wheelEvent(event)


class PlayerPage(QWidget):
    backRequested = Signal()
    historyRequested = Signal()
    fullscreenRequested = Signal()
    alwaysOnTopChanged = Signal(bool)
    notify = Signal(str, str)
    mediaChanged = Signal(int)

    def __init__(self, repo, settings, parent=None):
        super().__init__(parent)
        self.repo = repo
        self.settings = settings
        self._media: dict | None = None
        self._media_id: int | None = None
        self._animated = False
        self._aspect = "原始"
        self._speed = 1.0
        self._loop_limit = 0
        self._loop_done = 0
        self._anim_playing = False
        self._ending = False
        self._duration_ms = 0
        self._loading = False
        self._error_text = ""
        self._ended = False
        self._fullscreen = False
        self._controls_visible = True
        self._resume_active = False
        self._menu_open = False
        self._spinner_angle = 0
        self._subtitle_path = ""
        self._subtitle_cues = []
        self._subtitle_text = ""
        self._subtitle_enabled = False
        self._subtitle_font_size = int(settings.get("subtitle_font_size", 26) or 26)
        self._subtitle_delay_ms = int(settings.get("subtitle_delay_ms", 0) or 0)
        self._subtitle_bottom = 100.0
        self._resume_target_ms = 0
        self._resume_pos = 0
        self._queue: list[int] = []
        self._queue_index = -1
        self._history_started = False
        self._has_history = False
        self._played_ms = 0
        self._last_save_played = 0
        self._clock = QElapsedTimer()
        self._persist_audio_timer = QTimer(self)
        self._persist_audio_timer.setSingleShot(True)
        self._persist_audio_timer.setInterval(350)
        self._persist_audio_timer.timeout.connect(self._persist_audio_settings)
        self._syncing_volume = False
        self._osd_text = ""
        self._pending_seek_ms = 0
        self._pending_play = False
        self._anim_reader: QImageReader | None = None
        self._anim_delay = 80
        self._anim_loops_infinite = True
        self._auto_next_timer = QTimer(self)
        self._auto_next_timer.setSingleShot(True)
        self._auto_next_timer.setInterval(650)
        self._auto_next_timer.timeout.connect(self._auto_advance)

        self._audio = QAudioOutput(self)
        self._player = QMediaPlayer(self)
        self._sink = QVideoSink(self)
        self._player.setAudioOutput(self._audio)
        self._player.setVideoSink(self._sink)
        self._player.setLoops(1)

        self._volume = int(settings.get("volume", 80) or 0)
        self._muted = bool(settings.get("muted", False))
        self._last_volume = int(settings.get("last_volume", self._volume or 80) or 80)
        self._volume = max(0, min(100, self._volume))
        self._last_volume = max(1, min(100, self._last_volume))
        self._audio.setVolume(self._volume / 100.0)
        self._audio.setMuted(self._muted)

        root = QVBoxLayout(self)
        self._root = root
        root.setContentsMargins(24, 58, 24, 20)
        root.setSpacing(0)
        self.stage = PlayerStage(self)
        root.addWidget(self.stage)

        # Floating overlays live inside the video surface.
        self.header = QWidget(self.stage)
        self.header.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        hl = QHBoxLayout(self.header)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(12)
        self.back_btn = IconButton("back", self.header, size=40, tokens_key="night",
                                   tooltip="返回媒体库 (Esc)", accessible_name="返回媒体库")
        self.back_btn.clicked.connect(self._request_back)
        hl.addWidget(self.back_btn)
        title_col = QVBoxLayout()
        title_col.setSpacing(0)
        title_col.setContentsMargins(0, 0, 0, 0)
        self.title_label = _ElidedLabel("", px=20, weight=QFont.Weight.DemiBold)
        self.meta_label = _ElidedLabel("", px=12, color="#C6D3E8")
        title_col.addWidget(self.title_label)
        title_col.addWidget(self.meta_label)
        hl.addLayout(title_col, 1)
        self.history_btn = IconButton("history", self.header, size=38, tokens_key="night",
                                      tooltip="播放历史 (Ctrl+H)", accessible_name="播放历史")
        self.history_btn.clicked.connect(self.historyRequested.emit)
        hl.addWidget(self.history_btn)
        self.pin_btn = IconButton("pin", self.header, size=38, checkable=True, tokens_key="night",
                                  tooltip="窗口置顶", accessible_name="窗口置顶")
        self.pin_btn.toggled.connect(self.alwaysOnTopChanged.emit)
        hl.addWidget(self.pin_btn)

        self.control_bar = _ControlBar(self)
        self.resume_banner = _ResumeBanner(self.stage)
        self.resume_banner.hide()
        self.resume_banner.continueRequested.connect(lambda: self._accept_resume(True))
        self.resume_banner.restartRequested.connect(lambda: self._accept_resume(False))

        self.center_play = IconButton("play", self.stage, size=68, icon_size=26, variant="accent",
                                      tokens_key="night", tooltip="播放 (Space)",
                                      accessible_name="播放")
        self.center_play.clicked.connect(self.toggle_play)
        self.center_play.hide()

        self._header_effect = QGraphicsOpacityEffect(self.header)
        self._header_effect.setOpacity(1.0)
        self.header.setGraphicsEffect(self._header_effect)
        self._control_effect = QGraphicsOpacityEffect(self.control_bar)
        self._control_effect.setOpacity(1.0)
        self.control_bar.setGraphicsEffect(self._control_effect)
        self._header_anim: QPropertyAnimation | None = None
        self._control_anim: QPropertyAnimation | None = None

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.setInterval(1200)
        self._hide_timer.timeout.connect(self._hide_controls_if_idle)
        self._resume_timer = QTimer(self)
        self._resume_timer.setSingleShot(True)
        self._resume_timer.setInterval(5000)
        self._resume_timer.timeout.connect(lambda: self._accept_resume(True))
        self._click_timer = QTimer(self)
        self._click_timer.setSingleShot(True)
        self._click_timer.setInterval(240)
        self._click_timer.timeout.connect(self._fire_stage_click)
        self._click_pending = False
        self._spinner_timer = QTimer(self)
        self._spinner_timer.setInterval(40)
        self._spinner_timer.timeout.connect(self._advance_spinner)
        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(500)
        self._tick_timer.timeout.connect(self._on_tick)
        self._anim_timer = QTimer(self)
        self._anim_timer.setSingleShot(True)
        self._anim_timer.timeout.connect(self._advance_animation)

        self._sink.videoFrameChanged.connect(self._on_frame)
        self._player.positionChanged.connect(self._on_position)
        self._player.durationChanged.connect(self._on_duration)
        self._player.playbackStateChanged.connect(self._on_playback_state)
        self._player.mediaStatusChanged.connect(self._on_media_status)
        self._player.errorOccurred.connect(self._on_error)
        self._player.bufferProgressChanged.connect(self._on_buffer)

        for w in (self.control_bar, self.header, self.resume_banner):
            w.installEventFilter(self)

        self._sync_controls_ui()
        self._set_controls_visible(True, animate=False)
        self._apply_layout_mode()
        self._arrange_stage()

    # ------------------------------------------------------------------ public api
    def open_media(self, media_id: int, *, direct_resume: bool = False,
                   from_start: bool = False, queue: list[int] | None = None,
                   queue_index: int | None = None) -> bool:
        """Open a library item.  Normal entry shows a five-second resume prompt;
        history entry passes direct_resume=True to jump straight to the saved spot."""
        media = self.repo.get_media(int(media_id))
        if not media:
            self._show_error("媒体记录不存在，可能已经从媒体库移除。")
            return False
        self._auto_next_timer.stop()
        self._save_before_switch()
        media_id = int(media["id"])
        if queue is None:
            queue = [media_id]
        if queue_index is None:
            try:
                queue_index = queue.index(media_id)
            except ValueError:
                queue_index = 0
        old_id = self._media_id
        self._media_id = None
        self._stop_playback_engines()
        self._reset_for_media()
        self._media = media
        self._media_id = media_id
        self._queue = [int(x) for x in queue]
        self._queue_index = int(queue_index)
        path = str(media.get("path") or "")
        ext = str(media.get("ext") or Path(path).suffix.lstrip(".")).lower()
        self._animated = ext in {"gif", "webp"}
        self._error_text = ""
        self._ended = False
        self._loading = True
        self._aspect = "原始"
        self._loop_limit = 0
        self._loop_done = 0
        self._speed = 1.0
        self._player.setPlaybackRate(1.0)
        self._subtitle_path = ""
        self._subtitle_cues = []
        self._subtitle_text = ""
        self._subtitle_enabled = False
        self._subtitle_font_size = int(self.settings.get("subtitle_font_size", 26) or 26)
        self._subtitle_delay_ms = int(self.settings.get("subtitle_delay_ms", 0) or 0)
        self._duration_ms = int(media.get("duration_ms") or media.get("duration") or 0)
        history = self.repo.get_history(media_id) or {}
        prev_pos = int(history.get("position_ms") or media.get("position_ms") or 0)
        prev_dur = int(history.get("duration_ms") or self._duration_ms or 0)
        prev_finished = bool(history.get("finished")) or media.get("watched") or \
            (prev_dur > 0 and prev_pos / prev_dur >= 0.96)
        self._has_history = bool(history) and prev_pos > 0
        if from_start and history:
            # "Play from start" keeps the history entry but clears its saved
            # position, exactly like the four restart entry points require.
            reset_dur = int(history.get("duration_ms") or self._duration_ms or 0)
            try:
                self.repo.save_progress(media_id, 0, reset_dur)
            except Exception:
                pass
            history = dict(history)
            history["position_ms"] = 0
            history["finished"] = 0
            self._has_history = True
            prev_pos = 0
        allow_resume = bool(self.settings.get("resume_on_start", True)) and not self._animated \
            and not from_start
        show_prompt = allow_resume and not direct_resume and not prev_finished and \
            prev_pos > 0
        direct_seek = 0
        if allow_resume and direct_resume and not prev_finished and prev_pos > 0:
            direct_seek = prev_pos
        if not path or not Path(path).exists():
            self._show_error("文件不存在或已经被移动：\n" + path)
            self._update_stage_labels()
            return False
        self._pending_seek_ms = direct_seek
        self._resume_target_ms = prev_pos if show_prompt else 0
        self._load_subtitles(path)
        self._update_stage_labels()
        if self._animated:
            ok = self._open_animation(path)
            if not ok:
                return False
            self._set_loading(False)
            self._anim_playing = True
            self._ended = False
            self._clock.start()
            self._tick_timer.start()
            self._schedule_animation_frame()
        else:
            self._player.setSource(QUrl.fromLocalFile(path))
            self._player.setPlaybackRate(1.0)
            self._player.play()
        if show_prompt:
            self._start_resume_prompt()
        else:
            self._resume_active = False
            self.resume_banner.hide()
        self._sync_controls_ui()
        self._update_center_play()
        self._show_controls(animate=False)
        if old_id is not None and old_id != media_id:
            self.mediaChanged.emit(media_id)
        elif old_id is None:
            self.mediaChanged.emit(media_id)
        return True

    def current_media_id(self) -> int | None:
        return self._media_id

    def current_media(self) -> dict | None:
        return self._media

    def is_playing(self) -> bool:
        if self._animated:
            return self._anim_playing
        return self._player.playbackState() == QMediaPlayer.PlaybackState.PlayingState

    def shutdown(self, *, save: bool = True) -> None:
        if save and self.settings.get("save_on_exit", True):
            self._save_on_pause(force=True)
        self._auto_next_timer.stop()
        self._resume_timer.stop()
        self._media_id = None
        self._stop_playback_engines()

    def set_fullscreen_mode(self, fullscreen: bool) -> None:
        self._fullscreen = bool(fullscreen)
        self._apply_layout_mode()
        self._sync_controls_ui()
        self._show_controls(animate=False)
        self._arrange_stage()
        self.stage.update()

    def set_always_on_top(self, checked: bool) -> None:
        self.pin_btn.blockSignals(True)
        self.pin_btn.setChecked(bool(checked))
        self.pin_btn.blockSignals(False)
        self.pin_btn.update()

    def apply_settings(self) -> None:
        # Volume and toggle settings are persisted by their own widgets; when
        # the settings page closes we only need to refresh pointer/tooltips.
        self._sync_controls_ui()

    def refresh_theme(self) -> None:
        # Overlay controls deliberately keep a fixed dark treatment, so only
        # repaint the stage and menus.
        self.stage.update()

    # -------------------------------------------------------------- transport api
    def toggle_play(self) -> None:
        if self._media_id is None or self._error_text:
            return
        self._auto_next_timer.stop()
        if self._resume_active:
            self._dismiss_resume(keep_prompt=True)
        if self._animated:
            if self._anim_playing:
                self._pause_animation()
            else:
                if self._anim_ended:
                    self._anim_ended = False
                    self._anim_reader = QImageReader(str(self._media.get("path") or ""))
                    self._anim_reader.setAutoTransform(True)
                    self._anim_reader.setQuality(100)
                    img = self._anim_reader.read()
                    if not img.isNull():
                        self.stage.set_image(img)
                        self._anim_delay = max(15, int(self._anim_reader.nextImageDelay() or 60))
                        self._loop_done = 0
                self._anim_playing = True
                if not self._clock.isValid():
                    self._clock.start()
                self._tick_timer.start()
                self._schedule_animation_frame()
                self._handle_play_started()
            return
        state = self._player.playbackState()
        if state == QMediaPlayer.PlaybackState.PlayingState:
            self._player.pause()
        else:
            if self._ended or self._player.mediaStatus() == QMediaPlayer.MediaStatus.EndOfMedia:
                self._ended = False
                self._player.setPosition(0)
                self._seek_buffer_ui(0)
            self._player.play()

    def seek(self, position_ms: int) -> None:
        if self._animated or self._media_id is None or self._duration_ms <= 0:
            return
        if self._resume_active:
            self._dismiss_resume()
        pos = max(0, min(int(position_ms), max(0, self._duration_ms - 60)))
        self._ended = False
        self._player.setPosition(pos)
        self._seek_buffer_ui(pos)

    def seek_relative(self, delta_ms: int) -> None:
        if self._animated or self._media_id is None:
            return
        self.seek(self._current_position() + int(delta_ms))

    def restart(self) -> None:
        if self._media_id is None:
            return
        self._auto_next_timer.stop()
        if self._animated:
            self.open_media(self._media_id, from_start=True, queue=self._queue,
                            queue_index=self._queue_index)
            return
        self._dismiss_resume()
        self._reset_saved_progress()
        self._player.setPosition(0)
        self._seek_buffer_ui(0)
        self._ended = False
        self._player.play()
        self.show_osd("已从头开始播放")

    def set_speed(self, speed: float) -> None:
        speed = max(0.25, min(4.0, float(speed)))
        self._speed = speed
        if self._player.playbackRate() != speed:
            self._player.setPlaybackRate(speed)
        if self._animated:
            self._schedule_animation_frame()
        if hasattr(self, "control_bar"):
            self.control_bar.speed.setText(f"{speed:g}x")
        self.show_osd(f"{speed:g}x")

    def speed_step(self, direction: int) -> None:
        speeds = [0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0, 2.5, 3.0]
        idx = min(range(len(speeds)), key=lambda i: abs(speeds[i] - self._speed))
        idx = max(0, min(len(speeds) - 1, idx + (1 if direction > 0 else -1)))
        self.set_speed(speeds[idx])

    def adjust_volume(self, delta: int) -> None:
        new = max(0, min(100, self._volume + int(delta)))
        if self._muted and new > 0:
            self._muted = False
            self._audio.setMuted(False)
        self._set_volume(new, persist=True)
        self.show_osd(f"音量 {new}%")

    def set_volume_from_ui(self, value: int) -> None:
        if self._syncing_volume:
            return
        value = max(0, min(100, int(value)))
        if value > 0:
            self._muted = False
            self._audio.setMuted(False)
            self._last_volume = value
        self._set_volume(value, persist=True)

    def toggle_mute(self) -> None:
        if self._muted or self._volume == 0:
            self._muted = False
            self._audio.setMuted(False)
            target = self._last_volume if self._last_volume > 0 else 80
            self._set_volume(target, persist=True)
            self.show_osd(f"音量 {target}%")
        else:
            self._last_volume = max(1, self._volume)
            self._muted = True
            self._audio.setMuted(True)
            self.show_osd("已静音")
        self._persist_audio_timer.start()
        self._sync_controls_ui()

    def take_screenshot(self) -> None:
        if self._media_id is None:
            return
        image = QImage()
        if self._animated and self.stage.image is not None:
            image = self.stage.image.copy()
        elif self.stage.frame is not None and self.stage.frame.isValid():
            try:
                image = self.stage.frame.toImage()
            except Exception:
                image = QImage()
        if image.isNull():
            image = self.stage.grab().toImage()
        if image.isNull():
            self.show_osd("截图失败")
            self.notify.emit("截图失败，当前画面不可用。", "error")
            return
        try:
            folder = screenshot_directory()
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            path = Path(folder) / f"GlassPlayer_{stamp}.png"
            n = 2
            while path.exists():
                path = Path(folder) / f"GlassPlayer_{stamp}_{n}.png"
                n += 1
            if not image.save(str(path), "PNG"):
                raise OSError("PNG 写入失败")
        except OSError as exc:
            self.show_osd("截图保存失败")
            self.notify.emit(f"截图保存失败：{exc}", "error")
            return
        self.show_osd("截图已保存")
        self.notify.emit(f"截图已保存到 {path}", "success")

    def show_osd(self, text: str) -> None:
        if not hasattr(self, "control_bar"):
            return
        # OSD is painted by the stage so that it can sit above controls.
        self._osd_text = text
        self._osd_until = datetime.now().timestamp() + 1.4
        if not hasattr(self, "_osd_timer"):
            self._osd_timer = QTimer(self)
            self._osd_timer.setSingleShot(True)
            self._osd_timer.timeout.connect(self._clear_osd)
        self._osd_timer.start(1400)
        self.stage.update()

    def _clear_osd(self) -> None:
        self._osd_text = ""
        self.stage.update()

    # ---------------------------------------------------------------- menus
    def show_speed_menu(self, anchor: QWidget) -> None:
        menu = QMenu(self)
        for value in (0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0, 2.5, 3.0):
            act = menu.addAction(f"{value:g}x")
            act.setCheckable(True)
            act.setChecked(abs(value - self._speed) < 1e-6)
            act.triggered.connect(lambda checked=False, v=value: self.set_speed(v))
        self._popup_menu(menu, anchor)

    def show_aspect_menu(self, anchor: QWidget) -> None:
        menu = QMenu(self)
        for name in ("原始", "16:9", "4:3", "填充", "裁剪"):
            act = menu.addAction(name)
            act.setCheckable(True)
            act.setChecked(name == self._aspect)
            act.triggered.connect(lambda checked=False, m=name: self.set_aspect(m))
        self._popup_menu(menu, anchor)

    def set_aspect(self, mode: str) -> None:
        if mode not in ("原始", "16:9", "4:3", "填充", "裁剪"):
            return
        self._aspect = mode
        self.control_bar.aspect_btn.setText(mode)
        self.stage.update()

    def show_loop_menu(self, anchor: QWidget) -> None:
        menu = QMenu(self)
        for label, value in (("无限循环", 0), ("播放 1 次", 1), ("播放 3 次", 3), ("播放 5 次", 5)):
            act = menu.addAction(label)
            act.setCheckable(True)
            act.setChecked(value == self._loop_limit)
            act.triggered.connect(lambda checked=False, v=value: self.set_loop_limit(v))
        self._popup_menu(menu, anchor)

    def set_loop_limit(self, limit: int) -> None:
        self._loop_limit = max(0, int(limit))
        self._loop_done = 0
        if hasattr(self, "control_bar"):
            self.control_bar.loop.setText("循环" if self._loop_limit == 0 else f"{self._loop_limit} 次")
        self.show_osd("无限循环" if self._loop_limit == 0 else f"循环 {self._loop_limit} 次")

    def show_subtitle_menu(self, anchor: QWidget) -> None:
        menu = QMenu(self)
        off = menu.addAction("关闭字幕")
        off.setCheckable(True)
        off.setChecked(not self._subtitle_enabled)
        off.triggered.connect(self.disable_subtitles)
        menu.addSeparator()
        paths = find_external_subtitles(str(self._media.get("path") or "")) if self._media else []
        if self._subtitle_path and self._subtitle_path not in paths:
            paths.append(self._subtitle_path)
        for path in paths:
            act = menu.addAction(subtitle_track_label(path))
            act.setCheckable(True)
            act.setChecked(path == self._subtitle_path and self._subtitle_enabled)
            act.triggered.connect(lambda checked=False, p=path: self.load_subtitle_file(p))
        if not paths:
            none = menu.addAction("未找到同名字幕")
            none.setEnabled(False)
        choose = menu.addAction("选择字幕文件…")
        choose.triggered.connect(self.choose_subtitle_file)
        menu.addSeparator()
        d1 = menu.addAction("延迟 -0.5 秒")
        d1.triggered.connect(lambda: self.adjust_subtitle_delay(-500))
        d2 = menu.addAction("延迟 +0.5 秒")
        d2.triggered.connect(lambda: self.adjust_subtitle_delay(500))
        size_up = menu.addAction("字幕字号 +")
        size_up.triggered.connect(lambda: self.adjust_subtitle_font(2))
        size_down = menu.addAction("字幕字号 -")
        size_down.triggered.connect(lambda: self.adjust_subtitle_font(-2))
        self._popup_menu(menu, anchor)

    def choose_subtitle_file(self) -> None:
        if not self._media:
            return
        path, _ = QFileDialog.getOpenFileName(
            self, "选择字幕文件", str(Path(self._media.get("dir") or "")),
            "字幕文件 (*.srt *.ass *.ssa *.vtt);;所有文件 (*)")
        if path:
            self.load_subtitle_file(path)

    def load_subtitle_file(self, path: str) -> None:
        cues = load_subtitle(path)
        if not cues:
            self.notify.emit("字幕文件为空或格式不受支持。", "error")
            self.show_osd("字幕加载失败")
            return
        self._subtitle_path = path
        self._subtitle_cues = cues
        self._subtitle_enabled = True
        self._update_subtitle_cue()
        self.show_osd(f"已加载字幕：{subtitle_track_label(path)}")

    def disable_subtitles(self) -> None:
        self._subtitle_enabled = False
        self._subtitle_text = ""
        self.stage.update()
        self.show_osd("字幕已关闭")

    def adjust_subtitle_delay(self, delta_ms: int) -> None:
        self._subtitle_delay_ms = max(-10000, min(10000, self._subtitle_delay_ms + int(delta_ms)))
        self.settings.set("subtitle_delay_ms", self._subtitle_delay_ms)
        self._update_subtitle_cue()
        self.show_osd(f"字幕延迟 {self._subtitle_delay_ms / 1000:+.1f}s")

    def adjust_subtitle_font(self, delta: int) -> None:
        self._subtitle_font_size = max(14, min(48, self._subtitle_font_size + int(delta)))
        self.settings.set("subtitle_font_size", self._subtitle_font_size)
        self.stage.update()
        self.show_osd(f"字幕字号 {self._subtitle_font_size}")

    def show_audio_menu(self, anchor: QWidget) -> None:
        menu = QMenu(self)
        tracks = list(self._player.audioTracks())
        current = self._player.activeAudioTrack()
        if not tracks:
            act = menu.addAction("当前文件没有可用音轨")
            act.setEnabled(False)
        else:
            for idx, track in enumerate(tracks):
                # stringValue() converts every field to text inside Qt. value() on
                # AudioCodec raises RuntimeError in PySide6 because the
                # QMediaFormat::AudioCodec enum has no Python converter.
                lang = track.stringValue(QMediaMetaData.Key.Language)
                title = track.stringValue(QMediaMetaData.Key.Title)
                codec = track.stringValue(QMediaMetaData.Key.AudioCodec)
                bits = [str(x).strip() for x in (title, lang, codec) if x and str(x).strip()]
                label = "音轨 %d" % (idx + 1) + (" · " + " · ".join(bits) if bits else "")
                act = menu.addAction(label)
                act.setCheckable(True)
                act.setChecked(idx == current)
                act.triggered.connect(lambda checked=False, i=idx: self._player.setActiveAudioTrack(i))
        self._popup_menu(menu, anchor)

    def _popup_menu(self, menu: QMenu, anchor: QWidget) -> None:
        self._menu_open = True
        self._hide_timer.stop()
        pos = anchor.mapToGlobal(QPoint(0, -menu.sizeHint().height() - 8))
        screen = anchor.screen()
        if screen is not None:
            geo = screen.availableGeometry()
            if pos.x() + menu.sizeHint().width() > geo.right():
                pos.setX(max(geo.left(), geo.right() - menu.sizeHint().width()))
            if pos.y() < geo.top():
                pos.setY(anchor.mapToGlobal(QPoint(0, anchor.height() + 8)).y())
        menu.exec(pos)
        self._menu_open = False
        self._show_controls()

    # ---------------------------------------------------------------- internal state
    def _request_back(self) -> None:
        self.backRequested.emit()

    def _reset_for_media(self) -> None:
        self._media = None
        self._animated = False
        self._ended = False
        self._ending = False
        self._anim_playing = False
        self._duration_ms = 0
        self._loading = True
        self._error_text = ""
        self._pending_seek_ms = 0
        self._history_started = False
        self._has_history = False
        self._played_ms = 0
        self._last_save_played = 0
        self._played_clock_reset()
        self._anim_ended = False
        self._anim_reader = None
        self._anim_loops_infinite = True
        self._resume_active = False
        self._resume_timer.stop()
        self.resume_banner.hide()
        self._resume_target_ms = 0
        self._subtitle_enabled = False
        self._subtitle_text = ""
        self._subtitle_path = ""
        self._subtitle_cues = []
        self._osd_text = ""
        self.stage.clear_visual()
        self._player.setPosition(0)

    def _played_clock_reset(self) -> None:
        self._clock.invalidate()

    def _stop_playback_engines(self) -> None:
        self._auto_next_timer.stop()
        self._anim_timer.stop()
        self._tick_timer.stop()
        self._spinner_timer.stop()
        self._hide_timer.stop()
        self._anim_playing = False
        self._anim_ended = False
        self._loading = False
        self._clock.invalidate()
        try:
            self._player.stop()
        except Exception:
            pass
        try:
            self._player.setSource(QUrl())
        except Exception:
            pass
        self.stage.clear_visual()

    def _load_subtitles(self, path: str) -> None:
        self._subtitle_enabled = False
        self._subtitle_cues = []
        self._subtitle_text = ""
        sidecars = find_external_subtitles(path)
        if not sidecars:
            return
        cues = load_subtitle(sidecars[0])
        if not cues:
            return
        self._subtitle_path = sidecars[0]
        self._subtitle_cues = cues
        self._subtitle_enabled = True

    def _open_animation(self, path: str) -> bool:
        reader = QImageReader(path)
        reader.setAutoTransform(True)
        reader.setQuality(100)
        if not reader.canRead():
            self._show_error(f"无法读取动图：{path}")
            return False
        image = reader.read()
        if image.isNull():
            self._show_error(f"无法解码动图：{reader.errorString() or path}")
            return False
        self._anim_reader = reader
        self._anim_delay = max(15, int(reader.nextImageDelay() or 60))
        self._anim_ended = False
        self.stage.set_image(image)
        return True

    def _schedule_animation_frame(self) -> None:
        if not self._anim_playing:
            return
        delay = max(10, int(self._anim_delay / max(0.25, self._speed)))
        self._anim_timer.start(delay)

    def _advance_animation(self) -> None:
        if not self._anim_playing or self._anim_reader is None:
            return
        image = self._anim_reader.read()
        if image.isNull():
            self._loop_done += 1
            if self._loop_limit > 0 and self._loop_done >= self._loop_limit:
                self._anim_playing = False
                self._anim_ended = True
                self._pause_clock()
                self._tick_timer.stop()
                self._sync_controls_ui()
                self._show_controls(animate=False)
                self._update_center_play()
                return
            self._anim_reader.jumpToImage(0)
            image = self._anim_reader.read()
            if image.isNull():
                self._anim_playing = False
                self._sync_controls_ui()
                self._update_center_play()
                return
        self._anim_delay = max(15, int(self._anim_reader.nextImageDelay() or 60))
        self.stage.set_image(image)
        if self._anim_playing:
            self._schedule_animation_frame()

    def _pause_animation(self) -> None:
        self._anim_playing = False
        self._anim_timer.stop()
        self._pause_clock()
        self._tick_timer.stop()
        self._sync_controls_ui()
        self._show_controls(animate=False)
        self._update_center_play()

    def _show_error(self, message: str) -> None:
        self._error_text = message or "播放失败"
        self._loading = False
        self._ended = False
        self._spinner_timer.stop()
        self._pause_clock()
        self._tick_timer.stop()
        self._anim_timer.stop()
        self._anim_playing = False
        self._sync_controls_ui()
        self._update_center_play()
        self._show_controls(animate=False)
        self.stage.update()
        self.notify.emit(self._error_text, "error")

    def _on_error(self, error, message: str) -> None:
        if error == QMediaPlayer.Error.NoError:
            return
        if self._media_id is None:
            return
        self._show_error(message or self._player.errorString() or "播放失败")

    def _set_loading(self, loading: bool) -> None:
        self._loading = bool(loading)
        if self._loading:
            if not self._spinner_timer.isActive():
                self._spinner_timer.start()
        else:
            self._spinner_timer.stop()
        self.stage.update()
        self._update_center_play()

    def _advance_spinner(self) -> None:
        self._spinner_angle = (self._spinner_angle - 12) % 360
        self.stage.update()

    def _on_frame(self, frame: QVideoFrame) -> None:
        if not frame.isValid():
            return
        if self._media_id is None or self._animated:
            return
        self.stage.set_frame(frame)
        if self._loading:
            self._set_loading(False)
        self._update_center_play()

    def _on_duration(self, duration: int) -> None:
        if self._animated:
            return
        if duration and duration > 0:
            self._duration_ms = int(duration)
        self.control_bar.seek.set_duration(self._duration_ms)
        if self._pending_seek_ms > 0:
            target = min(self._pending_seek_ms, max(0, self._duration_ms - 60))
            self._pending_seek_ms = 0
            QTimer.singleShot(0, lambda t=target: self._apply_pending_seek(t))
        self._update_time_label()

    def _apply_pending_seek(self, target: int) -> None:
        if self._media_id is None or self._animated:
            return
        self._player.setPosition(max(0, int(target)))
        self._seek_buffer_ui(target)

    def _on_position(self, position: int) -> None:
        if self._animated or self._media_id is None:
            return
        self.control_bar.seek.set_duration(self._duration_ms)
        self.control_bar.seek.set_position(position)
        self._update_time_label()
        self._update_subtitle_cue()

    def _on_buffer(self, progress: float) -> None:
        if self._animated:
            return
        self.control_bar.seek.set_buffered(float(progress or 0.0))

    def _on_media_status(self, status) -> None:
        if self._media_id is None or self._animated:
            return
        S = QMediaPlayer.MediaStatus
        if status in (S.LoadingMedia, S.BufferingMedia, S.StalledMedia):
            self._set_loading(True)
        elif status in (S.LoadedMedia, S.BufferedMedia):
            self._set_loading(False)
            if status == S.LoadedMedia:
                self._player.setPlaybackRate(self._speed)
        elif status == S.EndOfMedia:
            self._set_loading(False)
            self._on_end_of_media()
        elif status == S.InvalidMedia:
            if not self._error_text:
                self._show_error(self._player.errorString() or "文件格式无法识别")

    def _on_end_of_media(self) -> None:
        if self._animated or self._media_id is None or self._ending:
            return
        self._ending = True
        self._ended = True
        self._accumulate_clock()
        self._tick_timer.stop()
        self._finish_history()
        self._resume_timer.stop()
        self._resume_active = False
        self.resume_banner.hide()
        self._sync_controls_ui()
        self._show_controls(animate=False)
        self._update_center_play()
        if bool(self.settings.get("auto_play_next", True)) and \
                self._queue_index + 1 < len(self._queue):
            self._auto_next_timer.start()
        self._ending = False

    def _auto_advance(self) -> None:
        if not self._ended or self._media_id is None:
            return
        if not bool(self.settings.get("auto_play_next", True)):
            return
        if self._queue_index + 1 >= len(self._queue):
            return
        next_index = self._queue_index + 1
        next_id = self._queue[next_index]
        self.open_media(next_id, direct_resume=False, from_start=False,
                        queue=self._queue, queue_index=next_index)

    def _on_playback_state(self, state) -> None:
        if self._animated or self._media_id is None:
            return
        if state == QMediaPlayer.PlaybackState.PlayingState:
            self._handle_play_started()
        elif state in (QMediaPlayer.PlaybackState.PausedState,
                       QMediaPlayer.PlaybackState.StoppedState):
            self._handle_play_paused()

    def _handle_play_started(self) -> None:
        self._ended = False
        if not self._clock.isValid():
            self._clock.start()
        if not self._tick_timer.isActive():
            self._tick_timer.start()
        self._sync_controls_ui()
        self._update_center_play()
        self._show_controls()
        self._schedule_hide()
        if self._loading:
            if not self._spinner_timer.isActive():
                self._spinner_timer.start()

    def _handle_play_paused(self) -> None:
        self._pause_clock()
        self._tick_timer.stop()
        if not self._loading and self._media_id is not None:
            self._save_on_pause(force=False)
        self._sync_controls_ui()
        self._show_controls(animate=False)
        self._update_center_play()

    def _pause_clock(self) -> None:
        self._accumulate_clock()

    def _accumulate_clock(self) -> None:
        if self._clock.isValid():
            self._played_ms += max(0, self._clock.elapsed())
            self._clock.invalidate()
        self.stage.update()

    def _played_total(self) -> int:
        total = self._played_ms
        if self._clock.isValid():
            total += max(0, self._clock.elapsed())
        return total

    def _on_tick(self) -> None:
        if self._media_id is None or self._animated:
            return
        if not self._clock.isValid():
            return
        self._maybe_begin_history()
        self._maybe_periodic_save()

    def _maybe_begin_history(self) -> None:
        if self._history_started or self._animated or self._media_id is None:
            return
        if self._played_total() >= 5000:
            pos = self._current_position()
            dur = self._duration_ms
            try:
                self.repo.record_play_started(self._media_id, pos, dur)
                self.repo.save_progress(self._media_id, pos, dur)
            except Exception:
                return
            self._history_started = True
            self._has_history = True
            self._last_save_played = self._played_total()
            self.stage.update()

    def _save_on_pause(self, force: bool = False) -> None:
        if self._media_id is None or self._animated:
            return
        pos = self._current_position()
        dur = self._duration_ms
        if not self._history_started and not self._has_history:
            return
        if not force and not self._history_started and pos <= 0:
            return
        try:
            if self._history_started or force:
                if not self._history_started and self._has_history:
                    self.repo.record_play_started(self._media_id, pos, dur)
                    self._history_started = True
                self.repo.save_progress(self._media_id, pos, dur)
                self._last_save_played = self._played_total()
            else:
                self.repo.save_progress(self._media_id, pos, dur)
        except Exception:
            pass

    def _maybe_periodic_save(self) -> None:
        if not self._history_started or self._media_id is None or self._animated:
            return
        if self._played_total() - self._last_save_played >= 5000:
            self._save_on_pause()

    def _save_before_switch(self) -> None:
        if self._animated or self._media_id is None:
            return
        if self._history_started:
            self._pause_clock()
            self._maybe_begin_history()
            self._save_on_pause(force=True)
        elif self._has_history:
            self._pause_clock()
            pos = self._current_position()
            dur = self._duration_ms
            try:
                self.repo.save_progress(self._media_id, pos, dur)
            except Exception:
                pass
        self.control_bar.seek.set_position(self._current_position())

    def _finish_history(self) -> None:
        if self._animated or self._media_id is None:
            return
        dur = self._duration_ms or self._current_position()
        pos = max(self._current_position(), dur)
        try:
            if not self._history_started:
                # Short complete videos and repeated plays count as watched.
                if not self._has_history or self._played_total() >= 5000 or dur <= 8000:
                    self.repo.record_play_started(self._media_id, pos, dur)
                    self._history_started = True
            self.repo.save_progress(self._media_id, dur, dur)
            self._last_save_played = self._played_total()
            self._has_history = True
        except Exception:
            pass
        self._update_time_label()

    def _stop_playback_skip(self) -> None:
        self._stopping = True
        self._player.stop()
        self._stopping = False

    def _current_position(self) -> int:
        if self._animated:
            return 0
        if self._ended and self._duration_ms > 0:
            return self._duration_ms
        try:
            pos = int(self._player.position())
        except Exception:
            pos = 0
        if pos < 0:
            pos = 0
        if self._duration_ms > 0:
            pos = min(pos, self._duration_ms)
        return pos

    def _seek_buffer_ui(self, pos: int) -> None:
        self.control_bar.seek.set_position(pos)
        self._update_time_label()

    def _update_time_label(self) -> None:
        if not hasattr(self, "control_bar"):
            return
        pos = self._current_position()
        dur = self._duration_ms
        self.control_bar.time.setText(f"{format_duration(pos)} / {format_duration(dur)}")

    def _update_subtitle_cue(self) -> None:
        if not self._subtitle_enabled or not self._subtitle_cues:
            if self._subtitle_text:
                self._subtitle_text = ""
                self.stage.update()
            return
        cue = active_cue(self._subtitle_cues, self._current_position(), self._subtitle_delay_ms)
        text = cue.text if cue is not None else ""
        if text != self._subtitle_text:
            self._subtitle_text = text
            self.stage.update()

    def _paint_subtitle(self, p: QPainter, w: int, h: int) -> None:
        if not self._subtitle_enabled or not self._subtitle_text:
            return
        p.save()
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        p.setFont(_font(self._subtitle_font_size, QFont.Weight.DemiBold))
        bottom = max(80.0, float(self._subtitle_bottom))
        rect = QRectF(w * 0.08, max(24.0, bottom - 200.0), w * 0.84, 200.0)
        flags = int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom |
                    Qt.TextFlag.TextWordWrap)
        for dx, dy in ((-1.5, 0), (1.5, 0), (0, -1.5), (0, 1.5), (1.0, 1.0)):
            p.setPen(QColor(0, 0, 0, 205))
            p.drawText(rect.translated(dx, dy), flags, self._subtitle_text)
        p.setPen(QColor("#F4F7FC"))
        p.drawText(rect, flags, self._subtitle_text)
        p.restore()

    # ------------------------------------------------------------- resume prompt
    def _start_resume_prompt(self) -> None:
        if self._resume_target_ms <= 0:
            return
        self._resume_active = True
        self._resume_pos = self._resume_target_ms
        self.resume_banner.set_target(self._resume_pos)
        self.resume_banner.setFixedHeight(64)
        self.resume_banner.show()
        self._hide_timer.stop()
        self._show_controls(animate=False)
        self._arrange_stage()
        self._resume_timer.start()
        final_y = self.control_bar.y() - 12 - self.resume_banner.height()
        self._animate_resume_in(final_y)

    def _animate_resume_in(self, final_y: int) -> None:
        if os_reduce_motion():
            self.resume_banner.move((self.stage.width() - self.resume_banner.width()) // 2, final_y)
            return
        x = (self.stage.width() - self.resume_banner.width()) // 2
        start = QPoint(x, final_y + 12)
        end = QPoint(x, final_y)
        self.resume_banner.move(start)
        effect = self.resume_banner.graphicsEffect()
        if not isinstance(effect, QGraphicsOpacityEffect):
            effect = QGraphicsOpacityEffect(self.resume_banner)
            self.resume_banner.setGraphicsEffect(effect)
        effect.setOpacity(0.0)
        geom = QPropertyAnimation(self.resume_banner, b"pos", self)
        geom.setDuration(260)
        geom.setStartValue(start)
        geom.setEndValue(end)
        geom.setEasingCurve(QEasingCurve.Type.OutCubic)
        fade = QPropertyAnimation(effect, b"opacity", self)
        fade.setDuration(200)
        fade.setStartValue(0.0)
        fade.setEndValue(1.0)
        geom.start()
        fade.start()
        self._resume_anims = (geom, fade)

    def _accept_resume(self, continue_play: bool) -> None:
        if not self._resume_active:
            return
        self._resume_timer.stop()
        self._resume_active = False
        self.resume_banner.hide()
        if continue_play and self._media_id is not None and not self._animated:
            target = max(0, min(self._resume_pos, max(0, self._duration_ms - 60)))
            self._player.setPosition(target)
            self._seek_buffer_ui(target)
            if self._player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
                self._player.play()
            self.show_osd(f"已从 {format_duration(target)} 继续播放")
        elif not continue_play:
            self._reset_saved_progress()
            if self._media_id is not None and not self._animated:
                self._player.setPosition(0)
                self._seek_buffer_ui(0)
                self._ended = False
                if self._player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
                    self._player.play()
            self.show_osd("从头开始播放")
        self._arrange_stage()
        self._show_controls()
        self._schedule_hide()

    def _reset_saved_progress(self) -> None:
        """Clear the persisted position for a restart without removing the
        history row.  Only existing history is touched, so pressing G in the
        first five seconds of a brand-new video does not create a record."""
        if self._media_id is None or self._animated:
            return
        if not (self._has_history or self._history_started):
            return
        try:
            history = self.repo.get_history(self._media_id) or {}
            duration = self._duration_ms or int(history.get("duration_ms") or 0)
            self.repo.save_progress(self._media_id, 0, duration)
        except Exception:
            pass
        self._has_history = True
        self._last_save_played = self._played_total()

    def _dismiss_resume(self, keep_prompt: bool = False) -> None:
        if not self._resume_active:
            return
        self._resume_timer.stop()
        self._resume_active = False
        self.resume_banner.hide()
        self._arrange_stage()

    # -------------------------------------------------------------- controls/hiding
    def _set_controls_visible(self, visible: bool, *, animate: bool = True) -> None:
        visible = bool(visible)
        if self._resume_active:
            visible = True
        changed = visible != self._controls_visible or not self.header.isVisible()
        self._controls_visible = visible
        if visible:
            if not self.header.isVisible():
                self.header.show()
                self.control_bar.show()
                self._header_effect.setOpacity(1.0)
                self._control_effect.setOpacity(1.0)
            if animate and not os_reduce_motion() and changed:
                self._fade_overlay(self.header, self._header_effect, 1.0)
                self._fade_overlay(self.control_bar, self._control_effect, 1.0)
            else:
                self._header_effect.setOpacity(1.0)
                self._control_effect.setOpacity(1.0)
            self.header.raise_()
            self.control_bar.raise_()
            if self._resume_active:
                self.resume_banner.raise_()
            self.center_play.raise_()
        else:
            if animate and not os_reduce_motion():
                self._fade_overlay(self.header, self._header_effect, 0.0, hide_after=True)
                self._fade_overlay(self.control_bar, self._control_effect, 0.0, hide_after=True)
            else:
                self.header.hide()
                self.control_bar.hide()
        self._set_cursor_for_state()
        self._arrange_stage()
        self.stage.update()

    def _fade_overlay(self, widget: QWidget, effect: QGraphicsOpacityEffect, target: float,
                      hide_after: bool = False) -> None:
        if widget is self.header:
            if self._header_anim is not None:
                self._header_anim.stop()
            anim = QPropertyAnimation(effect, b"opacity", self)
            self._header_anim = anim
        else:
            if self._control_anim is not None:
                self._control_anim.stop()
            anim = QPropertyAnimation(effect, b"opacity", self)
            self._control_anim = anim
        anim.setDuration(180 if not hide_after else 200)
        anim.setStartValue(effect.opacity())
        anim.setEndValue(float(target))
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        if hide_after:
            def _done():
                if not self._controls_visible:
                    widget.hide()
            anim.finished.connect(_done)
        anim.start()

    def _show_controls(self, *, animate: bool = True) -> None:
        if self._media_id is None:
            self._set_controls_visible(True, animate=False)
            self._schedule_hide()
            return
        if not self._controls_visible or not self.header.isVisible():
            self._set_controls_visible(True, animate=animate)
        if self.is_playing() and not self._resume_active and not self._menu_open:
            self._schedule_hide()
        self._set_cursor_for_state()

    def _schedule_hide(self) -> None:
        if self._resume_active or self._menu_open:
            self._hide_timer.stop()
            return
        if self.is_playing():
            self._hide_timer.start(1200)
        else:
            self._hide_timer.stop()

    def _hide_controls_if_idle(self) -> None:
        if self._resume_active or self._menu_open:
            return
        if not self.is_playing():
            return
        pos = self.stage.mapFromGlobal(QCursor.pos())
        for w in (self.header, self.control_bar, self.resume_banner):
            if w.isVisible() and w.geometry().contains(pos):
                self._hide_timer.start(500)
                return
        self._set_controls_visible(False, animate=True)

    def _set_cursor_for_state(self) -> None:
        if self._fullscreen and not self._controls_visible:
            self.stage.setCursor(Qt.CursorShape.BlankCursor)
        else:
            self.stage.setCursor(Qt.CursorShape.ArrowCursor)

    def _sync_controls_ui(self) -> None:
        if not hasattr(self, "control_bar"):
            return
        bar = self.control_bar
        playing = self.is_playing()
        bar.play.set_icon_name("pause" if playing else "play")
        bar.play.setToolTip("暂停 (Space)" if playing else "播放 (Space)")
        bar.fullscreen_btn.set_icon_name("fullscreen_exit" if self._fullscreen else "fullscreen")
        bar.fullscreen_btn.setToolTip("退出全屏 (F / Esc)" if self._fullscreen else "全屏 (F / 双击画面)")
        if self._muted or self._volume == 0:
            bar.volume_btn.set_icon_name("volume_mute")
        elif self._volume < 45:
            bar.volume_btn.set_icon_name("volume_low")
        else:
            bar.volume_btn.set_icon_name("volume")
        bar.speed.setText(f"{self._speed:g}x")
        bar.loop.setText("循环" if self._loop_limit == 0 else f"{self._loop_limit} 次")
        bar.aspect_btn.setText(self._aspect)
        self.pin_btn.update()
        # A valid drawing is needed before transport is enabled.
        ready = self._media_id is not None and not self._error_text
        bar.play.setEnabled(ready)
        bar.play.update()
        self._update_center_play()

    def _update_center_play(self) -> None:
        if not hasattr(self, "center_play"):
            return
        visible = self._media_id is not None and not self._loading and not self._error_text and \
            not self.is_playing()
        self.center_play.setVisible(visible)
        if visible:
            ended = self._ended or getattr(self, "_anim_ended", False)
            self.center_play.set_icon_name("restart" if ended else "play")
            self.center_play.setToolTip("重新播放" if ended else "播放 (Space)")
            self.center_play.raise_()

    def _apply_volume_ui(self) -> None:
        if not hasattr(self, "control_bar"):
            return
        self._syncing_volume = True
        self.control_bar.volume_slider.setValue(self._volume)
        self._syncing_volume = False
        self._sync_controls_ui()

    def _set_volume(self, value: int, *, persist: bool = True) -> None:
        value = max(0, min(100, int(value)))
        self._volume = value
        self._audio.setVolume(value / 100.0)
        if value > 0:
            self._last_volume = value
        self._syncing_volume = True
        if hasattr(self, "control_bar"):
            self.control_bar.volume_slider.setValue(value)
        self._syncing_volume = False
        self._sync_controls_ui()
        if persist:
            self._persist_audio_timer.start()

    def _persist_audio_settings(self) -> None:
        try:
            self.settings.set("volume", int(self._volume))
            self.settings.set("muted", bool(self._muted))
            self.settings.set("last_volume", int(self._last_volume))
        except Exception:
            pass

    # ------------------------------------------------------------- stage events
    def _on_stage_mouse_press(self) -> None:
        pass

    def _on_stage_mouse_release(self) -> None:
        if self._media_id is not None:
            self._click_pending = True
            self._click_timer.start()

    def _cancel_stage_click(self) -> None:
        self._click_timer.stop()
        self._click_pending = False

    def _fire_stage_click(self) -> None:
        if self._click_pending:
            self._click_pending = False
            self.toggle_play()

    def _on_stage_mouse_move(self) -> None:
        self._show_controls()

    def _on_stage_leave(self) -> None:
        if self.is_playing() and not self._resume_active:
            self._schedule_hide()

    def eventFilter(self, watched, event):
        if watched in (self.control_bar, self.header, self.resume_banner):
            if event.type() in (QEvent.Type.MouseMove, QEvent.Type.Enter):
                self._show_controls()
            elif event.type() == QEvent.Type.Leave:
                if self.is_playing():
                    self._schedule_hide()
        return super().eventFilter(watched, event)

    def _apply_layout_mode(self) -> None:
        if self._fullscreen:
            self._root.setContentsMargins(0, 0, 0, 0)
        else:
            self._root.setContentsMargins(24, 58, 24, 20)

    def _arrange_stage(self) -> None:
        if not hasattr(self, "stage") or not hasattr(self, "control_bar"):
            return
        w = max(1, self.stage.width())
        h = max(1, self.stage.height())
        header_margin = 20 if not self._fullscreen else 28
        self.header.setGeometry(header_margin, 14 if not self._fullscreen else 20,
                                max(1, w - header_margin * 2), 52)
        cb = self.control_bar
        cb.setFixedWidth(min(1120, max(300, w - 40)))
        lay = cb.layout()
        if lay is not None:
            lay.activate()
        cb.setFixedHeight(max(54, cb.sizeHint().height()))
        cb.move((w - cb.width()) // 2, h - 18 - cb.height())
        banner_w = min(540, max(300, w - 48))
        self.resume_banner.setFixedWidth(banner_w)
        banner_y = cb.y() - 12 - self.resume_banner.height()
        if self._resume_active:
            if self.resume_banner.geometry().top() != banner_y or \
                    self.resume_banner.geometry().left() != (w - banner_w) // 2:
                self.resume_banner.move((w - banner_w) // 2, banner_y)
        self.center_play.move((w - self.center_play.width()) // 2,
                              max(76, (h - self.center_play.height()) // 2 - 8))
        blocker = cb.y()
        if self._resume_active:
            blocker = min(blocker, banner_y)
        self._subtitle_bottom = max(52.0, blocker - 16.0) if \
            (self._controls_visible or self._resume_active) else max(52.0, h - 42.0)
        if self.header.isVisible():
            self.header.raise_()
        if cb.isVisible():
            cb.raise_()
        if self._resume_active:
            self.resume_banner.raise_()
        if self.center_play.isVisible():
            self.center_play.raise_()
        self.stage.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange_stage()

    def showEvent(self, event):
        super().showEvent(event)
        self._arrange_stage()

    def _update_stage_labels(self) -> None:
        if self._media:
            title = str(self._media.get("title") or self._media.get("filename") or "未命名")
            self.title_label.setText(title)
            if self._animated:
                meta = f"动图 · {str(self._media.get('ext') or '').upper()} · {self._media.get('filename') or ''}"
            else:
                bits = []
                w = self._media.get("width")
                h = self._media.get("height")
                if w and h:
                    bits.append(f"{int(w)}×{int(h)}")
                if self._media.get("vcodec"):
                    bits.append(str(self._media["vcodec"]))
                bits.append(str(self._media.get("ext") or "").upper())
                meta = " · ".join(x for x in bits if x)
                if self._media.get("duration") and not self._duration_ms:
                    self._duration_ms = int(self._media.get("duration") or 0)
            self.meta_label.setText(meta)
        else:
            self.title_label.setText("播放")
            self.meta_label.setText("")
        self._update_time_label()
        self.control_bar.seek.set_duration(self._duration_ms)
        self.control_bar.seek.set_position(0)
        self._sync_controls_ui()

    def paintEvent(self, event):
        # The stage paints the video itself, but the page margins around it
        # still need a dark canvas in the windowed layout.  Otherwise the
        # pale app background shows around the video and white window buttons
        # become unreadable.  Fullscreen uses the same dark base.
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect())
        if self._fullscreen:
            painter.fillRect(rect, QColor("#05070C"))
            painter.end()
            return
        paint_aurora(painter, rect, radius=0.0, tokens=NIGHT)
        painter.fillRect(rect, QColor(5, 7, 12, 96))
        painter.end()
