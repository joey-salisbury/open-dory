"""Aspect-ratio-preserving video viewport with purposeful overlays and states."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QMouseEvent, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsOpacityEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from open_dory.apps.pilot_qt.controller import PilotViewState


def _set_property(widget: QWidget, name: str, value: str) -> None:
    """Update a dynamic QSS property and repolish only when it changes."""
    if widget.property(name) != value:
        widget.setProperty(name, value)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


def _set_text(label: QLabel, text: str) -> None:
    if label.text() != text:
        label.setText(text)


def _set_btn_text(button: QPushButton, text: str) -> None:
    if button.text() != text:
        button.setText(text)


def _format_battery(view: PilotViewState) -> str:
    if view.battery_remaining is not None:
        freshness = "" if view.battery_fresh else " (stale)"
        volt = (
            f" · {view.battery_voltage_mv / 1000:.2f}V"
            if view.battery_voltage_mv is not None
            else ""
        )
        return f"Raw {view.battery_remaining}%{volt}{freshness}"
    if view.battery_voltage_mv is not None:
        return f"Raw {view.battery_voltage_mv / 1000:.2f}V"
    return "Unavailable"


def _status_text_and_tone(view: PilotViewState) -> tuple[str, str]:
    state = view.connection_state
    if view.unconfirmed_disarm:
        return "▲ Unconfirmed Disarm", "danger"
    if state == "Armed":
        return "▲ ARMED", "armed"
    if state == "Ready/disarmed":
        return "● Ready / Disarmed", "ready"
    if state == "Observing":
        return "● Observing (Read-only)", "info"
    if state in ("Connecting", "Initializing", "Requesting telemetry"):
        return f"◌ {state}", "info"
    if state == "Recovery/disarm":
        return "▲ Recovery / Disarm", "armed"
    if state in ("Connection lost", "Connection failed"):
        return f"✕ {state}", "danger"
    return "○ Not connected", "neutral"


class VideoCanvas(QWidget):
    """Paints live QImage preserving exact aspect ratio, or a quiet ocean backdrop."""

    double_clicked = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._frame: Optional[QImage] = None
        self._dimmed = False
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_frame(self, image: Optional[QImage]) -> None:
        """Store the latest frame and schedule a repaint."""
        self._frame = image
        self.update()

    def set_dimmed(self, dimmed: bool) -> None:
        """Dim retained imagery when video is stale or session is lost."""
        if self._dimmed != dimmed:
            self._dimmed = dimmed
            self.update()

    def has_frame(self) -> bool:
        """True if a decoded frame is currently retained."""
        return self._frame is not None and not self._frame.isNull()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.double_clicked.emit()
        super().mouseDoubleClickEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        rect = self.rect()
        painter.fillRect(rect, QColor("#06090D"))

        if self._frame is not None and not self._frame.isNull():
            scaled = self._frame.size().scaled(
                rect.size(), Qt.AspectRatioMode.KeepAspectRatio
            )
            x = (rect.width() - scaled.width()) // 2
            y = (rect.height() - scaled.height()) // 2
            target = QRectF(x, y, scaled.width(), scaled.height())
            painter.drawImage(target, self._frame)
            if self._dimmed:
                painter.fillRect(target, QColor(8, 12, 18, 135))
        else:
            # Subtle, restrained underwater reference reticle — not decorative clutter.
            w, h = rect.width(), rect.height()
            cx, cy = w / 2.0, h / 2.0
            pen = QPen(QColor(34, 184, 207, 24))
            pen.setWidth(1)
            painter.setPen(pen)
            step = max(48, min(w, h) // 10)
            for y in range(step, h, step):
                painter.drawLine(0, y, w, y)
            for x in range(step, w, step):
                painter.drawLine(x, 0, x, h)
            painter.setPen(QPen(QColor(56, 189, 248, 42), 1))
            painter.drawEllipse(QRectF(cx - 140, cy - 140, 280, 280))
            painter.drawEllipse(QRectF(cx - 240, cy - 240, 480, 480))
        painter.end()


class PitchBar(QWidget):
    """Compact center-zero bar visualizing commanded pitch (-1..+1), not measured angle."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._value: Optional[float] = None
        self.setFixedSize(112, 8)

    def set_value(self, value: Optional[float]) -> None:
        clamped = None if value is None else max(-1.0, min(1.0, float(value)))
        if self._value != clamped:
            self._value = clamped
            self.update()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        mid = w / 2.0
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#263241"))
        painter.drawRoundedRect(QRectF(0, 1, w, h - 2), 3, 3)
        if self._value is not None and abs(self._value) > 0.005:
            painter.setBrush(QColor("#22B8CF"))
            span = (w / 2.0) * abs(self._value)
            left = mid if self._value >= 0 else mid - span
            painter.drawRoundedRect(QRectF(left, 1, span, h - 2), 2, 2)
        painter.setBrush(QColor("#98A6B5"))
        painter.drawRect(QRectF(mid - 0.75, 0, 1.5, h))
        painter.end()


