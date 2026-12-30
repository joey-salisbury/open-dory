"""Aspect-ratio-preserving video viewport with purposeful overlays and states."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import (
    QEasingCurve,
    QPointF,
    QPropertyAnimation,
    QRectF,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QImage,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QPolygonF,
)
from PySide6.QtWidgets import (
    QAbstractButton,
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


def _is_loading_telemetry(view: PilotViewState) -> bool:
    return view.telemetry_init_status == "requesting" or view.connection_state in (
        "Initializing",
        "Requesting telemetry",
    )


def _format_battery_tooltip(view: PilotViewState) -> str:
    """Detailed provenance tooltip for the compact battery indicator."""
    if view.battery_remaining is None and view.battery_voltage_mv is None:
        if _is_loading_telemetry(view):
            return "Loading battery telemetry… (raw, unvalidated)"
        if view.battery_invalid_fields:
            return (
                f"Battery reading invalid ({', '.join(view.battery_invalid_fields)}). "
                "Source: " + view.battery_source
            )
        return "No battery telemetry received."
    parts: list[str] = []
    if view.simulated:
        parts.append("SIMULATED / synthetic reading")
    if view.battery_remaining is not None:
        parts.append(f"Reported: {view.battery_remaining}%")
    if view.battery_voltage_mv is not None:
        parts.append(f"Voltage: {view.battery_voltage_mv / 1000:.2f} V")
    if view.battery_source and view.battery_source != "none":
        parts.append(f"Source: {view.battery_source}")
    if view.battery_age is not None:
        freshness = "fresh" if view.battery_fresh else "stale"
        parts.append(f"Age: {view.battery_age:.1f}s ({freshness})")
    if view.battery_invalid_fields:
        parts.append(f"Invalid fields: {', '.join(view.battery_invalid_fields)}")
    parts.append("Raw, physically unvalidated reading.")
    return "\n".join(parts)


class _BatteryGlyph(QWidget):
    """Minimal horizontal battery outline with terminal nub."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._percent: Optional[int] = None
        self._stale = False
        self._loading = False
        self.setFixedSize(26, 13)

    def set_state(self, percent: Optional[int], *, stale: bool, loading: bool) -> None:
        if self._percent != percent or self._stale != stale or self._loading != loading:
            self._percent = percent
            self._stale = stale
            self._loading = loading
            self.update()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        body = QRectF(0.75, 1.0, 21.0, 11.0)
        outline_color = QColor(
            "#38BDF8"
            if self._loading
            else (
                "#F59E0B"
                if self._stale
                else ("#64748B" if self._percent is None else "#98A6B5")
            )
        )
        painter.setPen(QPen(outline_color, 1.25))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(body, 2.2, 2.2)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(outline_color)
        painter.drawRoundedRect(QRectF(22.6, 4.0, 2.4, 5.0), 1.0, 1.0)

        if self._percent is not None:
            clamped = max(0.0, min(100.0, float(self._percent)))
            if clamped > 0:
                fill_color = QColor(
                    "#F59E0B"
                    if self._stale
                    else (
                        "#EF4444"
                        if clamped <= 10
                        else ("#F59E0B" if clamped <= 25 else "#2EC4B6")
                    )
                )
                painter.setBrush(fill_color)
                inner_w = 17.0 * (clamped / 100.0)
                painter.drawRoundedRect(
                    QRectF(2.75, 3.0, max(2.0, inner_w), 7.0), 1.2, 1.2
                )
        elif self._loading:
            painter.setBrush(QColor(56, 189, 248, 120))
            painter.drawRoundedRect(QRectF(2.75, 3.0, 8.5, 7.0), 1.2, 1.2)
        painter.end()


