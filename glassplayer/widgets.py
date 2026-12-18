"""Shared glass widgets and layout helpers."""

from __future__ import annotations

from typing import Callable, Iterable, Sequence

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QMargins,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSize,
    Qt,
    Property,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QFrame,
    QGraphicsDropShadowEffect,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLayoutItem,
    QPushButton,
    QLineEdit,
    QSizePolicy,
    QSpacerItem,
    QVBoxLayout,
    QWidget,
)

from .anim import animate_property, fade_widget
from .icons import make_icon, make_pixmap, role_color
from .theme import (
    active_theme,
    blend,
    glass_fill,
    motion_enabled,
    paint_glass,
    paint_soft_shadow,
    performance_mode,
    theme_by_key,
    with_alpha,
)


# ----------------------------------------------------------------- helpers
def set_font(widget: QWidget, px: int, weight=QFont.Weight.Normal, mono: bool = False) -> None:
    font = widget.font()
    font.setPixelSize(px)
    font.setWeight(weight)
    if mono:
        font.setFamilies(["Cascadia Mono", "Consolas", "Courier New"])
    else:
        font.setFamilies(["Microsoft YaHei UI", "Segoe UI", "sans-serif"])
    widget.setFont(font)


def make_label(
    text: str = "",
    *,
    role: str | None = None,
    px: int | None = None,
    weight=QFont.Weight.Normal,
    wrap: bool = False,
    selectable: bool = False,
    mono: bool = False,
    align=None,
) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(wrap)
    if role:
        label.setProperty("role", role)
    if selectable:
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    if px is not None or weight != QFont.Weight.Normal or mono:
        set_font(label, px or 13, weight, mono)
    if align is not None:
        label.setAlignment(align)
    label.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
    return label


def h_line(parent=None) -> QFrame:
    line = QFrame(parent)
    line.setFixedHeight(1)
    line.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    line.setStyleSheet("background: transparent; border: none;")

    class _Paint(QFrame):
        def paintEvent(self, event):  # pragma: no cover - trivial
            p = QPainter(self)
            p.fillRect(self.rect(), active_theme().divider)

    # Keep the QFrame instance but paint through an event filter-free subclass
    # is not possible; use a dedicated widget instead.
    from .theme import active_theme as _active

    class Divider(QWidget):
        def __init__(self):
            super().__init__(parent)
            self.setFixedHeight(1)
            self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        def paintEvent(self, event):
            p = QPainter(self)
            p.fillRect(self.rect(), _active().divider)

    return Divider()  # type: ignore[return-value]


def fit_width(widget: QWidget, max_width: int | None = None) -> None:
    widget.setMaximumWidth(max_width) if max_width else widget.setSizePolicy(
        QSizePolicy.Policy.Expanding, widget.sizePolicy().verticalPolicy()
    )


def apply_shadow(widget: QWidget, color: QColor, blur: int = 24, offset_y: int = 8,
                 offset_x: int = 0) -> QGraphicsDropShadowEffect:
    effect = QGraphicsDropShadowEffect(widget)
    effect.setBlurRadius(blur)
    effect.setOffset(offset_x, offset_y)
    effect.setColor(color)
    widget.setGraphicsEffect(effect)
    return effect


# --------------------------------------------------------------- glass panel
class GlassPanel(QWidget):
    """A rounded glass container that paints the material behind its children."""

    def __init__(
        self,
        parent=None,
        *,
        radius: float = 18.0,
        shadow: bool = False,
        shadow_strength: float = 1.0,
        tokens_key: str | None = None,
        border: bool = True,
        margin: int | Sequence[int] = 0,
        spacing: int = 12,
        hoverable: bool = False,
    ):
        super().__init__(parent)
        self._radius = radius
        self._shadow = shadow
        self._shadow_strength = shadow_strength
        self._tokens_key = tokens_key
        self._border = border
        self._hoverable = hoverable
        self._hover = 0.0
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        if isinstance(margin, int):
            m = QMargins(margin, margin, margin, margin)
        elif len(margin) == 2:
            m = QMargins(margin[0], margin[1], margin[0], margin[1])
        else:
            m = QMargins(*margin)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(m)
        layout.setSpacing(spacing)
        if hoverable:
            self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
            self.setMouseTracking(True)

    def tokens(self):
        return theme_by_key(self._tokens_key) if self._tokens_key else active_theme()

    def content_layout(self) -> QVBoxLayout:
        return self.layout()  # type: ignore[return-value]

    def set_radius(self, radius: float) -> None:
        self._radius = radius
        self.update()

    def set_hoverable(self, enabled: bool) -> None:
        self._hoverable = enabled
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, enabled)
        self.setMouseTracking(enabled)

    def enterEvent(self, event):
        if self._hoverable:
            animate_property(self, b"hoverProgress", 1.0, 160)
        super().enterEvent(event)

    def leaveEvent(self, event):
        if self._hoverable:
            animate_property(self, b"hoverProgress", 0.0, 180)
        super().leaveEvent(event)

    def _get_hover(self) -> float:
        return self._hover

    def _set_hover(self, value: float) -> None:
        self._hover = float(value)
        self.update()

    hoverProgress = Property(float, _get_hover, _set_hover)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        tokens = self.tokens()
        # When a shadow is requested reserve a little breathing room.
        if self._shadow:
            paint_glass(painter, rect, self._radius, tokens=tokens, hover=self._hover,
                        border=tokens.glass_border if self._border else None,
                        shadow=True, shadow_strength=self._shadow_strength)
        else:
            paint_glass(painter, rect, self._radius, tokens=tokens, hover=self._hover,
                        border=tokens.glass_border if self._border else None)

    def refresh_theme(self) -> None:
        self.update()