class TelemetryOverlay(QFrame):
    """Compact corner overlay showing simplified real telemetry only."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("TelemetryOverlay")
        self._show_unvalidated = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 9, 12, 9)
        layout.setSpacing(4)

        title = QLabel("TELEMETRY")
        title.setObjectName("OverlayTitle")
        layout.addWidget(title)

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(3)
        layout.addLayout(grid)

        def row(r: int, name: str) -> tuple[QLabel, QLabel]:
            k = QLabel(name)
            k.setObjectName("MutedLabel")
            v = QLabel("—")
            v.setObjectName("OverlayValue")
            grid.addWidget(k, r, 0)
            grid.addWidget(v, r, 1, Qt.AlignmentFlag.AlignRight)
            return k, v

        self._pitch_key, self.pitch_val = row(0, "Pitch (cmd)")
        self.pitch_bar = PitchBar()
        grid.addWidget(self.pitch_bar, 1, 0, 1, 2, Qt.AlignmentFlag.AlignRight)
        self._batt_key, self.batt_val = row(2, "Battery*")
        self._press_key, self.press_val = row(3, "Pressure*")
        self._att_key, self.att_val = row(4, "Attitude*")
        self._hdg_key, self.hdg_val = row(5, "Heading*")

        self.note = QLabel("*Cmd ≠ angle; sensors unvalidated.")
        self.note.setObjectName("SmallLabel")
        self.note.setWordWrap(True)
        layout.addWidget(self.note)

        self.setMaximumWidth(260)
        self.set_show_unvalidated(False)

    def set_show_unvalidated(self, enabled: bool) -> None:
        """Show or hide optional raw unvalidated sensor rows."""
        self._show_unvalidated = enabled
        for widget in (
            self._press_key,
            self.press_val,
            self._att_key,
            self.att_val,
            self._hdg_key,
            self.hdg_val,
        ):
            widget.setVisible(enabled)
        self.adjustSize()

    def update_state(self, view: PilotViewState) -> None:
        """Update simplified labels; raw channels/counters live in Diagnostics."""
        if view.commanded_pitch is not None:
            pct = round(view.commanded_pitch * 100)
            _set_text(self.pitch_val, f"{pct:+d}% cmd")
            self.pitch_bar.set_value(view.commanded_pitch)
        else:
            _set_text(self.pitch_val, "—")
            self.pitch_bar.set_value(None)

        batt_text = (
            _format_battery(view)
            if (
                view.battery_remaining is not None
                or view.battery_voltage_mv is not None
            )
            else "No telemetry"
        )
        _set_text(self.batt_val, batt_text)

        if view.pressure_abs is not None:
            st = "" if view.pressure_fresh else " stale"
            _set_text(self.press_val, f"{view.pressure_abs:.1f} raw{st}")
        else:
            _set_text(self.press_val, "No telemetry")

        if view.attitude_raw is not None:
            r, p, y = view.attitude_raw
            st = "" if view.attitude_fresh else " stale"
            _set_text(self.att_val, f"{r:.2f}/{p:.2f}/{y:.2f}{st}")
        else:
            _set_text(self.att_val, "No telemetry")

        if view.heading_raw is not None:
            _set_text(self.hdg_val, f"{view.heading_raw} raw")
        else:
            _set_text(self.hdg_val, "No telemetry")
        self.adjustSize()


class StateCard(QFrame):
    """Purposeful overlay card for disconnected, connecting, lost, and failed states."""

    connect_requested = Signal()
    simulate_requested = Signal()
    retry_requested = Signal()
    cancel_requested = Signal()
    recovery_requested = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("StateCard")
        self.setMaximumWidth(560)
        self.setMinimumWidth(400)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(12)

        self.eyebrow = QLabel("OPENDORY PILOT")
        self.eyebrow.setObjectName("OverlayTitle")
        self.eyebrow.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.eyebrow)

        self.title = QLabel("Ready to explore")
        self.title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title.setStyleSheet("font-size: 20px; font-weight: 600;")
        layout.addWidget(self.title)

        self.body = QLabel(
            "Connect to your CHASING DORY or launch Simulation mode "
            "to explore the interface with synthetic video and state."
        )
        self.body.setObjectName("MutedLabel")
        self.body.setWordWrap(True)
        self.body.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.body)

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.hide()
        layout.addWidget(self.progress)

        self.warning = QLabel("")
        self.warning.setWordWrap(True)
        self.warning.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.warning.setStyleSheet("color: #FCA5A5; font-size: 12px; font-weight: 500;")
        self.warning.hide()
        layout.addWidget(self.warning)

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        buttons.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.connect_btn = QPushButton("Connect to Dory")
        self.connect_btn.setObjectName("PrimaryButton")
        self.connect_btn.clicked.connect(self.connect_requested.emit)
        buttons.addWidget(self.connect_btn)

        self.simulate_btn = QPushButton("Start Simulation")
        self.simulate_btn.setObjectName("SecondaryCta")
        self.simulate_btn.clicked.connect(self.simulate_requested.emit)
        buttons.addWidget(self.simulate_btn)

        self.retry_btn = QPushButton("Retry (F5)")
        self.retry_btn.setObjectName("PrimaryButton")
        self.retry_btn.clicked.connect(self.retry_requested.emit)
        buttons.addWidget(self.retry_btn)

        self.cancel_btn = QPushButton("Cancel (F6)")
        self.cancel_btn.clicked.connect(self.cancel_requested.emit)
        buttons.addWidget(self.cancel_btn)

        layout.addLayout(buttons)

        self.recovery_btn = QPushButton("Recovery: connect + disarm (F7)")
        self.recovery_btn.setObjectName("RecoveryButton")
        self.recovery_btn.clicked.connect(self.recovery_requested.emit)
        layout.addWidget(self.recovery_btn, alignment=Qt.AlignmentFlag.AlignCenter)

        self.footnote = QLabel(
            "Simulation opens no sockets and sends no hardware traffic. "
            "No physics model is included."
        )
        self.footnote.setObjectName("SmallLabel")
        self.footnote.setWordWrap(True)
        self.footnote.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.footnote)

    def update_state(self, view: PilotViewState) -> None:
        """Configure card messaging and actions without hide/show click flicker."""
        state = view.connection_state
        show_progress = False
        show_warning = False
        show_connect = False
        show_simulate = False
        show_retry = False
        show_cancel = False
        show_recovery = False
        connect_text = "Connect to Dory"
        cancel_text = "Cancel (F6)"
        warning_text = ""

        if view.cleanup_blocked:
            eyebrow = "CLEANUP UNCONFIRMED"
            title = "Restart Pilot before reconnecting"
            body = (
                "Local session cleanup did not finish cleanly. "
                "Do not overlap sessions; close and restart OpenDory Pilot."
            )
            warning_text = "; ".join(view.cleanup_errors)
            show_warning = True
            footnote = "Vehicle physical state UNKNOWN; local closure is not physical stopping."
        elif state in ("Connecting", "Initializing", "Requesting telemetry"):
            eyebrow = (
                "SIMULATION" if view.session_mode == "simulation" else "VEHICLE LINK"
            )
            title = f"{state}…"
            body = view.status_message
            show_progress = True
            show_cancel = True
            footnote = (
                "Connecting runs in the background so the window stays responsive."
            )
        elif (
            state in ("Connection lost", "Connection failed") or view.unconfirmed_disarm
        ):
            eyebrow = "LINK UNAVAILABLE"
            title = "Unconfirmed disarm" if view.unconfirmed_disarm else state
            body = view.error_detail or view.status_message
            warning_text = (
                "Vehicle physical state UNKNOWN — unavailable is not disarmed."
            )
            show_warning = True
            show_retry = True
            show_connect = True
            connect_text = "Options…"
            show_simulate = True
            show_recovery = True
            footnote = (
                "Recovery attempts one disarm-only connection and cannot arm or move."
            )
        elif state == "Recovery/disarm":
            eyebrow = "RECOVERY MODE"
            title = "Restricted disarm-only session"
            body = view.status_message
            warning_text = (
                "Protocol disarm is not independent physical-stop confirmation."
            )
            show_warning = True
            show_cancel = True
            cancel_text = "Close Recovery (F6)"
            footnote = "Close recovery and start a new normal session before piloting."
        else:
            eyebrow = "OPENDORY PILOT"
            title = "Disconnected"
            if view.recovery_outcome:
                body = (
                    f"Recovery result: {view.recovery_outcome}. "
                    "Protocol disarm does not confirm physical stopping. "
                    "Choose Connect to Dory for a fresh session or Start Simulation."
                )
            elif view.error_detail and view.session_mode != "none":
                body = view.error_detail
            else:
                body = (
                    "Start Simulation to explore with synthetic video and controls, "
                    "or Connect to Dory to authorize a live session."
                )
            show_connect = True
            show_simulate = True
            show_recovery = True
            footnote = (
                "Launch never arms motors automatically. "
                "Simulation opens no sockets and sends no hardware traffic."
            )

        _set_text(self.eyebrow, eyebrow)
        _set_text(self.title, title)
        _set_text(self.body, body)
        _set_text(self.footnote, footnote)
        _set_text(self.warning, warning_text)
        _set_btn_text(self.connect_btn, connect_text)
        _set_btn_text(self.cancel_btn, cancel_text)

        self.progress.setVisible(show_progress)
        self.warning.setVisible(show_warning)
        self.connect_btn.setVisible(show_connect)
        self.connect_btn.setEnabled(view.can_connect)
        self.simulate_btn.setVisible(show_simulate)
        self.simulate_btn.setEnabled(view.can_connect)
        self.retry_btn.setVisible(show_retry)
        self.retry_btn.setEnabled(view.can_retry)
        self.cancel_btn.setVisible(show_cancel)
        self.cancel_btn.setEnabled(
            view.can_cancel
            if state in ("Connecting", "Initializing", "Requesting telemetry")
            else True
        )
        self.recovery_btn.setVisible(show_recovery)
        self.recovery_btn.setEnabled(view.can_recover)


class TransientHudToast(QFrame):
    """Fading pill for transient mode/lighting feedback in fullscreen."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("TransientToast")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 2, 6, 2)
        self.label = QLabel("")
        self.label.setObjectName("ToastText")
        layout.addWidget(self.label)

        self._effect = QGraphicsOpacityEffect(self)
        self._effect.setOpacity(0.0)
        self.setGraphicsEffect(self._effect)

        self._fade_anim = QPropertyAnimation(self._effect, b"opacity", self)
        self._fade_anim.setDuration(450)
        self._fade_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._fade_anim.finished.connect(self._on_anim_finished)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.setInterval(2600)
        self._hide_timer.timeout.connect(self._fade_out)
        self.hide()

    def show_message(self, text: str) -> None:
        """Display a transient message, then fade out automatically."""
        _set_text(self.label, text)
        self.adjustSize()
        self._fade_anim.stop()
        self._effect.setOpacity(1.0)
        self.show()
        self._hide_timer.start()

    def _fade_out(self) -> None:
        self._fade_anim.stop()
        self._fade_anim.setStartValue(self._effect.opacity())
        self._fade_anim.setEndValue(0.0)
        self._fade_anim.start()

    def _on_anim_finished(self) -> None:
        if self._effect.opacity() <= 0.01:
            self.hide()


