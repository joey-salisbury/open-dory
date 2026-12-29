"""Offline tests for the optional Qt OpenDory Pilot shell (sockets blocked)."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from open_dory.apps.pilot_qt import app as qt_app

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")


def test_missing_pyside6_exits_cleanly_before_resources(monkeypatch, capsys):
    monkeypatch.delitem(qt_app.sys.modules, "PySide6", raising=False)
    monkeypatch.setattr(
        qt_app.importlib.util,
        "find_spec",
        lambda name: None if name == "PySide6" else object(),
    )
    with pytest.raises(SystemExit) as error:
        qt_app.main([])
    assert error.value.code == 2
    err = capsys.readouterr().err
    assert "open-dory[video,piloting,gui]" in err
    assert "Traceback" not in err


def test_qt_app_uses_public_sdk_and_not_examples():
    root = Path(qt_app.__file__).parent
    for path in root.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "from examples" not in text, path.name
        assert "from open_dory._" not in text, path.name


def test_cli_explicit_flag_detection():
    assert not qt_app._has_explicit_session_flags([])
    assert not qt_app._has_explicit_session_flags(["--profile", "fine"])
    assert qt_app._has_explicit_session_flags(["--transport", "memory"])
    assert qt_app._has_explicit_session_flags(["--transport=udp"])
    assert qt_app._has_explicit_session_flags(["--authorize-connect"])
    assert qt_app._has_explicit_session_flags(["--recovery-only"])


def _qapp():
    qt_widgets = pytest.importorskip("PySide6.QtWidgets")
    existing = qt_widgets.QApplication.instance()
    if existing is not None:
        return existing
    return qt_widgets.QApplication([])


def _wait_until(app, predicate, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("condition not met before timeout")


def test_preferences_allowlist_and_reset(tmp_path):
    pytest.importorskip("PySide6")
    from PySide6.QtCore import QSettings

    from open_dory.apps.pilot_qt.settings import PilotPreferences, PreferencesStore

    ini = tmp_path / "prefs.ini"
    qsettings = QSettings(str(ini), QSettings.Format.IniFormat)
    store = PreferencesStore(qsettings)
    assert store.load() == PilotPreferences()

    saved = PilotPreferences(
        default_bind_address="192.168.1.42",
        input_source="gamepad",
        controller_index=1,
        startup_profile="cruise",
        show_telemetry_overlay=False,
        show_unvalidated_telemetry=True,
        diagnostics_expanded=True,
    )
    store.save(saved)
    loaded = store.load()
    assert loaded.default_bind_address == "192.168.1.42"
    assert loaded.input_source == "gamepad"
    assert loaded.controller_index == 1
    assert loaded.startup_profile == "cruise"
    assert not loaded.show_telemetry_overlay
    assert loaded.show_unvalidated_telemetry
    assert loaded.diagnostics_expanded

    # Verify forbidden safety keys are never stored.
    text = ini.read_text(encoding="utf-8").lower()
    for forbidden in ("armed", "authority", "token", "pitch", "authorize", "led"):
        assert forbidden not in text

    defaults = store.reset()
    assert defaults == PilotPreferences()
    assert store.load() == PilotPreferences()


def test_qt_input_state_mappings_focus_and_opposite_keys():
    pytest.importorskip("PySide6")
    from PySide6.QtCore import Qt

    from open_dory.apps.pilot_qt.input_qt import GamepadPoll, QtInputState

    state = QtInputState()
    assert state.key_press(Qt.Key.Key_W)
    assert state.key_press(Qt.Key.Key_D)
    assert state.key_press(Qt.Key.Key_R)
    assert state.key_press(Qt.Key.Key_E)
    sample = state.build_sample(source="keyboard", now=10.0)
    assert sample.axes == (1.0, 1.0, 1.0)
    assert sample.pitch_up == 1.0 and sample.pitch_down == 0.0
    assert sample.focused and sample.connected and not sample.interrupted

    # Opposite keys mark sample interrupted.
    state.key_press(Qt.Key.Key_S)
    opp = state.build_sample(source="keyboard", now=10.02)
    assert opp.interrupted

    # Focus loss clears held keys and interrupts.
    state.set_focused(False)
    lost = state.build_sample(source="keyboard", now=10.04)
    assert not lost.focused and lost.interrupted and lost.axes == (0.0, 0.0, 0.0)

    # Gamepad poll integrates with Qt focus and Escape disarm.
    state.set_focused(True)
    state.key_press(Qt.Key.Key_Escape)
    gp = GamepadPoll(
        attached=True,
        interrupted=False,
        axes=(0.5, -0.25, 0.1),
        pitch_up=0.7,
        pitch_down=0.0,
        start=True,
        disarm=False,
        pitch_reset=True,
        led_toggle=True,
        profile_toggle=True,
    )
    gs = state.build_sample(source="gamepad", gamepad=gp, now=10.06)
    assert gs.axes == (0.5, -0.25, 0.1)
    assert gs.pitch_up == 0.7
    assert gs.start and gs.disarm and gs.pitch_reset and gs.led_toggle
    assert gs.profile_toggle and gs.connected and gs.focused

    # Detached gamepad interrupts cleanly.
    detached = state.build_sample(
        source="gamepad",
        gamepad=GamepadPoll(attached=False, interrupted=True),
        now=10.08,
    )
    assert not detached.connected and detached.interrupted


def test_gamepad_backend_displayless_enumeration_and_cleanup():
    pytest.importorskip("PySide6")
    from open_dory.apps.pilot_qt.input_qt import GamepadBackend

    backend = GamepadBackend()
    try:
        assert backend.initialize()
        items = backend.list_controllers()
        assert isinstance(items, list)
        # Opening an absent index must fail explicitly rather than silently fall back.
        with pytest.raises((ValueError, RuntimeError)):
            backend.open(99)
    finally:
        backend.close()


def test_connect_dialog_modes_and_settings_dialog(tmp_path):
    _qapp()
    from open_dory.apps.pilot_qt.dialogs import (
        ConnectDialog,
        MappingsDialog,
        SettingsDialog,
    )
    from open_dory.apps.pilot_qt.settings import PilotPreferences

    dlg = ConnectDialog(bind_address="192.168.1.25", profile_name="fine")
    assert dlg.selected_mode() == "udp_manual"
    assert dlg.selected_bind_address() == "192.168.1.25"
    assert dlg.selected_profile() == "fine"
    dlg.observe_radio.setChecked(True)
    assert dlg.selected_mode() == "udp_observe"
    assert not dlg.profile_combo.isEnabled()
    dlg.recovery_radio.setChecked(True)
    assert dlg.selected_mode() == "udp_recovery"
    dlg.close()

    mdlg = MappingsDialog()
    mdlg.close()

    sdlg = SettingsDialog(PilotPreferences(), [])
    assert sdlg.preferences().startup_profile == "fine"
    sdlg.close()


def test_simulation_lifecycle_controls_stall_safety_and_fullscreen(tmp_path):
    app = _qapp()
    from PySide6.QtCore import QSettings

    from open_dory.apps.pilot_qt.controller import SessionCoordinator
    from open_dory.apps.pilot_qt.settings import PreferencesStore

    store = PreferencesStore(
        QSettings(str(tmp_path / "ui.ini"), QSettings.Format.IniFormat)
    )
    coordinator = SessionCoordinator(preferences=store)
    window = qt_app.create_main_window(coordinator, preferences_store=store)
    try:
        # Option A: launches cleanly into disconnected state.
        view = coordinator.current_view
        assert view.connection_state == "Not connected"
        assert view.session_mode == "none"
        assert not view.controls_enabled
        assert window.viewport.state_card.isVisibleTo(window)

        # Start simulation -> ready/disarmed -> live frame arrives.
        frames = []
        coordinator.frame_ready.connect(frames.append)
        assert coordinator.start_session("simulation")
        _wait_until(
            app,
            lambda: coordinator.current_view.connection_state == "Ready/disarmed"
            and coordinator.current_view.controls_enabled
            and len(frames) >= 1,
        )
        view = coordinator.current_view
        assert view.simulated
        assert view.controls_enabled
        assert view.can_arm and view.can_disarm
        assert view.mode == "fine"
        assert not view.video_stale

        # Arm explicitly via button handler.
        coordinator.request_arm()
        _wait_until(app, lambda: coordinator.current_view.connection_state == "Armed")
        assert coordinator.current_view.observed_armed is True

        # Switch Fine -> Cruise (neutral sticks allowed).
        coordinator.set_mode("cruise")
        coordinator._emit_view_state()
        app.processEvents()
        assert coordinator.current_view.mode == "cruise"

        # Deflect movement after one neutral ARMED tick clears post-arm recovery.
        from PySide6.QtCore import Qt

        coordinator._on_control_tick()
        coordinator.input_state.key_press(Qt.Key.Key_W)
        coordinator._on_control_tick()
        assert coordinator.logic is not None
        assert coordinator.logic.intent[0] > 0
        # Simulate GUI/timer stall past 0.25s control lifetime.
        time.sleep(0.30)
        coordinator._on_control_tick()
        assert coordinator.logic.intent == (0.0, 0.0, 0.0)
        assert coordinator.logic.recovery is True

        # Increase Fine -> Cruise while deflected must remain pending.
        coordinator.input_state.key_release(Qt.Key.Key_W)
        coordinator._on_control_tick()
        coordinator.set_mode("fine")
        coordinator.input_state.key_press(Qt.Key.Key_W)
        coordinator.set_mode("cruise")
        assert coordinator.logic.mode == "fine"
        assert coordinator.logic.pending_mode == "cruise"
        coordinator.input_state.key_release(Qt.Key.Key_W)
        coordinator._on_control_tick()
        assert coordinator.logic.mode == "cruise"
        assert coordinator.logic.pending_mode is None

        # Toggle LED (commanded) and pitch reset.
        coordinator.toggle_led()
        coordinator.reset_pitch()
        coordinator._emit_view_state()
        app.processEvents()
        assert coordinator.current_view.commanded_led is True

        # Fullscreen retains essential connection/arming pill.
        window.show()
        window._toggle_fullscreen()
        app.processEvents()
        assert window.viewport.fullscreen_pill.isVisible()
        assert "ARMED" in window.viewport.fullscreen_pill.status_label.text()
        assert window.header.isHidden()
        window._toggle_fullscreen()
        app.processEvents()
        assert not window.viewport.fullscreen_pill.isVisible()
        assert not window.header.isHidden()

        # Overlay and diagnostics toggles work.
        window._on_overlay_toggled(False)
        window.viewport.set_overlay_enabled(False)
        assert not window.viewport.overlay.isVisible()
        window._on_diagnostics_toggled(True)
        assert window.diagnostics.isVisible()
        assert "owner=" in window.diagnostics.text.toPlainText()

        # Explicit disarm.
        coordinator.request_disarm()
        _wait_until(
            app, lambda: coordinator.current_view.connection_state == "Ready/disarmed"
        )
        assert coordinator.current_view.observed_armed is False

        # Disconnect cleanly.
        coordinator.cancel_or_disconnect()
        _wait_until(
            app, lambda: coordinator.current_view.connection_state == "Not connected"
        )
    finally:
        window.close()
        coordinator.close()


def test_observation_only_and_recovery_modes_mocked(tmp_path):
    app = _qapp()
    from PySide6.QtCore import QSettings

    from open_dory import DoryClient
    from open_dory.apps.pilot_qt.controller import SessionCoordinator
    from open_dory.apps.pilot_qt.settings import PreferencesStore

    created = []

    def create(**kwargs):
        created.append(kwargs)
        # Always force memory transport in offline tests regardless of mode flag.
        client = DoryClient(transport="memory", video=kwargs["video"])
        return client

    store = PreferencesStore(
        QSettings(str(tmp_path / "modes.ini"), QSettings.Format.IniFormat)
    )
    coordinator = SessionCoordinator(
        preferences=store,
        client_factory=create,
    )
    try:
        # Observation-only: authorizes connect only, NO control/propulsion/LED.
        assert coordinator.start_session("udp_observe", bind_address="192.168.1.10")
        _wait_until(
            app, lambda: coordinator.current_view.connection_state == "Observing"
        )
        assert created[-1]["authorize_connect"] is True
        assert created[-1]["video"] is True
        view = coordinator.current_view
        assert view.session_mode == "observation"
        assert not view.controls_enabled
        assert not view.can_arm
        assert not view.can_control_lights
        assert coordinator.logic is None
        coordinator.cancel_or_disconnect()
        _wait_until(
            app, lambda: coordinator.current_view.connection_state == "Not connected"
        )

        # Restricted recovery: connects without video and executes single disarm.
        assert coordinator.start_session("udp_recovery", bind_address="192.168.1.10")
        _wait_until(
            app,
            lambda: coordinator.current_view.recovery_outcome != ""
            and not coordinator.current_view.busy,
        )
        assert created[-1]["authorize_connect"] is True
        assert created[-1]["video"] is False
        assert not coordinator.current_view.controls_enabled
        assert not coordinator.current_view.can_arm
    finally:
        coordinator.close()


def test_namespace_mapping_never_overgrants():
    pytest.importorskip("PySide6")
    from open_dory.apps.pilot_qt.controller import _namespace_for_mode

    sim = _namespace_for_mode(
        "simulation",
        "auto",
        profile_name="fine",
        input_source="keyboard",
        controller_index=0,
    )
    assert sim.transport == "memory" and not sim.authorize_connect

    obs = _namespace_for_mode(
        "udp_observe",
        "auto",
        profile_name="fine",
        input_source="keyboard",
        controller_index=0,
    )
    assert obs.transport == "udp"
    assert (
        obs.authorize_connect
        and not obs.authorize_control
        and not obs.authorize_propulsion
        and not obs.authorize_led
    )

    rec = _namespace_for_mode(
        "udp_recovery",
        "auto",
        profile_name="fine",
        input_source="keyboard",
        controller_index=0,
    )
    assert rec.transport == "udp"
    assert rec.authorize_connect and rec.authorize_control and rec.recovery_only
    assert not rec.authorize_propulsion and not rec.authorize_led

    man = _namespace_for_mode(
        "udp_manual",
        "192.168.1.5",
        profile_name="cruise",
        input_source="gamepad",
        controller_index=1,
    )
    assert man.transport == "udp"
    assert (
        man.authorize_connect
        and man.authorize_control
        and man.authorize_propulsion
        and man.authorize_led
    )
    assert man.bind_address == "192.168.1.5"
    assert man.profile == "cruise"
    assert man.input == "gamepad" and man.controller_index == 1


def test_stale_video_and_failure_states_in_viewport(tmp_path):
    _qapp()
    from open_dory.apps.pilot_qt.controller import PilotViewState
    from open_dory.apps.pilot_qt.video_widget import VideoViewport

    viewport = VideoViewport()
    viewport.resize(960, 540)

    # Stale video while connected shows explicit banner.
    viewport.update_state(
        PilotViewState(
            connection_state="Ready/disarmed",
            session_mode="simulation",
            controls_enabled=True,
            video_age=4.2,
            video_stale=True,
        )
    )
    assert not viewport.stale_banner.isHidden()
    assert "STALE VIDEO" in viewport.stale_banner.text()

    # Connection failed shows warning and recovery/retry controls.
    viewport.update_state(
        PilotViewState(
            connection_state="Connection failed",
            session_mode="manual",
            error_detail="route unavailable",
            can_connect=True,
            can_retry=True,
            can_recover=True,
        )
    )
    assert not viewport.state_card.isHidden()
    assert "UNKNOWN" in viewport.state_card.warning.text()
    assert not viewport.state_card.retry_btn.isHidden()
    assert not viewport.state_card.recovery_btn.isHidden()
    viewport.close()


def _human_click(app, widget, hold_seconds: float = 0.15) -> None:
    """Press, pump the Qt event loop across multiple UI timer ticks, then release."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    QTest.mousePress(widget, Qt.MouseButton.LeftButton)
    deadline = time.monotonic() + hold_seconds
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.005)
    QTest.mouseRelease(widget, Qt.MouseButton.LeftButton)
    app.processEvents()