# -------------------------------------------------------------------- buttons
class IconButton(QAbstractButton):
    """Circular/pill icon button with glass, accent or plain styling."""

    def __init__(
        self,
        icon_name: str,
        parent=None,
        *,
        size: int = 36,
        icon_size: int | None = None,
        variant: str = "glass",
        role: str = "primary",
        icon_role: str | None = None,
        round: bool = True,
        radius: float | None = None,
        tooltip: str = "",
        checkable: bool = False,
        tokens_key: str | None = None,
        accessible_name: str | None = None,
        direction: str | None = None,
    ):
        super().__init__(parent)
        self._icon_name = icon_name
        self._icon_size = icon_size or {28: 15, 30: 15, 32: 16, 36: 17, 40: 18,
                                         44: 20, 48: 21, 52: 22}.get(int(size), max(14, int(size * 0.48)))
        self._variant = variant
        self._role = role
        self._icon_role = icon_role
        self._round = round
        self._radius = radius if radius is not None else (size / 2 if round else 10.0)
        self._tokens_key = tokens_key
        self._hover_progress = 0.0
        self._hovered = False
        self._direction = direction
        self.setFixedSize(int(size), int(size))
        self.setCheckable(checkable)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setMouseTracking(True)
        if tooltip:
            self.setToolTip(tooltip)
        self.setAccessibleName(accessible_name or tooltip or icon_name)
        self.setAccessibleDescription(tooltip)

    # -- animated hover
    def _get_hover(self) -> float:
        return self._hover_progress

    def _set_hover(self, value: float) -> None:
        self._hover_progress = float(value)
        self.update()

    hoverProgress = Property(float, _get_hover, _set_hover)

    def enterEvent(self, event):
        self._hovered = True
        animate_property(self, b"hoverProgress", 1.0, 150)
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        animate_property(self, b"hoverProgress", 0.0, 180)
        self.update()
        super().leaveEvent(event)

    def set_icon_name(self, name: str) -> None:
        self._icon_name = name
        self.update()

    def icon_name(self) -> str:
        return self._icon_name

    def tokens(self):
        return theme_by_key(self._tokens_key) if self._tokens_key else active_theme()

    def refresh_theme(self) -> None:
        self.update()

    def _icon_color(self, tokens):
        if not self.isEnabled():
            return with_alpha(tokens.primary if self._variant != "accent" else tokens.on_accent, 0.36)
        if self._icon_role:
            return role_color(self._icon_role, tokens)
        if self._variant == "accent":
            return QColor(tokens.on_accent)
        if self._variant == "danger":
            return QColor(tokens.danger)
        if self.isChecked():
            return QColor(tokens.accent)
        return role_color(self._role, tokens)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        tokens = self.tokens()
        hover = self._hover_progress
        enabled = self.isEnabled()
        down = self.isDown()
        rect = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        if down:
            rect = rect.adjusted(0.7, 0.9, -0.7, -0.7)
        radius = min(self._radius, rect.width() / 2)
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        if not enabled:
            painter.setOpacity(0.55)

        # Surface.
        if not performance_mode():
            if self._variant == "accent":
                glow = QColor(tokens.accent)
                glow.setAlphaF(0.16 + 0.18 * hover)
                paint_soft_shadow(painter, rect, radius, glow, spread=1.8 + hover * 0.6)
            elif self._variant == "glass" and hover > 0.01:
                glow = QColor(tokens.accent)
                glow.setAlphaF(0.10 * hover)
                paint_soft_shadow(painter, rect, radius, glow, spread=1.4)
            elif self._variant == "glass" and not tokens.is_dark:
                paint_soft_shadow(painter, rect, radius, tokens.shadow, spread=0.7)

        if self._variant == "accent":
            grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
            top = tokens.accent.lighter(126 if not tokens.is_dark else 122)
            bottom = tokens.accent.darker(112)
            grad.setColorAt(0.0, top)
            grad.setColorAt(1.0, bottom)
            painter.fillPath(path, grad)
            painter.setClipPath(path)
            hi = QLinearGradient(rect.left(), rect.top(), rect.left(), rect.top() + rect.height() * 0.5)
            hi.setColorAt(0.0, QColor(255, 255, 255, 78))
            hi.setColorAt(1.0, QColor(255, 255, 255, 0))
            painter.fillRect(rect, hi)
            painter.setClipping(False)
            painter.setPen(QPen(QColor(255, 255, 255, 70), 1.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)
        elif self._variant == "plain":
            if self.isChecked() or hover > 0.01:
                base = tokens.accent
                alpha = 0.15 if self.isChecked() else 0.11 * hover
                painter.fillPath(path, with_alpha(base, alpha + (0.04 * hover if self.isChecked() else 0)))
            # keep the content background transparent so ancestor glass shows
        else:  # glass / danger
            if self._variant == "danger":
                if hover > 0.01 or self.isChecked():
                    painter.fillPath(path, with_alpha(tokens.danger, 0.10 + 0.12 * hover))
                painter.setPen(QPen(with_alpha(tokens.danger, 0.28 + 0.22 * hover), 1.0))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPath(path)
            else:
                if tokens.is_dark:
                    fill = QColor(255, 255, 255, int((16 + 24 * hover) * (0.85 if self._variant == "glass" else 0.5)))
                    if self.isChecked():
                        fill = with_alpha(tokens.accent, 0.18 + 0.08 * hover)
                else:
                    fill = QColor(255, 255, 255, int((135 + 85 * hover)))
                    if self.isChecked():
                        fill = with_alpha(tokens.accent, 0.15 + 0.07 * hover)
                painter.fillPath(path, fill)
                painter.setClipPath(path)
                hi = QLinearGradient(rect.left(), rect.top(), rect.left(), rect.top() + rect.height() * 0.55)
                hi.setColorAt(0.0, QColor(255, 255, 255, 58 if tokens.is_dark else 120))
                hi.setColorAt(1.0, QColor(255, 255, 255, 0))
                painter.fillRect(rect, hi)
                painter.setClipping(False)
                border_color = tokens.glass_border if not self.isChecked() else with_alpha(tokens.accent, 0.55)
                if tokens.is_dark:
                    bc = with_alpha(QColor(255, 255, 255), 0.14 + 0.10 * hover)
                else:
                    bc = with_alpha(QColor(255, 255, 255), 0.80)
                painter.setPen(QPen(border_color if self.isChecked() else bc, 1.0))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPath(path)

        # Icon.
        color = self._icon_color(tokens)
        pix = make_pixmap(self._icon_name, color, self._icon_size)
        # Let "play" and "pause" sit a little more optically centred.
        off_x, off_y = 0.0, 0.0
        if self._icon_name == "play" and not self._direction:
            off_x = 0.6
        if self._direction == "left":
            off_x = -0.6
        if self._direction == "right":
            off_x = 0.6
        target = QRectF(rect.center().x() - self._icon_size / 2 + off_x,
                        rect.center().y() - self._icon_size / 2 + off_y,
                        self._icon_size, self._icon_size)
        painter.setOpacity(1.0 if enabled else 0.5)
        painter.drawPixmap(target, pix, QRectF(pix.rect()))

        # Keyboard focus ring (always visible when focused through Tab/keys).
        if self.hasFocus():
            painter.setOpacity(1.0)
            ring_rect = QRectF(self.rect()).adjusted(0.8, 0.8, -0.8, -0.8)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            ring = QPen(tokens.accent, 2.0)
            painter.setPen(ring)
            ring_path = QPainterPath()
            ring_path.addRoundedRect(ring_rect, min(self.width(), self.height()) / 2, self._radius + 1)
            painter.drawPath(ring_path)


def _pill_style(tokens, variant: str, height: int) -> str:
    accent = tokens.accent
    primary = tokens.primary
    secondary = tokens.secondary
    if variant == "accent":
        bg = f"rgba({accent.red()}, {accent.green()}, {accent.blue()}, 0.96)"
        bg_hover = f"rgba({accent.lighter(112).red()}, {accent.lighter(112).green()}, {accent.lighter(112).blue()}, 1.0)"
        bg_press = f"rgba({accent.darker(112).red()}, {accent.darker(112).green()}, {accent.darker(112).blue()}, 1.0)"
        fg = f"rgb({tokens.on_accent.red()}, {tokens.on_accent.green()}, {tokens.on_accent.blue()})"
        border = "rgba(255, 255, 255, 0.42)"
    elif variant == "danger":
        d = tokens.danger
        bg = f"rgba({d.red()}, {d.green()}, {d.blue()}, 0.12)"
        bg_hover = f"rgba({d.red()}, {d.green()}, {d.blue()}, 0.22)"
        bg_press = f"rgba({d.red()}, {d.green()}, {d.blue()}, 0.30)"
        fg = f"rgb({d.red()}, {d.green()}, {d.blue()})"
        border = f"rgba({d.red()}, {d.green()}, {d.blue()}, 0.35)"
    elif variant == "plain":
        bg = "rgba(0, 0, 0, 0)"
        bg_hover = f"rgba({accent.red()}, {accent.green()}, {accent.blue()}, 0.12)"
        bg_press = f"rgba({accent.red()}, {accent.green()}, {accent.blue()}, 0.20)"
        fg = f"rgb({secondary.red()}, {secondary.green()}, {secondary.blue()})"
        border = "rgba(0, 0, 0, 0)"
    else:
        if tokens.is_dark:
            bg = "rgba(255, 255, 255, 0.075)"
            bg_hover = "rgba(255, 255, 255, 0.14)"
            bg_press = "rgba(255, 255, 255, 0.20)"
            border = "rgba(255, 255, 255, 0.15)"
        else:
            bg = "rgba(255, 255, 255, 0.56)"
            bg_hover = "rgba(255, 255, 255, 0.82)"
            bg_press = "rgba(255, 255, 255, 0.95)"
            border = "rgba(255, 255, 255, 0.88)"
        fg = f"rgb({primary.red()}, {primary.green()}, {primary.blue()})"
    focus = f"rgb({accent.red()}, {accent.green()}, {accent.blue()})"
    secondary_fg = f"rgba({secondary.red()}, {secondary.green()}, {secondary.blue()}, 0.55)"
    return f"""
    QPushButton {{
        color: {fg};
        background-color: {bg};
        border: 1px solid {border};
        border-radius: {max(8, height // 2)}px;
        padding: 0px 16px;
        font-size: 13px;
        font-weight: 600;
        text-align: center;
        outline: none;
    }}
    QPushButton:hover {{ background-color: {bg_hover}; }}
    QPushButton:pressed {{ background-color: {bg_press}; padding-top: 1px; padding-bottom: 0px; }}
    QPushButton:focus {{ border: 2px solid {focus}; padding: 0px 15px; }}
    QPushButton:disabled {{ color: {secondary_fg}; background-color: rgba(128,128,128,0.08); border-color: rgba(128,128,128,0.16); }}
    """


class PillButton(QPushButton):
    """Text pill button with optional leading icon.  Used for actions and prompts."""

    def __init__(
        self,
        text: str = "",
        parent=None,
        *,
        icon_name: str | None = None,
        variant: str = "glass",
        height: int = 36,
        min_width: int = 0,
        tokens_key: str | None = None,
        tooltip: str = "",
        checkable: bool = False,
        glow: bool = True,
    ):
        super().__init__(text, parent)
        self._variant = variant
        self._height = height
        self._icon_name = icon_name
        self._tokens_key = tokens_key
        self._min_width = min_width
        self._glow = glow
        self.setFixedHeight(height)
        if min_width:
            self.setMinimumWidth(min_width)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCheckable(checkable)
        if tooltip:
            self.setToolTip(tooltip)
        self._has_icon = bool(icon_name)
        self._apply_style()

    def tokens(self):
        return theme_by_key(self._tokens_key) if self._tokens_key else active_theme()

    def _apply_style(self) -> None:
        tokens = self.tokens()
        self.setStyleSheet(_pill_style(tokens, self._variant, self._height))
        if self._icon_name:
            if self._variant == "accent":
                color = QColor(tokens.on_accent)
            elif self._variant == "danger":
                color = QColor(tokens.danger)
            elif self._variant == "plain":
                color = QColor(tokens.secondary)
            else:
                color = QColor(tokens.primary)
            self.setIcon(make_icon(self._icon_name, color, 16))
            self.setIconSize(QSize(16, 16))
        if self._variant == "accent" and self._glow and not performance_mode():
            effect = self.graphicsEffect()
            if not isinstance(effect, QGraphicsDropShadowEffect):
                effect = QGraphicsDropShadowEffect(self)
                self.setGraphicsEffect(effect)
            effect.setBlurRadius(20)
            effect.setOffset(0, 5)
            glow = QColor(tokens.accent)
            glow.setAlpha(110)
            effect.setColor(glow)

    def refresh_theme(self) -> None:
        self._apply_style()
        self.update()

    def set_variant(self, variant: str) -> None:
        self._variant = variant
        self._apply_style()


class ChipButton(QAbstractButton):
    """Checkable filter chip with rounded corners and animated hover."""

    def __init__(self, text: str, parent=None, *, tokens_key: str | None = None,
                 height: int = 32, min_width: int = 0, tooltip: str = ""):
        super().__init__(parent)
        self.setText(text)
        self._tokens_key = tokens_key
        self._height = height
        self._hover = 0.0
        self._min_width = min_width
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFixedHeight(height)
        if min_width:
            self.setMinimumWidth(min_width)
        if tooltip:
            self.setToolTip(tooltip)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.toggled.connect(self.update)
        self.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)

    def tokens(self):
        return theme_by_key(self._tokens_key) if self._tokens_key else active_theme()

    def _get_hover(self) -> float:
        return self._hover

    def _set_hover(self, value: float) -> None:
        self._hover = float(value)
        self.update()

    hoverProgress = Property(float, _get_hover, _set_hover)

    def enterEvent(self, event):
        animate_property(self, b"hoverProgress", 1.0, 140)
        super().enterEvent(event)

    def leaveEvent(self, event):
        animate_property(self, b"hoverProgress", 0.0, 160)
        super().leaveEvent(event)

    def sizeHint(self) -> QSize:
        fm = QFontMetrics(self.font())
        width = fm.horizontalAdvance(self.text()) + 30
        return QSize(max(self._min_width, width), self._height)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def refresh_theme(self) -> None:
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        tokens = self.tokens()
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = rect.height() / 2
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        checked = self.isChecked()
        if checked:
            painter.fillPath(path, with_alpha(tokens.accent, 0.15 + 0.04 * self._hover))
            painter.setPen(QPen(with_alpha(tokens.accent, 0.55 + 0.2 * self._hover), 1.0))
            text_color = QColor(tokens.accent)
        else:
            painter.fillPath(path, with_alpha(tokens.primary, 0.04 + 0.055 * self._hover))
            painter.setPen(QPen(tokens.divider, 1.0))
            text_color = blend(tokens.secondary, tokens.primary, 0.35 + 0.4 * self._hover)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)
        font = self.font()
        font.setPixelSize(13)
        font.setWeight(QFont.Weight.Medium)
        painter.setFont(font)
        painter.setPen(text_color)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self.text())
        if self.hasFocus():
            painter.setPen(QPen(tokens.accent, 2.0))
            painter.drawPath(path)


