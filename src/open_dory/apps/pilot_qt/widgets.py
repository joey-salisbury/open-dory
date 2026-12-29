"""Header, control dock, footer, and expandable diagnostics drawer widgets."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from open_dory.apps.pilot_qt.controller import PilotViewState
from open_dory.apps.pilot_qt.video_widget import (
    BatteryIndicator,
    _set_property,
    _set_text,
    _status_text_and_tone,
)


class HeaderBar(QFrame):
    """Top bar: title, mode badge, connection/arm status, battery, and settings."""

    settings_requested = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("HeaderBar")
        self.setFixedHeight(52)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 0, 14, 0)
        layout.setSpacing(12)

        self.title = QLabel("OpenDory Pilot")
        self.title.setObjectName("AppTitle")
        layout.addWidget(self.title)

        self.mode_badge = QLabel("OFFLINE")
        self.mode_badge.setObjectName("ModeBadge")
        layout.addWidget(self.mode_badge, alignment=Qt.AlignmentFlag.AlignVCenter)

        layout.addStretch(1)

        self.status_pill = QLabel("○ Not connected")
        self.status_pill.setObjectName("StatusPill")
        layout.addWidget(self.status_pill, alignment=Qt.AlignmentFlag.AlignVCenter)

        self.battery = BatteryIndicator(self)
        layout.addWidget(self.battery, alignment=Qt.AlignmentFlag.AlignVCenter)

        self.settings_btn = QPushButton("Settings")
        self.settings_btn.setObjectName("GhostButton")
        self.settings_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.settings_btn.clicked.connect(self.settings_requested.emit)
        layout.addWidget(self.settings_btn)

    def update_state(self, view: PilotViewState) -> None:
        if view.session_mode == "simulation":
            badge_text, badge_mode = "SIMULATION · SYNTHETIC", "simulation"
        elif view.session_mode == "manual":
            badge_text, badge_mode = "UDP · HARDWARE", "hardware"
        elif view.session_mode == "observation":
            badge_text, badge_mode = "OBSERVE ONLY", "observation"
        elif view.session_mode == "recovery":
            badge_text, badge_mode = "RECOVERY · DISARM ONLY", "recovery"
        else:
            badge_text, badge_mode = "OFFLINE", "offline"
        _set_text(self.mode_badge, badge_text)
        _set_property(self.mode_badge, "mode", badge_mode)

        text, tone = _status_text_and_tone(view)
        _set_text(self.status_pill, text)
        _set_property(self.status_pill, "tone", tone)

        self.battery.update_state(view)


class ControlDock(QFrame):
    """Compact piloting controls beneath the viewport: mode, lights, pitch, arm/disarm."""

    mode_selected = Signal(str)
    lights_toggled = Signal()
    arm_requested = Signal()
    disarm_requested = Signal()
    pitch_reset_requested = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("ControlDock")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 10, 16, 10)
        outer.setSpacing(6)

        row = QHBoxLayout()
        row.setSpacing(14)
        outer.addLayout(row)

        # Fine Control / Cruise segmented selector
        mode_wrap = QHBoxLayout()
        mode_wrap.setSpacing(8)
        mode_label = QLabel("Mode")
        mode_label.setObjectName("MutedLabel")
        mode_wrap.addWidget(mode_label)

        seg = QFrame()
        seg.setObjectName("SegmentedControl")
        seg_layout = QHBoxLayout(seg)
        seg_layout.setContentsMargins(2, 2, 2, 2)
        seg_layout.setSpacing(2)

        self.fine_btn = QPushButton("Fine Control")
        self.fine_btn.setObjectName("SegmentButton")
        self.fine_btn.setCheckable(True)
        self.fine_btn.setChecked(True)
        self.fine_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.fine_btn.setToolTip("Lower movement bounds (Y / M toggles)")
        self.fine_btn.clicked.connect(lambda: self.mode_selected.emit("fine"))
        seg_layout.addWidget(self.fine_btn)

        self.cruise_btn = QPushButton("Cruise")
        self.cruise_btn.setObjectName("SegmentButton")
        self.cruise_btn.setCheckable(True)
        self.cruise_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.cruise_btn.setToolTip("Higher movement bounds (Y / M toggles)")
        self.cruise_btn.clicked.connect(lambda: self.mode_selected.emit("cruise"))
        seg_layout.addWidget(self.cruise_btn)

        mode_wrap.addWidget(seg)
        row.addLayout(mode_wrap)

        # Lighting control
        self.lights_btn = QPushButton("Lights: OFF")
        self.lights_btn.setObjectName("LightButton")
        self.lights_btn.setCheckable(True)
        self.lights_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.lights_btn.setToolTip(
            "Toggle commanded LED state (A / L). No physical acknowledgement."
        )
        self.lights_btn.clicked.connect(self.lights_toggled.emit)
        row.addWidget(self.lights_btn)

        # Target pitch indicator + explicit reset
        self.pitch_reset_btn = QPushButton("Target Pitch · Reset")
        self.pitch_reset_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.pitch_reset_btn.setToolTip(
            "Reset normalized target pitch command (RS click / C). "
            "Commanded value, not a measured physical angle."
        )
        self.pitch_reset_btn.clicked.connect(self.pitch_reset_requested.emit)
        row.addWidget(self.pitch_reset_btn)

        row.addStretch(1)

        # Explicit Arm / Disarm
        self.arm_btn = QPushButton("ARM (Start / Enter)")
        self.arm_btn.setObjectName("ArmButton")
        self.arm_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.arm_btn.setToolTip(
            "Explicitly arm after centering controls (Start / Enter)."
        )
        self.arm_btn.clicked.connect(self.arm_requested.emit)
        row.addWidget(self.arm_btn)

        self.disarm_btn = QPushButton("DISARM (B / Esc)")
        self.disarm_btn.setObjectName("DisarmButton")
        self.disarm_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.disarm_btn.setToolTip("Request explicit disarm (B / Escape).")
        self.disarm_btn.clicked.connect(self.disarm_requested.emit)
        row.addWidget(self.disarm_btn)

        # Actionable guidance line
        self.guidance = QLabel("Start Simulation or Connect to Dory.")
        self.guidance.setObjectName("MutedLabel")
        self.guidance.setWordWrap(True)
        outer.addWidget(self.guidance)

    def update_state(self, view: PilotViewState) -> None:
        self.fine_btn.setEnabled(view.can_switch_mode)
        self.cruise_btn.setEnabled(view.can_switch_mode)
        self.fine_btn.setChecked(view.mode == "fine")
        self.cruise_btn.setChecked(view.mode in ("cruise", "high"))

        if view.commanded_led is True:
            self.lights_btn.setText("Lights: ON (cmd)")
            self.lights_btn.setChecked(True)
        elif view.commanded_led is False:
            self.lights_btn.setText("Lights: OFF (cmd)")
            self.lights_btn.setChecked(False)
        else:
            self.lights_btn.setText("Lights: —")
            self.lights_btn.setChecked(False)
        self.lights_btn.setEnabled(view.can_control_lights)

        self.pitch_reset_btn.setEnabled(view.can_reset_pitch)
        if view.commanded_pitch is not None:
            pct = round(view.commanded_pitch * 100)
            self.pitch_reset_btn.setText(f"Target Pitch {pct:+d}% · Reset")
        else:
            self.pitch_reset_btn.setText("Target Pitch · Reset")

        self.arm_btn.setEnabled(view.can_arm)
        self.disarm_btn.setEnabled(view.can_disarm)

        parts = [view.status_message]
        if view.mode_feedback:
            parts.append(view.mode_feedback)
        elif view.pending_mode:
            parts.append(f"{view.pending_mode.title()} pending: center movement sticks")
        if view.controller_warning:
            parts.append(f"Controller: {view.controller_warning}")
        if view.controls_enabled and not view.led_authorized:
            parts.append("LED permission not granted")
        self.guidance.setText("  |  ".join(p for p in parts if p))


class FooterBar(QFrame):
    """Bottom bar: controller status, mappings dialog, session buttons, diagnostics toggle."""

    mappings_requested = Signal()
    retry_requested = Signal()
    cancel_requested = Signal()
    observe_requested = Signal()
    diagnostics_toggled = Signal(bool)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("FooterBar")
        self.setFixedHeight(42)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 0, 12, 0)
        layout.setSpacing(8)

        self.controller_label = QLabel("● Keyboard")
        self.controller_label.setObjectName("MutedLabel")
        layout.addWidget(self.controller_label)

        self.mappings_btn = QPushButton("Mappings")
        self.mappings_btn.setObjectName("GhostButton")
        self.mappings_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.mappings_btn.clicked.connect(self.mappings_requested.emit)
        layout.addWidget(self.mappings_btn)

        layout.addStretch(1)

        self.retry_btn = QPushButton("Retry (F5)")
        self.retry_btn.setObjectName("GhostButton")
        self.retry_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.retry_btn.clicked.connect(self.retry_requested.emit)
        layout.addWidget(self.retry_btn)

        self.cancel_btn = QPushButton("Disconnect (F6)")
        self.cancel_btn.setObjectName("GhostButton")
        self.cancel_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.cancel_btn.clicked.connect(self.cancel_requested.emit)
        layout.addWidget(self.cancel_btn)

        self.observe_btn = QPushButton("Observe (F7)")
        self.observe_btn.setObjectName("GhostButton")
        self.observe_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.observe_btn.setToolTip(
            "Observation-only reconnect (zero HTTP control acquisition or propulsion commands)."
        )
        self.observe_btn.clicked.connect(self.observe_requested.emit)
        layout.addWidget(self.observe_btn)

        self.capture_error_btn = QPushButton("▲ Capture error")
        self.capture_error_btn.setObjectName("GhostButton")
        self.capture_error_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.capture_error_btn.setStyleSheet(
            "color: #FCA5A5; font-size: 12px; font-weight: 600;"
        )
        self.capture_error_btn.setToolTip(
            "Recent local photo/video capture error — click to open Diagnostics."
        )
        self.capture_error_btn.hide()
        layout.addWidget(self.capture_error_btn)

        self.diag_btn = QPushButton("Diagnostics ▸")
        self.diag_btn.setObjectName("GhostButton")
        self.diag_btn.setCheckable(True)
        self.diag_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.diag_btn.toggled.connect(self._on_diag_toggled)
        self.capture_error_btn.clicked.connect(lambda: self.diag_btn.setChecked(True))
        layout.addWidget(self.diag_btn)

    def _on_diag_toggled(self, checked: bool) -> None:
        self.diag_btn.setText("Diagnostics ▾" if checked else "Diagnostics ▸")
        self.diagnostics_toggled.emit(checked)

    def set_diagnostics_expanded(self, expanded: bool) -> None:
        self.diag_btn.blockSignals(True)
        self.diag_btn.setChecked(expanded)
        self.diag_btn.setText("Diagnostics ▾" if expanded else "Diagnostics ▸")
        self.diag_btn.blockSignals(False)

    def update_state(self, view: PilotViewState) -> None:
        if view.controller_connected:
            self.controller_label.setText(f"● Input: {view.controller_name}")
            self.controller_label.setStyleSheet("color: #98A6B5; font-size: 12px;")
        else:
            self.controller_label.setText(
                f"▲ Input disconnected: {view.controller_name}"
            )
            self.controller_label.setStyleSheet("color: #FCD34D; font-size: 12px;")

        self.retry_btn.setVisible(view.can_retry)
        self.cancel_btn.setVisible(view.can_cancel)
        if view.connection_state in (
            "Connecting",
            "Initializing",
            "Requesting telemetry",
        ) or (view.connection_state == "Recovery/disarm" and view.busy):
            cancel_label = "Cancel (F6)"
        elif view.connection_state == "Recovery/disarm":
            cancel_label = "Close Recovery (F6)"
        else:
            cancel_label = "Disconnect (F6)"
        self.cancel_btn.setText(cancel_label)
        self.observe_btn.setEnabled(view.can_observe)
        self.capture_error_btn.setVisible(bool(view.recording_error))


class DiagnosticsDrawer(QFrame):
    """Expandable raw diagnostics panel (collapsed by default in everyday use)."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("DiagnosticsDrawer")
        self.setMaximumHeight(175)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 8, 14, 10)
        layout.setSpacing(4)

        header = QLabel(
            "DEVELOPER DIAGNOSTICS  (raw commands, freshness, bindings, and log path)"
        )
        header.setObjectName("SmallLabel")
        layout.addWidget(header)

        self.text = QPlainTextEdit()
        self.text.setObjectName("DiagnosticsText")
        self.text.setReadOnly(True)
        self.text.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        layout.addWidget(self.text)

    def update_state(self, view: PilotViewState) -> None:
        if not self.isVisible():
            return
        bounds_txt = (
            f"+/-{'/'.join(str(v) for v in view.bounds_rc)} RC"
            if view.bounds_rc
            else "inactive"
        )
        types_txt = (
            ",".join(view.observed_telemetry_types)
            if view.observed_telemetry_types
            else "none"
        )
        init_txt = view.telemetry_init_status
        if view.telemetry_init_detail:
            init_txt += f" ({view.telemetry_init_detail})"
        lines = [
            f"state={view.connection_state}  session={view.session_mode}  "
            f"phase={view.transition_phase}  hb={view.heartbeat_tuple}  "
            f"observed_armed={view.observed_armed}  "
            f"acq={view.acquisition_outcome}  "
            f"fresh={view.fresh}  revoked={view.revoked}  inhibited={view.movement_inhibited}",
            f"telemetry_init={init_txt}",
            f"observed_types={types_txt}",
            f"messages received={view.messages_received} dropped={view.messages_dropped} "
            f"parse_errors={view.parse_errors}  "
            f"battery_source={view.battery_source} invalid={list(view.battery_invalid_fields)}",
            f"mode={view.mode} (launch={view.launch_profile})  pending={view.pending_mode}  "
            f"bounds={bounds_txt}  pitch_max=+/-{view.pitch_max_rc} RC  pitch_rate={view.pitch_rate:g}/s",
            f"intent={view.intent}  last_rc={view.last_rc}  "
            f"owner={view.owner} (gen={view.authority_generation})",
            f"pitch_cmd={view.commanded_pitch} ch2/ch8={view.pitch_channels}  "
            f"led_cmd={view.commanded_led} (auth={view.led_authorized})",
            f"video frames={view.video_frames} dropped={view.video_dropped} "
            f"decode_errors={view.video_decode_errors} "
            f"age={'n/a' if view.video_age is None else f'{view.video_age:.2f}s'} "
            f"error={view.video_error or 'none'}",
            f"binding={view.binding or 'none'}",
            f"shutdown={view.shutdown_outcome or 'n/a'}  recovery={view.recovery_outcome or 'n/a'}  "
            f"log={view.log_file or 'console only'}",
        ]
        if (
            view.recording_active
            or view.recording_error
            or view.last_capture_summary
            or view.last_capture_path
        ):
            lines.append(
                f"capture active={view.recording_active} "
                f"elapsed={view.recording_elapsed:.1f}s "
                f"dropped={view.recording_dropped} "
                f"summary={view.last_capture_summary or 'n/a'} "
                f"error={view.recording_error or 'none'} "
                f"path={view.last_capture_path or view.recording_path or 'n/a'}"
            )
        if view.cleanup_errors:
            lines.append(f"cleanup_errors={list(view.cleanup_errors)}")
        self.text.setPlainText("\n".join(lines))