def test_ui_human_paced_buttons_and_keyboard_events(tmp_path):
    app = _qapp()
    from PySide6.QtCore import QSettings, Qt
    from PySide6.QtTest import QTest

    from open_dory.apps.pilot_qt.controller import SessionCoordinator
    from open_dory.apps.pilot_qt.settings import PreferencesStore

    store = PreferencesStore(
        QSettings(str(tmp_path / "ui_clicks.ini"), QSettings.Format.IniFormat)
    )
    coordinator = SessionCoordinator(preferences=store)
    window = qt_app.create_main_window(coordinator, preferences_store=store)
    try:
        window.show()
        app.processEvents()

        # Regression test: a 150ms human-paced click spans >2 ticks of the 66ms UI timer.
        _human_click(app, window.viewport.state_card.simulate_btn)
        _wait_until(
            app,
            lambda: coordinator.current_view.connection_state == "Ready/disarmed"
            and coordinator.current_view.can_arm
            and window.control_dock.arm_btn.isEnabled()
            and not window.viewport.state_card.isVisible(),
        )
        assert coordinator.current_view.simulated
        assert coordinator.current_view.session_mode == "simulation"

        # Click real ControlDock buttons (no direct controller calls).
        _human_click(app, window.control_dock.arm_btn, hold_seconds=0.09)
        _wait_until(app, lambda: coordinator.current_view.connection_state == "Armed")

        _human_click(app, window.control_dock.cruise_btn, hold_seconds=0.09)
        _wait_until(app, lambda: coordinator.current_view.mode == "cruise")

        _human_click(app, window.control_dock.lights_btn, hold_seconds=0.09)
        _wait_until(app, lambda: coordinator.current_view.commanded_led is True)

        # Verify Qt keyPress / keyRelease events drive PilotInputState.
        QTest.keyPress(window, Qt.Key.Key_W)
        assert coordinator.input_state.build_sample(source="keyboard").axes[0] == 1.0
        QTest.keyRelease(window, Qt.Key.Key_W)
        assert coordinator.input_state.build_sample(source="keyboard").axes[0] == 0.0

        # Escape key disarms via real event handling.
        QTest.keyPress(window, Qt.Key.Key_Escape)
        coordinator._on_control_tick()
        QTest.keyRelease(window, Qt.Key.Key_Escape)
        _wait_until(
            app, lambda: coordinator.current_view.connection_state == "Ready/disarmed"
        )

        # Re-arm and disarm through the explicit Disarm button.
        _human_click(app, window.control_dock.arm_btn, hold_seconds=0.09)
        _wait_until(app, lambda: coordinator.current_view.connection_state == "Armed")
        _human_click(app, window.control_dock.disarm_btn, hold_seconds=0.09)
        _wait_until(
            app, lambda: coordinator.current_view.connection_state == "Ready/disarmed"
        )

        # Disconnect through Footer button.
        _human_click(app, window.footer.cancel_btn, hold_seconds=0.09)
        _wait_until(
            app, lambda: coordinator.current_view.connection_state == "Not connected"
        )
    finally:
        window.close()
        coordinator.close()