class ToggleSwitch(QAbstractButton):
    """iOS-style 44x24 switch."""

    def __init__(self, parent=None, *, checked: bool = False, tokens_key: str | None = None,
                 tooltip: str = ""):
        super().__init__(parent)
        self._tokens_key = tokens_key
        self._knob = 1.0 if checked else 0.0
        self._hover = 0.0
        self.setCheckable(True)
        self.setChecked(checked)
        self.setFixedSize(44, 24)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        if tooltip:
            self.setToolTip(tooltip)
        self.setAccessibleName(tooltip or "开关")
        self.toggled.connect(self._on_toggled)

    def tokens(self):
        return theme_by_key(self._tokens_key) if self._tokens_key else active_theme()

    def _on_toggled(self, checked: bool):
        animate_property(self, b"knobPos", 1.0 if checked else 0.0, 180, QEasingCurve.Type.OutCubic)

    def _get_knob(self) -> float:
        return self._knob

    def _set_knob(self, value: float) -> None:
        self._knob = float(value)
        self.update()

    knobPos = Property(float, _get_knob, _set_knob)

    def _get_hover(self) -> float:
        return self._hover

    def _set_hover(self, value: float) -> None:
        self._hover = float(value)
        self.update()

    hoverProgress = Property(float, _get_hover, _set_hover)

    def enterEvent(self, event):
        animate_property(self, b"hoverProgress", 1.0, 140)
        super().enterEvent(event)

    def leaveEvent(self, event):
        animate_property(self, b"hoverProgress", 0.0, 160)
        super().leaveEvent(event)

    def sizeHint(self) -> QSize:
        return QSize(44, 24)

    def refresh_theme(self) -> None:
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        tokens = self.tokens()
        track = QRectF(1, 3, self.width() - 2, self.height() - 6)
        radius = track.height() / 2
        path = QPainterPath()
        path.addRoundedRect(track, radius, radius)
        off = tokens.track
        fill = blend(off, tokens.accent, self._knob)
        painter.fillPath(path, fill)
        if self._knob > 0.02:
            painter.setPen(QPen(with_alpha(QColor(255, 255, 255), 0.25), 1.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)
        knob_r = radius - 1.5
        x = track.left() + knob_r + 1.5 + self._knob * (track.width() - 2 * knob_r - 3)
        center = QPointF(x, track.center().y())
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 36))
        painter.drawEllipse(center + QPointF(0, 1.2), knob_r + 0.5, knob_r + 0.5)
        painter.setBrush(QColor(255, 255, 255, 250))
        painter.drawEllipse(center, knob_r, knob_r)
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(tokens.accent, 2.0))
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), radius + 2, radius + 2)


