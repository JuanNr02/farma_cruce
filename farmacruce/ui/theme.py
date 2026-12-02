"""Tema corporativo sobrio: superficies neutras + acento teal clínico único."""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import QApplication

FUENTES_UI = ["Inter", "Segoe UI", "SF Pro Text", ".AppleSystemUIFont", "Helvetica Neue", "Arial"]
FUENTES_MONO = ["JetBrains Mono", "Cascadia Mono", "Consolas", "SF Mono", "Menlo", "Courier New"]


@dataclass(frozen=True)
class Paleta:
    nombre: str
    bg: str
    panel: str
    border: str
    text: str
    muted: str
    accent: str
    accent_hover: str
    accent_soft: str
    accent_soft_text: str
    pos: str
    neg: str
    header_bg: str
    grid: str
    alt: str
    accent_pressed: str
    win_bg: str      # verde esmeralda: celda ganadora de cada métrica
    win_text: str
    warn: str        # ámbar: stock parcial
    warn_bg: str
    neg_bg: str      # rojo suave: sin stock / comprar


CLARO = Paleta(
    nombre="claro", bg="#F8FAFC", panel="#FFFFFF", border="#E2E8F0", text="#0F172A",
    muted="#64748B", accent="#0D9488", accent_hover="#0F766E", accent_soft="#CCFBF1",
    accent_soft_text="#134E4A", pos="#15803D", neg="#B91C1C", header_bg="#F1F5F9",
    grid="#EEF2F6", alt="#FBFCFD", accent_pressed="#115E59", win_bg="#D1FAE5", win_text="#065F46",
    warn="#92400E", warn_bg="#FEF3C7", neg_bg="#FEE2E2",
)
# En oscuro el verde/rojo del semáforo se aclaran para mantener contraste AA.
OSCURO = Paleta(
    nombre="oscuro", bg="#0F172A", panel="#1E293B", border="#334155", text="#F1F5F9",
    muted="#94A3B8", accent="#0D9488", accent_hover="#14B8A6", accent_soft="#134E4A",
    accent_soft_text="#CCFBF1", pos="#4ADE80", neg="#F87171", header_bg="#172033",
    grid="#273449", alt="#1B2537", accent_pressed="#0F766E", win_bg="#065F46", win_text="#D1FAE5",
    warn="#FCD34D", warn_bg="#451A03", neg_bg="#450A0A",
)

_actual: Paleta = CLARO


def actual() -> Paleta:
    return _actual


def color(nombre: str) -> QColor:
    return QColor(getattr(_actual, nombre))


def fuente_ui(puntos: float = 10.0, negrita: bool = False) -> QFont:
    f = QFont()
    f.setFamilies(FUENTES_UI)
    f.setPointSizeF(puntos)
    f.setBold(negrita)
    return f


def fuente_mono(puntos: float = 9.5, negrita: bool = False) -> QFont:
    f = QFont()
    f.setFamilies(FUENTES_MONO)
    f.setStyleHint(QFont.StyleHint.Monospace)
    f.setPointSizeF(puntos)
    f.setBold(negrita)
    return f