def test_ui_connect_button_opens_dialog_without_hardware(monkeypatch, tmp_path):
    app = _qapp()
    from PySide6.QtCore import QSettings

    from open_dory import DoryClient
    from open_dory.apps.pilot_qt import dialogs
    from open_dory.apps.pilot_qt.controller import SessionCoordinator
    from open_dory.apps.pilot_qt.settings import PreferencesStore

    created = []

    def mock_client(**kwargs):
        created.append(kwargs)
        return DoryClient(transport="memory", video=kwargs["video"])

    opened = []

    def fake_exec(self):
        opened.append(self.windowTitle())
        self.observe_radio.setChecked(True)
        self.bind_edit.setText("192.168.1.33")
        return dialogs.ConnectDialog.DialogCode.Accepted

    monkeypatch.setattr(dialogs.ConnectDialog, "exec", fake_exec)

    store = PreferencesStore(
        QSettings(str(tmp_path / "connect_btn.ini"), QSettings.Format.IniFormat)
    )
    coordinator = SessionCoordinator(preferences=store, client_factory=mock_client)
    window = qt_app.create_main_window(coordinator, preferences_store=store)
    try:
        window.show()
        app.processEvents()
        _human_click(app, window.viewport.state_card.connect_btn, hold_seconds=0.15)
        _wait_until(
            app, lambda: coordinator.current_view.connection_state == "Observing"
        )
        assert opened == ["Connect to Dory"]
        assert created[-1]["authorize_connect"] is True
        assert created[-1]["video"] is True
        assert coordinator.current_view.session_mode == "observation"
        assert not coordinator.current_view.controls_enabled
    finally:
        window.close()
        coordinator.close()


def test_gamepad_poll_mapping_and_hotplug_events():
    pytest.importorskip("PySide6")
    from types import SimpleNamespace

    from open_dory.apps.pilot_qt.input_qt import GamepadBackend

    axis_values = {
        1: -16384,  # LEFTY up (negative in SDL -> +0.5 surge)
        3: 16384,  # RIGHTY down (positive in SDL -> -0.5 heave)
        0: 32767,  # LEFTX right (+1.0 yaw)
        5: 16384,  # TRIGGERRIGHT (+0.5 pitch up)
        4: 0,  # TRIGGERLEFT (0.0 pitch down)
    }
    button_values = {
        6: 1,  # START
        1: 0,  # B
        8: 1,  # RIGHTSTICK
        0: 1,  # A
        3: 1,  # Y
    }
    events = []

    class FakeDevice:
        def __init__(self):
            self._attached = True

        def attached(self):
            return self._attached

        def get_axis(self, code):
            return axis_values[code]

        def get_button(self, code):
            return button_values[code]

        def quit(self):
            pass

    fake_pg = SimpleNamespace(
        CONTROLLERDEVICEREMOVED=100,
        CONTROLLERDEVICEREMAPPED=101,
        CONTROLLER_AXIS_LEFTX=0,
        CONTROLLER_AXIS_LEFTY=1,
        CONTROLLER_AXIS_RIGHTY=3,
        CONTROLLER_AXIS_TRIGGERLEFT=4,
        CONTROLLER_AXIS_TRIGGERRIGHT=5,
        CONTROLLER_BUTTON_A=0,
        CONTROLLER_BUTTON_B=1,
        CONTROLLER_BUTTON_Y=3,
        CONTROLLER_BUTTON_START=6,
        CONTROLLER_BUTTON_RIGHTSTICK=8,
        event=SimpleNamespace(get=lambda: list(events)),
        joystick=None,
        display=None,
        quit=lambda: None,
    )

    backend = GamepadBackend()
    backend._pg = fake_pg
    backend._initialized = True
    dev = FakeDevice()
    backend._device = dev

    poll = backend.poll()
    assert poll.attached and not poll.interrupted
    assert poll.axes[0] == pytest.approx(0.5)
    assert poll.axes[1] == pytest.approx(-0.5, abs=1e-3)
    assert poll.axes[2] == pytest.approx(1.0)
    assert poll.pitch_up == pytest.approx(0.5, abs=1e-3)
    assert poll.pitch_down == 0.0
    assert poll.start and not poll.disarm and poll.pitch_reset
    assert poll.led_toggle and poll.profile_toggle

    # Removal event marks poll interrupted.
    events.append(SimpleNamespace(type=fake_pg.CONTROLLERDEVICEREMOVED))
    removed = backend.poll()
    assert removed.interrupted
    events.clear()

    # Detached controller marks attached=False and interrupted=True.
    dev._attached = False
    detached = backend.poll()
    assert not detached.attached and detached.interrupted