class Divider(QWidget):
    def __init__(self, parent=None, *, tokens_key: str | None = None):
        super().__init__(parent)
        self._tokens_key = tokens_key
        self.setFixedHeight(1)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def paintEvent(self, event):
        tokens = theme_by_key(self._tokens_key) if self._tokens_key else active_theme()
        p = QPainter(self)
        p.fillRect(self.rect(), tokens.divider)


class IconBadge(QWidget):
    def __init__(self, icon_name: str, parent=None, *, size: int = 44, icon_size: int | None = None,
                 variant: str = "glass", tokens_key: str | None = None):
        super().__init__(parent)
        self._icon_name = icon_name
        self._size = size
        self._icon_size = icon_size or max(16, int(size * 0.44))
        self._variant = variant
        self._tokens_key = tokens_key
        self.setFixedSize(size, size)

    def set_icon_name(self, icon_name: str) -> None:
        self._icon_name = icon_name
        self.update()

    def refresh_theme(self) -> None:
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        tokens = theme_by_key(self._tokens_key) if self._tokens_key else active_theme()
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(rect, rect.width() / 2, rect.height() / 2)
        if self._variant == "accent":
            painter.fillPath(path, with_alpha(tokens.accent, 0.17))
            painter.setPen(QPen(with_alpha(tokens.accent, 0.4), 1.0))
            icon_color = QColor(tokens.accent)
        else:
            painter.fillPath(path, with_alpha(tokens.primary, 0.055))
            painter.setPen(QPen(tokens.divider, 1.0))
            icon_color = QColor(tokens.secondary)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)
        pix = make_pixmap(self._icon_name, icon_color, self._icon_size)
        painter.drawPixmap(
            QRectF(rect.center().x() - self._icon_size / 2, rect.center().y() - self._icon_size / 2,
                   self._icon_size, self._icon_size),
            pix, QRectF(pix.rect()),
        )


