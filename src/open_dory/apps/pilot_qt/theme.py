"""Quiet dark neutral theme with restrained cyan/blue accents for OpenDory Pilot."""

from __future__ import annotations

BG_CANVAS = "#0B0F14"
BG_SURFACE = "#121820"
BG_ELEVATED = "#18202B"
BG_HOVER = "#1F2A38"
BORDER = "#263241"
BORDER_STRONG = "#364659"

TEXT_PRIMARY = "#E8EEF4"
TEXT_SECONDARY = "#98A6B5"
TEXT_MUTED = "#6E7E8F"

ACCENT_CYAN = "#22B8CF"
ACCENT_BLUE = "#3B82F6"
ACCENT_CYAN_SOFT = "rgba(34, 184, 207, 0.16)"

STATUS_READY = "#2EC4B6"
STATUS_ARMED = "#F59E0B"
STATUS_DANGER = "#EF4444"
STATUS_DANGER_DARK = "#991B1B"
STATUS_INFO = "#38BDF8"
STATUS_MUTED = "#64748B"

STYLESHEET = f"""
QWidget {{
    background-color: {BG_CANVAS};
    color: {TEXT_PRIMARY};
    font-family: "Segoe UI", "Inter", "SF Pro Text", "Noto Sans", sans-serif;
    font-size: 13px;
}}

QMainWindow {{
    background-color: {BG_CANVAS};
}}

QFrame#HeaderBar, QFrame#ControlDock, QFrame#FooterBar, QFrame#DiagnosticsDrawer {{
    background-color: {BG_SURFACE};
    border-color: {BORDER};
}}

QFrame#HeaderBar {{
    border-bottom: 1px solid {BORDER};
}}

QFrame#ControlDock {{
    border-top: 1px solid {BORDER};
    border-bottom: 1px solid {BORDER};
}}

QFrame#FooterBar {{
    border-top: 1px solid {BORDER};
}}

QFrame#DiagnosticsDrawer {{
    background-color: #0E141B;
    border-top: 1px solid {BORDER};
}}

QFrame#TelemetryOverlay {{
    background-color: rgba(11, 15, 20, 205);
    border: 1px solid rgba(54, 70, 89, 190);
    border-radius: 8px;
}}

QFrame#FullscreenPill {{
    background-color: rgba(11, 15, 20, 215);
    border: 1px solid rgba(54, 70, 89, 210);
    border-radius: 14px;
}}

QFrame#PreparationBanner {{
    background-color: rgba(11, 15, 20, 222);
    border: 1px solid rgba(34, 184, 207, 150);
    border-radius: 10px;
}}

QFrame#SafetyWarningBox {{
    background-color: rgba(245, 158, 11, 0.14);
    border: 1px solid rgba(245, 158, 11, 0.78);
    border-radius: 7px;
}}

QLabel#SafetyWarningTitle {{
    color: #FDE68A;
    font-size: 12px;
    font-weight: 700;
}}

QLabel#SafetyWarningBody {{
    color: #FEF3C7;
    font-size: 12px;
    font-weight: 500;
}}

QFrame#RecBadge {{
    background-color: rgba(153, 27, 27, 232);
    border: 1px solid {STATUS_DANGER};
    border-radius: 11px;
}}

QPushButton#RecordButton {{
    background-color: rgba(18, 24, 32, 220);
    border: 1px solid {BORDER_STRONG};
    border-radius: 6px;
    color: {TEXT_PRIMARY};
    padding: 6px 10px;
    font-weight: 600;
}}

QPushButton#RecordButton:hover:!disabled {{
    background-color: {BG_HOVER};
    border-color: rgba(239, 68, 68, 0.7);
}}

QPushButton#RecordButton:checked {{
    background-color: {STATUS_DANGER_DARK};
    border-color: {STATUS_DANGER};
    color: #FFFFFF;
}}

QPushButton#RecordButton:disabled {{
    background-color: #11161C;
    border-color: #1E2732;
    color: #526070;
}}

QPushButton#CaptureButton {{
    background-color: rgba(18, 24, 32, 220);
    border: 1px solid {BORDER_STRONG};
    border-radius: 6px;
    color: {TEXT_PRIMARY};
    padding: 6px 10px;
    font-weight: 500;
}}

QPushButton#CaptureButton:hover:!disabled {{
    background-color: {BG_HOVER};
    border-color: {ACCENT_CYAN};
}}

QPushButton#CaptureButton:disabled {{
    background-color: #11161C;
    border-color: #1E2732;
    color: #526070;
}}

QFrame#StateCard {{
    background-color: rgba(18, 24, 32, 232);
    border: 1px solid {BORDER_STRONG};
    border-radius: 12px;
}}

QFrame#SegmentedControl {{
    background-color: {BG_CANVAS};
    border: 1px solid {BORDER_STRONG};
    border-radius: 7px;
}}

QLabel {{
    background-color: transparent;
}}

QLabel#AppTitle {{
    font-size: 15px;
    font-weight: 600;
    color: {TEXT_PRIMARY};
    letter-spacing: 0.2px;
}}

QLabel#MutedLabel {{
    color: {TEXT_SECONDARY};
    font-size: 12px;
}}

QLabel#SmallLabel {{
    color: {TEXT_MUTED};
    font-size: 11px;
}}

QLabel#OverlayTitle {{
    color: {ACCENT_CYAN};
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 0.6px;
}}

QLabel#OverlayValue {{
    color: {TEXT_PRIMARY};
    font-family: "Cascadia Mono", "Consolas", "SF Mono", "DejaVu Sans Mono", monospace;
    font-size: 12px;
}}

QLabel#StaleBanner {{
    background-color: rgba(153, 27, 27, 230);
    border: 1px solid {STATUS_DANGER};
    border-radius: 6px;
    color: #FFFFFF;
    font-weight: 600;
    font-size: 12px;
    padding: 5px 12px;
}}

QLabel#ModeBadge {{
    background-color: {BG_ELEVATED};
    border: 1px solid {BORDER_STRONG};
    border-radius: 5px;
    color: {TEXT_SECONDARY};
    font-size: 11px;
    font-weight: 600;
    padding: 3px 8px;
}}

QLabel#ModeBadge[mode="simulation"] {{
    background-color: rgba(56, 189, 248, 0.14);
    border-color: rgba(56, 189, 248, 0.55);
    color: #7DD3FC;
}}

QLabel#ModeBadge[mode="hardware"] {{
    background-color: rgba(34, 184, 207, 0.16);
    border-color: rgba(34, 184, 207, 0.65);
    color: #67E8F9;
}}

QLabel#ModeBadge[mode="observation"] {{
    background-color: rgba(148, 163, 184, 0.14);
    border-color: rgba(148, 163, 184, 0.45);
    color: #CBD5E1;
}}

QLabel#ModeBadge[mode="recovery"] {{
    background-color: rgba(245, 158, 11, 0.14);
    border-color: rgba(245, 158, 11, 0.55);
    color: #FCD34D;
}}

QLabel#StatusPill {{
    background-color: {BG_ELEVATED};
    border: 1px solid {BORDER_STRONG};
    border-radius: 12px;
    color: {TEXT_PRIMARY};
    font-size: 12px;
    font-weight: 600;
    padding: 4px 11px;
}}

QLabel#StatusPill[tone="ready"] {{
    background-color: rgba(46, 196, 182, 0.15);
    border-color: rgba(46, 196, 182, 0.65);
    color: #5EEAD4;
}}

QLabel#StatusPill[tone="armed"] {{
    background-color: rgba(245, 158, 11, 0.22);
    border-color: {STATUS_ARMED};
    color: #FDE68A;
}}

QLabel#StatusPill[tone="danger"] {{
    background-color: rgba(239, 68, 68, 0.20);
    border-color: {STATUS_DANGER};
    color: #FCA5A5;
}}

QLabel#StatusPill[tone="info"] {{
    background-color: rgba(56, 189, 248, 0.15);
    border-color: rgba(56, 189, 248, 0.55);
    color: #7DD3FC;
}}

QPushButton {{
    background-color: {BG_ELEVATED};
    border: 1px solid {BORDER_STRONG};
    border-radius: 6px;
    color: {TEXT_PRIMARY};
    padding: 6px 12px;
    font-weight: 500;
}}

QPushButton:hover {{
    background-color: {BG_HOVER};
    border-color: #465A73;
}}

QPushButton:pressed {{
    background-color: #243140;
}}

QPushButton:disabled {{
    background-color: #11161C;
    border-color: #1E2732;
    color: #526070;
}}

QPushButton:focus {{
    border-color: {ACCENT_CYAN};
}}

QPushButton#PrimaryButton {{
    background-color: #0E7490;
    border: 1px solid {ACCENT_CYAN};
    color: #FFFFFF;
    font-weight: 600;
    padding: 8px 18px;
}}

QPushButton#PrimaryButton:hover {{
    background-color: #0891B2;
}}

QPushButton#SecondaryCta {{
    background-color: {BG_ELEVATED};
    border: 1px solid #3B82F6;
    color: #BFDBFE;
    font-weight: 600;
    padding: 8px 18px;
}}

QPushButton#SecondaryCta:hover {{
    background-color: rgba(59, 130, 246, 0.18);
}}

QPushButton#SegmentButton {{
    background-color: transparent;
    border: none;
    border-radius: 5px;
    color: {TEXT_SECONDARY};
    padding: 5px 14px;
    font-weight: 600;
}}

QPushButton#SegmentButton:checked {{
    background-color: #0E7490;
    color: #FFFFFF;
}}

QPushButton#SegmentButton:hover:!checked {{
    background-color: {BG_HOVER};
    color: {TEXT_PRIMARY};
}}

QPushButton#SegmentButton:checked:disabled {{
    background-color: #1A2633;
    color: #5E7082;
}}

QPushButton#SegmentButton:disabled {{
    color: #4C5A69;
}}

QPushButton#ArmButton {{
    background-color: rgba(245, 158, 11, 0.16);
    border: 1px solid rgba(245, 158, 11, 0.70);
    color: #FCD34D;
    font-weight: 700;
    padding: 7px 18px;
}}

QPushButton#ArmButton:hover:!disabled {{
    background-color: rgba(245, 158, 11, 0.28);
}}

QPushButton#ArmButton:disabled {{
    background-color: #11161C;
    border-color: #262E38;
    color: #55606E;
}}

QPushButton#DisarmButton {{
    background-color: {STATUS_DANGER_DARK};
    border: 1px solid {STATUS_DANGER};
    color: #FFFFFF;
    font-weight: 700;
    padding: 7px 18px;
}}

QPushButton#DisarmButton:hover:!disabled {{
    background-color: #B91C1C;
}}

QPushButton#DisarmButton:disabled {{
    background-color: #1A171A;
    border-color: #2D262B;
    color: #635B61;
}}

QPushButton#LightButton:checked {{
    background-color: rgba(34, 184, 207, 0.20);
    border-color: {ACCENT_CYAN};
    color: #67E8F9;
}}

QPushButton#GhostButton {{
    background-color: transparent;
    border: 1px solid transparent;
    color: {TEXT_SECONDARY};
    padding: 4px 8px;
}}

QPushButton#GhostButton:hover {{
    background-color: {BG_ELEVATED};
    border-color: {BORDER};
    color: {TEXT_PRIMARY};
}}

QPushButton#RecoveryButton {{
    background-color: rgba(245, 158, 11, 0.10);
    border: 1px solid rgba(245, 158, 11, 0.45);
    color: #FCD34D;
    padding: 4px 10px;
}}

QPushButton#RecoveryButton:hover:!disabled {{
    background-color: rgba(245, 158, 11, 0.22);
}}

QPlainTextEdit#DiagnosticsText {{
    background-color: #090D12;
    border: 1px solid {BORDER};
    border-radius: 6px;
    color: #CBD5E1;
    font-family: "Cascadia Mono", "Consolas", "SF Mono", "DejaVu Sans Mono", monospace;
    font-size: 11px;
    padding: 6px;
}}

QGroupBox {{
    background-color: {BG_CANVAS};
    border: 1px solid {BORDER_STRONG};
    border-radius: 8px;
    margin-top: 12px;
    padding: 12px 10px 10px 10px;
    font-weight: 600;
    color: {ACCENT_CYAN};
}}

QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 12px;
    padding: 0 6px;
    background-color: {BG_SURFACE};
}}

QDialog {{
    background-color: {BG_SURFACE};
}}

QTabWidget::pane {{
    border: 1px solid {BORDER};
    background-color: {BG_CANVAS};
    border-radius: 6px;
    padding: 10px;
}}

QTabBar::tab {{
    background-color: {BG_SURFACE};
    border: 1px solid {BORDER};
    border-bottom: none;
    padding: 7px 14px;
    margin-right: 2px;
    color: {TEXT_SECONDARY};
    border-top-left-radius: 5px;
    border-top-right-radius: 5px;
}}

QTabBar::tab:selected {{
    background-color: {BG_CANVAS};
    color: {ACCENT_CYAN};
    font-weight: 600;
}}

QLineEdit, QComboBox, QSpinBox {{
    background-color: {BG_ELEVATED};
    border: 1px solid {BORDER_STRONG};
    border-radius: 5px;
    padding: 5px 8px;
    color: {TEXT_PRIMARY};
}}

QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{
    border-color: {ACCENT_CYAN};
}}

QCheckBox {{
    spacing: 8px;
    color: {TEXT_PRIMARY};
}}

QRadioButton {{
    spacing: 10px;
    color: {TEXT_PRIMARY};
    font-weight: 500;
}}

QRadioButton::indicator {{
    width: 15px;
    height: 15px;
    border-radius: 8px;
    border: 2px solid #5A7088;
    background-color: {BG_CANVAS};
}}

QRadioButton::indicator:hover {{
    border-color: {ACCENT_CYAN};
}}

QRadioButton::indicator:checked {{
    border: 2px solid {ACCENT_CYAN};
    background-color: {ACCENT_CYAN};
}}

QFrame#TransientToast {{
    background-color: rgba(11, 15, 20, 215);
    border: 1px solid rgba(34, 184, 207, 140);
    border-radius: 12px;
}}

QLabel#ToastText {{
    color: {TEXT_PRIMARY};
    font-size: 12px;
    font-weight: 600;
    padding: 4px 12px;
}}

QTableWidget {{
    background-color: {BG_CANVAS};
    border: 1px solid {BORDER};
    gridline-color: {BORDER};
    color: {TEXT_PRIMARY};
}}

QHeaderView::section {{
    background-color: {BG_ELEVATED};
    color: {TEXT_SECONDARY};
    border: 1px solid {BORDER};
    padding: 5px 8px;
    font-weight: 600;
}}

QProgressBar {{
    background-color: {BG_ELEVATED};
    border: 1px solid {BORDER_STRONG};
    border-radius: 4px;
    height: 6px;
    text-align: center;
}}

QProgressBar::chunk {{
    background-color: {ACCENT_CYAN};
    border-radius: 3px;
}}

QToolTip {{
    background-color: {BG_ELEVATED};
    color: {TEXT_PRIMARY};
    border: 1px solid {BORDER_STRONG};
    padding: 4px 8px;
}}
"""