def test_sys_status_battery_fallback_and_diagnostics(tmp_path):
    _qapp()
    from types import SimpleNamespace

    from PySide6.QtCore import QSettings

    from open_dory.apps.pilot_qt.controller import SessionCoordinator
    from open_dory.apps.pilot_qt.settings import PreferencesStore
    from open_dory.apps.pilot_qt.widgets import DiagnosticsDrawer
    from open_dory.telemetry import (
        BatteryStatus,
        Observation,
        SystemStatus,
        TelemetrySnapshot,
    )

    store = PreferencesStore(
        QSettings(str(tmp_path / "batt.ini"), QSettings.Format.IniFormat)
    )
    coord = SessionCoordinator(preferences=store)
    try:
        mock_client = SimpleNamespace(
            status=SimpleNamespace(
                messages_received=42, messages_dropped=3, parse_errors=0
            ),
            video=SimpleNamespace(health=None),
            capabilities={},
            telemetry=TelemetrySnapshot(
                battery=Observation(
                    value=BatteryStatus(
                        voltages=(65535,),
                        current_battery=-1,
                        battery_remaining=-1,
                        current_consumed=-1,
                    ),
                    received_at=10.0,
                    age=0.2,
                    fresh=True,
                    simulated=False,
                    present_fields=("battery_remaining",),
                    invalid_fields=("battery_remaining", "current_battery", "voltages"),
                ),
                system_status=Observation(
                    value=SystemStatus(
                        voltage_battery=11850, current_battery=200, battery_remaining=74
                    ),
                    received_at=10.0,
                    age=0.1,
                    fresh=True,
                    simulated=False,
                    present_fields=("voltage_battery", "battery_remaining"),
                ),
            ),
        )
        coord._connection = SimpleNamespace(
            client=mock_client,
            video=None,
            busy=False,
            blocked=False,
            observation_only=True,
            recovery=False,
            session_ready=True,
            state="Observing",
            error="",
            binding={"requested": "auto"},
            result={},
            cleanup_errors=[],
        )
        coord._active_mode = "udp_observe"
        view = coord._build_view_state()
        assert view.battery_remaining == 74
        assert view.battery_voltage_mv == 11850
        assert view.battery_source == "SYS_STATUS"
        assert view.battery_fresh is True
        assert view.messages_received == 42
        assert view.messages_dropped == 3

        drawer = DiagnosticsDrawer()
        drawer.show()
        drawer.update_state(view)
        text = drawer.text.toPlainText()
        assert "messages received=42 dropped=3 parse_errors=0" in text
        assert "battery_source=SYS_STATUS" in text
        drawer.close()
    finally:
        coord._connection = None
        coord.close()


def test_simplified_overlay_fullscreen_hud_and_connect_dialog():
    _qapp()
    from open_dory.apps.pilot_qt.controller import PilotViewState
    from open_dory.apps.pilot_qt.dialogs import ConnectDialog
    from open_dory.apps.pilot_qt.video_widget import VideoViewport

    vp = VideoViewport()
    vp.resize(1200, 700)
    vp.set_fullscreen_mode(True)

    # Ordinary manual hardware fullscreen hides UDP HARDWARE badge.
    hw_view = PilotViewState(
        connection_state="Armed",
        session_mode="manual",
        controls_enabled=True,
        observed_armed=True,
        commanded_pitch=0.25,
        pitch_channels=(1525, 1512),
        commanded_led=False,
        mode="fine",
        battery_remaining=80,
        battery_fresh=True,
        video_age=0.05,
        video_stale=False,
    )
    vp.update_state(hw_view)
    assert vp.fullscreen_pill.mode_badge.isHidden()
    assert "ARMED" in vp.fullscreen_pill.status_label.text()
    assert "80%" in vp.fullscreen_pill.battery.label.text()
    assert vp.overlay._pitch_key.text() == "Target Pitch"
    assert vp.overlay.pitch_val.text() == "+25%"
    assert "not a measured physical angle" in vp.overlay._pitch_key.toolTip()
    assert not hasattr(vp.overlay, "pitch_ch_val")
    assert not hasattr(vp.overlay, "vid_val")

    # Switching mode in fullscreen triggers transient toast.
    vp.update_state(
        PilotViewState(**{**hw_view.__dict__, "mode": "cruise", "commanded_led": True})
    )
    assert not vp.toast.isHidden()
    assert "Cruise" in vp.toast.label.text()
    assert vp.toast._hide_timer.isActive()

    # Simulation fullscreen ALWAYS retains unmistakable SIMULATION badge.
    vp.update_state(
        PilotViewState(
            **{**hw_view.__dict__, "session_mode": "simulation", "simulated": True}
        )
    )
    assert not vp.fullscreen_pill.mode_badge.isHidden()
    assert "SIMULATION" in vp.fullscreen_pill.mode_badge.text()

    # Stale video warning remains visible in fullscreen.
    vp.update_state(PilotViewState(**{**hw_view.__dict__, "video_stale": True}))
    assert not vp.stale_banner.isHidden()
    vp.close()

    # ConnectDialog hides manual bind address under Advanced and omits raw RC bounds.
    dlg = ConnectDialog()
    assert dlg.advanced_panel.isHidden()
    dlg.advanced_toggle.setChecked(True)
    assert not dlg.advanced_panel.isHidden()
    labels = [dlg.profile_combo.itemText(i) for i in range(dlg.profile_combo.count())]
    assert all(
        "RC" not in lbl and "120" not in lbl and "400" not in lbl for lbl in labels
    )
    dlg.close()


def test_initialize_with_telemetry_ordering_and_failures():
    pytest.importorskip("PySide6")
    from types import SimpleNamespace

    from open_dory.apps.pilot_qt.controller import _initialize_with_telemetry
    from open_dory.exceptions import AuthorizationRequiredError, ConnectionLostError
    from open_dory.motors import ControlConfig

    def make_client(cfg_effect=None, state="CONNECTED", init="READY", native=True):
        order = []
        client = SimpleNamespace(
            status=SimpleNamespace(
                state=state, native_connected=native, initialization=init
            ),
            connect=lambda: order.append("connect"),
            initialize_control=lambda **kw: order.append(("init", kw)),
            configure_telemetry=lambda profile="rich", **kw: (
                order.append(("telemetry", profile)),
                (
                    (_ for _ in ()).throw(cfg_effect)
                    if cfg_effect is not None
                    else SimpleNamespace(
                        requests_sent=40,
                        observed_messages=("HEARTBEAT", "BATTERY_STATUS"),
                    )
                ),
            )[1],
            motors=SimpleNamespace(
                start=lambda cfg, **kw: order.append(("motors", kw))
            ),
        )
        return client, order

    # Normal ordering: connect -> initialize_control -> configure_telemetry -> motors.start
    c, order = make_client()
    conn = SimpleNamespace(state="Initializing", result={})
    _initialize_with_telemetry(
        c, ControlConfig(), authorize_led=True, enhanced_telemetry=True, connection=conn
    )
    assert [x if isinstance(x, str) else x[0] for x in order] == [
        "connect",
        "init",
        "telemetry",
        "motors",
    ]
    assert conn.result["telemetry_init"]["status"] == "configured"
    assert conn.result["telemetry_init"]["requests_sent"] == 40

    # Skipped by preference: configure_telemetry not called, motors still start.
    c, order = make_client()
    conn = SimpleNamespace(state="Initializing", result={})
    _initialize_with_telemetry(
        c,
        ControlConfig(),
        authorize_led=True,
        enhanced_telemetry=False,
        connection=conn,
    )
    assert [x if isinstance(x, str) else x[0] for x in order] == [
        "connect",
        "init",
        "motors",
    ]
    assert conn.result["telemetry_init"]["status"] == "skipped"

    # Optional telemetry TimeoutError while healthy still allows piloting.
    c, order = make_client(cfg_effect=TimeoutError("stream timeout"))
    conn = SimpleNamespace(state="Initializing", result={})
    _initialize_with_telemetry(
        c, ControlConfig(), authorize_led=True, enhanced_telemetry=True, connection=conn
    )
    assert conn.result["telemetry_init"]["status"] == "failed"
    assert any(isinstance(x, tuple) and x[0] == "motors" for x in order)

    # Substantive connection/authorization failures MUST propagate without starting motors.
    for exc in (ConnectionLostError("lost"), AuthorizationRequiredError("denied")):
        c, order = make_client(cfg_effect=exc)
        with pytest.raises(type(exc)):
            _initialize_with_telemetry(
                c, ControlConfig(), authorize_led=True, enhanced_telemetry=True
            )
        assert not any(isinstance(x, tuple) and x[0] == "motors" for x in order)

    # Session no longer healthy after error must also propagate.
    c, order = make_client(cfg_effect=RuntimeError("boom"), state="FAILED")
    with pytest.raises(RuntimeError, match="boom"):
        _initialize_with_telemetry(
            c, ControlConfig(), authorize_led=True, enhanced_telemetry=True
        )
    assert not any(isinstance(x, tuple) and x[0] == "motors" for x in order)


