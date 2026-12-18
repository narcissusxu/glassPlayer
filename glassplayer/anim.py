"""Animation helpers that honour the system reduce-motion preference."""

from __future__ import annotations

from PySide6.QtCore import QAbstractAnimation, QEasingCurve, QObject, QPropertyAnimation

from .theme import motion_enabled


def animate_property(
    target: QObject,
    prop: bytes | str,
    end_value,
    duration: int = 160,
    easing: QEasingCurve.Type = QEasingCurve.Type.OutCubic,
    start_value=None,
    on_finished=None,
) -> QPropertyAnimation | None:
    """Animate ``prop`` on ``target``; jump immediately when motion is off.

    Only one animation per property is kept alive per target so rapid hover
    changes do not queue up or fight each other.
    """
    name = prop.decode() if isinstance(prop, (bytes, bytearray)) else str(prop)
    if not motion_enabled():
        try:
            target.setProperty(name, end_value)
        except Exception:
            pass
        if hasattr(target, "update"):
            target.update()
        if on_finished is not None:
            on_finished()
        return None
    store = getattr(target, "_prop_anims", None)
    if store is None:
        store = {}
        setattr(target, "_prop_anims", store)
    previous = store.get(name)
    if previous is not None:
        try:
            previous.stop()
        except RuntimeError:
            pass
    anim = QPropertyAnimation(target, name.encode("utf-8"), target)
    anim.setDuration(max(1, int(duration)))
    anim.setStartValue(target.property(name) if start_value is None else start_value)
    anim.setEndValue(end_value)
    anim.setEasingCurve(easing)
    if on_finished is not None:
        anim.finished.connect(on_finished)
    anim.start(QAbstractAnimation.DeletionPolicy.KeepWhenStopped)
    store[name] = anim
    return anim


def fade_widget(widget, target: float, duration: int = 160, effect=None, on_finished=None):
    """Animate a QGraphicsOpacityEffect attached to ``widget``."""
    from PySide6.QtWidgets import QGraphicsOpacityEffect

    if effect is None:
        effect = widget.graphicsEffect()
        if not isinstance(effect, QGraphicsOpacityEffect):
            effect = QGraphicsOpacityEffect(widget)
            widget.setGraphicsEffect(effect)
    if not motion_enabled():
        effect.setOpacity(target)
        if on_finished is not None:
            on_finished()
        return effect

    anim = QPropertyAnimation(effect, b"opacity", widget)
    anim.setDuration(max(1, duration))
    anim.setStartValue(effect.opacity())
    anim.setEndValue(target)
    anim.setEasingCurve(QEasingCurve.Type.OutCubic)
    if on_finished is not None:
        anim.finished.connect(on_finished)
    anim.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)
    return effect


def pop_in(widget, duration: int = 260) -> None:
    """Gentle opacity fade-in for page/grid content."""
    fade_widget(widget, 1.0, duration)

