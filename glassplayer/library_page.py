"""Media library page: header, filters and a custom-painted virtualized grid."""

from __future__ import annotations

import math
import time
from typing import Callable

from PySide6.QtCore import (
    QEasingCurve,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Property,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QColor,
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
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QMenu,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .anim import animate_property
from .icons import make_pixmap
from .metadata import format_label, codec_label
from .theme import (
    active_theme,
    glass_fill,
    motion_enabled,
    paint_glass,
    paint_soft_shadow,
    performance_mode,
    with_alpha,
)
from .utils import (
    format_duration,
    format_duration_text,
    format_size,
    humanize_resolution,
    relative_time,
)
from .widgets import (
    ChipButton,
    EmptyState,
    FlowLayout,
    IconBadge,
    IconButton,
    LoadingBar,
    PillButton,
    SearchField,
    make_label,
    set_font,
)


DURATION_BUCKETS: list[tuple[str, str, int | None, int | None]] = [
    ("short", "5 分钟以内", None, 5 * 60 * 1000),
    ("medium", "5 – 20 分钟", 5 * 60 * 1000, 20 * 60 * 1000),
    ("long", "20 分钟以上", 20 * 60 * 1000, None),
]

SORT_OPTIONS: list[tuple[str, str]] = [
    ("recent", "最近播放"),
    ("added", "最近添加"),
    ("filename", "文件名"),
    ("size", "文件大小"),
    ("duration", "时长"),
]

WATCHED_OPTIONS: list[tuple[str, str]] = [
    ("all", "全部"),
    ("in_progress", "未看完"),
    ("watched", "已看完"),
]


class RemovableChip(QAbstractButton):
    """Small filter token with a close glyph."""

    def __init__(self, text: str, parent=None, *, tokens_key: str | None = None):
        super().__init__(parent)
        self.setText(text)
        self._tokens_key = tokens_key
        self._hover = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFixedHeight(28)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self.setAccessibleName(f"移除筛选条件：{text}")
        self.clicked.connect(self._maybe_remove)

    def _maybe_remove(self):
        pass

    def tokens(self):
        from .theme import theme_by_key

        return theme_by_key(self._tokens_key) if self._tokens_key else active_theme()

    def enterEvent(self, event):
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def sizeHint(self) -> QSize:
        fm = QFontMetrics(self.font())
        return QSize(fm.horizontalAdvance(self.text()) + 42, 28)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        tokens = self.tokens()
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        painter.fillPath(path, with_alpha(tokens.accent, 0.10 + 0.05 * self._hover))
        painter.setPen(QPen(with_alpha(tokens.accent, 0.35), 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)
        font = self.font()
        font.setPixelSize(12)
        font.setWeight(QFont.Weight.Medium)
        painter.setFont(font)
        painter.setPen(tokens.accent)
        painter.drawText(rect.adjusted(12, 0, -24, 0),
                         Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.text())
        close = make_pixmap("close", tokens.accent, 11)
        painter.drawPixmap(QRectF(rect.right() - 21, rect.center().y() - 5.5, 11, 11),
                           close, QRectF(close.rect()))
        if self.hasFocus():
            painter.setPen(QPen(tokens.accent, 2.0))
            painter.drawPath(path)


class ScanBanner(QWidget):
    """Progress banner shown while a scan/import runs."""

    cancelRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(58)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(18, 8, 12, 8)
        layout.setSpacing(12)
        self.badge = IconBadge("refresh", self, size=30, icon_size=15, variant="accent")
        layout.addWidget(self.badge)
        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        self.title_label = make_label("正在扫描媒体文件", px=13, weight=QFont.Weight.DemiBold)
        self.detail_label = make_label("", role="secondary", px=11)
        text_col.addWidget(self.title_label)
        text_col.addWidget(self.detail_label)
        layout.addLayout(text_col)
        layout.addStretch(1)
        self.bar = LoadingBar(self, height=4)
        self.bar.setFixedWidth(170)
        layout.addWidget(self.bar)
        self.cancel_btn = PillButton("取消", self, height=30, variant="glass", icon_name=None)
        self.cancel_btn.clicked.connect(self.cancelRequested.emit)
        layout.addWidget(self.cancel_btn)
        self.title_label.setMinimumWidth(140)
        self.detail_label.setMaximumWidth(520)
        self._active = False
        self.hide()

    def set_state(self, active: bool, info: dict | None = None) -> None:
        self._active = active
        if not active:
            self.hide()
            self.bar.set_progress(0.0)
            return
        self.show()
        info = info or {}
        self.bar.set_progress(info.get("fraction"))
        self.title_label.setText(str(info.get("title") or "正在扫描媒体文件"))
        self.update_info(info)

    def update_info(self, info: dict) -> None:
        if not self._active:
            return
        processed = int(info.get("processed", 0))
        discovered = int(info.get("discovered", 0))
        added = int(info.get("added", 0))
        current = str(info.get("current") or "")
        if current:
            tail = current.replace("\\", "/").rstrip("/").split("/")[-1]
            detail = f"已导入 {added} 个 · 已处理 {processed} / {discovered} · {tail}"
        else:
            detail = f"已导入 {added} 个 · 已处理 {processed} / {discovered}"
        self.detail_label.setText(detail)
        fraction = info.get("fraction")
        if fraction is not None:
            self.bar.set_progress(float(fraction))

    def refresh_theme(self) -> None:
        for child in self.findChildren(QWidget):
            if hasattr(child, "refresh_theme"):
                child.refresh_theme()
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        tokens = active_theme()
        paint_glass(painter, QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 16,
                    tokens=tokens, shadow=False, hover=0.0)


class MediaGridView(QWidget):
    """Virtualized, custom-painted card grid."""

    playRequested = Signal(int)
    playFromStartRequested = Signal(int)
    detailsRequested = Signal(int)
    revealRequested = Signal(int)
    restartRequested = Signal(int)
    contextMenuRequested = Signal(int, QPoint)

    GAP = 18
    MIN_CARD = 268
    PAD = 10
    INNER_GAP = 18

    def __init__(self, covers, click_behavior_getter: Callable[[], str], parent=None):
        super().__init__(parent)
        self.covers = covers
        self._click_behavior = click_behavior_getter
        self._items: list[dict] = []
        self._cols = 3
        self._card_w = 300
        self._cover_h = 160.0
        self._card_h = 300
        self._row_h = 300
        self._hover_idx = -1
        self._hover_progress = 0.0
        self._hover_action: str | None = None
        self._selected = -1
        self._pressed_idx = -1
        self._pressed_action: str | None = None
        self._scroll_area: QScrollArea | None = None
        self._reveal_active = False
        self._reveal_start = 0.0
        self._reveal_timer = QTimer(self)
        self._reveal_timer.setInterval(16)
        self._reveal_timer.timeout.connect(self._tick_reveal)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumHeight(260)
        self.setAccessibleName("视频媒体网格")

    # --------------------------------------------------------------- layout
    def set_scroll_area(self, scroll: QScrollArea) -> None:
        self._scroll_area = scroll

    def _set_hover_progress(self, value: float) -> None:
        self._hover_progress = max(0.0, min(1.0, float(value)))
        if self._hover_idx >= 0:
            rect = self._card_rect(self._hover_idx)
            self.update(rect.toAlignedRect().adjusted(-14, -24, 14, 18))

    def _get_hover_progress(self) -> float:
        return self._hover_progress

    hoverProgress = Property(float, _get_hover_progress, _set_hover_progress)

    def _get_hover(self) -> float:
        return self._hover_progress

    def _set_hover(self, value: float) -> None:
        self._set_hover_progress(value)

    # A second alias property keeps QPropertyAnimation happy on all builds.
    hover = Property(float, _get_hover, _set_hover)

    def _recompute(self) -> None:
        width = max(1, self.width())
        gap = self.GAP
        cols = max(1, min(5, int((width + gap) // (self.MIN_CARD + gap))))
        if width < 560:
            cols = 1
        self._cols = cols
        self._card_w = int((width - gap * (cols - 1)) / cols)
        self._cover_h = (self._card_w - self.PAD * 2) * 9.0 / 16.0
        self._card_h = int(round(self._cover_h + 138.0))
        self._row_h = self._card_h + 20
        rows = max(1, math.ceil(len(self._items) / self._cols)) if self._items else 1
        total = 8 + rows * self._row_h
        self.setMinimumHeight(max(260, total))
        self.updateGeometry()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._recompute()

    def _card_rect(self, index: int) -> QRectF:
        row, col = divmod(index, self._cols)
        x = col * (self._card_w + self.GAP)
        y = 4 + row * self._row_h
        return QRectF(x, y, self._card_w, self._card_h)

    def _cover_rect(self, card: QRectF) -> QRectF:
        return QRectF(card.left() + self.PAD, card.top() + self.PAD,
                      card.width() - self.PAD * 2, self._cover_h)

    def _mini_rects(self, card: QRectF) -> list[tuple[str, QRectF]]:
        cover = self._cover_rect(card)
        size = 30.0
        spacing = 6.0
        names = ("restart", "details", "reveal")
        total = len(names) * size + (len(names) - 1) * spacing
        x0 = cover.right() - 10 - total
        y = cover.bottom() - 10 - size
        return [(name, QRectF(x0 + i * (size + spacing), y, size, size))
                for i, name in enumerate(names)]

    def _visible_index_range(self, clip: QRect) -> tuple[int, int]:
        if not self._items:
            return 0, -1
        rows = math.ceil(len(self._items) / self._cols)
        top = clip.top() - 30
        bottom = clip.bottom() + 20
        first_row = max(0, int(top // self._row_h))
        last_row = min(rows - 1, int(bottom // self._row_h) + 1)
        return first_row * self._cols, min(len(self._items) - 1, (last_row + 1) * self._cols - 1)

    # ---------------------------------------------------------------- data
    def set_items(self, items: list[dict]) -> None:
        selected_id = self._items[self._selected]["id"] if 0 <= self._selected < len(self._items) else None
        self._items = list(items)
        self._hover_idx = -1
        self._hover_progress = 0.0
        self._hover_action = None
        self._pressed_idx = -1
        self._pressed_action = None
        self._selected = -1
        if selected_id is not None:
            for i, item in enumerate(self._items):
                if item.get("id") == selected_id:
                    self._selected = i
                    break
        self._recompute()
        self._start_reveal()
        self.update()

    def items(self) -> list[dict]:
        return self._items

    def _start_reveal(self) -> None:
        self._reveal_timer.stop()
        self._reveal_active = bool(self._items) and motion_enabled()
        if self._reveal_active:
            self._reveal_start = time.monotonic()
            self._reveal_timer.start()
        self.update()

    def _tick_reveal(self) -> None:
        elapsed = time.monotonic() - self._reveal_start
        if elapsed >= 0.32 + 11 * 0.024 + 0.04:
            self._reveal_active = False
            self._reveal_timer.stop()
        self.update()

    def _reveal_factor(self, index: int) -> float:
        if not self._reveal_active or index >= 12:
            return 1.0
        elapsed = time.monotonic() - self._reveal_start
        local = (elapsed - index * 0.024) / 0.32
        if local <= 0:
            return 0.0
        if local >= 1:
            return 1.0
        return 1.0 - (1.0 - local) ** 3

    # -------------------------------------------------------------- painting
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        clip = event.rect()
        first, last = self._visible_index_range(clip)
        if last < first:
            return
        context = {"tokens": active_theme()}
        for index in range(first, last + 1):
            card = self._card_rect(index)
            if card.bottom() < clip.top() - 24 or card.top() > clip.bottom() + 24:
                continue
            self._paint_card(painter, index, card, context)

    def _paint_card(self, painter: QPainter, index: int, card: QRectF, context: dict) -> None:
        item = self._items[index]
        tokens = context["tokens"]
        hover = self._hover_progress if index == self._hover_idx else 0.0
        pressed = self._pressed_idx == index
        factor = self._reveal_factor(index)
        if factor <= 0.01:
            return
        painter.save()
        if factor < 0.999:
            painter.setOpacity(factor)
            card = card.translated(0, (1.0 - factor) * 8.0)
        if pressed:
            card = card.adjusted(1.5, 1.5, -1.5, -1.5)
        lift = -4.0 * hover
        card = card.translated(0, lift)
        radius = 18.0
        paint_glass(painter, card, radius, tokens=tokens, hover=hover,
                    shadow=not performance_mode(), shadow_strength=0.9)
        painter.setClipRect(card.adjusted(-2, -2, 2, 2))

        cover = self._cover_rect(card)
        cover_radius = 12.0
        cover_path = QPainterPath()
        cover_path.addRoundedRect(cover, cover_radius, cover_radius)
        pixmap = self.covers.get(item) if item.get("thumb") else None
        painter.save()
        painter.setClipPath(cover_path)
        if pixmap is not None:
            zoom = 1.0 + 0.04 * hover
            target_w = int(round(cover.width() * zoom))
            target_h = int(round(cover.height() * zoom))
            scaled = pixmap.scaled(QSize(target_w, target_h),
                                   Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                   Qt.TransformationMode.SmoothTransformation)
            sx = max(0, (scaled.width() - int(round(cover.width()))) // 2)
            sy = max(0, (scaled.height() - int(round(cover.height()))) // 2)
            painter.drawPixmap(cover, scaled, QRectF(sx, sy, cover.width(), cover.height()))
        else:
            grad = QLinearGradient(cover.topLeft(), cover.bottomRight())
            seed = int(item.get("id") or 0)
            if tokens.is_dark:
                c1 = QColor.fromHsv((seed * 47) % 360, 135, 110)
                c2 = QColor(16, 18, 26)
            else:
                c1 = QColor.fromHsv((seed * 47) % 360, 90, 225)
                c2 = tokens.accent
                c2 = QColor(c2)
                c2.setAlpha(160)
            grad.setColorAt(0.0, c1)
            grad.setColorAt(1.0, c2 if tokens.is_dark else c2.lighter(110))
            painter.fillPath(cover_path, grad)
            icon_size = max(26, int(min(cover.width(), cover.height()) * 0.19))
            icon_pix = make_pixmap("video", QColor(255, 255, 255, 180), icon_size)
            painter.drawPixmap(QRectF(cover.center().x() - icon_size / 2,
                                      cover.center().y() - icon_size / 2 - 4, icon_size, icon_size),
                               icon_pix, QRectF(icon_pix.rect()))
            f = painter.font()
            f.setPixelSize(max(11, int(cover.height() * 0.075)))
            f.setWeight(QFont.Weight.DemiBold)
            painter.setFont(f)
            painter.setPen(QColor(255, 255, 255, 200))
            painter.drawText(cover.adjusted(0, 0, 0, -10),
                             Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom,
                             format_label(item.get("ext") or ""))

        # Dark gradient at the bottom of the cover, mostly for the hover actions.
        if hover > 0.01:
            bottom = QLinearGradient(cover.left(), cover.bottom() - cover.height() * 0.42,
                                     cover.left(), cover.bottom())
            bottom.setColorAt(0.0, QColor(5, 7, 12, 0))
            bottom.setColorAt(1.0, QColor(5, 7, 12, int(170 * hover)))
            painter.fillRect(QRectF(cover.left(), cover.bottom() - cover.height() * 0.42,
                                    cover.width(), cover.height() * 0.42), bottom)

        # Watched badge.
        if item.get("watched"):
            badge = QRectF(cover.left() + 9, cover.top() + 9, 22, 22)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(with_alpha(tokens.accent, 0.94))
            painter.drawEllipse(badge)
            check = make_pixmap("check", tokens.on_accent, 12)
            painter.drawPixmap(badge.center() - QPointF(6, 6), check)

        # Duration pill (fades as the three hover buttons come in).
        if not item.get("is_animated") and item.get("duration"):
            label = format_duration(item.get("duration"))
        elif item.get("is_animated"):
            label = "动图"
        else:
            label = ""
        if label:
            painter.save()
            painter.setOpacity(1.0 - hover)
            f = painter.font()
            f.setPixelSize(11)
            f.setWeight(QFont.Weight.DemiBold)
            painter.setFont(f)
            fm = QFontMetrics(f)
            tw = fm.horizontalAdvance(label)
            pill = QRectF(cover.right() - 12 - tw - 14, cover.bottom() - 10 - 22, tw + 14, 22)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(6, 8, 13, 165))
            painter.drawRoundedRect(pill, 8, 8)
            painter.setPen(QColor(255, 255, 255, 235))
            painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, label)
            painter.restore()

        # Hover action buttons.
        if hover > 0.01:
            painter.save()
            painter.setOpacity(hover)
            for name, rect in self._mini_rects(card):
                hot = self._hover_action == name and index == self._hover_idx
                painter.setPen(QPen(QColor(255, 255, 255, 80), 1.0))
                painter.setBrush(with_alpha(tokens.accent, 0.92) if hot else QColor(12, 15, 22, 170))
                painter.drawEllipse(rect)
                icon_name = {"restart": "restart", "details": "info", "reveal": "folder"}[name]
                icon_pix = make_pixmap(icon_name, QColor(255, 255, 255, 240), 15)
                painter.drawPixmap(rect.center() - QPointF(7.5, 7.5), icon_pix)
            painter.restore()
        painter.restore()  # cover clip

        # Text block.
        left = card.left() + 13
        right = card.right() - 13
        text_w = right - left
        title_top = cover.bottom() + 9
        painter.setPen(tokens.primary)
        font = painter.font()
        font.setPixelSize(16)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        fm = QFontMetrics(font)
        title = fm.elidedText(str(item.get("title") or item.get("filename") or "未命名"), Qt.TextElideMode.ElideRight,
                              int(text_w))
        painter.drawText(QRectF(left, title_top, text_w, 24),
                         Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, title)

        author_top = title_top + 24 + 3
        author_font = painter.font()
        author_font.setPixelSize(12)
        author_font.setWeight(QFont.Weight.Normal)
        painter.setFont(author_font)
        recent = relative_time(item.get("last_played_at"))
        recent_w = (QFontMetrics(author_font).horizontalAdvance(recent) + 8) if recent else 0
        painter.setPen(tokens.secondary)
        author_text = QFontMetrics(author_font).elidedText(
            str(item.get("author") or "未知作者"), Qt.TextElideMode.ElideRight, max(30, int(text_w - recent_w)))
        painter.drawText(QRectF(left, author_top, text_w - recent_w, 18),
                         Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, author_text)
        if recent:
            painter.setPen(tokens.tertiary)
            painter.drawText(QRectF(left, author_top, text_w, 18),
                             Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, recent)

        meta_top = author_top + 18 + 8
        fmt_text = format_label(item.get("ext") or "")
        badge_font = painter.font()
        badge_font.setPixelSize(10)
        badge_font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(badge_font)
        fm_badge = QFontMetrics(badge_font)
        badge_w = fm_badge.horizontalAdvance(fmt_text) + 14
        badge_rect = QRectF(left, meta_top, badge_w, 20)
        bpath = QPainterPath()
        bpath.addRoundedRect(badge_rect, 6, 6)
        painter.fillPath(bpath, with_alpha(tokens.accent, 0.12))
        painter.setPen(tokens.accent)
        painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, fmt_text)
        parts = []
        if item.get("vcodec"):
            parts.append(codec_label(str(item.get("vcodec"))))
        if item.get("width") and item.get("height"):
            parts.append(humanize_resolution(item.get("width"), item.get("height")))
        if item.get("size"):
            parts.append(format_size(item.get("size")))
        painter.setFont(author_font)
        painter.setPen(tokens.tertiary)
        meta_text = " · ".join(parts)
        meta_x = left + badge_w + 8
        if meta_text:
            meta_text = QFontMetrics(author_font).elidedText(meta_text, Qt.TextElideMode.ElideRight,
                                                              max(10, int(right - meta_x)))
            painter.drawText(QRectF(meta_x, meta_top, right - meta_x, 20),
                             Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, meta_text)

        # Description is the sixth card datum; keep a calm fallback for items
        # that have no metadata or manual description yet.
        desc_top = meta_top + 20 + 5
        description = str(item.get("description") or "").strip() or "暂无简介"
        description = QFontMetrics(author_font).elidedText(
            description, Qt.TextElideMode.ElideRight, int(text_w))
        painter.setFont(author_font)
        painter.setPen(tokens.secondary)
        painter.drawText(QRectF(left, desc_top, text_w, 18),
                         Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, description)

        progress_top = desc_top + 18 + 8
        bar_rect = QRectF(left, progress_top, text_w, 4)
        bar_path = QPainterPath()
        bar_path.addRoundedRect(bar_rect, 2, 2)
        painter.fillPath(bar_path, tokens.track)
        duration = float(item.get("duration") or item.get("duration_ms") or 0)
        position = float(item.get("position_ms") or 0)
        fraction = 1.0 if item.get("watched") else (min(1.0, position / duration) if duration > 0 else 0.0)
        if fraction > 0.005:
            fill = QRectF(bar_rect.left(), bar_rect.top(), max(4.0, bar_rect.width() * fraction),
                          bar_rect.height())
            fpath = QPainterPath()
            fpath.addRoundedRect(fill, 2, 2)
            grad = QLinearGradient(fill.topLeft(), fill.topRight())
            grad.setColorAt(0.0, tokens.accent.lighter(120))
            grad.setColorAt(1.0, tokens.accent)
            painter.fillPath(fpath, grad)

        # Keyboard focus.
        if self.hasFocus() and index == self._selected:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(tokens.accent, 2.0))
            ring_path = QPainterPath()
            ring_path.addRoundedRect(card.adjusted(-3, -3, 3, 3), radius + 3, radius + 3)
            painter.drawPath(ring_path)
        painter.restore()

    # ------------------------------------------------------------- hit tests
    def index_at(self, pos: QPointF) -> int:
        if not self._items:
            return -1
        if pos.x() < 0:
            return -1
        col = int(pos.x() // (self._card_w + self.GAP))
        if col < 0 or col >= self._cols:
            return -1
        within_x = pos.x() - col * (self._card_w + self.GAP)
        if within_x > self._card_w:
            return -1
        row = int((pos.y() - 4) // self._row_h)
        if row < 0:
            return -1
        index = row * self._cols + col
        if index < 0 or index >= len(self._items):
            return -1
        card = self._card_rect(index)
        if self._hover_idx == index:
            card = card.translated(0, -4.0 * self._hover_progress)
        if not card.contains(pos):
            return -1
        return index

    def action_at(self, index: int, pos: QPointF) -> str | None:
        if index < 0 or self._hover_progress <= 0.05:
            return None
        card = self._card_rect(index).translated(0, -4.0 * self._hover_progress)
        for name, rect in self._mini_rects(card):
            if rect.contains(pos):
                return name
        return None

    def _update_hover_card(self, index: int) -> None:
        if index >= 0:
            rect = self._card_rect(index)
            self.update(rect.toAlignedRect().adjusted(-14, -24, 14, 18))

    # ---------------------------------------------------------------- events
    def mouseMoveEvent(self, event):
        pos = event.position()
        index = self.index_at(pos)
        action = self.action_at(index, pos) if index >= 0 else None
        if index != self._hover_idx:
            old = self._hover_idx
            if old >= 0:
                # Drop the old card's hover immediately; the new one fades in.
                self._hover_idx = old
                self._hover_progress = 0.0
                self._update_hover_card(old)
            self._hover_idx = index
            self._hover_progress = 0.0
            if index >= 0:
                animate_property(self, b"hoverProgress", 1.0, 160, QEasingCurve.Type.OutCubic)
                self._update_hover_card(index)
        if action != self._hover_action:
            self._hover_action = action
            self._update_hover_card(index)
        self.setCursor(Qt.CursorShape.PointingHandCursor if index >= 0 else Qt.CursorShape.ArrowCursor)
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        old = self._hover_idx
        self._hover_action = None
        if old >= 0:
            animate_property(self, b"hoverProgress", 0.0, 180)
            self._update_hover_card(old)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()
            index = self.index_at(pos)
            if index >= 0:
                self._pressed_idx = index
                self._pressed_action = self.action_at(index, pos)
                self.update(self._card_rect(index).toAlignedRect().adjusted(-10, -20, 10, 14))
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._pressed_idx >= 0:
            idx = self._pressed_idx
            action = self._pressed_action
            self._pressed_idx = -1
            self._pressed_action = None
            self.update(self._card_rect(idx).toAlignedRect().adjusted(-10, -20, 10, 14))
            pos = event.position()
            release_idx = self.index_at(pos)
            if release_idx == idx and self.rect().contains(int(pos.x()), int(pos.y())):
                item = self._items[idx]
                media_id = int(item.get("id"))
                if action == "restart":
                    self.playFromStartRequested.emit(media_id)
                elif action == "details":
                    self.detailsRequested.emit(media_id)
                elif action == "reveal":
                    self.revealRequested.emit(media_id)
                elif action is None:
                    if self._click_behavior() == "details":
                        self.detailsRequested.emit(media_id)
                    else:
                        self.playRequested.emit(media_id)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def contextMenuEvent(self, event):
        index = self.index_at(QPointF(event.pos()))
        if index < 0:
            return
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        self._selected = index
        media_id = int(self._items[index].get("id"))
        self.update()
        self.contextMenuRequested.emit(media_id, event.globalPos())
        event.accept()

    def wheelEvent(self, event):
        if self._scroll_area is not None:
            bar = self._scroll_area.verticalScrollBar()
            bar.setValue(bar.value() - int(event.angleDelta().y() * 0.6))
            event.accept()
            return
        super().wheelEvent(event)

    def focusInEvent(self, event):
        if self._selected < 0 and self._items:
            self._selected = 0
        self.update()
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        self.update()
        super().focusOutEvent(event)

    def _ensure_visible(self, index: int) -> None:
        if self._scroll_area is None or index < 0:
            return
        card = self._card_rect(index)
        self._scroll_area.ensureVisible(int(card.center().x()), int(card.center().y()), 20, 30)

    def _select(self, index: int) -> None:
        if not self._items:
            return
        index = max(0, min(len(self._items) - 1, index))
        if index != self._selected:
            old = self._selected
            self._selected = index
            if old >= 0:
                self.update(self._card_rect(old).toAlignedRect().adjusted(-8, -18, 8, 12))
            self.update(self._card_rect(index).toAlignedRect().adjusted(-8, -18, 8, 12))
            self._ensure_visible(index)

    def keyPressEvent(self, event):
        key = event.key()
        if not self._items:
            super().keyPressEvent(event)
            return
        if self._selected < 0:
            self._selected = 0
        cols = self._cols
        if key == Qt.Key.Key_Left:
            self._select(self._selected - 1)
        elif key == Qt.Key.Key_Right:
            self._select(self._selected + 1)
        elif key == Qt.Key.Key_Up:
            self._select(self._selected - cols)
        elif key == Qt.Key.Key_Down:
            self._select(self._selected + cols)
        elif key == Qt.Key.Key_Home:
            self._select(0)
        elif key == Qt.Key.Key_End:
            self._select(len(self._items) - 1)
        elif key == Qt.Key.Key_PageDown:
            self._select(self._selected + cols * 2)
        elif key == Qt.Key.Key_PageUp:
            self._select(self._selected - cols * 2)
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            item = self._items[self._selected]
            media_id = int(item.get("id"))
            if self._click_behavior() == "details" and key not in (Qt.Key.Key_Return,):
                self.detailsRequested.emit(media_id)
            else:
                self.playRequested.emit(media_id)
        elif key == Qt.Key.Key_I:
            self.detailsRequested.emit(int(self._items[self._selected].get("id")))
        else:
            super().keyPressEvent(event)
            return
        event.accept()

    def refresh_theme(self) -> None:
        self.update()

    def set_cover_cache(self, covers) -> None:
        self.covers = covers
        self.update()


class LibraryPage(QWidget):
    """The main library view."""

    openFileRequested = Signal()
    addFolderRequested = Signal()
    rescanRequested = Signal()
    cancelScanRequested = Signal()
    filesDropped = Signal(list)
    playRequested = Signal(int)
    playFromStartRequested = Signal(int)
    detailsRequested = Signal(int)
    revealRequested = Signal(int)
    regenerateCoverRequested = Signal(int)
    removeFromLibraryRequested = Signal(int)
    deleteSourceRequested = Signal(int)

    def __init__(self, repo, settings, covers, parent=None):
        super().__init__(parent)
        self.repo = repo
        self.settings = settings
        self.covers = covers
        self.setAcceptDrops(True)
        self._filters = {
            "formats": set(),
            "duration": None,   # bucket key or None
            "watched": "all",
            "dir": None,
            "sort": "recent",
        }
        self._items: list[dict] = []
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(180)
        self._search_timer.timeout.connect(self.reload)
        self._build_ui()
        self._apply_theme_texts()
        self._connect_grid()

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(26, 46, 26, 14)
        root.setSpacing(12)

        # Header: search + actions.
        header = QHBoxLayout()
        header.setSpacing(10)
        self.search = SearchField(self, placeholder="搜索视频、文件名、作者或简介", height=42,
                                  min_width=240, max_width=460)
        self.search.textChanged.connect(self._on_search_changed)
        self.search.returnPressed.connect(self._search_now)
        header.addWidget(self.search, 1)
        header.addStretch(0)
        self.open_btn = PillButton("打开文件", self, icon_name="file", variant="glass", height=38)
        self.open_btn.setToolTip("打开本地视频文件（Ctrl+O）")
        self.open_btn.clicked.connect(self.openFileRequested.emit)
        header.addWidget(self.open_btn)
        self.folder_btn = PillButton("添加文件夹", self, icon_name="folder_add", variant="accent", height=38)
        self.folder_btn.setToolTip("添加扫描目录并导入其中的视频")
        self.folder_btn.clicked.connect(self.addFolderRequested.emit)
        header.addWidget(self.folder_btn)
        self.rescan_btn = IconButton("refresh", self, size=38, tooltip="重新扫描媒体库")
        self.rescan_btn.clicked.connect(self.rescanRequested.emit)
        header.addWidget(self.rescan_btn)
        # Space for the floating window controls at the top-right.
        header.addSpacing(104)
        root.addLayout(header)

        # Greeting + offline chip.
        greeting = QHBoxLayout()
        greeting.setSpacing(12)
        self.greeting_badge = IconBadge("sun", self, size=46, icon_size=22, variant="accent")
        greeting.addWidget(self.greeting_badge)
        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        self.title_label = make_label("发现精彩", px=28, weight=QFont.Weight.Bold)
        self.title_label.setStyleSheet("font-weight: 700;")
        self.subtitle_label = make_label("", role="secondary", px=13)
        text_col.addWidget(self.title_label)
        text_col.addWidget(self.subtitle_label)
        greeting.addLayout(text_col)
        greeting.addStretch(1)
        offline = QHBoxLayout()
        offline.setSpacing(6)
        self.offline_badge = IconBadge("disk", self, size=28, icon_size=14, variant="glass")
        offline.addWidget(self.offline_badge)
        self.offline_label = make_label("完全离线 · 本地媒体库", role="secondary", px=12)
        offline.addWidget(self.offline_label)
        greeting.addLayout(offline)
        root.addLayout(greeting)

        # Filter row.
        filters = QHBoxLayout()
        filters.setSpacing(8)
        self.watched_group = QButtonGroup(self)
        self.watched_group.setExclusive(True)
        self.watched_buttons: dict[str, ChipButton] = {}
        for value, text in WATCHED_OPTIONS:
            chip = ChipButton(text, self, height=32)
            chip.clicked.connect(lambda checked=False, v=value: self._set_watched(v))
            self.watched_group.addButton(chip)
            self.watched_buttons[value] = chip
            filters.addWidget(chip)
        self.watched_buttons["all"].setChecked(True)
        filters.addSpacing(8)
        self.format_btn = PillButton("格式", self, variant="glass", height=32)
        self.format_btn.clicked.connect(self._show_format_menu)
        filters.addWidget(self.format_btn)
        self.duration_btn = PillButton("时长", self, variant="glass", height=32)
        self.duration_btn.clicked.connect(self._show_duration_menu)
        filters.addWidget(self.duration_btn)
        self.dir_btn = PillButton("目录", self, variant="glass", height=32)
        self.dir_btn.clicked.connect(self._show_dir_menu)
        filters.addWidget(self.dir_btn)
        filters.addStretch(1)
        self.sort_btn = PillButton("排序", self, variant="glass", height=32, icon_name="filter")
        self.sort_btn.clicked.connect(self._show_sort_menu)
        filters.addWidget(self.sort_btn)
        root.addLayout(filters)

        # Active filter chips.
        self.chips_host = QWidget(self)
        self.chips_layout = FlowLayout(self.chips_host, margin=0, h_spacing=8, v_spacing=6)
        root.addWidget(self.chips_host)
        self.chips_host.hide()

        # Scan banner.
        self.scan_banner = ScanBanner(self)
        self.scan_banner.cancelRequested.connect(self.cancelScanRequested.emit)
        root.addWidget(self.scan_banner)

        # Grid / empty states.
        self.stack = QStackedWidget(self)
        self.stack.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll.viewport().setAutoFillBackground(False)
        self.scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self.grid = MediaGridView(self.covers, self._click_behavior, self)
        self.grid.set_scroll_area(self.scroll)
        self.scroll.setWidget(self.grid)
        self.stack.addWidget(self.scroll)
        self.empty_library = EmptyState(
            self, icon_name="video", title="媒体库还是空的",
            description="添加一个文件夹或打开本地视频文件。扫描完全在本机完成，不会联网。",
            primary_text="打开视频文件", secondary_text="添加文件夹",
            primary_icon="file", secondary_icon="folder_add",
        )
        self.empty_library.actionPrimary.connect(self.openFileRequested.emit)
        self.empty_library.actionSecondary.connect(self.addFolderRequested.emit)
        self.stack.addWidget(self.empty_library)
        self.empty_filter = EmptyState(
            self, icon_name="search", title="没有符合条件的视频",
            description="换个关键词，或移除部分筛选条件再试试。",
            primary_text="清除筛选", primary_icon="refresh",
        )
        self.empty_filter.actionPrimary.connect(self.clear_filters)
        self.stack.addWidget(self.empty_filter)
        root.addWidget(self.stack, 1)

        # Footer.
        footer = QHBoxLayout()
        footer.setSpacing(10)
        self.stats_label = make_label("", role="secondary", px=12)
        footer.addWidget(self.stats_label)
        footer.addStretch(1)
        drop_hint = make_label("拖拽视频或文件夹到窗口即可导入", role="tertiary", px=11)
        footer.addWidget(drop_hint)
        root.addLayout(footer)

    def _connect_grid(self) -> None:
        self.grid.playRequested.connect(self.playRequested.emit)
        self.grid.playFromStartRequested.connect(self.playFromStartRequested.emit)
        self.grid.detailsRequested.connect(self.detailsRequested.emit)
        self.grid.revealRequested.connect(self.revealRequested.emit)
        self.grid.contextMenuRequested.connect(self._show_context_menu)

    def _click_behavior(self) -> str:
        return str(self.settings.get("click_behavior", "play"))

    # --------------------------------------------------------------- texts
    def _apply_theme_texts(self) -> None:
        from .theme import active_theme_key

        key = active_theme_key()
        if key == "forest":
            self.greeting_badge.set_icon_name("leaf")
            self.subtitle_label.setText("自然，总能带来更温柔的明天。")
        elif key == "night":
            self.greeting_badge.set_icon_name("moon")
            self.subtitle_label.setText("在光影之间，找到下一段旅程。")
        else:
            self.greeting_badge.set_icon_name("sun")
            self.subtitle_label.setText("精选本地视频，开启美好一天。")

    # --------------------------------------------------------------- data
    def showEvent(self, event):
        super().showEvent(event)
        self.reload()

    def reload(self, preserve_scroll: bool = False) -> None:
        old_value = self.scroll.verticalScrollBar().value() if preserve_scroll else 0
        q = self.search.text().strip()
        duration_bucket = None
        durations = None
        if self._filters["duration"]:
            for key, _, lo, hi in DURATION_BUCKETS:
                if key == self._filters["duration"]:
                    duration_bucket = (lo, hi)
                    durations = [duration_bucket]
                    break
        dirs = [self._filters["dir"]] if self._filters["dir"] else None
        formats = sorted(self._filters["formats"]) or None
        try:
            items = self.repo.search_media(
                query=q,
                formats=formats,
                durations=durations,
                watched=self._filters["watched"],
                dirs=dirs,
                sort=self._filters["sort"],
            )
        except Exception:
            items = []
        self._items = items
        self.grid.set_items(items)
        self._update_filter_ui()
        if not items:
            has_media = bool(self.repo.stats().get("media_count"))
            active_filter = bool(q or formats or durations or self._filters["dir"]
                                 or self._filters["watched"] != "all")
            self.stack.setCurrentWidget(self.empty_filter if (has_media and active_filter) else self.empty_library)
        else:
            self.stack.setCurrentWidget(self.scroll)
        if preserve_scroll:
            QTimer.singleShot(0, lambda: self.scroll.verticalScrollBar().setValue(old_value))
        stats = self.repo.stats()
        duration_text = format_duration_text(stats.get("total_duration_ms") or 0)
        self.stats_label.setText(
            f"共 {stats.get('media_count', 0)} 个视频  ·  总时长 {duration_text}  ·  已看完 {stats.get('watched_count', 0)} 个"
        )
        self._update_filter_ui()

    def set_covers(self, covers) -> None:
        self.covers = covers
        self.grid.set_cover_cache(covers)

    def _on_search_changed(self, text: str) -> None:
        self._search_timer.start()
        self._update_filter_ui()

    def _search_now(self) -> None:
        self._search_timer.stop()
        self.reload()

    def _set_watched(self, value: str) -> None:
        if self._filters["watched"] != value:
            self._filters["watched"] = value
            self.reload()

    def _set_format_filter(self, ext: str) -> None:
        formats = self._filters["formats"]
        if ext in formats:
            formats.remove(ext)
        else:
            formats.add(ext)
        self.reload()

    def _set_duration_filter(self, key: str | None) -> None:
        self._filters["duration"] = key
        self.reload()

    def _set_dir_filter(self, directory: str | None) -> None:
        self._filters["dir"] = directory
        self.reload()

    def _set_sort(self, sort: str) -> None:
        self._filters["sort"] = sort
        self.reload()

    def clear_filters(self) -> None:
        self._search_timer.stop()
        self.search.edit.blockSignals(True)
        self.search.setText("")
        self.search.edit.blockSignals(False)
        self._filters.update({"formats": set(), "duration": None, "watched": "all", "dir": None})
        self.watched_buttons["all"].setChecked(True)
        self.reload()

    def _update_filter_ui(self) -> None:
        self._apply_theme_texts()
        self.watched_buttons[self._filters["watched"]].setChecked(True)
        n_formats = len(self._filters["formats"])
        self.format_btn.setText(f"格式 · {n_formats}" if n_formats else "格式")
        dur_key = self._filters["duration"]
        if dur_key:
            label = next((lab for k, lab, _, _ in DURATION_BUCKETS if k == dur_key), "时长")
            self.duration_btn.setText(f"时长 · {label}")
        else:
            self.duration_btn.setText("时长")
        if self._filters["dir"]:
            import os
            tail = os.path.basename(self._filters["dir"].rstrip("\\/")) or self._filters["dir"]
            self.dir_btn.setText(f"目录 · {tail[:16]}")
        else:
            self.dir_btn.setText("目录")
        sort_label = next((lab for k, lab in SORT_OPTIONS if k == self._filters["sort"]), "最近播放")
        self.sort_btn.setText(f"排序 · {sort_label}")
        self._rebuild_chips()

    def _rebuild_chips(self) -> None:
        self.chips_layout.clear()
        chips: list[tuple[str, Callable[[], None]]] = []
        for ext in sorted(self._filters["formats"]):
            chips.append((f"格式：{format_label(ext)}",
                          lambda e=ext: self._set_format_filter(e)))
        if self._filters["duration"]:
            key = self._filters["duration"]
            label = next((lab for k, lab, _, _ in DURATION_BUCKETS if k == key), key)
            chips.append((f"时长：{label}", lambda: self._set_duration_filter(None)))
        if self._filters["dir"]:
            import os
            directory = self._filters["dir"]
            tail = os.path.basename(directory.rstrip("\\/")) or directory
            chips.append((f"目录：{tail}", lambda: self._set_dir_filter(None)))
        if self._filters["watched"] != "all":
            label = next((lab for k, lab in WATCHED_OPTIONS if k == self._filters["watched"]), "")
            chips.append((f"状态：{label}", lambda: self._set_watched("all")))
        if not chips:
            self.chips_host.hide()
            return
        for text, callback in chips:
            chip = RemovableChip(text, self.chips_host)
            chip.clicked.connect(lambda checked=False, cb=callback: cb())
            self.chips_layout.addWidget(chip)
        clear_btn = PillButton("清除全部", self.chips_host, variant="plain", height=28)
        clear_btn.setStyleSheet(clear_btn.styleSheet() + "QPushButton { padding: 0px 10px; font-size: 12px; }")
        clear_btn.clicked.connect(self.clear_filters)
        self.chips_layout.addWidget(clear_btn)
        self.chips_host.show()

    # -------------------------------------------------------------- menus
    def _open_menu(self, menu: QMenu, button: QWidget) -> None:
        menu.exec(button.mapToGlobal(QPoint(0, button.height() + 6)))

    def _show_format_menu(self) -> None:
        menu = QMenu(self)
        counts = self.repo.format_counts()
        if not counts:
            action = QAction("媒体库中还没有视频", menu)
            action.setEnabled(False)
            menu.addAction(action)
        for ext, count in counts:
            selected = ext in self._filters["formats"]
            text = ("✓  " if selected else "    ") + f"{format_label(ext)}  ({count})"
            action = menu.addAction(text)
            action.triggered.connect(lambda checked=False, e=ext: self._set_format_filter(e))
        if self._filters["formats"]:
            menu.addSeparator()
            clear = menu.addAction("清除格式筛选")
            clear.triggered.connect(lambda: (self._filters["formats"].clear(), self.reload()))
        self._open_menu(menu, self.format_btn)

    def _show_duration_menu(self) -> None:
        menu = QMenu(self)
        all_action = menu.addAction(("✓  " if self._filters["duration"] is None else "    ") + "不限时长")
        all_action.triggered.connect(lambda: self._set_duration_filter(None))
        for key, label, _, _ in DURATION_BUCKETS:
            text = ("✓  " if self._filters["duration"] == key else "    ") + label
            action = menu.addAction(text)
            action.triggered.connect(lambda checked=False, k=key: self._set_duration_filter(k))
        self._open_menu(menu, self.duration_btn)

    def _show_dir_menu(self) -> None:
        menu = QMenu(self)
        all_action = menu.addAction(("✓  " if self._filters["dir"] is None else "    ") + "全部目录")
        all_action.triggered.connect(lambda: self._set_dir_filter(None))
        for row in self.repo.library_dirs():
            directory = row["dir"]
            selected = self._filters["dir"] == directory
            shown = directory
            if len(shown) > 52:
                shown = shown[:24] + "…" + shown[-26:]
            action = menu.addAction(("✓  " if selected else "    ") + f"{shown}  ({row['count']})")
            action.setToolTip(directory)
            action.triggered.connect(lambda checked=False, d=directory: self._set_dir_filter(d))
        self._open_menu(menu, self.dir_btn)

    def _show_sort_menu(self) -> None:
        menu = QMenu(self)
        for key, label in SORT_OPTIONS:
            selected = self._filters["sort"] == key
            action = menu.addAction(("✓  " if selected else "    ") + label)
            action.triggered.connect(lambda checked=False, k=key: self._set_sort(k))
        self._open_menu(menu, self.sort_btn)

    def _show_context_menu(self, media_id: int, global_pos: QPoint) -> None:
        media = self.repo.get_media(media_id)
        if not media:
            return
        menu = QMenu(self)
        play = menu.addAction("播放")
        play_from_start = menu.addAction("从头播放")
        details = menu.addAction("查看详情")
        menu.addSeparator()
        edit = menu.addAction("编辑信息")
        regen = menu.addAction("重新生成封面")
        reveal = menu.addAction("在文件夹中显示")
        menu.addSeparator()
        remove = menu.addAction("从媒体库移除")
        delete = menu.addAction("删除源文件")
        chosen = menu.exec(global_pos)
        if chosen is None:
            return
        if chosen is play:
            self.playRequested.emit(media_id)
        elif chosen is play_from_start:
            self.playFromStartRequested.emit(media_id)
        elif chosen is details:
            self.detailsRequested.emit(media_id)
        elif chosen is edit:
            self.detailsRequested.emit(media_id)
            detail_page = getattr(self, "detail_page", None)
            if detail_page is not None and hasattr(detail_page, "start_edit"):
                detail_page.start_edit()
        elif chosen is regen:
            self.regenerateCoverRequested.emit(media_id)
        elif chosen is reveal:
            self.revealRequested.emit(media_id)
        elif chosen is remove:
            self.removeFromLibraryRequested.emit(media_id)
        elif chosen is delete:
            self.deleteSourceRequested.emit(media_id)

    # ------------------------------------------------------------- scanning
    def set_scanning(self, active: bool, info: dict | None = None) -> None:
        self.scan_banner.set_state(active, info)

    def update_scan(self, info: dict) -> None:
        self.scan_banner.update_info(info)

    @property
    def is_scanning(self) -> bool:
        return self.scan_banner._active

    # --------------------------------------------------------------- drag
    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dropEvent(self, event):
        if not event.mimeData().hasUrls():
            super().dropEvent(event)
            return
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        if paths:
            self.filesDropped.emit(paths)
            event.acceptProposedAction()

    # ------------------------------------------------------------- refresh
    def refresh_theme(self) -> None:
        self._apply_theme_texts()
        for child in self.findChildren(QWidget):
            if hasattr(child, "refresh_theme"):
                try:
                    child.refresh_theme()
                except Exception:
                    pass
        self.reload(preserve_scroll=True)