def test_simulation_receives_rich_telemetry_and_skip_preference(tmp_path):
    app = _qapp()
    from PySide6.QtCore import QSettings

    from open_dory.apps.pilot_qt.controller import SessionCoordinator
    from open_dory.apps.pilot_qt.settings import PilotPreferences, PreferencesStore

    store = PreferencesStore(
        QSettings(str(tmp_path / "tel.ini"), QSettings.Format.IniFormat)
    )
    assert store.load().enhanced_telemetry is True
    store.save(PilotPreferences(enhanced_telemetry=False))
    assert store.load().enhanced_telemetry is False
    assert store.reset().enhanced_telemetry is True

    coord = SessionCoordinator(preferences=store)
    try:
        # Default enhanced_telemetry=True streams synthetic rich observations.
        assert coord.start_session("simulation")
        _wait_until(
            app,
            lambda: coord.current_view.connection_state == "Ready/disarmed"
            and coord.current_view.battery_remaining is not None,
        )
        view = coord.current_view
        assert view.telemetry_init_status == "configured"
        assert view.battery_remaining == 80
        assert view.battery_voltage_mv == 12000
        assert view.battery_source == "BATTERY_STATUS"
        assert view.pressure_abs is not None
        assert view.attitude_raw is not None
        assert "BATTERY_STATUS" in view.observed_telemetry_types
        assert "ATTITUDE" in view.observed_telemetry_types
        assert "SCALED_PRESSURE" in view.observed_telemetry_types

        coord.cancel_or_disconnect()
        _wait_until(app, lambda: coord.current_view.connection_state == "Not connected")

        # Explicit skip omits configure_telemetry while still reaching Ready/disarmed.
        assert coord.start_session("simulation", enhanced_telemetry=False)
        _wait_until(
            app, lambda: coord.current_view.connection_state == "Ready/disarmed"
        )
        skipped = coord.current_view
        assert skipped.telemetry_init_status == "skipped"
        assert skipped.battery_remaining is None
        assert "HEARTBEAT" in skipped.observed_telemetry_types
        assert "BATTERY_STATUS" not in skipped.observed_telemetry_types
    finally:
        coord.close()


def test_observation_only_never_configures_telemetry(tmp_path):
    app = _qapp()
    from PySide6.QtCore import QSettings

    from open_dory import DoryClient
    from open_dory.apps.pilot_qt.controller import SessionCoordinator
    from open_dory.apps.pilot_qt.settings import PreferencesStore

    calls = []

    def create(**kwargs):
        client = DoryClient(transport="memory", video=kwargs["video"])
        orig_init = client.initialize_control
        orig_cfg = client.configure_telemetry
        orig_start = client.motors.start

        def wrapped_init(**kw):
            calls.append("init")
            return orig_init(**kw)

        def wrapped_cfg(*a, **kw):
            calls.append("configure_telemetry")
            return orig_cfg(*a, **kw)

        def wrapped_start(*a, **kw):
            calls.append("motors_start")
            return orig_start(*a, **kw)

        client.initialize_control = wrapped_init  # type: ignore[method-assign]
        client.configure_telemetry = wrapped_cfg  # type: ignore[method-assign]
        client.motors.start = wrapped_start  # type: ignore[method-assign]
        return client

    store = PreferencesStore(
        QSettings(str(tmp_path / "obs.ini"), QSettings.Format.IniFormat)
    )
    coord = SessionCoordinator(preferences=store, client_factory=create)
    try:
        assert coord.start_session("udp_observe", bind_address="192.168.1.10")
        _wait_until(app, lambda: coord.current_view.connection_state == "Observing")
        assert calls == []
        assert coord.current_view.telemetry_init_status == "not_requested"
        assert not coord.current_view.controls_enabled
    finally:
        coord.close()


def test_progressive_video_loading_states_and_cancel():
    _qapp()
    from PySide6.QtGui import QImage

    from open_dory.apps.pilot_qt.controller import PilotViewState
    from open_dory.apps.pilot_qt.video_widget import VideoViewport
    from open_dory.apps.pilot_qt.widgets import ControlDock

    vp = VideoViewport()
    dock = ControlDock()
    vp.resize(1100, 650)

    # Before first frame: StateCard is visible, PrepBanner is hidden.
    req_view = PilotViewState(
        connection_state="Requesting telemetry",
        session_mode="manual",
        telemetry_init_status="requesting",
        can_cancel=True,
        can_connect=False,
        controls_enabled=False,
        can_arm=False,
        video_stale=True,
    )
    vp.update_state(req_view)
    dock.update_state(req_view)
    assert not vp.state_card.isHidden()
    assert vp.prep_banner.isHidden()
    assert not dock.arm_btn.isEnabled()
    assert "Target Pitch" in dock.pitch_reset_btn.text()

    # Once a live frame arrives during Requesting telemetry, show video unobscured!
    img = QImage(320, 180, QImage.Format.Format_RGB32)
    img.fill(0xFF102030)
    live_req = PilotViewState(
        **{**req_view.__dict__, "video_age": 0.05, "video_stale": False}
    )
    vp.update_state(live_req)
    vp.set_frame(img)
    assert vp.state_card.isHidden()
    assert not vp.prep_banner.isHidden()
    assert "Configuring telemetry streams" in vp.prep_banner.label.text()
    assert vp.canvas._dimmed is False
    assert vp.overlay.batt_val.text() == "Loading…"
    assert vp.overlay.press_val.text() == "Loading…"
    assert not vp.prep_banner.cancel_btn.isHidden()

    # Once readings are already populated during Requesting telemetry, status must not say "Loading telemetry".
    populated_req = PilotViewState(
        **{
            **live_req.__dict__,
            "battery_remaining": 75,
            "battery_voltage_mv": 11900,
            "battery_fresh": True,
            "pressure_abs": 1022.7,
            "pressure_fresh": True,
        }
    )
    vp.update_state(populated_req)
    assert "Finalizing telemetry setup" in vp.prep_banner.label.text()
    assert "75%" in vp.overlay.batt_val.text()

    # Clicking cancel emits cancel_requested.
    cancelled = []
    vp.cancel_requested.connect(lambda: cancelled.append(True))
    vp.prep_banner.cancel_btn.click()
    assert cancelled == [True]

    # Connection failure restores StateCard and dims retained imagery.
    vp.update_state(
        PilotViewState(
            connection_state="Connection failed",
            session_mode="manual",
            error_detail="lost link",
            can_connect=True,
            can_retry=True,
            can_recover=True,
        )
    )
    assert not vp.state_card.isHidden()
    assert vp.prep_banner.isHidden()
    assert vp.canvas._dimmed is True

    dock.close()
    vp.close()


