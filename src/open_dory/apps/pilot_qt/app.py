"""CLI entrypoint and QMainWindow for the OpenDory Pilot desktop application.

Run ``opendory-pilot`` (or the compatibility alias ``opendory-pilot-qt``);
requires ``open-dory[video,piloting,gui]``. By default opens in a clean
disconnected state with Start Simulation and Connect to Dory actions. Explicit
CLI flags still auto-start as specified. The legacy SDL application remains
available as ``opendory-pilot-legacy`` (``open-dory[video,piloting]``).
"""

from __future__ import annotations

import importlib.util
import json
import logging
import logging.handlers
import math
import queue
import sys
from typing import Any, Optional


def _check_optional_dependencies(*, require_gui: bool = True) -> list[str]:
    required = ["av", "numpy", "pygame"]
    if require_gui:
        required.append("PySide6")
    return [
        name
        for name in required
        if name not in sys.modules and importlib.util.find_spec(name) is None
    ]


def _has_explicit_session_flags(argv: list[str]) -> bool:
    return any(
        arg == "--transport"
        or arg.startswith("--transport=")
        or arg.startswith("--authorize-")
        or arg == "--recovery-only"
        for arg in argv
    )


def create_main_window(coordinator: Any, *, preferences_store: Any) -> Any:
    """Build the QMainWindow (imported lazily so core SDK stays Qt-free)."""
    from PySide6.QtCore import QByteArray, QEvent, Qt
    from PySide6.QtGui import QCloseEvent, QKeyEvent
    from PySide6.QtWidgets import QMainWindow, QVBoxLayout, QWidget

    from open_dory.apps.pilot_qt.dialogs import (
        ConnectDialog,
        MappingsDialog,
        SettingsDialog,
    )
    from open_dory.apps.pilot_qt.video_widget import VideoViewport
    from open_dory.apps.pilot_qt.widgets import (
        ControlDock,
        DiagnosticsDrawer,
        FooterBar,
        HeaderBar,
    )

    class PilotMainWindow(QMainWindow):
        def __init__(self) -> None:
            super().__init__()
            self.coordinator = coordinator
            self._store = preferences_store
            self._fullscreen_active = False

            self.setWindowTitle("OpenDory Pilot")
            self.resize(1240, 820)
            self.setMinimumSize(820, 560)

            prefs = coordinator.prefs
            if prefs.window_geometry:
                self.restoreGeometry(QByteArray(prefs.window_geometry))

            root = QWidget()
            layout = QVBoxLayout(root)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(0)

            self.header = HeaderBar()
            self.viewport = VideoViewport()
            self.control_dock = ControlDock()
            self.footer = FooterBar()
            self.diagnostics = DiagnosticsDrawer()

            layout.addWidget(self.header)
            layout.addWidget(self.viewport, stretch=1)
            layout.addWidget(self.control_dock)
            layout.addWidget(self.footer)
            layout.addWidget(self.diagnostics)
            self.setCentralWidget(root)

            # Apply persisted display preferences (never arm/authority).
            self.viewport.set_overlay_enabled(prefs.show_telemetry_overlay)
            self.viewport.set_show_unvalidated(prefs.show_unvalidated_telemetry)
            self.diagnostics.setVisible(prefs.diagnostics_expanded)
            self.footer.set_diagnostics_expanded(prefs.diagnostics_expanded)

            # Wire signals
            self.header.settings_requested.connect(self._open_settings)
            self.viewport.toggle_fullscreen.connect(self._toggle_fullscreen)
            self.viewport.connect_requested.connect(self._open_connect_dialog)
            self.viewport.simulate_requested.connect(
                lambda: self.coordinator.start_session("simulation")
            )
            self.viewport.retry_requested.connect(self.coordinator.retry)
            self.viewport.cancel_requested.connect(
                self.coordinator.cancel_or_disconnect
            )
            self.viewport.observe_requested.connect(self.coordinator.start_observation)
            self.viewport.overlay_toggled.connect(self._on_overlay_toggled)
            self.viewport.photo_requested.connect(self.coordinator.capture_photo)
            self.viewport.record_toggled.connect(self.coordinator.toggle_recording)

            self.control_dock.mode_selected.connect(self.coordinator.set_mode)
            self.control_dock.lights_toggled.connect(self.coordinator.toggle_led)
            self.control_dock.arm_requested.connect(self.coordinator.request_arm)
            self.control_dock.disarm_requested.connect(self.coordinator.request_disarm)
            self.control_dock.pitch_reset_requested.connect(
                self.coordinator.reset_pitch
            )

            self.footer.mappings_requested.connect(self._open_mappings)
            self.footer.retry_requested.connect(self.coordinator.retry)
            self.footer.cancel_requested.connect(self.coordinator.cancel_or_disconnect)
            self.footer.observe_requested.connect(self.coordinator.start_observation)
            self.footer.diagnostics_toggled.connect(self._on_diagnostics_toggled)

            self.coordinator.state_changed.connect(self._on_state_changed)
            self.coordinator.frame_ready.connect(self.viewport.set_frame)
            self.coordinator.capture_feedback.connect(self.viewport.show_feedback)

            self._on_state_changed(self.coordinator.current_view)

        def _on_state_changed(self, view: Any) -> None:
            if view.connection_state == "Not connected" and view.session_mode == "none":
                self.viewport.clear_frame()
            self.header.update_state(view)
            self.viewport.update_state(view)
            self.control_dock.update_state(view)
            self.footer.update_state(view)
            self.diagnostics.update_state(view)

            suffix = (
                "SIMULATION"
                if view.session_mode == "simulation"
                else (
                    "UDP HARDWARE"
                    if view.session_mode == "manual"
                    else (
                        "OBSERVE ONLY"
                        if view.session_mode == "observation"
                        else (
                            "RECOVERY"
                            if view.session_mode == "recovery"
                            else "Disconnected"
                        )
                    )
                )
            )
            self.setWindowTitle(f"OpenDory Pilot — {suffix}")

        def _on_overlay_toggled(self, enabled: bool) -> None:
            from dataclasses import replace

            updated = replace(self.coordinator.prefs, show_telemetry_overlay=enabled)
            self.coordinator.prefs = updated
            self._store.save(updated)

        def _on_diagnostics_toggled(self, expanded: bool) -> None:
            from dataclasses import replace

            self.diagnostics.setVisible(expanded)
            if expanded:
                self.diagnostics.update_state(self.coordinator.current_view)
            updated = replace(self.coordinator.prefs, diagnostics_expanded=expanded)
            self.coordinator.prefs = updated
            self._store.save(updated)

        def _toggle_fullscreen(self) -> None:
            self._fullscreen_active = not self._fullscreen_active
            if self._fullscreen_active:
                self.header.hide()
                self.control_dock.hide()
                self.footer.hide()
                self.diagnostics.hide()
                self.viewport.set_fullscreen_mode(True)
                self.showFullScreen()
            else:
                self.showNormal()
                self.header.show()
                self.control_dock.show()
                self.footer.show()
                self.diagnostics.setVisible(self.coordinator.prefs.diagnostics_expanded)
                self.viewport.set_fullscreen_mode(False)

        def _open_connect_dialog(self) -> None:
            self.coordinator.input_state.interrupt()
            dialog = ConnectDialog(
                bind_address=self.coordinator.prefs.default_bind_address,
                profile_name=self.coordinator.profile.name,
                enhanced_telemetry=self.coordinator.prefs.enhanced_telemetry,
                parent=self,
            )
            if dialog.exec() == ConnectDialog.DialogCode.Accepted:
                self.coordinator.start_session(
                    dialog.selected_mode(),
                    bind_address=dialog.selected_bind_address(),
                    profile_name=dialog.selected_profile(),
                    enhanced_telemetry=dialog.selected_enhanced_telemetry(),
                )

        def _open_mappings(self) -> None:
            self.coordinator.input_state.interrupt()
            MappingsDialog(parent=self).exec()

        def _open_settings(self) -> None:
            self.coordinator.input_state.interrupt()
            controllers = self.coordinator.list_controllers()
            dialog = SettingsDialog(
                self.coordinator.prefs,
                controllers,
                on_reset=self.coordinator.reset_preferences,
                parent=self,
            )
            if dialog.exec() == SettingsDialog.DialogCode.Accepted:
                prefs = dialog.preferences()
                self.coordinator.update_preferences(prefs)
                self.viewport.set_overlay_enabled(prefs.show_telemetry_overlay)
                self.viewport.set_show_unvalidated(prefs.show_unvalidated_telemetry)
                self.diagnostics.setVisible(prefs.diagnostics_expanded)
                self.footer.set_diagnostics_expanded(prefs.diagnostics_expanded)

        def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
            if event.key() == Qt.Key.Key_F11 and not event.isAutoRepeat():
                self._toggle_fullscreen()
                event.accept()
                return
            if self.coordinator.input_state.key_press(
                event.key(), is_auto_repeat=event.isAutoRepeat()
            ):
                event.accept()
                return
            super().keyPressEvent(event)

        def keyReleaseEvent(self, event: QKeyEvent) -> None:  # noqa: N802
            if self.coordinator.input_state.key_release(
                event.key(), is_auto_repeat=event.isAutoRepeat()
            ):
                event.accept()
                return
            super().keyReleaseEvent(event)

        def changeEvent(self, event: QEvent) -> None:  # noqa: N802
            if event.type() == QEvent.Type.WindowStateChange:
                minimized = bool(self.windowState() & Qt.WindowState.WindowMinimized)
                self.coordinator.input_state.set_minimized(minimized)
            elif event.type() == QEvent.Type.ActivationChange:
                self.coordinator.input_state.set_focused(self.isActiveWindow())
            super().changeEvent(event)

        def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
            from dataclasses import replace

            if not self._fullscreen_active:
                updated = replace(
                    self.coordinator.prefs,
                    window_geometry=bytes(self.saveGeometry().data()),
                )
                self.coordinator.prefs = updated
                self._store.save(updated)
            self.coordinator.input_state.request_quit()
            self.coordinator.close()
            super().closeEvent(event)

    return PilotMainWindow()


