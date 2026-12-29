"""In-app connection authorization, settings, mappings, and About dialogs."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

import open_dory
from open_dory.apps.pilot_qt.controller import ConnectionMode
from open_dory.apps.pilot_qt.settings import PilotPreferences
from open_dory.video.capture import default_capture_dir

_MAPPINGS = (
    ("Surge positive / negative", "Left stick up / down", "W / S"),
    ("Yaw positive / negative", "Left stick right / left", "D / A"),
    ("Heave positive / negative", "Right stick up / down", "R / F"),
    ("Increase / decrease pitch cmd", "Hold RT / LT", "Hold E / Q"),
    ("Center pitch command", "Right-stick click", "C"),
    ("Fine Control / Cruise", "Y", "M"),
    ("Arm (disarmed) / Disarm (armed)", "Start", "Enter"),
    ("Explicit disarm", "B (or Esc)", "Escape"),
    ("Toggle lighting (commanded)", "A", "L"),
    ("Retry connection", "—", "F5"),
    ("Cancel / Disconnect", "—", "F6"),
    ("Observe vehicle state (read-only)", "—", "F7"),
    ("Fullscreen toggle", "—", "F11 (or double-click video)"),
)

_PROFILE_CHOICES = (
    ("fine", "Fine Control (default)"),
    ("cruise", "Cruise (higher speed)"),
    ("acceptance", "Acceptance (commissioning)"),
    ("precision", "Precision"),
    ("normal", "Normal"),
    ("high", "High"),
)


class ConnectDialog(QDialog):
    """Concise, deliberate authorization dialog mapping to SDK connection modes."""

    def __init__(
        self,
        *,
        bind_address: str = "auto",
        profile_name: str = "fine",
        enhanced_telemetry: bool = True,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Connect to Dory")
        self.setMinimumWidth(520)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 16)
        layout.setSpacing(12)

        intro = QLabel(
            "Connect to Dory Wi-Fi and keep the vehicle supervised. "
            "Connecting never arms motors automatically."
        )
        intro.setObjectName("MutedLabel")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        group = QGroupBox("Session mode")
        group_layout = QVBoxLayout(group)
        group_layout.setSpacing(6)

        self._mode_group = QButtonGroup(self)

        self.manual_radio = QRadioButton("Manual piloting")
        self.manual_radio.setChecked(True)
        self._mode_group.addButton(self.manual_radio)
        manual_desc = QLabel("Video, movement, pitch, and lights. Starts disarmed.")
        manual_desc.setObjectName("SmallLabel")
        manual_desc.setWordWrap(True)
        manual_desc.setContentsMargins(25, 0, 0, 6)

        self.observe_radio = QRadioButton("Observation only")
        self._mode_group.addButton(self.observe_radio)
        observe_desc = QLabel("Live video and telemetry. Controls disabled.")
        observe_desc.setObjectName("SmallLabel")
        observe_desc.setWordWrap(True)
        observe_desc.setContentsMargins(25, 0, 0, 6)

        self.recovery_radio = QRadioButton("Recovery / disarm only (disabled)")
        self.recovery_radio.setEnabled(False)
        self._mode_group.addButton(self.recovery_radio)
        recovery_desc = QLabel(
            "Disabled after unexpected propulsion on a disarmed vehicle. "
            "Use Observation only to inspect fresh state without sending commands."
        )
        recovery_desc.setObjectName("SmallLabel")
        recovery_desc.setWordWrap(True)
        recovery_desc.setContentsMargins(25, 0, 0, 2)

        for widget in (
            self.manual_radio,
            manual_desc,
            self.observe_radio,
            observe_desc,
            self.recovery_radio,
            recovery_desc,
        ):
            group_layout.addWidget(widget)
        layout.addWidget(group)

        form = QFormLayout()
        self.profile_combo = QComboBox()
        for key, label in _PROFILE_CHOICES:
            self.profile_combo.addItem(label, key)
        idx = self.profile_combo.findData(profile_name)
        if idx >= 0:
            self.profile_combo.setCurrentIndex(idx)
        form.addRow("Startup profile:", self.profile_combo)
        layout.addLayout(form)

        # Collapsible Advanced section (manual bind address override)
        self.advanced_toggle = QPushButton("Advanced ▸")
        self.advanced_toggle.setObjectName("GhostButton")
        self.advanced_toggle.setCheckable(True)
        self.advanced_toggle.setChecked(False)
        self.advanced_toggle.toggled.connect(self._toggle_advanced)
        layout.addWidget(self.advanced_toggle, alignment=Qt.AlignmentFlag.AlignLeft)

        self.advanced_panel = QWidget()
        adv_layout = QFormLayout(self.advanced_panel)
        adv_layout.setContentsMargins(8, 2, 0, 4)
        self.bind_edit = QLineEdit(bind_address or "auto")
        self.bind_edit.setPlaceholderText("auto (or local IPv4, e.g. 192.168.1.10)")
        self.bind_edit.setToolTip(
            "auto selects the local route to 192.168.1.1 per attempt. "
            "Video SDP still binds 0.0.0.0."
        )
        adv_layout.addRow("Local bind address:", self.bind_edit)
        self.telemetry_check = QCheckBox(
            "Request enhanced telemetry on connect (adds ~30 s; raw/unvalidated)"
        )
        self.telemetry_check.setChecked(enhanced_telemetry)
        adv_layout.addRow(self.telemetry_check)
        note = QLabel(
            "Bind address does not restrict video (SDP uses 0.0.0.0). "
            "Use an isolated network."
        )
        note.setObjectName("SmallLabel")
        note.setWordWrap(True)
        adv_layout.addRow(note)
        self.advanced_panel.setVisible(False)
        layout.addWidget(self.advanced_panel)

        # Visually distinct loss-of-communications warning shown before live
        # propulsion authorization; acknowledging or authorizing does not
        # eliminate the underlying physical risk.
        self.manual_warning = QFrame()
        self.manual_warning.setObjectName("SafetyWarningBox")
        warning_layout = QVBoxLayout(self.manual_warning)
        warning_layout.setContentsMargins(12, 10, 12, 10)
        warning_layout.setSpacing(4)
        self.manual_warning_title = QLabel("WARNING — Loss of communications")
        self.manual_warning_title.setObjectName("SafetyWarningTitle")
        self.manual_warning_label = QLabel(
            "Thrusters may remain engaged if communications are lost. "
            "Automatic disarm recovery is disabled. Reconnecting to an armed "
            "vehicle inhibits movement, pitch, lighting, and arming pending "
            "physical validation; use DISARM (B / Esc) to request manual disarm. "
            "If control acquisition is denied or ambiguous, observation stays "
            "active with controls inhibited. Maintain direct supervision and an "
            "independent means of intervention. Do not retrieve, handle, or "
            "disconnect the tether on an actively propelling Dory to stop it."
        )
        self.manual_warning_label.setObjectName("SafetyWarningBody")
        self.manual_warning_label.setWordWrap(True)
        warning_layout.addWidget(self.manual_warning_title)
        warning_layout.addWidget(self.manual_warning_label)
        layout.addWidget(self.manual_warning)

        self.manual_radio.toggled.connect(self._on_manual_mode_toggled)
        self._on_manual_mode_toggled(self.manual_radio.isChecked())

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        ok_btn = buttons.button(QDialogButtonBox.StandardButton.Ok)
        ok_btn.setText("Authorize && Connect")
        ok_btn.setObjectName("PrimaryButton")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _on_manual_mode_toggled(self, is_manual: bool) -> None:
        self.profile_combo.setEnabled(is_manual)
        self.telemetry_check.setEnabled(is_manual)
        self.manual_warning.setVisible(is_manual)
        self.adjustSize()

    def _toggle_advanced(self, expanded: bool) -> None:
        self.advanced_toggle.setText("Advanced ▾" if expanded else "Advanced ▸")
        self.advanced_panel.setVisible(expanded)
        self.adjustSize()

    def selected_mode(self) -> ConnectionMode:
        if self.observe_radio.isChecked():
            return "udp_observe"
        return "udp_manual"

    def selected_bind_address(self) -> str:
        return self.bind_edit.text().strip() or "auto"

    def selected_profile(self) -> str:
        return str(self.profile_combo.currentData() or "fine")

    def selected_enhanced_telemetry(self) -> bool:
        return self.telemetry_check.isChecked()


class MappingsDialog(QDialog):
    """Discoverable Xbox/SDL gamepad and keyboard control reference."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Control Mappings")
        self.setMinimumSize(640, 420)

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        intro = QLabel(
            "Directions are normalized commands, not guaranteed physical directions. "
            "Opposite movement keys are treated as an interruption. "
            "Pitch is retained commanded offset, not measured angle."
        )
        intro.setObjectName("MutedLabel")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        table = QTableWidget(len(_MAPPINGS), 3)
        table.setHorizontalHeaderLabels(["Action", "Gamepad (SDL Xbox)", "Keyboard"])
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        for row, (action, pad, key) in enumerate(_MAPPINGS):
            table.setItem(row, 0, QTableWidgetItem(action))
            table.setItem(row, 1, QTableWidgetItem(pad))
            table.setItem(row, 2, QTableWidgetItem(key))
        header = table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(table)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)