class EmptyState(QWidget):
    """Centred empty state with two optional actions."""

    actionPrimary = Signal()
    actionSecondary = Signal()

    def __init__(self, parent=None, *, icon_name: str = "video", title: str = "这里还没有内容",
                 description: str = "", primary_text: str = "", secondary_text: str = "",
                 primary_icon: str | None = None, secondary_icon: str | None = None,
                 tokens_key: str | None = None):
        super().__init__(parent)
        self._tokens_key = tokens_key
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 30, 24, 30)
        layout.setSpacing(12)
        layout.addStretch(1)
        glyph = IconBadge(icon_name, self, size=84, icon_size=34, variant="accent", tokens_key=tokens_key)
        layout.addWidget(glyph, 0, Qt.AlignmentFlag.AlignHCenter)
        self.title_label = make_label(title, px=20, weight=QFont.Weight.DemiBold,
                                      align=Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(self.title_label)
        self.desc_label = make_label(description, role="secondary", px=13, wrap=True,
                                     align=Qt.AlignmentFlag.AlignHCenter)
        self.desc_label.setMaximumWidth(520)
        # QLabel with wordWrap often reports a tiny width hint; give it a real
        # minimum so descriptions are never clipped to a few characters.
        self.desc_label.setMinimumWidth(380)
        layout.addWidget(self.desc_label, 0, Qt.AlignmentFlag.AlignHCenter)
        self._button_row = QHBoxLayout()
        self._button_row.setSpacing(10)
        self._button_row.setContentsMargins(0, 8, 0, 0)
        self.primary_button = None
        self.secondary_button = None
        if secondary_text:
            self.secondary_button = PillButton(secondary_text, self, icon_name=secondary_icon or "folder",
                                               variant="glass", height=38, tokens_key=tokens_key)
            self.secondary_button.clicked.connect(self.actionSecondary.emit)
            self._button_row.addWidget(self.secondary_button)
        if primary_text:
            self.primary_button = PillButton(primary_text, self, icon_name=primary_icon or "file",
                                             variant="accent", height=38, tokens_key=tokens_key)
            self.primary_button.clicked.connect(self.actionPrimary.emit)
            self._button_row.addWidget(self.primary_button)
        if self.primary_button or self.secondary_button:
            layout.addSpacing(4)
            layout.addLayout(self._button_row)
        layout.addStretch(1)

    def set_text(self, title: str, description: str, primary_text: str | None = None,
                 secondary_text: str | None = None) -> None:
        self.title_label.setText(title)
        self.desc_label.setText(description)
        if self.primary_button is not None and primary_text is not None:
            self.primary_button.setText(primary_text)
            self.primary_button.setVisible(bool(primary_text))
        if self.secondary_button is not None and secondary_text is not None:
            self.secondary_button.setText(secondary_text)
            self.secondary_button.setVisible(bool(secondary_text))

    def refresh_theme(self) -> None:
        for child in self.findChildren(QWidget):
            if hasattr(child, "refresh_theme"):
                child.refresh_theme()
        self.update()


class FlowLayout(QLayout):
    """Left-to-right wrapping layout (used for filter chips)."""

    def __init__(self, parent=None, margin: int = 0, h_spacing: int = 8, v_spacing: int = 8):
        super().__init__(parent)
        if parent is not None:
            self.setContentsMargins(margin, margin, margin, margin)
        self._items: list[QLayoutItem] = []
        self._h_spacing = h_spacing
        self._v_spacing = v_spacing

    def addItem(self, item: QLayoutItem) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int):
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._do_layout(QRect(0, 0, width, 0), test_only=True)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        size += QSize(margins.left() + margins.right(), margins.top() + margins.bottom())
        return size

    def clear(self) -> None:
        while self._items:
            item = self._items.pop()
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

    def _do_layout(self, rect: QRect, test_only: bool) -> int:
        margins = self.contentsMargins()
        effective = rect.adjusted(margins.left(), margins.top(), -margins.right(), -margins.bottom())
        x = effective.x()
        y = effective.y()
        line_height = 0
        for item in self._items:
            widget = item.widget()
            if widget is not None and widget.isHidden():
                continue
            hint = item.sizeHint()
            next_x = x + hint.width() + self._h_spacing
            if next_x - self._h_spacing > effective.right() + 1 and line_height > 0:
                x = effective.x()
                y += line_height + self._v_spacing
                line_height = 0
                next_x = x + hint.width() + self._h_spacing
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x = next_x
            line_height = max(line_height, hint.height())
        return y + line_height - rect.y() + margins.bottom()