def main(argv: Optional[list[str]] = None) -> int:
    """Validate options and optional dependencies, then launch the Qt desktop app."""
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    from open_dory.apps.pilot.app import NonblockingLogHandler, build_parser

    parser = build_parser()
    parser.description = (
        "OpenDory Pilot (Qt desktop shell). By default launches disconnected "
        "with Start Simulation and Connect to Dory actions. Explicit CLI flags "
        "override startup behavior."
    )
    args = parser.parse_args(raw_argv)
    if args.recovery_only:
        from open_dory.recovery import RECOVERY_DISABLED_REASON

        parser.error(RECOVERY_DISABLED_REASON)
    try:
        if args.controller_index < 0:
            raise ValueError("controller index must be nonnegative")
        if args.duration is not None and (
            not math.isfinite(args.duration) or args.duration <= 0
        ):
            raise ValueError("duration must be finite and positive")
        if (
            args.bounds
            and args.profile != "custom"
            or args.profile == "custom"
            and not args.bounds
        ):
            raise ValueError("--bounds and --profile custom must be used together")
    except ValueError as exc:
        parser.error(str(exc))

    missing = _check_optional_dependencies(require_gui=True)
    if missing:
        parser.error(
            f"Missing optional dependencies: {', '.join(missing)}. "
            'Install with: python -m pip install "open-dory[video,piloting,gui]"'
        )

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    from open_dory.apps.pilot._diagnostics import (
        default_log_path,
        log_environment,
        log_sinks,
    )
    from open_dory.apps.pilot_qt.controller import SessionCoordinator, make_profile
    from open_dory.apps.pilot_qt.settings import PreferencesStore
    from open_dory.apps.pilot_qt.theme import STYLESHEET

    path = None if args.no_log_file else args.log_file or default_log_path()
    sinks, actual_path = log_sinks(path)
    records: queue.Queue[Any] = queue.Queue(maxsize=4096)
    handler = NonblockingLogHandler(records)
    root = logging.getLogger()
    previous_handlers, previous_level = root.handlers[:], root.level
    root.handlers = [handler]
    root.setLevel(getattr(logging, args.log_level))
    listener = logging.handlers.QueueListener(records, *sinks)
    listener.start()

    code = 0
    report: dict[str, Any] = {}
    try:
        explicit = _has_explicit_session_flags(raw_argv)
        log_environment(args.transport if explicit else "disconnected")

        profile = None
        if explicit or args.bounds is not None:
            bounds = tuple(args.bounds) if args.bounds is not None else None
            profile = make_profile(
                args.profile,
                bounds=bounds,
                gains=tuple(args.gains),
                deadzones=tuple(args.deadzone),
                exponent=args.exponent,
                pitch_delta=args.pitch_delta,
                pitch_rate=args.pitch_rate,
                pitch_polarity=args.pitch_polarity,
                trigger_deadzone=args.trigger_deadzone,
            )

        app = QApplication([sys.argv[0]])
        app.setApplicationName("OpenDory Pilot")
        app.setOrganizationName("OpenDory")
        app.setStyleSheet(STYLESHEET)

        store = PreferencesStore()
        coordinator = SessionCoordinator(
            preferences=store,
            cli_args=args if explicit else None,
            profile=profile,
            log_file="" if actual_path is None else str(actual_path),
        )
        window = create_main_window(coordinator, preferences_store=store)
        window.show()

        if explicit:
            coordinator.start_from_cli()
        if args.duration is not None:
            QTimer.singleShot(int(args.duration * 1000), window.close)

        code = int(app.exec())
        coordinator.close()
        report = coordinator.build_report(exit_code=code, reason="user_exit")
        report["log_records_dropped"] = handler.dropped
        if args.report:
            try:
                with args.report.open("x", encoding="utf-8") as stream:
                    json.dump(report, stream, indent=2)
            except OSError as exc:
                report["report_error"] = str(exc)
                code = report["exit_code"] = code or 1
                logging.exception("could not write pilot report")
    finally:
        root.handlers, root.level = previous_handlers, previous_level
        while records.full():
            records.get_nowait()
        listener.stop()
        for sink in sinks:
            sink.close()

    return code


if __name__ == "__main__":
    raise SystemExit(main())
