"""Global Qt style sheet for native controls, derived from the active theme."""

from __future__ import annotations

from .theme import active_theme


def _rgba(color, alpha: float | None = None) -> str:
    a = color.alphaF() if alpha is None else alpha
    return f"rgba({color.red()}, {color.green()}, {color.blue()}, {a:.3f})"


def build_qss() -> str:
    t = active_theme()
    primary = t.primary.name()
    secondary = t.secondary.name()
    tertiary = t.tertiary.name()
    accent = t.accent.name()
    accent_soft = _rgba(t.accent, 0.16)
    selection = _rgba(t.accent, 0.30)
    line = _rgba(t.divider, max(0.05, t.divider.alphaF() * 2.4))
    return f"""
    * {{
        outline: none;
    }}
    QWidget {{
        color: {primary};
        font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    }}
    QLabel {{
        color: {primary};
        background: transparent;
    }}
    QLabel[role="secondary"] {{ color: {secondary}; }}
    QLabel[role="tertiary"] {{ color: {tertiary}; }}
    QLabel[role="accent"] {{ color: {accent}; }}
    QLabel[role="on-accent"] {{ color: {_rgba(t.on_accent)}; }}
    QLabel[role="danger"] {{ color: {t.danger.name()}; }}
    QLineEdit, QPlainTextEdit, QTextEdit {{
        color: {primary};
        background: {_rgba(t.primary, 0.045)};
        border: 1px solid {line};
        border-radius: 10px;
        padding: 8px 11px;
        selection-background-color: {_rgba(t.accent, 0.55)};
        selection-color: {primary};
    }}
    QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus {{
        border: 1px solid {_rgba(t.accent, 0.85)};
        background: {_rgba(t.primary, 0.065)};
    }}
    QLineEdit[transparent="true"] {{
        background: transparent;
        border: none;
        padding: 0px;
        color: {primary};
    }}
    QLineEdit[transparent="true"]:focus {{ border: none; background: transparent; }}
    QLineEdit:disabled, QPlainTextEdit:disabled {{ color: {tertiary}; }}
    QSpinBox {{
        color: {primary};
        background: {_rgba(t.primary, 0.045)};
        border: 1px solid {line};
        border-radius: 9px;
        padding: 5px 26px 5px 10px;
        min-height: 24px;
        selection-background-color: {_rgba(t.accent, 0.55)};
        selection-color: {primary};
    }}
    QSpinBox:focus {{ border: 1px solid {_rgba(t.accent, 0.85)}; }}
    QSpinBox:disabled {{ color: {tertiary}; }}
    QSpinBox::up-button {{
        subcontrol-origin: border;
        subcontrol-position: top right;
        width: 20px;
        margin: 1px 1px 0 0;
        border: none;
        border-left: 1px solid {line};
        border-top-right-radius: 8px;
        background: transparent;
    }}
    QSpinBox::down-button {{
        subcontrol-origin: border;
        subcontrol-position: bottom right;
        width: 20px;
        margin: 0 1px 1px 0;
        border: none;
        border-left: 1px solid {line};
        border-bottom-right-radius: 8px;
        background: transparent;
    }}
    QSpinBox::up-button:hover, QSpinBox::down-button:hover {{ background: {accent_soft}; }}
    QSlider::groove:horizontal {{
        height: 4px;
        background: {_rgba(t.secondary, 0.22)};
        border-radius: 2px;
    }}
    QSlider::sub-page:horizontal {{
        background: {accent};
        border-radius: 2px;
    }}
    QSlider::handle:horizontal {{
        width: 14px;
        height: 14px;
        margin: -5px 0;
        border-radius: 7px;
        border: 2px solid {accent};
        background: {_rgba(t.on_accent)};
    }}
    QSlider::handle:horizontal:hover {{ background: {accent}; }}
    QSlider:disabled {{ color: {tertiary}; }}
    QScrollArea {{
        background: transparent;
        border: none;
    }}
    QScrollArea > QWidget > QWidget {{
        background: transparent;
    }}
    QAbstractScrollArea {{
        background: transparent;
        border: none;
    }}
    QScrollBar:vertical {{
        background: transparent;
        width: 9px;
        margin: 2px 1px 2px 1px;
    }}
    QScrollBar::handle:vertical {{
        background: {_rgba(t.secondary, 0.32)};
        min-height: 28px;
        border-radius: 4px;
    }}
    QScrollBar::handle:vertical:hover {{ background: {_rgba(t.secondary, 0.52)}; }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
    QScrollBar:horizontal {{ height: 0px; }}
    QToolTip {{
        color: {primary};
        background: {_rgba(t.popover, 0.98)};
        border: 1px solid {_rgba(t.glass_border, 0.75 if not t.is_dark else 0.25)};
        border-radius: 8px;
        padding: 6px 9px;
        font-size: 12px;
    }}
    QMenu {{
        color: {primary};
        background: {_rgba(t.popover, 0.98)};
        border: 1px solid {_rgba(t.glass_border, 0.85 if not t.is_dark else 0.25)};
        border-radius: 12px;
        padding: 6px;
    }}
    QMenu::item {{
        padding: 7px 24px 7px 12px;
        border-radius: 8px;
    }}
    QMenu::item:selected {{ background: {accent_soft}; color: {primary}; }}
    QMenu::separator {{ height: 1px; background: {line}; margin: 5px 8px; }}
    QMenu::indicator {{ width: 0px; height: 0px; }}
    QKbdSequenceEdit, QKeySequenceEdit {{
        color: {primary};
        background: {_rgba(t.primary, 0.045)};
        border: 1px solid {line};
        border-radius: 9px;
        padding: 5px 8px;
        min-width: 130px;
    }}
    QKeySequenceEdit:focus {{ border: 1px solid {_rgba(t.accent, 0.85)}; }}
    QDialog {{
        background: transparent;
    }}
    QMessageBox, QErrorMessage {{ background: {t.popover.name()}; color: {primary}; }}
    QFileDialog {{ background: {t.bg_start.name()}; color: {primary}; }}
    QFileDialog QTreeView, QFileDialog QListView {{
        background: {_rgba(t.primary, 0.04)};
        color: {primary};
        border: 1px solid {line};
        border-radius: 8px;
    }}
    QFileDialog QTreeView::item:selected, QFileDialog QListView::item:selected {{
        background: {_rgba(t.accent, 0.35)}; color: {primary};
    }}
    QPushButton {{
        color: {primary};
        background: {_rgba(t.primary, 0.06)};
        border: 1px solid {line};
        border-radius: 9px;
        padding: 6px 14px;
    }}
    QPushButton:hover {{ background: {_rgba(t.accent, 0.18)}; }}
    QPushButton:default {{ background: {_rgba(t.accent, 0.85)}; color: {_rgba(t.on_accent)}; }}
    QComboBox {{
        color: {primary};
        background: {_rgba(t.primary, 0.05)};
        border: 1px solid {line};
        border-radius: 9px;
        padding: 6px 10px;
    }}
    QComboBox QAbstractItemView {{
        color: {primary};
        background: {_rgba(t.popover, 0.99)};
        border: 1px solid {line};
        selection-background-color: {_rgba(t.accent, 0.30)};
        selection-color: {primary};
        outline: none;
    }}
    """