class FullscreenStatusPill(QFrame):
    """Compact always-visible status bar retained in fullscreen."""

    exit_fullscreen = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("FullscreenPill")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 5, 8, 5)
        layout.setSpacing(10)

        self.mode_badge = QLabel("SIMULATION")
        self.mode_badge.setObjectName("ModeBadge")
        layout.addWidget(self.mode_badge, alignment=Qt.AlignmentFlag.AlignVCenter)

        self.status_label = QLabel("○ Not connected")
        self.status_label.setObjectName("StatusPill")
        layout.addWidget(self.status_label, alignment=Qt.AlignmentFlag.AlignVCenter)

        self.battery_label = QLabel("Batt: —")
        self.battery_label.setObjectName("MutedLabel")
        layout.addWidget(self.battery_label, alignment=Qt.AlignmentFlag.AlignVCenter)

        self.exit_btn = QPushButton("Exit (F11)")
        self.exit_btn.setObjectName("GhostButton")
        self.exit_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.exit_btn.clicked.connect(self.exit_fullscreen.emit)
        layout.addWidget(self.exit_btn, alignment=Qt.AlignmentFlag.AlignVCenter)

    def update_state(self, view: PilotViewState) -> None:
        text, tone = _status_text_and_tone(view)
        _set_text(self.status_label, text)
        _set_property(self.status_label, "tone", tone)

        # Hide mode badge in ordinary hardware piloting; always retain SIMULATION.
        if view.session_mode == "simulation":
            _set_text(self.mode_badge, "SIMULATION")
            _set_property(self.mode_badge, "mode", "simulation")
            self.mode_badge.setVisible(True)
        elif view.session_mode == "manual":
            self.mode_badge.setVisible(False)
        elif view.session_mode == "observation":
            _set_text(self.mode_badge, "OBSERVE ONLY")
            _set_property(self.mode_badge, "mode", "observation")
            self.mode_badge.setVisible(True)
        elif view.session_mode == "recovery":
            _set_text(self.mode_badge, "RECOVERY")
            _set_property(self.mode_badge, "mode", "recovery")
            self.mode_badge.setVisible(True)
        else:
            _set_text(self.mode_badge, "OFFLINE")
            _set_property(self.mode_badge, "mode", "offline")
            self.mode_badge.setVisible(True)

        batt_text = (
            _format_battery(view)
            if (
                view.battery_remaining is not None
                or view.battery_voltage_mv is not None
            )
            else "—"
        )
        _set_text(self.battery_label, f"Batt*: {batt_text}")
        self.adjustSize()