class BatteryIndicator(QWidget):
    """Compact conventional battery icon + percentage with provenance tooltip."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self._icon = _BatteryGlyph(self)
        layout.addWidget(self._icon, alignment=Qt.AlignmentFlag.AlignVCenter)

        self.label = QLabel("—")
        self.label.setObjectName("MutedLabel")
        layout.addWidget(self.label, alignment=Qt.AlignmentFlag.AlignVCenter)

    def update_state(self, view: PilotViewState) -> None:
        loading = (
            _is_loading_telemetry(view)
            and view.battery_remaining is None
            and view.battery_voltage_mv is None
        )
        pct = view.battery_remaining
        stale = pct is not None and not view.battery_fresh
        self._icon.set_state(pct, stale=stale, loading=loading)

        if pct is not None:
            suffix = "* (stale)" if stale else "*"
            _set_text(self.label, f"{pct}%{suffix}")
            color = "#FCD34D" if (stale or pct <= 25) else "#E8EEF4"
            if pct <= 10 and not stale:
                color = "#FCA5A5"
        elif loading:
            _set_text(self.label, "Loading…")
            color = "#7DD3FC"
        elif view.battery_voltage_mv is not None:
            _set_text(self.label, f"{view.battery_voltage_mv / 1000:.1f}V*")
            color = "#98A6B5"
        else:
            _set_text(self.label, "—")
            color = "#98A6B5"
        self.label.setStyleSheet(f"color: {color}; font-size: 12px; font-weight: 500;")
        self.setToolTip(_format_battery_tooltip(view))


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
    if state == "Arming":
        return "◌ Arming…", "armed"
    if state == "Disarming":
        return "◌ Disarming (confirming…)", "armed"
    if state == "Transition pending":
        return "▲ Transition Pending", "danger"
    if state == "Ready/disarmed":
        return "● Ready / Disarmed", "ready"
    if state == "Observing":
        if view.acquisition_outcome == "denied":
            return "▲ Control Denied · Observing", "danger"
        if view.acquisition_outcome == "ambiguous":
            return "▲ Ownership Ambiguous · Observing", "danger"
        return "● Observing (Read-only)", "info"
    if state in ("Connecting", "Initializing", "Requesting telemetry"):
        return f"◌ {state}", "info"
    if state == "Recovery/disarm":
        if not view.busy and view.recovery_outcome.upper() == "CONFIRMED_DISARMED":
            return "● Recovery Disarm Confirmed", "ready"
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
        grid.setVerticalSpacing(5)
        layout.addLayout(grid)

        def row(r: int, name: str) -> tuple[QLabel, QLabel]:
            k = QLabel(name)
            k.setObjectName("MutedLabel")
            v = QLabel("—")
            v.setObjectName("OverlayValue")
            grid.addWidget(k, r, 0)
            grid.addWidget(v, r, 1, Qt.AlignmentFlag.AlignRight)
            return k, v

        self._pitch_key, self.pitch_val = row(0, "Target Pitch")
        self._pitch_key.setToolTip(
            "Normalized commanded pitch target (-100% to +100%), "
            "not a measured physical angle."
        )
        self.pitch_val.setToolTip(
            "Normalized commanded pitch target (-100% to +100%), "
            "not a measured physical angle."
        )
        self.pitch_bar = PitchBar()
        self.pitch_bar.setToolTip(
            "Centered target pitch command (-100% to +100%), not measured angle."
        )
        grid.addWidget(self.pitch_bar, 1, 0, 1, 2, Qt.AlignmentFlag.AlignRight)
        self._hb_key, self.hb_val = row(2, "Heartbeat")
        self._hb_key.setToolTip(
            "Raw (base_mode, custom_mode, system_status) observed from vehicle. "
            "Physical thruster state is unknown from telemetry alone."
        )
        self.hb_val.setToolTip(self._hb_key.toolTip())
        self._batt_key, self.batt_val = row(3, "Battery*")
        self._press_key, self.press_val = row(4, "Pressure*")
        self._att_key, self.att_val = row(5, "Attitude*")
        self._hdg_key, self.hdg_val = row(6, "Heading*")

        self.note = QLabel("*Unvalidated raw data. Target ≠ angle.")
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
        loading = _is_loading_telemetry(view)
        if view.commanded_pitch is not None:
            pct = round(view.commanded_pitch * 100)
            _set_text(self.pitch_val, f"{pct:+d}%")
            self.pitch_bar.set_value(view.commanded_pitch)
        else:
            _set_text(self.pitch_val, "Preparing…" if loading else "—")
            self.pitch_bar.set_value(None)

        if view.heartbeat_tuple is not None:
            age_txt = (
                f" {view.heartbeat_age:.1f}s" if view.heartbeat_age is not None else ""
            )
            st = "" if view.heartbeat_fresh else " stale"
            _set_text(self.hb_val, f"{view.heartbeat_tuple}{age_txt}{st}")
        else:
            _set_text(self.hb_val, "Loading…" if loading else "None")

        if view.battery_remaining is not None or view.battery_voltage_mv is not None:
            batt_text = _format_battery(view)
        else:
            batt_text = "Loading…" if loading else "No telemetry"
        _set_text(self.batt_val, batt_text)
        self.batt_val.setToolTip(_format_battery_tooltip(view))

        absent = "Loading…" if loading else "No telemetry"
        if view.pressure_abs is not None:
            st = "" if view.pressure_fresh else " stale"
            _set_text(self.press_val, f"{view.pressure_abs:.1f} raw{st}")
        else:
            _set_text(self.press_val, absent)

        if view.attitude_raw is not None:
            r, p, y = view.attitude_raw
            st = "" if view.attitude_fresh else " stale"
            _set_text(self.att_val, f"{r:.2f}/{p:.2f}/{y:.2f}{st}")
        else:
            _set_text(self.att_val, absent)

        if view.heading_raw is not None:
            _set_text(self.hdg_val, f"{view.heading_raw} raw")
        else:
            _set_text(self.hdg_val, absent)
        lay = self.layout()
        if lay is not None:
            lay.activate()
        self.resize(self.sizeHint())


class StateCard(QFrame):
    """Purposeful overlay card for disconnected, connecting, lost, and failed states."""

    connect_requested = Signal()
    simulate_requested = Signal()
    retry_requested = Signal()
    cancel_requested = Signal()
    observe_requested = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("StateCard")
        self.setMaximumWidth(620)
        self.setMinimumWidth(400)
        self._last_render_key: Optional[tuple[object, ...]] = None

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

        self.retry_btn = QPushButton("Reconnect (F5)")
        self.retry_btn.setObjectName("PrimaryButton")
        self.retry_btn.clicked.connect(self.retry_requested.emit)
        buttons.addWidget(self.retry_btn)

        self.cancel_btn = QPushButton("Cancel (F6)")
        self.cancel_btn.clicked.connect(self.cancel_requested.emit)
        buttons.addWidget(self.cancel_btn)

        layout.addLayout(buttons)

        self.observe_btn = QPushButton("Observe Vehicle State")
        self.observe_btn.setObjectName("SecondaryCta")
        self.observe_btn.setToolTip(
            "Read-only reconnect: zero HTTP control acquisition and zero propulsion commands."
        )
        self.observe_btn.clicked.connect(self.observe_requested.emit)
        self.observe_btn.hide()
        layout.addWidget(self.observe_btn, alignment=Qt.AlignmentFlag.AlignCenter)

        self.footnote = QLabel(
            "Simulation opens no sockets and sends no hardware traffic. "
            "No physics model is included."
        )
        self.footnote.setObjectName("SmallLabel")
        self.footnote.setWordWrap(True)
        self.footnote.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.footnote)

    def update_state(self, view: PilotViewState) -> bool:
        """Configure card messaging and actions without hide/show click flicker.

        Returns True when visible card content or button state changed.
        """
        state = view.connection_state
        recovery_upper = view.recovery_outcome.upper()
        is_recovery = view.session_mode == "recovery"
        recovery_complete = (
            state == "Recovery/disarm"
            and not view.busy
            and recovery_upper == "CONFIRMED_DISARMED"
        )
        show_progress = False
        show_warning = False
        show_connect = False
        show_simulate = False
        show_retry = False
        show_cancel = False
        show_recovery = False
        connect_text = "Connect to Dory"
        cancel_text = "Cancel (F6)"
        cancel_enabled = view.can_cancel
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
            eyebrow = "RECOVERY UNCONFIRMED" if is_recovery else "LINK UNAVAILABLE"
            if is_recovery and recovery_upper == "NOT_STARTED":
                title = "Recovery failed"
                body = (
                    f"Disarm was not sent. {view.error_detail or view.status_message}"
                )
                warning_text = (
                    "Vehicle physical state UNKNOWN — unavailable is not disarmed."
                )
            elif view.unconfirmed_disarm:
                title = "Unconfirmed disarm"
                body = view.error_detail or view.status_message
                warning_text = (
                    "Vehicle physical state UNKNOWN — recovery did not confirm disarm."
                    if is_recovery
                    else "Vehicle physical state UNKNOWN — unavailable is not disarmed."
                )
            else:
                title = state
                body = view.error_detail or view.status_message
                warning_text = (
                    "Vehicle state UNKNOWN — thrusters may remain engaged. "
                    "Unavailable is not disarmed."
                )
            show_warning = True
            show_retry = view.can_retry
            show_connect = not view.can_retry
            connect_text = "Connect to Dory"
            show_simulate = False
            show_recovery = False
            footnote = (
                "Reconnect (F5) re-establishes the authorized session and checks "
                "vehicle state without automatically arming, disarming, or replaying "
                "commands. Do not handle or disconnect the tether on an actively "
                "propelling Dory."
            )
        elif recovery_complete:
            eyebrow = "RECOVERY COMPLETE"
            title = "Protocol disarm confirmed"
            body = (
                "Recovery sent one disarm request and observed a matching disarmed "
                "heartbeat. Confirm physical vehicle state before starting a new "
                "session."
            )
            warning_text = (
                "Protocol disarm is not independent physical-stop confirmation."
            )
            show_warning = True
            show_connect = True
            connect_text = "Connect to Dory"
            show_simulate = True
            show_cancel = True
            cancel_text = "Close Recovery (F6)"
            cancel_enabled = view.can_cancel
            footnote = (
                "Connect to Dory opens explicit authorization for a fresh normal "
                "session (starts disarmed; never restores prior commands)."
            )
        elif state == "Recovery/disarm":
            eyebrow = "RECOVERY MODE"
            title = (
                "Disarm-only recovery running…"
                if view.busy
                else "Restricted disarm-only session"
            )
            body = view.status_message
            warning_text = (
                "Protocol disarm is not independent physical-stop confirmation."
            )
            show_progress = view.busy
            show_warning = True
            show_cancel = True
            cancel_text = "Cancel (F6)" if view.busy else "Close Recovery (F6)"
            cancel_enabled = view.can_cancel
            footnote = (
                "Recovery cannot arm, move, pitch, or toggle lights. "
                "Close recovery before starting a new normal session."
            )
        else:
            eyebrow = "OPENDORY PILOT"
            title = "Disconnected"
            if recovery_upper == "CONFIRMED_DISARMED":
                body = (
                    "Last recovery result: CONFIRMED_DISARMED (protocol disarm only; "
                    "physical stopping is not independently confirmed). Choose Connect "
                    "to Dory to explicitly authorize a fresh session, or Start Simulation."
                )
            elif recovery_upper == "NOT_STARTED":
                body = (
                    "Last recovery result: disarm was not sent. Physical vehicle state "
                    "UNKNOWN. Choose Connect to Dory for a fresh session or Start Simulation."
                )
            elif view.recovery_outcome:
                body = (
                    f"Last recovery result: {view.recovery_outcome}. "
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
            connect_text = "Connect to Dory"
            show_simulate = True
            show_recovery = False
            footnote = (
                "Launch never arms motors automatically. "
                "Simulation opens no sockets and sends no hardware traffic."
            )

        render_key = (
            eyebrow,
            title,
            body,
            footnote,
            warning_text,
            connect_text,
            cancel_text,
            show_progress,
            show_warning,
            show_connect,
            view.can_connect,
            show_simulate,
            show_retry,
            view.can_retry,
            show_cancel,
            cancel_enabled,
            show_recovery,
            view.can_observe,
        )
        if render_key == self._last_render_key:
            return False
        self._last_render_key = render_key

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
        self.cancel_btn.setEnabled(cancel_enabled)
        self.observe_btn.setVisible(show_recovery)
        self.observe_btn.setEnabled(view.can_observe)
        return True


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


class PreparationBanner(QFrame):
    """Non-obscuring top pill shown over live video during initialization/telemetry."""

    cancel_requested = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("PreparationBanner")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 5, 8, 5)
        layout.setSpacing(10)

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.setFixedWidth(54)
        self.progress.setFixedHeight(5)
        layout.addWidget(self.progress, alignment=Qt.AlignmentFlag.AlignVCenter)

        self.label = QLabel("Preparing session…")
        self.label.setStyleSheet("color: #7DD3FC; font-size: 12px; font-weight: 600;")
        layout.addWidget(self.label, alignment=Qt.AlignmentFlag.AlignVCenter)

        self.cancel_btn = QPushButton("Cancel (F6)")
        self.cancel_btn.setObjectName("GhostButton")
        self.cancel_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.cancel_btn.clicked.connect(self.cancel_requested.emit)
        layout.addWidget(self.cancel_btn, alignment=Qt.AlignmentFlag.AlignVCenter)

    def update_state(self, view: PilotViewState) -> None:
        if view.connection_state == "Requesting telemetry":
            has_sensors = any(
                value is not None
                for value in (
                    view.battery_remaining,
                    view.battery_voltage_mv,
                    view.pressure_abs,
                    view.attitude_raw,
                    view.heading_raw,
                )
            )
            if has_sensors:
                _set_text(self.label, "Finalizing telemetry setup…")
                self.setToolTip(
                    "Telemetry readings are arriving while stream configuration "
                    "finishes before enabling manual controls."
                )
            else:
                _set_text(self.label, "Configuring telemetry streams…")
                self.setToolTip(
                    "Requesting vehicle telemetry streams before starting manual "
                    "controls (may take ~30 s on cold start). Live video stays active."
                )
        elif view.connection_state == "Initializing":
            _set_text(self.label, "Initializing controls…")
            self.setToolTip(
                "Completing control initialization before enabling arming. "
                "Live video stays active."
            )
        else:
            _set_text(self.label, f"{view.connection_state}…")
        self.cancel_btn.setEnabled(view.can_cancel)
        self.adjustSize()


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

        self.battery = BatteryIndicator(self)
        layout.addWidget(self.battery, alignment=Qt.AlignmentFlag.AlignVCenter)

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

        self.battery.update_state(view)
        self.adjustSize()


class CircleCaptureButton(QAbstractButton):
    """Circular 50x50 dark translucent button with crisp vector camera icons."""

    def __init__(self, kind: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._kind = kind  # "photo" | "record"
        self._hovered = False
        self.setFixedSize(50, 50)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)

    def enterEvent(self, event: object) -> None:  # noqa: N802
        self._hovered = True
        self.update()
        super().enterEvent(event)  # type: ignore[arg-type]

    def leaveEvent(self, event: object) -> None:  # noqa: N802
        self._hovered = False
        self.update()
        super().leaveEvent(event)  # type: ignore[arg-type]

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        enabled = self.isEnabled()
        pressed = self.isDown()
        active_rec = self._kind == "record" and self.isChecked()

        if not enabled:
            bg = QColor(14, 19, 25, 165)
            border = QColor(65, 78, 92, 110)
            icon_color = QColor(100, 116, 139, 150)
        elif active_rec:
            bg = QColor(127, 29, 29, 232) if not pressed else QColor(99, 23, 23, 240)
            border = QColor(239, 68, 68, 225)
            icon_color = QColor(255, 255, 255)
        elif pressed:
            bg = QColor(24, 34, 46, 238)
            border = (
                QColor(34, 184, 207, 220)
                if self._kind == "photo"
                else QColor(239, 68, 68, 215)
            )
            icon_color = (
                QColor(255, 255, 255)
                if self._kind == "photo"
                else QColor(248, 113, 113)
            )
        elif self._hovered:
            bg = QColor(28, 39, 52, 228)
            border = (
                QColor(34, 184, 207, 205)
                if self._kind == "photo"
                else QColor(239, 68, 68, 195)
            )
            icon_color = (
                QColor(255, 255, 255)
                if self._kind == "photo"
                else QColor(248, 113, 113)
            )
        else:
            bg = QColor(13, 19, 26, 205)
            border = QColor(148, 163, 184, 105)
            icon_color = (
                QColor(248, 250, 252) if self._kind == "photo" else QColor(239, 68, 68)
            )

        circle = QRectF(1.5, 1.5, self.width() - 3.0, self.height() - 3.0)
        painter.setBrush(bg)
        painter.setPen(QPen(border, 1.5))
        painter.drawEllipse(circle)

        cx, cy = self.width() / 2.0, self.height() / 2.0
        if self._kind == "photo":
            # White camera body + viewfinder bump + lens circle.
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(icon_color)
            painter.drawRoundedRect(QRectF(cx - 11.0, cy - 6.0, 22.0, 14.5), 2.8, 2.8)
            bump = QPolygonF(
                [
                    QPointF(cx - 5.2, cy - 5.5),
                    QPointF(cx - 3.2, cy - 9.0),
                    QPointF(cx + 3.2, cy - 9.0),
                    QPointF(cx + 5.2, cy - 5.5),
                ]
            )
            painter.drawPolygon(bump)
            painter.setBrush(bg)
            painter.drawEllipse(QPointF(cx, cy + 1.2), 4.8, 4.8)
            painter.setBrush(icon_color)
            painter.drawEllipse(QPointF(cx, cy + 1.2), 2.6, 2.6)
        elif active_rec:
            # Red stop square inside red-highlighted circle.
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(248, 113, 113))
            painter.drawRoundedRect(QRectF(cx - 7.5, cy - 7.5, 15.0, 15.0), 2.5, 2.5)
        else:
            # Red video camera body + lens cone.
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(icon_color)
            painter.drawRoundedRect(QRectF(cx - 11.5, cy - 6.5, 16.0, 13.0), 2.6, 2.6)
            cone = QPolygonF(
                [
                    QPointF(cx + 4.8, cy - 2.6),
                    QPointF(cx + 11.5, cy - 6.2),
                    QPointF(cx + 11.5, cy + 6.2),
                    QPointF(cx + 4.8, cy + 2.6),
                ]
            )
            painter.drawPolygon(cone)
        painter.end()


class VideoViewport(QWidget):
    """Composite container hosting VideoCanvas plus positioned HUD overlays."""

    toggle_fullscreen = Signal()
    connect_requested = Signal()
    simulate_requested = Signal()
    retry_requested = Signal()
    cancel_requested = Signal()
    observe_requested = Signal()
    overlay_toggled = Signal(bool)
    photo_requested = Signal()
    record_toggled = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._overlay_enabled = True
        self._fullscreen = False
        self._session_active = False
        self._last_view: Optional[PilotViewState] = None

        self.canvas = VideoCanvas(self)
        self.canvas.double_clicked.connect(self.toggle_fullscreen.emit)

        self.overlay = TelemetryOverlay(self)
        self.state_card = StateCard(self)
        self.state_card.connect_requested.connect(self.connect_requested.emit)
        self.state_card.simulate_requested.connect(self.simulate_requested.emit)
        self.state_card.retry_requested.connect(self.retry_requested.emit)
        self.state_card.cancel_requested.connect(self.cancel_requested.emit)
        self.state_card.observe_requested.connect(self.observe_requested.emit)

        self.prep_banner = PreparationBanner(self)
        self.prep_banner.cancel_requested.connect(self.cancel_requested.emit)
        self.prep_banner.hide()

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

        # Circular icon capture buttons along the right edge.
        self.photo_btn = CircleCaptureButton("photo", self)
        self.photo_btn.setEnabled(False)
        self.photo_btn.setAccessibleName("Take photo")
        self.photo_btn.setToolTip("Take Photo (PNG, no overlays)")
        self.photo_btn.clicked.connect(self.photo_requested.emit)
        self._photo_effect = QGraphicsOpacityEffect(self.photo_btn)
        self._photo_effect.setOpacity(1.0)
        self.photo_btn.setGraphicsEffect(self._photo_effect)
        self._photo_fade = QPropertyAnimation(self._photo_effect, b"opacity", self)
        self._photo_fade.setDuration(400)

        self.record_btn = CircleCaptureButton("record", self)
        self.record_btn.setCheckable(True)
        self.record_btn.setEnabled(False)
        self.record_btn.setAccessibleName("Start recording")
        self.record_btn.setToolTip("Start Recording (MP4, no overlays)")
        self.record_btn.clicked.connect(self.record_toggled.emit)
        self._record_effect = QGraphicsOpacityEffect(self.record_btn)
        self._record_effect.setOpacity(1.0)
        self.record_btn.setGraphicsEffect(self._record_effect)
        self._record_fade = QPropertyAnimation(self._record_effect, b"opacity", self)
        self._record_fade.setDuration(400)

        # Persistent REC badge (never fades while recording is active).
        self.rec_badge = QFrame(self)
        self.rec_badge.setObjectName("RecBadge")
        rec_layout = QHBoxLayout(self.rec_badge)
        rec_layout.setContentsMargins(10, 3, 10, 3)
        self.rec_label = QLabel("● REC 00:00")
        self.rec_label.setStyleSheet(
            "color: #FFFFFF; font-size: 12px; font-weight: 700; "
            'font-family: "Cascadia Mono", "Consolas", monospace;'
        )
        rec_layout.addWidget(self.rec_label)
        self.rec_badge.hide()

        self.setMouseTracking(True)
        self.canvas.setMouseTracking(True)
        self.setMinimumSize(640, 360)

    def show_feedback(self, message: str, is_error: bool = False) -> None:
        """Show transient capture feedback in both windowed and fullscreen modes."""
        color = "#FCA5A5" if is_error else "#E8EEF4"
        self.toast.label.setStyleSheet(
            f"color: {color}; font-size: 12px; font-weight: 600; padding: 4px 12px;"
        )
        self.toast.show_message(message)
        self._reposition()

    def _wake_controls(self) -> None:
        for anim, effect in (
            (self._overlay_btn_fade, self._overlay_btn_effect),
            (self._photo_fade, self._photo_effect),
            (self._record_fade, self._record_effect),
        ):
            anim.stop()
            effect.setOpacity(1.0)
        if self._fullscreen:
            self._idle_timer.start()
        else:
            self._idle_timer.stop()

    def _fade_idle_controls(self) -> None:
        if not self._fullscreen:
            return
        for anim, effect in (
            (self._overlay_btn_fade, self._overlay_btn_effect),
            (self._photo_fade, self._photo_effect),
            (self._record_fade, self._record_effect),
        ):
            anim.stop()
            anim.setStartValue(effect.opacity())
            anim.setEndValue(0.22)
            anim.start()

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
        """Display a new decoded video frame, revealing progressive video immediately."""
        had_frame = self.canvas.has_frame()
        self.canvas.set_frame(image)
        if not had_frame and self.canvas.has_frame() and self._last_view is not None:
            self.update_state(self._last_view)

    def clear_frame(self) -> None:
        """Clear any retained frame when returning to an empty disconnected state."""
        self.canvas.set_frame(None)

    def update_state(self, view: PilotViewState) -> None:
        """Synchronize state card, prep banner, stale banner, overlay, and fullscreen pill."""
        self._last_view = view
        state = view.connection_state
        live_session = state in (
            "Ready/disarmed",
            "Armed",
            "Arming",
            "Disarming",
            "Transition pending",
            "Observing",
        )
        preparing = state in ("Initializing", "Requesting telemetry")
        has_frame = self.canvas.has_frame()
        progressive_video = preparing and has_frame and not view.unconfirmed_disarm
        self._session_active = live_session or progressive_video

        card_changed = self.state_card.update_state(view)
        self.prep_banner.update_state(view)
        self.overlay.update_state(view)
        self.fullscreen_pill.update_state(view)

        show_card = (
            not live_session and not progressive_video
        ) or view.unconfirmed_disarm
        card_visibility_changed = self.state_card.isVisible() != show_card
        self.state_card.setVisible(show_card)
        self.prep_banner.setVisible(progressive_video)

        show_stale = ((live_session or progressive_video) and view.video_stale) or (
            has_frame and not live_session and not progressive_video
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

        # Capture button availability & persistent REC indicator.
        can_capture = self._session_active and view.capture_available
        self.photo_btn.setEnabled(can_capture)
        self.record_btn.setEnabled(can_capture or view.recording_active)
        self.record_btn.setChecked(view.recording_active)
        self.record_btn.setAccessibleName(
            "Stop recording" if view.recording_active else "Start recording"
        )
        self.record_btn.setToolTip(
            "Stop Recording (MP4)"
            if view.recording_active
            else "Start Recording (MP4, no overlays)"
        )
        self.record_btn.update()
        self.rec_badge.setVisible(view.recording_active)
        if view.recording_active:
            total = int(max(0.0, view.recording_elapsed))
            mins, secs = divmod(total, 60)
            drop_txt = f" ({view.recording_dropped}d)" if view.recording_dropped else ""
            _set_text(self.rec_label, f"● REC {mins:02d}:{secs:02d}{drop_txt}")
            self.rec_badge.adjustSize()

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

        self._reposition(relayout_card=card_changed or card_visibility_changed)

    def _reposition(self, *, relayout_card: bool = True) -> None:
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

        # Circular icon capture controls stacked vertically at right-center.
        self.photo_btn.setVisible(self._session_active)
        self.record_btn.setVisible(self._session_active)
        if self._session_active:
            btn_size = self.photo_btn.width()
            spacing = 12
            total_h = btn_size * 2 + spacing
            mid_y = max(top_offset + 44, (h - total_h) // 2)
            x = w - 16 - btn_size
            self.photo_btn.move(x, mid_y)
            self.record_btn.move(x, mid_y + btn_size + spacing)

        # Persistent REC badge sits below the overlay (or at top-left when hidden).
        if self.rec_badge.isVisible():
            self.rec_badge.adjustSize()
            rec_y = (
                top_offset + self.overlay.height() + 8
                if self.overlay.isVisible()
                else top_offset
            )
            self.rec_badge.move(14, rec_y)

        banner_y = top_offset
        if self.prep_banner.isVisible():
            self.prep_banner.adjustSize()
            self.prep_banner.move(
                max(12, (w - self.prep_banner.width()) // 2), banner_y
            )
            banner_y += self.prep_banner.height() + 8

        self.stale_banner.move(max(12, (w - self.stale_banner.width()) // 2), banner_y)

        self.toast.adjustSize()
        self.toast.move(
            max(12, (w - self.toast.width()) // 2),
            max(12, h - self.toast.height() - 22),
        )

        if self.state_card.isVisible():
            max_cw = max(320, w - 32)
            if relayout_card or self.state_card.width() > max_cw:
                self.state_card.setMinimumWidth(0)
                self.state_card.setMaximumWidth(min(620, max_cw))
                self.state_card.adjustSize()
                cw = min(max(self.state_card.width(), min(400, max_cw)), max_cw)
                if (
                    self.state_card.minimumWidth() != cw
                    or self.state_card.maximumWidth() != cw
                ):
                    self.state_card.setFixedWidth(cw)
                    self.state_card.adjustSize()
            cw = self.state_card.width()
            ch = self.state_card.height()
            cx = max(8, (w - cw) // 2)
            cy = max(8, (h - ch) // 2)
            if self.state_card.x() != cx or self.state_card.y() != cy:
                self.state_card.move(cx, cy)

    def resizeEvent(self, event: object) -> None:  # noqa: N802
        del event
        self._reposition()
