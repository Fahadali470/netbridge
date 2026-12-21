"""Design tokens and QSS stylesheets for NetBridge desktop."""

from __future__ import annotations

DARK_TOKENS = {
    "primary": "#38BDF8",
    "primary_hover": "#0EA5E9",
    "secondary": "#BAE6FD",
    "bg": "#0B1120",
    "sidebar": "#0F172A",
    "surface": "#111827",
    "surface_alt": "#1E293B",
    "border": "#1F2937",
    "text": "#F8FAFC",
    "muted": "#94A3B8",
    "success": "#22C55E",
    "warning": "#F59E0B",
    "danger": "#EF4444",
}

LIGHT_TOKENS = {
    "primary": "#0284C7",
    "primary_hover": "#0369A1",
    "secondary": "#0EA5E9",
    "bg": "#F1F5F9",
    "sidebar": "#FFFFFF",
    "surface": "#FFFFFF",
    "surface_alt": "#E2E8F0",
    "border": "#CBD5E1",
    "text": "#0F172A",
    "muted": "#475569",
    "success": "#16A34A",
    "warning": "#D97706",
    "danger": "#DC2626",
}


def build_stylesheet(theme: str = "dark") -> str:
    t = LIGHT_TOKENS if theme == "light" else DARK_TOKENS
    return f"""
    QMainWindow, QDialog, QWidget#root {{
        background: {t['bg']};
        color: {t['text']};
        font-family: "Inter", "Segoe UI", "Noto Sans", sans-serif;
        font-size: 13px;
    }}
    QWidget#sidebar {{
        background: {t['sidebar']};
        border-right: 1px solid {t['border']};
    }}
    QLabel {{
        color: {t['text']};
    }}
    QLabel#brandTitle {{
        color: {t['primary']};
        font-size: 22px;
        font-weight: 700;
    }}
    QLabel#pageTitle {{
        font-size: 22px;
        font-weight: 700;
        color: {t['text']};
    }}
    QLabel#sectionTitle {{
        color: {t['primary']};
        font-size: 15px;
        font-weight: 700;
        padding-top: 10px;
        border-bottom: 1px solid {t['border']};
    }}
    QLabel#muted, QLabel#tagline {{
        color: {t['muted']};
        font-size: 12px;
    }}
    QLabel#metricValue {{
        font-size: 26px;
        font-weight: 700;
        color: {t['primary']};
    }}
    QLabel#sasCode {{
        font-size: 32px;
        font-weight: 800;
        letter-spacing: 6px;
        color: {t['primary']};
        background: {t['surface_alt']};
        border-radius: 10px;
        padding: 12px 20px;
    }}
    QFrame#card, QFrame#dropZone {{
        background: {t['surface']};
        border: 1px solid {t['border']};
        border-radius: 12px;
    }}
    QFrame#dropZone {{
        border: 2px dashed {t['primary']};
    }}
    QPushButton {{
        background: {t['surface_alt']};
        color: {t['text']};
        border: 1px solid {t['border']};
        border-radius: 8px;
        padding: 7px 14px;
        font-weight: 500;
    }}
    QPushButton:hover {{
        border-color: {t['primary']};
    }}
    QPushButton:focus, QLineEdit:focus, QComboBox:focus, QCheckBox:focus,
    QListWidget:focus, QTableWidget:focus {{
        border: 2px solid {t['primary']};
    }}
    QPushButton:disabled {{
        color: {t['muted']};
    }}
    QPushButton#primaryBtn {{
        background: {t['primary']};
        color: #0B1120;
        border: none;
        font-weight: 600;
    }}
    QPushButton#primaryBtn:hover {{
        background: {t['primary_hover']};
    }}
    QPushButton#dangerBtn {{
        background: transparent;
        color: {t['danger']};
        border: 1px solid {t['danger']};
    }}
    QPushButton#navBtn {{
        text-align: left;
        background: transparent;
        border: none;
        border-radius: 8px;
        padding: 10px 14px;
        color: {t['muted']};
        font-size: 13px;
        font-weight: 500;
    }}
    QPushButton#navBtn:hover {{
        background: {t['surface_alt']};
        color: {t['text']};
    }}
    QPushButton#navBtn[active="true"] {{
        background: {t['surface_alt']};
        color: {t['primary']};
        font-weight: 600;
    }}
    QLineEdit, QComboBox, QSpinBox {{
        background: {t['surface_alt']};
        color: {t['text']};
        border: 1px solid {t['border']};
        border-radius: 8px;
        padding: 6px 10px;
    }}
    QListWidget, QTableWidget {{
        background: {t['surface']};
        color: {t['text']};
        border: 1px solid {t['border']};
        border-radius: 10px;
        gridline-color: {t['border']};
    }}
    QHeaderView::section {{
        background: {t['surface_alt']};
        color: {t['muted']};
        border: none;
        padding: 6px 8px;
        font-weight: 600;
    }}
    QProgressBar {{
        background: {t['surface_alt']};
        border: none;
        border-radius: 5px;
        height: 10px;
        text-align: center;
        color: {t['text']};
    }}
    QProgressBar::chunk {{
        background: {t['primary']};
        border-radius: 5px;
    }}
    QCheckBox {{
        color: {t['text']};
        spacing: 8px;
    }}
    """