class VideoViewport(QWidget):
    """Composite container hosting VideoCanvas plus positioned HUD overlays."""

    toggle_fullscreen = Signal()
    connect_requested = Signal()
    simulate_requested = Signal()
    retry_requested = Signal()
    cancel_requested = Signal()
    recovery_requested = Signal()
    overlay_toggled = Signal(bool)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._overlay_enabled = True
        self._fullscreen = False
        self._session_active = False

        self.canvas = VideoCanvas(self)
        self.canvas.double_clicked.connect(self.toggle_fullscreen.emit)

        self.overlay = TelemetryOverlay(self)
        self.state_card = StateCard(self)
        self.state_card.connect_requested.connect(self.connect_requested.emit)
        self.state_card.simulate_requested.connect(self.simulate_requested.emit)
        self.state_card.retry_requested.connect(self.retry_requested.emit)
        self.state_card.cancel_requested.connect(self.cancel_requested.emit)
        self.state_card.recovery_requested.connect(self.recovery_requested.emit)

        self.fullscreen_pill = FullscreenStatusPill(self)
        self.fullscreen_pill.exit_fullscreen.connect(self.toggle_fullscreen.emit)
        self.fullscreen_pill.hide()

        self.stale_banner = QLabel("▲ STALE VIDEO — NOT LIVE", self)
        self.stale_banner.setObjectName("StaleBanner")
        self.stale_banner.hide()

        self.overlay_btn = QPushButton("Telemetry", self)
        self.overlay_btn.setCheckable(True)
        self.overlay_btn.setChecked(True)
        self.overlay_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.overlay_btn.setToolTip("Show or hide telemetry overlay")
        self.overlay_btn.toggled.connect(self._on_overlay_toggled)

        self._overlay_btn_effect = QGraphicsOpacityEffect(self.overlay_btn)
        self._overlay_btn_effect.setOpacity(1.0)
        self.overlay_btn.setGraphicsEffect(self._overlay_btn_effect)
        self._overlay_btn_fade = QPropertyAnimation(
            self._overlay_btn_effect, b"opacity", self
        )
        self._overlay_btn_fade.setDuration(400)
        self._idle_timer = QTimer(self)
        self._idle_timer.setSingleShot(True)
        self._idle_timer.setInterval(3000)
        self._idle_timer.timeout.connect(self._fade_idle_controls)

        self.toast = TransientHudToast(self)
        self._prev_mode: Optional[str] = None
        self._prev_led: Optional[bool] = None
        self._prev_pending: Optional[str] = None

        self.fullscreen_btn = QPushButton("Fullscreen", self)
        self.fullscreen_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.fullscreen_btn.setToolTip("Toggle fullscreen (F11)")
        self.fullscreen_btn.clicked.connect(self.toggle_fullscreen.emit)

        self.setMouseTracking(True)
        self.canvas.setMouseTracking(True)
        self.setMinimumSize(640, 360)

    def _wake_controls(self) -> None:
        self._overlay_btn_fade.stop()
        self._overlay_btn_effect.setOpacity(1.0)
        if self._fullscreen:
            self._idle_timer.start()
        else:
            self._idle_timer.stop()

    def _fade_idle_controls(self) -> None:
        if not self._fullscreen:
            return
        self._overlay_btn_fade.stop()
        self._overlay_btn_fade.setStartValue(self._overlay_btn_effect.opacity())
        self._overlay_btn_fade.setEndValue(0.22)
        self._overlay_btn_fade.start()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self._wake_controls()
        super().mouseMoveEvent(event)

    def _on_overlay_toggled(self, checked: bool) -> None:
        self._overlay_enabled = checked
        self._reposition()
        self.overlay_toggled.emit(checked)

    def set_overlay_enabled(self, enabled: bool) -> None:
        """Set telemetry overlay visibility without triggering redundant noise."""
        self.overlay_btn.blockSignals(True)
        self.overlay_btn.setChecked(enabled)
        self.overlay_btn.blockSignals(False)
        self._overlay_enabled = enabled
        self._reposition()

    def set_show_unvalidated(self, enabled: bool) -> None:
        """Toggle raw unvalidated sensor rows inside the overlay."""
        self.overlay.set_show_unvalidated(enabled)
        self._reposition()

    def set_fullscreen_mode(self, active: bool) -> None:
        """Show compact connection/arming pill in fullscreen mode."""
        self._fullscreen = active
        self.fullscreen_btn.setText("Exit Fullscreen" if active else "Fullscreen")
        self._wake_controls()
        self._reposition()

    def set_frame(self, image: Optional[QImage]) -> None:
        """Display a new decoded video frame."""
        self.canvas.set_frame(image)

    def clear_frame(self) -> None:
        """Clear any retained frame when returning to an empty disconnected state."""
        self.canvas.set_frame(None)

    def update_state(self, view: PilotViewState) -> None:
        """Synchronize state card, stale banner, overlay, and fullscreen pill."""
        state = view.connection_state
        live_session = state in ("Ready/disarmed", "Armed", "Observing")
        self._session_active = live_session

        self.state_card.update_state(view)
        self.overlay.update_state(view)
        self.fullscreen_pill.update_state(view)

        show_card = not live_session or view.unconfirmed_disarm
        self.state_card.setVisible(show_card)

        show_stale = (live_session and view.video_stale) or (
            self.canvas.has_frame() and not live_session
        )
        if view.video_error:
            self.stale_banner.setText(f"▲ VIDEO UNAVAILABLE — {view.video_error}")
        else:
            age_txt = (
                "no frame" if view.video_age is None else f"{view.video_age:.1f}s old"
            )
            self.stale_banner.setText(f"▲ STALE VIDEO — NOT LIVE ({age_txt})")
        self.stale_banner.setVisible(show_stale)
        self.stale_banner.adjustSize()

        self.canvas.set_dimmed(show_stale or show_card)

        # Transient fullscreen hints for mode/pending/lighting changes.
        if self._fullscreen and live_session and view.controls_enabled:
            if self._prev_pending != view.pending_mode and view.pending_mode:
                self.toast.show_message(
                    f"{view.pending_mode.title()} pending — center movement sticks"
                )
            elif self._prev_mode is not None and view.mode != self._prev_mode:
                label = (
                    "Cruise"
                    if view.mode == "cruise"
                    else ("Fine Control" if view.mode == "fine" else view.mode.title())
                )
                self.toast.show_message(f"Mode: {label}")
            elif self._prev_led is not None and view.commanded_led != self._prev_led:
                state_txt = "ON (cmd)" if view.commanded_led else "OFF (cmd)"
                self.toast.show_message(f"Lights: {state_txt}")
        self._prev_mode = view.mode if view.controls_enabled else None
        self._prev_led = view.commanded_led if view.controls_enabled else None
        self._prev_pending = view.pending_mode if view.controls_enabled else None

        self._reposition()

    def _reposition(self) -> None:
        w, h = self.width(), self.height()
        self.canvas.setGeometry(0, 0, w, h)

        self.overlay_btn.adjustSize()
        self.fullscreen_btn.adjustSize()
        top_offset = 12
        if self._fullscreen:
            self.fullscreen_pill.setVisible(True)
            self.fullscreen_pill.adjustSize()
            self.fullscreen_pill.move(
                max(12, (w - self.fullscreen_pill.width()) // 2), 12
            )
            top_offset = 12 + self.fullscreen_pill.height() + 10
            self.fullscreen_btn.setVisible(False)
            self.overlay_btn.move(w - 14 - self.overlay_btn.width(), top_offset)
        else:
            self.fullscreen_pill.setVisible(False)
            right_x = w - 14 - self.fullscreen_btn.width()
            self.fullscreen_btn.move(right_x, 12)
            self.overlay_btn.move(right_x - 8 - self.overlay_btn.width(), 12)
            self.fullscreen_btn.setVisible(True)
        self.overlay_btn.setVisible(self._session_active)

        self.overlay.setVisible(self._session_active and self._overlay_enabled)
        self.overlay.move(14, top_offset)

        self.stale_banner.move(
            max(12, (w - self.stale_banner.width()) // 2), top_offset
        )

        self.toast.adjustSize()
        self.toast.move(
            max(12, (w - self.toast.width()) // 2),
            max(12, h - self.toast.height() - 22),
        )

        if self.state_card.isVisible():
            self.state_card.adjustSize()
            cw = min(self.state_card.width(), max(320, w - 32))
            if (
                self.state_card.minimumWidth() != cw
                or self.state_card.maximumWidth() != cw
            ):
                self.state_card.setFixedWidth(cw)
                self.state_card.adjustSize()
            ch = self.state_card.height()
            cx = max(8, (w - cw) // 2)
            cy = max(8, (h - ch) // 2)
            if self.state_card.x() != cx or self.state_card.y() != cy:
                self.state_card.move(cx, cy)

    def resizeEvent(self, event: object) -> None:  # noqa: N802
        del event
        self._reposition()
