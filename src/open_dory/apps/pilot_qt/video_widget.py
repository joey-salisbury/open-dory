"""Aspect-ratio-preserving video viewport with purposeful overlays and states."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QMouseEvent, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import (
    QFrame,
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
    if state in ("Connecting", "Initializing"):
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


class TelemetryOverlay(QFrame):
    """Collapsible corner overlay displaying only real, provenance-labeled fields."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("TelemetryOverlay")
        self._show_unvalidated = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(5)

        title = QLabel("TELEMETRY")
        title.setObjectName("OverlayTitle")
        layout.addWidget(title)

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(4)
        layout.addLayout(grid)

        def row(r: int, name: str) -> tuple[QLabel, QLabel]:
            k = QLabel(name)
            k.setObjectName("MutedLabel")
            v = QLabel("—")
            v.setObjectName("OverlayValue")
            grid.addWidget(k, r, 0)
            grid.addWidget(v, r, 1, Qt.AlignmentFlag.AlignRight)
            return k, v

        self._pitch_key, self.pitch_val = row(0, "Cmd pitch")
        self._pitch_ch_key, self.pitch_ch_val = row(1, "ch2 / ch8")
        self._batt_key, self.batt_val = row(2, "Battery*")
        self._vid_key, self.vid_val = row(3, "Video age")
        self._press_key, self.press_val = row(4, "Pressure*")
        self._att_key, self.att_val = row(5, "Attitude*")
        self._hdg_key, self.hdg_val = row(6, "Heading*")

        self.note = QLabel("*Raw/unvalidated; pitch is commanded, not measured.")
        self.note.setObjectName("SmallLabel")
        self.note.setWordWrap(True)
        layout.addWidget(self.note)

        self.setMaximumWidth(290)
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
        """Update labels with explicit freshness/unvalidated qualifiers."""
        if view.commanded_pitch is not None and view.pitch_channels is not None:
            self.pitch_val.setText(f"{view.commanded_pitch:+.3f} (cmd)")
            self.pitch_ch_val.setText(
                f"{view.pitch_channels[0]} / {view.pitch_channels[1]}"
            )
        else:
            self.pitch_val.setText("Unavailable")
            self.pitch_ch_val.setText("—")

        self.batt_val.setText(_format_battery(view))

        if view.video_age is None:
            self.vid_val.setText("No frame")
        else:
            flag = " STALE" if view.video_stale else ""
            self.vid_val.setText(f"{view.video_age:.2f}s{flag}")

        if view.pressure_abs is not None:
            st = "" if view.pressure_fresh else " stale"
            self.press_val.setText(f"{view.pressure_abs:.1f} raw{st}")
        else:
            self.press_val.setText("Unavailable")

        if view.attitude_raw is not None:
            r, p, y = view.attitude_raw
            st = "" if view.attitude_fresh else " stale"
            self.att_val.setText(f"{r:.2f}/{p:.2f}/{y:.2f}{st}")
        else:
            self.att_val.setText("Unavailable")

        if view.heading_raw is not None:
            self.hdg_val.setText(f"{view.heading_raw} raw")
        else:
            self.hdg_val.setText("Unavailable")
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
        elif state in ("Connecting", "Initializing"):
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
            view.can_cancel if state in ("Connecting", "Initializing") else True
        )
        self.recovery_btn.setVisible(show_recovery)
        self.recovery_btn.setEnabled(view.can_recover)


class FullscreenStatusPill(QFrame):
    """Compact status bar retained in fullscreen so connection/arm state stays visible."""

    exit_fullscreen = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("FullscreenPill")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 6, 8, 6)
        layout.setSpacing(10)

        self.mode_badge = QLabel("SIMULATION")
        self.mode_badge.setObjectName("ModeBadge")
        layout.addWidget(self.mode_badge)

        self.status_label = QLabel("○ Not connected")
        self.status_label.setObjectName("StatusPill")
        layout.addWidget(self.status_label)

        self.profile_label = QLabel("")
        self.profile_label.setObjectName("MutedLabel")
        layout.addWidget(self.profile_label)

        self.battery_label = QLabel("Batt: —")
        self.battery_label.setObjectName("MutedLabel")
        layout.addWidget(self.battery_label)

        self.exit_btn = QPushButton("Exit Fullscreen (F11)")
        self.exit_btn.setObjectName("GhostButton")
        self.exit_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.exit_btn.clicked.connect(self.exit_fullscreen.emit)
        layout.addWidget(self.exit_btn)

    def update_state(self, view: PilotViewState) -> None:
        text, tone = _status_text_and_tone(view)
        _set_text(self.status_label, text)
        _set_property(self.status_label, "tone", tone)

        if view.session_mode == "simulation":
            badge_text, badge_mode = "SIMULATION", "simulation"
        elif view.session_mode == "manual":
            badge_text, badge_mode = "UDP HARDWARE", "hardware"
        elif view.session_mode == "observation":
            badge_text, badge_mode = "OBSERVE ONLY", "observation"
        elif view.session_mode == "recovery":
            badge_text, badge_mode = "RECOVERY", "recovery"
        else:
            badge_text, badge_mode = "OFFLINE", "offline"
        _set_text(self.mode_badge, badge_text)
        _set_property(self.mode_badge, "mode", badge_mode)

        if view.controls_enabled:
            name = (
                "Cruise"
                if view.mode == "cruise"
                else ("Fine Control" if view.mode == "fine" else view.mode.title())
            )
            _set_text(self.profile_label, name)
            self.profile_label.setVisible(True)
        else:
            self.profile_label.setVisible(False)
        _set_text(self.battery_label, f"Batt*: {_format_battery(view)}")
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

        self.fullscreen_btn = QPushButton("Fullscreen", self)
        self.fullscreen_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.fullscreen_btn.setToolTip("Toggle fullscreen (F11)")
        self.fullscreen_btn.clicked.connect(self.toggle_fullscreen.emit)

        self.setMinimumSize(640, 360)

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
