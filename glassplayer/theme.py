"""Theme tokens and shared styling helpers.

Every custom painted widget reads its colours from this module, so swapping
the active theme never requires touching component code.  The values follow
the three palettes defined in the GlassPlayer product brief.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable

from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import (
    QColor,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QRadialGradient,
)


def rgba(r: int, g: int, b: int, a: float = 1.0) -> QColor:
    return QColor(r, g, b, max(0, min(255, int(round(a * 255)))))


def with_alpha(color: QColor, alpha: float) -> QColor:
    out = QColor(color)
    out.setAlphaF(max(0.0, min(1.0, alpha)))
    return out


def blend(a: QColor, b: QColor, t: float) -> QColor:
    t = max(0.0, min(1.0, t))
    return QColor(
        int(a.red() + (b.red() - a.red()) * t),
        int(a.green() + (b.green() - a.green()) * t),
        int(a.blue() + (b.blue() - a.blue()) * t),
        int(a.alpha() + (b.alpha() - a.alpha()) * t),
    )


@dataclass(frozen=True)
class ThemeTokens:
    key: str
    label: str
    is_dark: bool
    bg_start: QColor
    bg_end: QColor
    blobs: tuple[QColor, ...]
    glass: QColor
    glass_border: QColor
    primary: QColor
    secondary: QColor
    tertiary: QColor
    divider: QColor
    accent: QColor
    on_accent: QColor
    glow: QColor
    shadow: QColor
    track: QColor
    buffered: QColor
    highlight: float
    scrim_top: QColor
    scrim_bottom: QColor
    popover: QColor
    popover_border: QColor
    danger: QColor


THEMES: dict[str, ThemeTokens] = {
    "day": ThemeTokens(
        key="day",
        label="白天",
        is_dark=False,
        bg_start=QColor("#EEF3FA"),
        bg_end=QColor("#D8E2F2"),
        blobs=(
            rgba(120, 170, 255, 0.45),
            rgba(255, 186, 205, 0.32),
            rgba(188, 224, 255, 0.32),
        ),
        glass=rgba(255, 255, 255, 0.56),
        glass_border=rgba(255, 255, 255, 0.85),
        primary=QColor("#14161A"),
        secondary=QColor("#5B6472"),
        tertiary=QColor("#8A93A3"),
        divider=rgba(20, 22, 26, 0.08),
        accent=QColor("#0A84FF"),
        on_accent=QColor("#FFFFFF"),
        glow=rgba(10, 132, 255, 0.35),
        shadow=rgba(22, 44, 84, 0.18),
        track=rgba(20, 22, 26, 0.12),
        buffered=rgba(20, 22, 26, 0.24),
        highlight=0.22,
        scrim_top=rgba(16, 24, 42, 0.80),
        scrim_bottom=rgba(7, 11, 20, 0.92),
        popover=rgba(250, 252, 255, 0.96),
        popover_border=rgba(255, 255, 255, 0.95),
        danger=QColor("#FF453A"),
    ),
    "night": ThemeTokens(
        key="night",
        label="黑夜",
        is_dark=True,
        bg_start=QColor("#08090D"),
        bg_end=QColor("#15171E"),
        blobs=(
            rgba(70, 110, 255, 0.28),
            rgba(120, 80, 200, 0.20),
            rgba(28, 62, 128, 0.24),
        ),
        glass=rgba(30, 32, 40, 0.56),
        glass_border=rgba(255, 255, 255, 0.14),
        primary=QColor("#F2F3F5"),
        secondary=QColor("#9AA0AB"),
        tertiary=QColor("#6B7280"),
        divider=rgba(255, 255, 255, 0.10),
        accent=QColor("#5B8CFF"),
        on_accent=QColor("#0B0F18"),
        glow=rgba(91, 140, 255, 0.45),
        shadow=rgba(0, 0, 0, 0.55),
        track=rgba(255, 255, 255, 0.14),
        buffered=rgba(255, 255, 255, 0.28),
        highlight=0.22,
        scrim_top=rgba(5, 7, 12, 0.82),
        scrim_bottom=rgba(3, 4, 9, 0.94),
        popover=rgba(28, 30, 38, 0.97),
        popover_border=rgba(255, 255, 255, 0.16),
        danger=QColor("#FF6B61"),
    ),
    "forest": ThemeTokens(
        key="forest",
        label="森林",
        is_dark=True,
        bg_start=QColor("#0B1511"),
        bg_end=QColor("#16301F"),
        blobs=(
            rgba(60, 200, 130, 0.20),
            rgba(30, 90, 70, 0.35),
            rgba(90, 170, 84, 0.16),
        ),
        glass=rgba(24, 48, 36, 0.58),
        glass_border=rgba(160, 220, 180, 0.20),
        primary=QColor("#EAF6EE"),
        secondary=QColor("#9FBFAC"),
        tertiary=QColor("#74927F"),
        divider=rgba(200, 240, 215, 0.10),
        accent=QColor("#45D68A"),
        on_accent=QColor("#07120C"),
        glow=rgba(69, 214, 138, 0.40),
        shadow=rgba(0, 18, 10, 0.55),
        track=rgba(200, 240, 215, 0.14),
        buffered=rgba(200, 240, 215, 0.26),
        highlight=0.22,
        scrim_top=rgba(4, 14, 9, 0.84),
        scrim_bottom=rgba(2, 8, 5, 0.95),
        popover=rgba(18, 37, 28, 0.97),
        popover_border=rgba(160, 220, 180, 0.22),
        danger=QColor("#FF7A70"),
    ),
}

THEME_ORDER = ("day", "night", "forest")

_active_key = "day"
_glass_level = "standard"
_motion_enabled = True
_performance_mode = False

GLASS_LEVELS: dict[str, tuple[str, float]] = {
    "soft": ("清透", 0.93),
    "standard": ("标准", 1.0),
    "deep": ("浓郁", 1.07),
}


def active_theme() -> ThemeTokens:
    return THEMES[_active_key]


def active_theme_key() -> str:
    return _active_key


def set_active_theme(key: str) -> ThemeTokens:
    global _active_key
    if key not in THEMES:
        key = "day"
    _active_key = key
    return THEMES[key]


def theme_by_key(key: str) -> ThemeTokens:
    return THEMES.get(key, THEMES["day"])


def set_glass_level(level: str) -> None:
    global _glass_level
    if level in GLASS_LEVELS:
        _glass_level = level


def glass_level() -> str:
    return _glass_level


def glass_factor() -> float:
    return GLASS_LEVELS.get(_glass_level, ("标准", 1.0))[1]


def set_motion_enabled(enabled: bool) -> None:
    global _motion_enabled
    _motion_enabled = bool(enabled)


def motion_enabled() -> bool:
    return _motion_enabled


def set_performance_mode(enabled: bool) -> None:
    global _performance_mode
    _performance_mode = bool(enabled)


def performance_mode() -> bool:
    return _performance_mode


def glass_fill(tokens: ThemeTokens | None = None, factor: float | None = None) -> QColor:
    """Panel tint, adjusted by the user's glass-strength setting.

    The product brief keeps the tint opacity in the 0.52 - 0.58 band.  The
    three strength levels map to that band rather than to arbitrary opacities.
    """
    tokens = tokens or active_theme()
    factor = glass_factor() if factor is None else factor
    color = QColor(tokens.glass)
    color.setAlphaF(max(0.0, min(1.0, tokens.glass.alphaF() * factor)))
    return color


def paint_glass(
    painter: QPainter,
    rect: QRectF,
    radius: float = 18.0,
    *,
    tokens: ThemeTokens | None = None,
    fill: QColor | None = None,
    border: QColor | None = None,
    highlight: float | None = None,
    hover: float = 0.0,
    opacity: float = 1.0,
    shadow: bool = False,
    shadow_strength: float = 1.0,
    shadow_offset: float = 12.0,
) -> QPainterPath:
    """Paint the four-layer glass material described in the PRD.

    backdrop blur is represented by the soft aurora background behind the
    panel; the remaining layers (tint, top highlight, inner stroke) are drawn
    here.  A soft multi-pass drop shadow is included when requested.
    """
    tokens = tokens or active_theme()
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing, True)
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)

    if opacity < 0.999:
        painter.setOpacity(opacity)

    if performance_mode():
        # Degraded material: 8% solid tint and a hairline stroke, no glow.
        painter.fillPath(path, with_alpha(tokens.primary, 0.08))
        painter.setPen(with_alpha(tokens.primary, 0.22))
        painter.setBrush(Qt_NoBrush)
        painter.drawPath(path)
        painter.restore()
        return path

    if shadow:
        # Soft, layered ambient shadow.  Painted before the panel body.
        base_alpha = max(0.05, tokens.shadow.alphaF() * 0.55 * shadow_strength)
        for i in range(8, 0, -1):
            grow = i * 1.9
            sp = QPainterPath()
            sp.addRoundedRect(rect.adjusted(-grow, -grow + shadow_offset * 0.35,
                                            grow, grow + shadow_offset * 0.55),
                              radius + grow, radius + grow)
            painter.fillPath(sp, with_alpha(tokens.shadow, base_alpha * (0.12 + 0.055 * (9 - i)) / 1.0))

    body = fill if fill is not None else glass_fill(tokens)
    body = QColor(body)
    if hover > 0:
        # Hover lifts the glass's inner highlight and slightly warms the tint.
        body = blend(body, QColor(255, 255, 255, body.alpha()), 0.035 * hover)
    painter.fillPath(path, body)

    # Clip the highlight and inner light to the panel shape.
    painter.save()
    painter.setClipPath(path)

    # Top highlight: 45% of the panel, white at 22% (30% on hover) to clear.
    hi = tokens.highlight if highlight is None else highlight
    hi = hi + (0.08 * hover)
    if hi > 0:
        grad = QLinearGradient(rect.left(), rect.top(), rect.left(), rect.top() + rect.height() * 0.45)
        grad.setColorAt(0.0, QColor(255, 255, 255, min(255, int(hi * 255))))
        grad.setColorAt(0.55, QColor(255, 255, 255, min(255, int(hi * 0.45 * 255))))
        grad.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.fillRect(QRectF(rect.left(), rect.top(), rect.width(), rect.height() * 0.45), grad)

    # A faint radial glint in the top-left corner gives the pane a glassy lean.
    glint = QRadialGradient(QPointF(rect.left() + rect.width() * 0.16, rect.top() + rect.height() * 0.06),
                            max(rect.width(), rect.height()) * 0.42)
    glint.setColorAt(0.0, QColor(255, 255, 255, int((0.12 + 0.05 * hover) * 255)))
    glint.setColorAt(1.0, QColor(255, 255, 255, 0))
    painter.fillRect(rect, glint)

    # Upper-left inner rim.
    rim = QLinearGradient(rect.left(), rect.top(), rect.left() + rect.width() * 0.55, rect.top() + rect.height() * 0.5)
    rim.setColorAt(0.0, QColor(255, 255, 255, int((0.24 + 0.08 * hover) * 255)))
    rim.setColorAt(1.0, QColor(255, 255, 255, 0))
    pen = painter.pen()
    pen.setWidthF(1.0)
    pen.setBrush(rim)
    painter.setPen(pen)
    painter.setBrush(Qt_NoBrush)
    painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius - 0.5, radius - 0.5)
    painter.restore()

    # Outer hairline: brighter on the top-left, dimmer on the bottom-right.
    border_color = border if border is not None else tokens.glass_border
    if border_color is not None:
        bpen = QLinearGradient(rect.left(), rect.top(), rect.right(), rect.bottom())
        bpen.setColorAt(0.0, QColor(border_color))
        bpen.setColorAt(1.0, with_alpha(border_color, max(0.06, border_color.alphaF() * 0.35)))
        pen = painter.pen()
        pen.setWidthF(1.0)
        pen.setBrush(bpen)
        painter.setPen(pen)
        painter.setBrush(Qt_NoBrush)
        painter.drawPath(path)

    painter.restore()
    return path


def paint_aurora(
    painter: QPainter,
    rect: QRectF,
    *,
    radius: float = 18.0,
    phase: float = 0.0,
    tokens: ThemeTokens | None = None,
    scrim: bool = False,
) -> None:
    """Low-frequency gradient plus slowly drifting light blobs."""
    tokens = tokens or active_theme()
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing, True)
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    painter.setClipPath(path)

    if scrim:
        grad = QLinearGradient(rect.left(), rect.top(), rect.left(), rect.bottom())
        grad.setColorAt(0.0, tokens.scrim_top)
        grad.setColorAt(1.0, tokens.scrim_bottom)
        painter.fillRect(rect, grad)
    else:
        grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
        grad.setColorAt(0.0, tokens.bg_start)
        grad.setColorAt(1.0, tokens.bg_end)
        painter.fillRect(rect, grad)

        w, h = rect.width(), rect.height()
        # Three soft blobs with gentle, out-of-phase drift.
        specs = (
            (0.16, 0.22, 0.46, 0.035, 0.030, 0.70, 0.0),
            (0.86, 0.16, 0.40, 0.030, 0.040, 0.62, 1.3),
            (0.58, 0.92, 0.47, 0.045, 0.030, 0.54, 2.4),
        )
        colors: Iterable[QColor] = tokens.blobs
        for color, (cx, cy, rf, dx, dy, speed, off) in zip(colors, specs):
            x = rect.left() + w * (cx + dx * math.sin(phase * speed + off))
            y = rect.top() + h * (cy + dy * math.cos(phase * speed * 0.8 + off))
            radius = max(w, h) * rf
            blob = QRadialGradient(QPointF(x, y), radius)
            blob.setColorAt(0.0, color)
            blob.setColorAt(0.46, with_alpha(color, color.alphaF() * 0.55))
            blob.setColorAt(1.0, with_alpha(color, 0.0))
            painter.fillRect(rect, blob)

        # A gentle translucent wash at the top ties the blobs to the glass.
        wash = QLinearGradient(rect.left(), rect.top(), rect.left(), rect.top() + h * 0.45)
        wash.setColorAt(0.0, QColor(255, 255, 255, 34 if not tokens.is_dark else 14))
        wash.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.fillRect(rect, wash)
    painter.restore()


def paint_soft_shadow(painter: QPainter, rect: QRectF, radius: float, color: QColor,
                      spread: float = 1.0) -> None:
    """Small reusable ambient shadow for buttons and mini panels."""
    painter.save()
    for i in range(5, 0, -1):
        grow = i * 1.4 * spread
        sp = QPainterPath()
        sp.addRoundedRect(rect.adjusted(-grow, -grow + 2.0, grow, grow + 2.0),
                          radius + grow, radius + grow)
        painter.fillPath(sp, with_alpha(color, color.alphaF() * (0.08 + 0.035 * (6 - i))))
    painter.restore()


# Imported late to avoid a circular import at module import time.
from PySide6.QtCore import Qt  # noqa: E402

Qt_NoBrush = Qt.NoBrush