def test_battery_indicator_states_and_provenance_tooltip():
    _qapp()
    from open_dory.apps.pilot_qt.controller import PilotViewState
    from open_dory.apps.pilot_qt.video_widget import BatteryIndicator

    ind = BatteryIndicator()

    # Unavailable
    ind.update_state(PilotViewState())
    assert ind.label.text() == "—"
    assert "No battery telemetry" in ind.toolTip()

    # Loading
    ind.update_state(
        PilotViewState(
            connection_state="Requesting telemetry",
            telemetry_init_status="requesting",
        )
    )
    assert ind.label.text() == "Loading…"
    assert "Loading" in ind.toolTip()

    # Live reading with voltage and source
    ind.update_state(
        PilotViewState(
            connection_state="Ready/disarmed",
            simulated=False,
            battery_remaining=64,
            battery_voltage_mv=11850,
            battery_source="BATTERY_STATUS",
            battery_age=0.4,
            battery_fresh=True,
        )
    )
    assert ind.label.text() == "64%*"
    tip = ind.toolTip()
    assert "11.85 V" in tip and "BATTERY_STATUS" in tip and "unvalidated" in tip
    assert "SIMULATED" not in tip

    # Simulated reading is unmistakably marked synthetic in tooltip
    ind.update_state(
        PilotViewState(
            connection_state="Ready/disarmed",
            simulated=True,
            battery_remaining=80,
            battery_voltage_mv=12000,
            battery_source="BATTERY_STATUS",
            battery_age=0.2,
            battery_fresh=True,
        )
    )
    assert "SIMULATED" in ind.toolTip()

    # Stale reading clearly marked
    ind.update_state(
        PilotViewState(
            connection_state="Ready/disarmed",
            battery_remaining=52,
            battery_source="SYS_STATUS",
            battery_age=12.0,
            battery_fresh=False,
        )
    )
    assert "stale" in ind.label.text()
    assert "stale" in ind.toolTip()

    # Voltage-only
    ind.update_state(
        PilotViewState(
            connection_state="Ready/disarmed",
            battery_remaining=None,
            battery_voltage_mv=11900,
            battery_source="SYS_STATUS",
            battery_fresh=True,
        )
    )
    assert ind.label.text() == "11.9V*"
    ind.close()


def test_configure_telemetry_skip_if_active_semantics():
    import time as _time

    from open_dory import DoryClient
    from open_dory.exceptions import SessionStateError

    # 1. Cold start: skip_if_active=True sends the full 40 requests when only heartbeat is present.
    cold = DoryClient(video=False)
    try:
        cold.connect()
        cold.initialize_control(authorize_control=True, authorize_led=True)
        cfg = cold.configure_telemetry(profile="rich", skip_if_active=True)
        assert cfg.requests_sent == 40
    finally:
        cold.close()

    # 2. Already-active rich stream: >=2 fresh samples of all required types skips requests.
    warm = DoryClient(video=False)
    try:
        warm.connect()
        warm.initialize_control(authorize_control=True, authorize_led=True)
        # Simulate pre-existing active rich stream on the vehicle before configure_telemetry.
        warm._peer.rich = True
        deadline = _time.monotonic() + 2.0
        while not warm._rich_telemetry_active():
            assert _time.monotonic() < deadline, "rich stream did not become active"
            _time.sleep(0.02)
        skipped = warm.configure_telemetry(profile="rich", skip_if_active=True)
        assert skipped.requests_sent == 0
        assert "BATTERY_STATUS" in skipped.observed_messages
        assert "ATTITUDE" in skipped.observed_messages

        # Default skip_if_active=False preserves existing full-sequence API behavior.
        full = warm.configure_telemetry(profile="rich")
        assert full.requests_sent == 40

        # Motor runtime exclusion still applies to skip_if_active=True.
        warm.motors.start(authorize_propulsion=True)
        with pytest.raises(SessionStateError):
            warm.configure_telemetry(profile="rich", skip_if_active=True)
    finally:
        warm.close()

    # 3. Single receipt, partial telemetry, and stale observations must NOT skip.
    partial = DoryClient(video=False)
    try:
        partial.connect()
        partial.initialize_control(authorize_control=True, authorize_led=True)
        now = _time.monotonic()
        # Only a single sample of each type -> must NOT skip.
        with partial._condition:
            fake_msg = partial._heartbeat
            assert fake_msg is not None
            for key in (
                "heartbeat",
                "attitude",
                "raw_imu",
                "pressure",
                "vfr_hud",
                "battery",
                "system_status",
            ):
                partial._observations[key] = (object(), fake_msg, ())
                partial._observation_counts[key] = 1
            assert not partial._rich_telemetry_active()

            # Multiple samples, but missing one required type (pressure) -> must NOT skip.
            for key in (
                "heartbeat",
                "attitude",
                "raw_imu",
                "vfr_hud",
                "battery",
                "system_status",
            ):
                partial._observation_counts[key] = 3
            partial._observations.pop("pressure", None)
            partial._observation_counts.pop("pressure", None)
            assert not partial._rich_telemetry_active()

            # All present with >=2 samples, but stale timestamp -> must NOT skip.
            from types import SimpleNamespace

            stale_msg = SimpleNamespace(received_at=now - partial._freshness - 1.0)
            partial._observations["pressure"] = (object(), stale_msg, ())
            partial._observation_counts["pressure"] = 3
            assert not partial._rich_telemetry_active()
    finally:
        partial.close()


def test_coordinator_reports_active_status_when_streams_already_running(tmp_path):
    import time as _time

    app = _qapp()
    from PySide6.QtCore import QSettings

    from open_dory import DoryClient
    from open_dory.apps.pilot_qt.controller import SessionCoordinator
    from open_dory.apps.pilot_qt.settings import PreferencesStore

    def warm_client(**kwargs):
        client = DoryClient(transport="memory", video=kwargs["video"])
        orig_connect = client.connect

        def wrapped_connect(*a, **kw):
            res = orig_connect(*a, **kw)
            client._peer.rich = True
            _time.sleep(0.5)
            return res

        client.connect = wrapped_connect  # type: ignore[method-assign]
        return client

    store = PreferencesStore(
        QSettings(str(tmp_path / "warm.ini"), QSettings.Format.IniFormat)
    )
    coord = SessionCoordinator(preferences=store, client_factory=warm_client)
    try:
        assert coord.start_session("simulation")
        _wait_until(
            app, lambda: coord.current_view.connection_state == "Ready/disarmed"
        )
        view = coord.current_view
        assert view.telemetry_init_status == "active"
        assert "already streaming" in view.telemetry_init_detail
        assert view.battery_remaining == 80
    finally:
        coord.close()