class SettingsDialog(QDialog):
    """Ordinary UI preferences and About dialog (never persists arm/authority)."""

    def __init__(
        self,
        prefs: PilotPreferences,
        controllers: list[dict[str, Any]],
        *,
        on_reset: Any = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setMinimumWidth(520)
        self._on_reset = on_reset
        self._result_prefs = prefs

        layout = QVBoxLayout(self)
        tabs = QTabWidget()
        layout.addWidget(tabs)

        # Connection tab
        conn_tab = QWidget()
        conn_form = QFormLayout(conn_tab)
        self.bind_edit = QLineEdit(prefs.default_bind_address)
        self.bind_edit.setPlaceholderText("auto")
        conn_form.addRow("Default bind address:", self.bind_edit)
        conn_note = QLabel(
            "auto selects the local IPv4 route to 192.168.1.1 on each attempt. "
            "No OS network settings are ever changed. "
            "UDP authorizations are never persisted."
        )
        conn_note.setObjectName("SmallLabel")
        conn_note.setWordWrap(True)
        conn_form.addRow(conn_note)
        self.telemetry_check = QCheckBox(
            "Request enhanced telemetry during manual piloting (~30 s on hardware)"
        )
        self.telemetry_check.setChecked(prefs.enhanced_telemetry)
        conn_form.addRow(self.telemetry_check)
        tabs.addTab(conn_tab, "Connection")

        # Controls tab
        ctrl_tab = QWidget()
        ctrl_form = QFormLayout(ctrl_tab)
        self.input_combo = QComboBox()
        self.input_combo.addItem("Keyboard", "keyboard")
        self.input_combo.addItem("Gamepad (SDL controller)", "gamepad")
        idx = self.input_combo.findData(prefs.input_source)
        if idx >= 0:
            self.input_combo.setCurrentIndex(idx)
        ctrl_form.addRow("Input source:", self.input_combo)

        self.controller_combo = QComboBox()
        if controllers:
            for item in controllers:
                self.controller_combo.addItem(
                    f"[{item['index']}] {item['name']}", int(item["index"])
                )
        else:
            self.controller_combo.addItem("Index 0 (no SDL gamepad detected)", 0)
        c_idx = self.controller_combo.findData(prefs.controller_index)
        if c_idx >= 0:
            self.controller_combo.setCurrentIndex(c_idx)
        ctrl_form.addRow("Controller:", self.controller_combo)

        self.profile_combo = QComboBox()
        for key, label in _PROFILE_CHOICES:
            self.profile_combo.addItem(label, key)
        p_idx = self.profile_combo.findData(prefs.startup_profile)
        if p_idx >= 0:
            self.profile_combo.setCurrentIndex(p_idx)
        ctrl_form.addRow("Default startup profile:", self.profile_combo)

        ctrl_note = QLabel(
            "Armed state, movement authority, commanded pitch, and LED state are "
            "never saved or restored between sessions."
        )
        ctrl_note.setObjectName("SmallLabel")
        ctrl_note.setWordWrap(True)
        ctrl_form.addRow(ctrl_note)
        tabs.addTab(ctrl_tab, "Controls")

        # Display tab
        disp_tab = QWidget()
        disp_layout = QVBoxLayout(disp_tab)
        self.overlay_check = QCheckBox("Show telemetry overlay by default")
        self.overlay_check.setChecked(prefs.show_telemetry_overlay)
        self.unvalidated_check = QCheckBox(
            "Show raw unvalidated sensor fields (pressure, attitude, heading)"
        )
        self.unvalidated_check.setChecked(prefs.show_unvalidated_telemetry)
        self.diag_check = QCheckBox("Expand developer diagnostics by default")
        self.diag_check.setChecked(prefs.diagnostics_expanded)
        disp_layout.addWidget(self.overlay_check)
        disp_layout.addWidget(self.unvalidated_check)
        disp_layout.addWidget(self.diag_check)
        disp_layout.addStretch(1)
        tabs.addTab(disp_tab, "Display")

        # Capture tab (local PNG snapshots and MP4 recordings)
        cap_tab = QWidget()
        cap_form = QFormLayout(cap_tab)
        dir_row = QHBoxLayout()
        default_dir = str(default_capture_dir())
        self.capture_dir_edit = QLineEdit(prefs.capture_directory or default_dir)
        self.capture_dir_edit.setPlaceholderText(default_dir)
        dir_row.addWidget(self.capture_dir_edit, stretch=1)
        browse_btn = QPushButton("Browse…")
        browse_btn.clicked.connect(self._browse_capture_dir)
        dir_row.addWidget(browse_btn)
        cap_form.addRow("Output folder:", dir_row)

        open_btn = QPushButton("Open Capture Folder")
        open_btn.clicked.connect(self._open_capture_dir)
        cap_form.addRow("", open_btn)

        cap_note = QLabel(
            "Saves native-resolution local PNG photos and MP4 videos without "
            "overlays or onboard vehicle commands. Simulation media files use a "
            "dory_sim_ prefix. Active recording state is never persisted."
        )
        cap_note.setObjectName("SmallLabel")
        cap_note.setWordWrap(True)
        cap_form.addRow(cap_note)
        tabs.addTab(cap_tab, "Capture")

        # About tab (includes LGPLv3 notice for PySide6/Qt)
        about_tab = QWidget()
        about_layout = QVBoxLayout(about_tab)
        about_text = QLabel(
            f"<b>OpenDory Pilot</b> (SDK v{open_dory.__version__})<br><br>"
            "Independent, unofficial Python SDK and desktop reference pilot for the "
            "CHASING DORY underwater ROV. Not affiliated with or endorsed by CHASING."
            "<br><br>"
            "<b>Operating limits:</b> Telemetry and battery readings are raw and "
            "unvalidated. Local cancellation, centered RC, and application closure do "
            "not guarantee physical stopping or disarm. Use an isolated network and "
            "direct supervision.<br><br>"
            "<b>Licensing:</b> OpenDory original code is licensed under MIT. "
            "This optional desktop UI uses <b>PySide6-Essentials</b> (Qt for Python), "
            "licensed under <b>LGPL-3.0-only</b> (or GPL-2.0/3.0), dynamically imported "
            "and not vendored in the OpenDory wheel. See THIRD_PARTY_NOTICES.md for "
            "full dependency notices."
        )
        about_text.setWordWrap(True)
        about_text.setTextFormat(Qt.TextFormat.RichText)
        about_text.setAlignment(Qt.AlignmentFlag.AlignTop)
        about_layout.addWidget(about_text)
        tabs.addTab(about_tab, "About")

        # Bottom buttons
        btn_row = QHBoxLayout()
        reset_btn = QPushButton("Reset to Defaults")
        reset_btn.clicked.connect(self._reset)
        btn_row.addWidget(reset_btn)
        btn_row.addStretch(1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._save_and_accept)
        buttons.rejected.connect(self.reject)
        btn_row.addWidget(buttons)
        layout.addLayout(btn_row)

    def _reset(self) -> None:
        defaults = (
            self._on_reset() if self._on_reset is not None else PilotPreferences()
        )
        self.bind_edit.setText(defaults.default_bind_address)
        self.telemetry_check.setChecked(defaults.enhanced_telemetry)
        idx = self.input_combo.findData(defaults.input_source)
        if idx >= 0:
            self.input_combo.setCurrentIndex(idx)
        c_idx = self.controller_combo.findData(defaults.controller_index)
        if c_idx >= 0:
            self.controller_combo.setCurrentIndex(c_idx)
        p_idx = self.profile_combo.findData(defaults.startup_profile)
        if p_idx >= 0:
            self.profile_combo.setCurrentIndex(p_idx)
        self.overlay_check.setChecked(defaults.show_telemetry_overlay)
        self.unvalidated_check.setChecked(defaults.show_unvalidated_telemetry)
        self.diag_check.setChecked(defaults.diagnostics_expanded)
        self.capture_dir_edit.setText(str(default_capture_dir()))

    def _browse_capture_dir(self) -> None:
        current = self.capture_dir_edit.text().strip() or str(default_capture_dir())
        selected = QFileDialog.getExistingDirectory(
            self, "Choose Capture Folder", current
        )
        if selected:
            self.capture_dir_edit.setText(selected)

    def _open_capture_dir(self) -> None:
        target = Path(
            self.capture_dir_edit.text().strip() or str(default_capture_dir())
        ).expanduser()
        target.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    def _save_and_accept(self) -> None:
        raw_dir = self.capture_dir_edit.text().strip()
        default_str = str(default_capture_dir())
        self._result_prefs = PilotPreferences(
            default_bind_address=self.bind_edit.text().strip() or "auto",
            enhanced_telemetry=self.telemetry_check.isChecked(),
            input_source=str(self.input_combo.currentData() or "keyboard"),
            controller_index=int(self.controller_combo.currentData() or 0),
            startup_profile=str(self.profile_combo.currentData() or "fine"),
            show_telemetry_overlay=self.overlay_check.isChecked(),
            show_unvalidated_telemetry=self.unvalidated_check.isChecked(),
            diagnostics_expanded=self.diag_check.isChecked(),
            capture_directory="" if raw_dir == default_str else raw_dir,
            window_geometry=self._result_prefs.window_geometry,
        )
        self.accept()

    def preferences(self) -> PilotPreferences:
        return self._result_prefs