class Toast(QWidget):
    """Small transient message pill.  MainWindow owns placement."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setWindowFlags(Qt.WindowType.ToolTip) if False else None
        self._icon_name = "check_circle"
        self._kind = "info"
        self._text = ""
        self._effect = QGraphicsOpacityEffect(self)
        self._effect.setOpacity(0.0)
        self.setGraphicsEffect(self._effect)
        self._timer = None
        self.hide()

    def show_message(self, text: str, duration: int = 2400, kind: str = "info") -> None:
        from PySide6.QtCore import QTimer

        self._text = text
        self._kind = kind
        self._icon_name = {"success": "check_circle", "error": "warning", "info": "info",
                           "warning": "warning"}.get(kind, "info")
        font = QFont(self.font())
        font.setPixelSize(13)
        font.setWeight(QFont.Weight.Medium)
        self.setFont(font)
        fm = QFontMetrics(font)
        width = min(760, fm.horizontalAdvance(text) + 78)
        self.setFixedSize(max(180, width), 44)
        self._reposition()
        self.show()
        self.raise_()
        fade_widget(self, 1.0, 160, effect=self._effect)
        if self._timer is not None:
            self._timer.stop()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._dismiss)
        self._timer.start(max(800, duration))

    def _reposition(self) -> None:
        parent = self.parentWidget()
        if parent is not None:
            self.move(max(12, (parent.width() - self.width()) // 2),
                      max(12, parent.height() - self.height() - 30))

    def _dismiss(self) -> None:
        fade_widget(self, 0.0, 160, effect=self._effect, on_finished=self.hide)

    def refresh_theme(self) -> None:
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        tokens = active_theme()
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        paint_glass(painter, rect, rect.height() / 2, tokens=tokens, fill=tokens.popover,
                    border=tokens.popover_border, highlight=0.08, shadow=True, shadow_strength=1.4)
        color = tokens.danger if self._kind in ("error", "warning") else tokens.accent
        pix = make_pixmap(self._icon_name, color, 18)
        icon_rect = QRectF(16, (self.height() - 18) / 2, 18, 18)
        painter.drawPixmap(icon_rect, pix, QRectF(pix.rect()))
        painter.setPen(tokens.primary)
        painter.drawText(QRectF(44, 0, self.width() - 56, self.height()),
                         Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self._text)


class LoadingBar(QWidget):
    """Slim indeterminate/determinate progress strip used during scans."""

    def __init__(self, parent=None, *, height: int = 4, tokens_key: str | None = None):
        super().__init__(parent)
        self._tokens_key = tokens_key
        self._value: float | None = None
        self._phase = 0.0
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        from PySide6.QtCore import QTimer

        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    def _tick(self) -> None:
        self._phase = (self._phase + 0.018) % 1.0
        self.update()

    def showEvent(self, event):
        if self._value is None and motion_enabled():
            self._timer.start()
        super().showEvent(event)

    def hideEvent(self, event):
        self._timer.stop()
        super().hideEvent(event)

    def set_progress(self, fraction: float | None) -> None:
        self._value = None if fraction is None else max(0.0, min(1.0, fraction))
        if self._value is None:
            self._phase = 0.0
            if self.isVisible() and motion_enabled():
                self._timer.start()
        else:
            self._timer.stop()
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        tokens = theme_by_key(self._tokens_key) if self._tokens_key else active_theme()
        rect = QRectF(self.rect()).adjusted(0, 0, 0, 0)
        path = QPainterPath()
        y = rect.center().y()
        path.addRoundedRect(QRectF(rect.left(), y - 2, rect.width(), 4), 2, 2)
        painter.fillPath(path, tokens.track)
        if self._value is None:
            # Indeterminate marquee segment.
            if rect.width() > 20:
                seg = max(48.0, rect.width() * 0.26)
                x = -seg + (rect.width() + seg) * self._phase
                frect = QRectF(x, y - 2, seg, 4)
                painter.save()
                painter.setClipRect(rect)
                fpath = QPainterPath()
                fpath.addRoundedRect(frect, 2, 2)
                grad = QLinearGradient(frect.left(), 0, frect.right(), 0)
                grad.setColorAt(0.0, with_alpha(tokens.accent, 0.0))
                grad.setColorAt(0.5, tokens.accent)
                grad.setColorAt(1.0, with_alpha(tokens.accent, 0.0))
                painter.fillPath(fpath, grad)
                painter.restore()
            return
        if self._value > 0:
            fill = QRectF(rect.left(), y - 2, max(4.0, rect.width() * self._value), 4)
            fpath = QPainterPath()
            fpath.addRoundedRect(fill, 2, 2)
            painter.fillPath(fpath, tokens.accent)


class SearchField(QWidget):
    """Glass search box with a magnifier and inline clear button."""

    textChanged = Signal(str)
    returnPressed = Signal()

    def __init__(self, parent=None, *, placeholder: str = "搜索视频", height: int = 42,
                 min_width: int = 260, max_width: int = 500, tokens_key: str | None = None):
        super().__init__(parent)
        self._tokens_key = tokens_key
        self._height = height
        self.setFixedHeight(height)
        self.setMinimumWidth(min_width)
        self.setMaximumWidth(max_width)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.edit = QLineEdit(self)
        self.edit.setPlaceholderText(placeholder)
        self.edit.setClearButtonEnabled(True)
        self.edit.setAccessibleName(placeholder)
        self.edit.setStyleSheet("background: transparent; border: none; padding: 0px;")
        self.edit.textChanged.connect(self.textChanged.emit)
        self.edit.returnPressed.connect(self.returnPressed.emit)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 0, 10, 0)
        layout.setSpacing(8)
        self._icon = QLabel(self)
        self._icon.setFixedSize(18, 18)
        layout.addWidget(self._icon)
        layout.addWidget(self.edit, 1)
        self.set_focus_proxy(self.edit)
        self._focus = False
        self.edit.installEventFilter(self)
        self._refresh_icon()

    def set_focus_proxy(self, widget):
        self._proxy = widget

    def eventFilter(self, obj, event):
        if obj is self.edit:
            if event.type() == QEvent.Type.FocusIn:
                self._focus = True
                self.update()
            elif event.type() == QEvent.Type.FocusOut:
                self._focus = False
                self.update()
        return super().eventFilter(obj, event)

    def _refresh_icon(self) -> None:
        tokens = theme_by_key(self._tokens_key) if self._tokens_key else active_theme()
        self._icon.setPixmap(make_pixmap("search", tokens.secondary, 18))

    def text(self) -> str:
        return self.edit.text()

    def setText(self, text: str) -> None:
        self.edit.setText(text)

    def setPlaceholderText(self, text: str) -> None:
        self.edit.setPlaceholderText(text)

    def refresh_theme(self) -> None:
        self._refresh_icon()
        tokens = self.tokens()
        self.edit.setStyleSheet(
            f"QLineEdit {{ background: transparent; border: none; padding: 0px; color: {tokens.primary.name()};"
            f" selection-background-color: rgba({tokens.accent.red()}, {tokens.accent.green()}, {tokens.accent.blue()}, 0.45); }}"
            f" QLineEdit::placeholder {{ color: {tokens.tertiary.name()}; }}"
        )
        self.update()

    def tokens(self):
        return theme_by_key(self._tokens_key) if self._tokens_key else active_theme()

    def mousePressEvent(self, event):
        self.edit.setFocus()
        super().mousePressEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        tokens = self.tokens()
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = rect.height() / 2
        paint_glass(painter, rect, radius, tokens=tokens,
                    border=with_alpha(tokens.accent, 0.55) if self._focus else tokens.glass_border,
                    hover=0.0, highlight=0.18, shadow=True, shadow_strength=0.35)

class CoverView(QWidget):
    """Rounded cover image with placeholder fallback."""

    def __init__(self, parent=None, *, radius: float = 14, placeholder: str = "GlassPlayer"):
        super().__init__(parent)
        self._radius = radius
        self._pixmap: QPixmap | None = None
        self._placeholder = placeholder
        self._badge: str | None = None
        self.setMinimumSize(80, 45)

    def set_cover(self, pixmap: QPixmap | None, badge: str | None = None) -> None:
        self._pixmap = pixmap
        self._badge = badge
        self.update()

    def paintEvent(self, event):
        from .widgets import _cover_paint  # local import to avoid reordering
        _cover_paint(self, self._pixmap, self.rect(), self._radius, self._placeholder, self._badge)


def _cover_paint(widget: QWidget, pixmap: QPixmap | None, rect: QRect, radius: float,
                 placeholder: str = "GlassPlayer", badge: str | None = None,
                 *, tokens=None, dim: float = 0.0):
    """Paint a cover (or its gradient placeholder) clipped to a rounded rect."""
    tokens = tokens or active_theme()
    painter = QPainter(widget)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    target = QRectF(rect)
    path = QPainterPath()
    path.addRoundedRect(target, radius, radius)
    painter.setClipPath(path)
    if pixmap is not None and not pixmap.isNull():
        scaled = pixmap.scaled(target.size().toSize(), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                               Qt.TransformationMode.SmoothTransformation)
        sx = max(0, (scaled.width() - int(target.width())) // 2)
        sy = max(0, (scaled.height() - int(target.height())) // 2)
        painter.drawPixmap(target, scaled, QRectF(sx, sy, target.width(), target.height()))
    else:
        grad = QLinearGradient(target.topLeft(), target.bottomRight())
        c1 = blend(tokens.accent, QColor(30, 34, 48), 0.55 if not tokens.is_dark else 0.7)
        c2 = blend(tokens.secondary, QColor(12, 14, 20), 0.72 if not tokens.is_dark else 0.85)
        grad.setColorAt(0.0, c1)
        grad.setColorAt(1.0, c2)
        painter.fillPath(path, grad)
        # Decorative rings.
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255, 20))
        painter.drawEllipse(QPointF(target.left() + target.width() * 0.78, target.top() + target.height() * 0.20),
                            target.width() * 0.20, target.width() * 0.20)
        painter.setBrush(QColor(255, 255, 255, 14))
        painter.drawEllipse(QPointF(target.left() + target.width() * 0.22, target.top() + target.height() * 0.86),
                            target.width() * 0.26, target.width() * 0.26)
        icon_size = max(26, int(min(target.width(), target.height()) * 0.20))
        pix = make_pixmap("video", QColor(255, 255, 255, 190), icon_size)
        painter.drawPixmap(
            QRectF(target.center().x() - icon_size / 2, target.center().y() - icon_size / 2, icon_size, icon_size),
            pix, QRectF(pix.rect()),
        )
        if badge:
            font = painter.font()
            font.setPixelSize(max(11, int(min(target.width(), target.height()) * 0.075)))
            font.setWeight(QFont.Weight.DemiBold)
            painter.setFont(font)
            painter.setPen(QColor(255, 255, 255, 210))
            painter.drawText(target.adjusted(0, 0, 0, -max(10, int(target.height() * 0.10))),
                             Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom, badge)
    if dim > 0:
        painter.fillPath(path, QColor(0, 0, 0, int(255 * max(0.0, min(1.0, dim)))))
    painter.end()