def test_ui_local_photo_and_video_capture_lifecycle(tmp_path, monkeypatch):
    import sys

    app = _qapp()
    # Ensure real PyAV is active even if unit tests left a mock in sys.modules.
    existing_av = sys.modules.get("av")
    if existing_av is not None and not hasattr(existing_av, "__file__"):
        monkeypatch.delitem(sys.modules, "av", raising=False)
        monkeypatch.delitem(sys.modules, "av.error", raising=False)
    real_av = pytest.importorskip("av")
    monkeypatch.setitem(sys.modules, "av", real_av)
    monkeypatch.setitem(sys.modules, "av.error", real_av.error)

    from PySide6.QtCore import QSettings

    from open_dory.apps.pilot_qt.controller import SessionCoordinator
    from open_dory.apps.pilot_qt.dialogs import SettingsDialog
    from open_dory.apps.pilot_qt.settings import PilotPreferences, PreferencesStore

    capture_dir = tmp_path / "captures"
    ini = tmp_path / "cap.ini"
    store = PreferencesStore(QSettings(str(ini), QSettings.Format.IniFormat))
    store.save(PilotPreferences(capture_directory=str(capture_dir)))
    assert store.load().capture_directory == str(capture_dir)
    assert "recording" not in ini.read_text(encoding="utf-8").lower()

    # Settings dialog exposes Capture tab cleanly.
    sdlg = SettingsDialog(store.load(), [])
    tab_names = (
        [sdlg.tabs.tabText(i) for i in range(sdlg.tabs.count())]
        if hasattr(sdlg, "tabs")
        else []
    )
    del tab_names
    assert sdlg.capture_dir_edit.text() == str(capture_dir)
    sdlg.close()

    coord = SessionCoordinator(preferences=store)
    window = qt_app.create_main_window(coord, preferences_store=store)
    feedback = []
    coord.capture_feedback.connect(lambda msg, err: feedback.append((msg, err)))
    try:
        window.show()
        app.processEvents()
        # Capture disabled while disconnected.
        assert not window.viewport.photo_btn.isEnabled()
        assert not window.viewport.record_btn.isEnabled()

        assert coord.start_session("simulation")
        _wait_until(
            app,
            lambda: coord.current_view.connection_state == "Ready/disarmed"
            and coord.current_view.capture_available,
        )
        assert window.viewport.photo_btn.isEnabled()
        assert window.viewport.record_btn.isEnabled()

        # Take photo via real circular button click; toast must be concise (no path).
        assert window.viewport.photo_btn.width() == 50
        assert window.viewport.photo_btn.accessibleName() == "Take photo"
        _human_click(app, window.viewport.photo_btn, hold_seconds=0.05)
        _wait_until(app, lambda: any(m == "Simulated photo saved" for m, _ in feedback))
        photos = list(capture_dir.glob("dory_sim_photo_*.png"))
        assert len(photos) == 1

        # Start recording via real circular button click, let frames arrive, verify REC badge.
        assert window.viewport.record_btn.accessibleName() == "Start recording"
        _human_click(app, window.viewport.record_btn, hold_seconds=0.05)
        _wait_until(app, lambda: coord.current_view.recording_active)
        assert window.viewport.record_btn.accessibleName() == "Stop recording"
        assert not window.viewport.rec_badge.isHidden()
        assert "REC" in window.viewport.rec_label.text()
        time.sleep(0.35)
        app.processEvents()

        # Disconnect must finalize the active recording cleanly.
        coord.cancel_or_disconnect()
        _wait_until(
            app,
            lambda: coord.current_view.connection_state == "Not connected"
            and not coord.current_view.recording_active,
        )
        videos = list(capture_dir.glob("dory_sim_video_*.mp4"))
        assert len(videos) == 1
        assert videos[0].stat().st_size > 0
        assert window.viewport.rec_badge.isHidden()
        assert window.footer.capture_error_btn.isHidden()

        # Persistent capture error badge stays visible & opens Diagnostics when errored.
        coord._last_capture_error = "Invalid argument returned 22"
        coord._last_capture_summary = "Recording failed (5 frames written)"
        coord._emit_view_state()
        app.processEvents()
        assert not window.footer.capture_error_btn.isHidden()
        window.footer.capture_error_btn.click()
        app.processEvents()
        assert window.diagnostics.isVisible()
        assert "Invalid argument returned 22" in window.diagnostics.text.toPlainText()
    finally:
        window.close()
        coord.close()


def test_connect_dialog_loss_of_comms_warning_and_authorization():
    app = _qapp()
    from PySide6.QtWidgets import QDialogButtonBox

    from open_dory.apps.pilot_qt.dialogs import ConnectDialog

    dlg = ConnectDialog(bind_address="192.168.1.40", profile_name="fine")
    try:
        dlg.show()
        app.processEvents()

        # Default selection is Manual piloting; warning must be visible before
        # authorization is granted, above the Authorize & Connect button.
        assert dlg.selected_mode() == "udp_manual"
        assert dlg.manual_warning.objectName() == "SafetyWarningBox"
        assert dlg.manual_warning.isVisible()
        warning_text = dlg.manual_warning_label.text()
        assert (
            "Thrusters may remain engaged if communications are lost." in warning_text
        )
        assert "Recovery is experimental." in warning_text
        assert "independent means of intervention" in warning_text
        assert "WARNING" in dlg.manual_warning_title.text()

        button_box = dlg.findChild(QDialogButtonBox)
        assert button_box is not None
        ok_btn = button_box.button(QDialogButtonBox.StandardButton.Ok)
        assert ok_btn is not None
        assert "Authorize" in ok_btn.text()
        assert dlg.manual_warning.geometry().bottom() <= button_box.geometry().top()

        # Observation only hides the live-propulsion warning and disables manual
        # piloting options while remaining distinct.
        dlg.observe_radio.setChecked(True)
        app.processEvents()
        assert dlg.selected_mode() == "udp_observe"
        assert dlg.manual_warning.isHidden()
        assert not dlg.profile_combo.isEnabled()
        assert not dlg.telemetry_check.isEnabled()

        # Recovery / disarm only also hides the manual-propulsion warning and
        # keeps its authorization mode distinct.
        dlg.recovery_radio.setChecked(True)
        app.processEvents()
        assert dlg.selected_mode() == "udp_recovery"
        assert dlg.manual_warning.isHidden()
        assert not dlg.profile_combo.isEnabled()
        assert not dlg.telemetry_check.isEnabled()

        # Returning to Manual piloting restores warning visibility and controls
        # without altering selected bind address or profile.
        dlg.manual_radio.setChecked(True)
        app.processEvents()
        assert dlg.selected_mode() == "udp_manual"
        assert dlg.manual_warning.isVisible()
        assert dlg.profile_combo.isEnabled()
        assert dlg.telemetry_check.isEnabled()
        assert dlg.selected_bind_address() == "192.168.1.40"
        assert dlg.selected_profile() == "fine"
        assert dlg.selected_enhanced_telemetry() is True
    finally:
        dlg.close()


def test_recovery_close_button_and_refresh_stability(tmp_path):
    app = _qapp()
    from PySide6.QtCore import QSettings

    from open_dory import DoryClient
    from open_dory.apps.pilot_qt.controller import SessionCoordinator
    from open_dory.apps.pilot_qt.settings import PreferencesStore

    clients = []

    def mock_client(**kwargs):
        client = DoryClient(transport="memory", video=kwargs["video"])
        connect = client.connect

        def armed_connect():
            connect()
            client._peer.motor_armed = True

        client.connect = armed_connect
        clients.append(client)
        return client

    store = PreferencesStore(
        QSettings(str(tmp_path / "rec_close.ini"), QSettings.Format.IniFormat)
    )
    coord = SessionCoordinator(preferences=store, client_factory=mock_client)
    window = qt_app.create_main_window(coord, preferences_store=store)
    try:
        window.show()
        app.processEvents()

        # Start restricted recovery against a mocked armed vehicle.
        assert coord.start_session("udp_recovery", bind_address="192.168.1.10")
        _wait_until(
            app,
            lambda: coord.current_view.connection_state == "Recovery/disarm"
            and coord.current_view.recovery_outcome == "CONFIRMED_DISARMED"
            and not coord.current_view.busy,
        )
        assert clients[0]._motor is None
        assert clients[0].close_report.complete

        card = window.viewport.state_card
        assert card.isVisible()
        assert card.eyebrow.text() == "RECOVERY COMPLETE"
        assert card.title.text() == "Protocol disarm confirmed"
        assert "not independent physical-stop confirmation" in card.warning.text()
        assert card.connect_btn.isVisible() and card.connect_btn.isEnabled()
        assert card.simulate_btn.isVisible() and card.simulate_btn.isEnabled()
        assert card.cancel_btn.isVisible() and card.cancel_btn.isEnabled()
        assert card.cancel_btn.text() == "Close Recovery (F6)"
        assert card.retry_btn.isHidden()
        assert window.footer.retry_btn.isHidden()
        assert window.footer.cancel_btn.isVisible()
        assert window.footer.cancel_btn.text() == "Close Recovery (F6)"
        assert "Recovery Disarm Confirmed" in window.header.status_pill.text()

        # Retry (F5) must never silently promote recovery into manual piloting.
        assert coord.retry() is False
        assert len(clients) == 1

        # Repeated UI updates with identical card state (e.g. ticking telemetry
        # age) must not churn StateCard layout mid-click.
        from dataclasses import replace

        ticked = replace(coord.current_view, battery_age=1.23)
        assert card.update_state(ticked) is False

        # Human-paced click spanning multiple 66ms UI timer ticks closes recovery.
        _human_click(app, card.cancel_btn, hold_seconds=0.18)
        _wait_until(app, lambda: coord.current_view.connection_state == "Not connected")
        assert card.isVisible()
        assert card.title.text() == "Disconnected"
        assert "CONFIRMED_DISARMED" in card.body.text()
        assert card.cancel_btn.isHidden()
        assert card.connect_btn.isVisible() and card.connect_btn.isEnabled()
        assert card.recovery_btn.isVisible() and card.recovery_btn.isEnabled()
        assert window.footer.cancel_btn.isHidden()

        # Starting a second recovery and pressing F6 closes it too.
        assert coord.start_session("udp_recovery", bind_address="192.168.1.10")
        _wait_until(
            app,
            lambda: coord.current_view.connection_state == "Recovery/disarm"
            and coord.current_view.recovery_outcome == "CONFIRMED_DISARMED"
            and not coord.current_view.busy,
        )
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        QTest.keyPress(window, Qt.Key.Key_F6)
        coord._on_control_tick()
        QTest.keyRelease(window, Qt.Key.Key_F6)
        coord._on_control_tick()
        _wait_until(app, lambda: coord.current_view.connection_state == "Not connected")
    finally:
        window.close()
        coord.close()