def _qss(p: Paleta) -> str:
    mono = ", ".join(f'"{f}"' for f in FUENTES_MONO)
    return f"""
    QWidget {{ background: {p.bg}; color: {p.text}; }}
    QLabel {{ background: transparent; }}
    QLabel[muted="true"] {{ color: {p.muted}; }}
    QLabel#Brand {{ font-size: 15px; font-weight: 600; letter-spacing: 0.2px; }}
    QLabel#SectionTitle {{ font-size: 13px; font-weight: 600; }}
    QLabel#Badge {{ color: {p.muted}; border: 1px solid {p.border}; border-radius: 4px; padding: 2px 6px;
                    font-family: {mono}; font-size: 11px; }}
    QLabel[kpiValue="true"] {{ font-family: {mono}; font-size: 17px; font-weight: 600; }}
    QLabel[kpiLabel="true"] {{ color: {p.muted}; font-size: 11px; text-transform: uppercase; }}
    QLabel#Banner {{ background: {p.header_bg}; border: 1px solid {p.border}; border-radius: 5px;
                     padding: 6px 10px; color: {p.muted}; }}

    QFrame#TopBar {{ background: {p.panel}; border-bottom: 1px solid {p.border}; }}
    QWidget#TopBarGroup {{ background: transparent; }}
    QFrame[card="true"] {{ background: {p.panel}; border: 1px solid {p.border}; border-radius: 6px; }}
    QFrame[card="true"] QLabel {{ background: transparent; }}
    QFrame#Separator {{ background: {p.border}; max-width: 1px; min-width: 1px; }}

    /* Botones: sin anillo de foco nativo (se desbordaba fuera del borde real en
       Windows/macOS). Todos los estados cambian solo color de fondo/borde/texto,
       nunca el tamaño del borde, padding ni margin -> sin saltos ni artefactos. */
    QPushButton {{ background: {p.panel}; border: 1px solid {p.border}; border-radius: 5px;
                   padding: 5px 12px; margin: 0px; color: {p.text}; outline: none; }}
    QPushButton:focus {{ outline: none; }}
    QPushButton:hover {{ border-color: {p.accent}; }}
    QPushButton:pressed {{ background: {p.header_bg}; border-color: {p.accent}; }}
    QPushButton:disabled {{ color: {p.muted}; border-color: {p.border}; }}
    QPushButton[variant="primary"] {{ background: {p.accent}; border-color: {p.accent}; color: #FFFFFF;
                                      font-weight: 600; }}
    QPushButton[variant="primary"]:hover {{ background: {p.accent_hover}; border-color: {p.accent_hover}; }}
    QPushButton[variant="primary"]:pressed {{ background: {p.accent_pressed}; border-color: {p.accent_pressed}; }}
    QPushButton[variant="primary"]:disabled {{ background: {p.border}; border-color: {p.border}; color: {p.muted}; }}
    QPushButton[variant="ghost"] {{ border-color: transparent; background: transparent; color: {p.muted}; }}
    QPushButton[variant="ghost"]:hover {{ color: {p.text}; border-color: {p.border}; }}
    QPushButton[variant="ghost"]:pressed {{ color: {p.text}; background: {p.header_bg}; border-color: {p.border}; }}
    QPushButton[variant="pill"] {{ border-radius: 12px; padding: 3px 12px; color: {p.muted}; }}
    QPushButton[variant="pill"]:hover {{ color: {p.text}; }}
    QPushButton[variant="pill"]:pressed {{ background: {p.header_bg}; }}
    QPushButton[variant="segment"] {{ border-radius: 0px; padding: 5px 12px; color: {p.muted}; }}
    QPushButton[variant="segment"]:hover {{ color: {p.text}; }}
    QPushButton[variant="segment"]:pressed {{ background: {p.header_bg}; }}
    QPushButton[variant="pill"]:checked, QPushButton[variant="segment"]:checked,
    QPushButton[variant="pill"]:checked:hover, QPushButton[variant="segment"]:checked:hover {{
        background: {p.accent_soft}; color: {p.accent_soft_text}; border-color: {p.accent}; }}
    QPushButton[segPos="left"] {{ border-top-left-radius: 5px; border-bottom-left-radius: 5px; }}
    QPushButton[segPos="mid"] {{ border-left: none; }}
    QPushButton[segPos="right"] {{ border-top-right-radius: 5px; border-bottom-right-radius: 5px; border-left: none; }}
    QTabBar:focus, QTabBar::tab:focus {{ outline: none; }}

    QLineEdit, QComboBox, QDateEdit, QSpinBox, QDoubleSpinBox {{
        background: {p.panel}; border: 1px solid {p.border}; border-radius: 5px; padding: 4px 8px;
        selection-background-color: {p.accent_soft}; selection-color: {p.accent_soft_text}; }}
    QLineEdit:focus, QComboBox:focus, QDateEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
        border-color: {p.accent}; }}
    QLineEdit:disabled, QDoubleSpinBox:disabled {{ color: {p.muted}; background: {p.header_bg}; }}
    QCheckBox {{ background: transparent; spacing: 6px; }}
    QCheckBox:focus {{ outline: none; }}
    QCalendarWidget QWidget {{ alternate-background-color: {p.header_bg}; }}
    QComboBox::drop-down {{ border: none; width: 18px; }}
    QComboBox QAbstractItemView {{ background: {p.panel}; border: 1px solid {p.border};
                                   selection-background-color: {p.accent_soft};
                                   selection-color: {p.accent_soft_text}; outline: 0; }}

    QTabWidget::pane {{ border: none; }}
    QTabBar {{ background: transparent; }}
    QTabBar::tab {{ background: transparent; border: none; border-bottom: 2px solid transparent;
                    padding: 8px 14px; color: {p.muted}; }}
    QTabBar::tab:selected {{ color: {p.text}; border-bottom: 2px solid {p.accent}; font-weight: 600; }}
    QTabBar::tab:hover {{ color: {p.text}; }}
    QTabBar::close-button {{ subcontrol-position: right; }}

    QTableView {{ background: {p.panel}; alternate-background-color: {p.alt}; gridline-color: {p.grid};
                  border: 1px solid {p.border}; border-radius: 4px; outline: 0;
                  selection-background-color: {p.accent_soft}; selection-color: {p.accent_soft_text}; }}
    QTableView QLineEdit {{ border: 1px solid {p.accent}; border-radius: 0px; padding: 0 4px; }}
    QHeaderView::section {{ background: {p.header_bg}; color: {p.muted}; border: none;
                            border-right: 1px solid {p.border}; border-bottom: 1px solid {p.border};
                            padding: 5px 6px; font-weight: 600; font-size: 11px; }}
    QTableCornerButton::section {{ background: {p.header_bg}; border: none;
                                   border-bottom: 1px solid {p.border}; border-right: 1px solid {p.border}; }}

    QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
    QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
    QScrollBar::handle {{ background: {p.border}; border-radius: 4px; min-height: 24px; min-width: 24px; }}
    QScrollBar::handle:hover {{ background: {p.muted}; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

    QStatusBar {{ background: {p.panel}; border-top: 1px solid {p.border}; color: {p.muted}; }}
    QStatusBar QLabel {{ color: {p.muted}; }}
    QProgressBar {{ background: {p.header_bg}; border: 1px solid {p.border}; border-radius: 3px;
                    height: 8px; text-align: center; font-size: 10px; }}
    QProgressBar::chunk {{ background: {p.accent}; border-radius: 2px; }}
    QToolTip {{ background: {p.panel}; color: {p.text}; border: 1px solid {p.border}; padding: 6px; }}
    QMenu {{ background: {p.panel}; border: 1px solid {p.border}; padding: 4px; }}
    QMenu::item {{ padding: 5px 18px; border-radius: 3px; }}
    QMenu::item:selected {{ background: {p.accent_soft}; color: {p.accent_soft_text}; }}
    QMenu::separator {{ height: 1px; background: {p.border}; margin: 4px 6px; }}
    QMessageBox {{ background: {p.panel}; }}
    """


def aplicar(app: QApplication, paleta: Paleta) -> None:
    global _actual
    _actual = paleta
    app.setFont(fuente_ui(10))
    app.setStyleSheet(_qss(paleta))