def test_recovery_to_fresh_authorized_manual_session_requires_explicit_rearm(
    monkeypatch, tmp_path
):
    app = _qapp()
    from PySide6.QtCore import QSettings, Qt

    from open_dory import DoryClient
    from open_dory.apps.pilot_qt import dialogs
    from open_dory.apps.pilot_qt.controller import SessionCoordinator
    from open_dory.apps.pilot_qt.settings import PreferencesStore

    clients = []
    call_kwargs = []

    def mock_client(**kwargs):
        call_kwargs.append(kwargs)
        client = DoryClient(transport="memory", video=kwargs["video"])
        if len(clients) == 1:
            # Recovery session sees the vehicle still armed after comms loss.
            connect = client.connect

            def armed_connect():
                connect()
                client._peer.motor_armed = True

            client.connect = armed_connect
        clients.append(client)
        return client

    dialog_warnings = []

    def accept_manual(self):
        dialog_warnings.append(self.manual_warning.isHidden())
        self.manual_radio.setChecked(True)
        self.bind_edit.setText("192.168.1.25")
        return dialogs.ConnectDialog.DialogCode.Accepted

    monkeypatch.setattr(dialogs.ConnectDialog, "exec", accept_manual)

    store = PreferencesStore(
        QSettings(str(tmp_path / "rec_to_manual.ini"), QSettings.Format.IniFormat)
    )
    coord = SessionCoordinator(preferences=store, client_factory=mock_client)
    window = qt_app.create_main_window(coord, preferences_store=store)
    try:
        window.show()
        app.processEvents()

        # 1. Start a manual session, arm, apply forward command, then drop link.
        assert coord.start_session("udp_manual", bind_address="192.168.1.25")
        _wait_until(
            app,
            lambda: coord.current_view.connection_state == "Ready/disarmed"
            and coord.current_view.controls_enabled,
        )
        coord.request_arm()
        _wait_until(app, lambda: coord.current_view.connection_state == "Armed")
        coord._on_control_tick()
        coord.input_state.key_press(Qt.Key.Key_W)
        coord._on_control_tick()
        assert coord.logic is not None and coord.logic.intent[0] > 0

        clients[0]._fail("mock Wi-Fi loss")
        _wait_until(
            app, lambda: coord.current_view.connection_state == "Connection lost"
        )
        assert not coord.current_view.controls_enabled

        # 2. Recover via Recovery (F7) button on the loss StateCard.
        _human_click(app, window.viewport.state_card.recovery_btn, hold_seconds=0.12)
        _wait_until(
            app,
            lambda: coord.current_view.connection_state == "Recovery/disarm"
            and coord.current_view.recovery_outcome == "CONFIRMED_DISARMED"
            and not coord.current_view.busy,
        )
        assert len(clients) == 2
        assert call_kwargs[1]["video"] is False
        assert clients[1]._motor is None
        assert clients[1].close_report.complete

        # 3. Return to normal piloting directly from completed recovery via
        # Connect to Dory (explicit authorization dialog with warning visible).
        _human_click(app, window.viewport.state_card.connect_btn, hold_seconds=0.12)
        _wait_until(
            app,
            lambda: coord.current_view.connection_state == "Ready/disarmed"
            and coord.current_view.controls_enabled,
        )
        assert dialog_warnings == [False]  # Warning was visible in ConnectDialog.
        assert len(clients) == 3
        assert call_kwargs[2]["authorize_connect"] is True
        assert call_kwargs[2]["video"] is True

        # Safeguards preserved: fresh disarmed session with a new client and
        # fresh generation-1 authority, no resumed movement, no restored
        # pitch/LED, and explicit arming required.
        view = coord.current_view
        assert view.session_mode == "manual"
        assert view.observed_armed is False
        assert view.intent == (0.0, 0.0, 0.0)
        assert view.last_rc == (0, 0, 0)
        assert view.authority_generation == 1
        assert view.movement_inhibited is True
        assert view.commanded_pitch == 0.0
        assert view.commanded_led is False
        assert coord.logic is not None
        assert coord.logic.motors is clients[2].motors
        assert coord.input_state.build_sample(source="keyboard").axes == (0.0, 0.0, 0.0)

        # Explicit arming is required on the fresh session.
        coord.request_arm()
        _wait_until(app, lambda: coord.current_view.connection_state == "Armed")
        assert coord.current_view.observed_armed is True
    finally:
        window.close()
        coord.close()


@pytest.mark.parametrize(
    "failure_kind,expected_phase,expected_title",
    [
        ("disarm_timeout", "UNCONFIRMED", "Unconfirmed disarm"),
        ("init_error", "NOT_STARTED", "Recovery failed"),
    ],
)
def test_failed_recovery_ui_reports_unknown_state_and_hides_retry(
    tmp_path, failure_kind, expected_phase, expected_title
):
    app = _qapp()
    from PySide6.QtCore import QSettings

    from open_dory import DoryClient
    from open_dory.apps.pilot_qt.controller import SessionCoordinator
    from open_dory.apps.pilot_qt.settings import PreferencesStore

    def mock_client(**kwargs):
        client = DoryClient(transport="memory", video=kwargs["video"])
        if failure_kind == "init_error":
            client.initialize_recovery = lambda **kw: (_ for _ in ()).throw(
                RuntimeError("unsupported state")
            )
        else:
            connect = client.connect

            def armed_connect():
                connect()
                client._peer.motor_armed = True

            client.connect = armed_connect
            init_rec = client.initialize_recovery

            def init_then_timeout(**kw):
                init_rec(**kw)

                def fail_disarm(**dkw):
                    client.recovery._phase = "UNCONFIRMED"
                    raise TimeoutError("disarm ACK timed out")

                client.recovery.disarm = fail_disarm

            client.initialize_recovery = init_then_timeout
        return client

    store = PreferencesStore(
        QSettings(
            str(tmp_path / f"rec_fail_{failure_kind}.ini"),
            QSettings.Format.IniFormat,
        )
    )
    coord = SessionCoordinator(preferences=store, client_factory=mock_client)
    window = qt_app.create_main_window(coord, preferences_store=store)
    try:
        window.show()
        app.processEvents()
        assert coord.start_session("udp_recovery", bind_address="192.168.1.10")
        _wait_until(
            app,
            lambda: coord.current_view.connection_state == "Connection failed"
            and not coord.current_view.busy,
        )
        view = coord.current_view
        assert view.recovery_outcome == expected_phase
        assert not view.can_retry
        if failure_kind == "disarm_timeout":
            assert view.unconfirmed_disarm is True
        card = window.viewport.state_card
        assert card.isVisible()
        assert card.title.text() == expected_title
        assert "UNKNOWN" in card.warning.text()
        assert card.retry_btn.isHidden()
        assert window.footer.retry_btn.isHidden()
        assert card.connect_btn.isVisible() and card.connect_btn.isEnabled()
        assert card.recovery_btn.isVisible() and card.recovery_btn.isEnabled()
        assert coord.retry() is False
    finally:
        window.close()
        coord.close()
