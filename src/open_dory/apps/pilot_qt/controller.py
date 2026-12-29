"""Session coordinator bridging PilotConnection/PilotLogic to the Qt UI."""

from __future__ import annotations

import argparse
import logging
import queue
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Literal, Optional

import numpy as np
from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QImage

from open_dory import DoryClient
from open_dory.apps.pilot._connection import PilotConnection
from open_dory.apps.pilot._diagnostics import log_health
from open_dory.apps.pilot._logic import (
    PROFILE_BOUNDS,
    InputSample,
    PilotLogic,
    Profile,
    condition,
)
from open_dory.apps.pilot._motor import initialize
from open_dory.apps.pilot.app import build_parser
from open_dory.apps.pilot_qt.input_qt import GamepadBackend, GamepadPoll, QtInputState
from open_dory.apps.pilot_qt.settings import PilotPreferences, PreferencesStore
from open_dory.exceptions import (
    AuthorizationRequiredError,
    ConnectionLostError,
    SessionStateError,
)
from open_dory.motors import (
    AxisConfig,
    ControlConfig,
    MovementIntent,
    PitchUpdate,
)
from open_dory.video.capture import (
    VideoRecorder,
    default_capture_dir,
    save_snapshot_png,
)

ConnectionMode = Literal["simulation", "udp_manual", "udp_observe", "udp_recovery"]

VIDEO_STALE_SECONDS = 3.0


class QtVideoPreparation:
    """Latest-only full-resolution BGR24 -> QImage worker (never writes control)."""

    def __init__(self, client: DoryClient) -> None:
        self.client = client
        self.frames: queue.Queue[QImage] = queue.Queue(maxsize=1)
        self.stop = threading.Event()
        self._frame_lock = threading.Lock()
        self._latest_raw: Any = None
        self._recorder: Optional[VideoRecorder] = None
        self.thread = threading.Thread(
            target=self._run, name="pilot_qt.video", daemon=True
        )
        self.error: Optional[str] = None
        self.last_frame_at: Optional[float] = None
        self.max_prepare_seconds = 0.0
        self.thread.start()

    def set_recorder(self, recorder: Optional[VideoRecorder]) -> None:
        """Attach or detach a non-blocking local MP4 recorder."""
        with self._frame_lock:
            self._recorder = recorder

    def latest_raw(self) -> Any:
        """Return the most recent decoded BGR24 VideoFrame, or None."""
        with self._frame_lock:
            return self._latest_raw

    def _run(self) -> None:
        try:
            while not self.stop.is_set():
                if not self.client.video.running:
                    self.stop.wait(0.01)
                    continue
                frame = self.client.video.read(timeout=0.05)
                if frame is None:
                    continue
                with self._frame_lock:
                    self._latest_raw = frame
                    recorder = self._recorder
                if recorder is not None:
                    recorder.submit(frame)
                at = time.monotonic()
                array = np.ascontiguousarray(frame.image)
                if array.ndim != 3 or array.shape[2] != 3:
                    continue
                height, width, _ = array.shape
                # Copy into Qt-owned memory so the worker never aliases a buffer.
                image = QImage(
                    array.data,
                    width,
                    height,
                    int(array.strides[0]),
                    QImage.Format.Format_BGR888,
                ).copy()
                self.last_frame_at = float(frame.timestamp)
                self.max_prepare_seconds = max(
                    self.max_prepare_seconds, time.monotonic() - at
                )
                try:
                    self.frames.get_nowait()
                except queue.Empty:
                    pass
                self.frames.put_nowait(image)
        except Exception as exc:
            if not self.stop.is_set():
                self.error = str(exc)
                logging.exception(
                    "Qt video preparation stopped; control session is separate"
                )

    def latest(self) -> Optional[QImage]:
        """Return only the most recent prepared QImage without blocking."""
        try:
            return self.frames.get_nowait()
        except queue.Empty:
            return None

    def close(self) -> None:
        """Stop and join the local conversion worker cleanly."""
        self.stop.set()
        self.thread.join(2)
        if self.thread.is_alive():
            raise RuntimeError("video preparation worker did not stop")


@dataclass(frozen=True)
class PilotViewState:
    """Immutable UI projection of SDK/Pilot state; never invents sensor values."""

    connection_state: str = "Not connected"
    session_mode: str = "none"  # none | simulation | manual | observation | recovery
    simulated: bool = False
    status_message: str = "Choose Start Simulation or Connect to Dory."
    error_detail: str = ""
    can_connect: bool = True
    can_retry: bool = False
    can_cancel: bool = False
    can_observe: bool = True
    can_recover: bool = False
    acquisition_outcome: str = "not_attempted"
    acquisition_reason: str = ""
    has_attempted: bool = False
    armed_reacquisition_available: bool = False
    can_arm: bool = False
    can_disarm: bool = False
    can_control_lights: bool = False
    can_switch_mode: bool = False
    can_reset_pitch: bool = False
    controls_enabled: bool = False
    observed_armed: Optional[bool] = None
    observed_age: Optional[float] = None
    heartbeat_tuple: Optional[tuple[int, int, int]] = None
    heartbeat_age: Optional[float] = None
    heartbeat_fresh: bool = False
    transition_phase: str = "DISCONNECTED"
    fresh: bool = False
    revoked: bool = False
    movement_inhibited: bool = False
    mode: str = "fine"
    pending_mode: Optional[str] = None
    mode_feedback: str = ""
    bounds_rc: Optional[tuple[int, int, int]] = None
    commanded_pitch: Optional[float] = None
    pitch_channels: Optional[tuple[int, int]] = None
    commanded_led: Optional[bool] = None
    led_authorized: bool = False
    battery_remaining: Optional[int] = None
    battery_voltage_mv: Optional[int] = None
    battery_age: Optional[float] = None
    battery_fresh: bool = False
    battery_source: str = "none"
    battery_invalid_fields: tuple[str, ...] = ()
    telemetry_init_status: str = "not_requested"
    telemetry_init_detail: str = ""
    observed_telemetry_types: tuple[str, ...] = ()
    messages_received: int = 0
    messages_dropped: int = 0
    parse_errors: int = 0
    pressure_abs: Optional[float] = None
    pressure_age: Optional[float] = None
    pressure_fresh: bool = False
    attitude_raw: Optional[tuple[float, float, float]] = None
    attitude_age: Optional[float] = None
    attitude_fresh: bool = False
    heading_raw: Optional[int] = None
    video_age: Optional[float] = None
    video_stale: bool = True
    video_error: Optional[str] = None
    video_frames: int = 0
    video_dropped: int = 0
    video_decode_errors: int = 0
    controller_source: str = "keyboard"
    controller_name: str = "Keyboard"
    controller_connected: bool = True
    controller_warning: str = ""
    intent: tuple[float, float, float] = (0.0, 0.0, 0.0)
    last_rc: Optional[tuple[int, int, int]] = None
    owner: Optional[str] = None
    authority_generation: Optional[int] = None
    binding: dict[str, Any] = field(default_factory=dict)
    shutdown_outcome: str = ""
    recovery_outcome: str = ""
    log_file: str = ""
    cleanup_blocked: bool = False
    cleanup_errors: tuple[str, ...] = ()
    pitch_max_rc: int = 100
    pitch_rate: float = 0.4
    launch_profile: str = "fine"
    busy: bool = False
    unconfirmed_disarm: bool = False
    capture_available: bool = False
    recording_active: bool = False
    recording_elapsed: float = 0.0
    recording_dropped: int = 0
    recording_error: str = ""
    recording_path: str = ""
    last_capture_summary: str = ""
    last_capture_path: str = ""


def make_profile(
    name: str,
    *,
    bounds: Optional[tuple[int, int, int]] = None,
    gains: tuple[float, float, float] = (1.0, 1.0, 1.0),
    deadzones: tuple[float, float, float] = (0.15, 0.15, 0.15),
    exponent: float = 1.0,
    pitch_delta: int = 100,
    pitch_rate: float = 0.4,
    pitch_polarity: int = 1,
    trigger_deadzone: float = 0.05,
) -> Profile:
    """Build a validated Pilot Profile matching existing CLI defaults."""
    limits = bounds if bounds is not None else PROFILE_BOUNDS[name]
    config = ControlConfig(
        surge=AxisConfig(limits[0], limits[0]),
        heave=AxisConfig(limits[1], limits[1]),
        yaw=AxisConfig(limits[2], limits[2]),
        pitch_delta=pitch_delta,
        pitch_polarity=pitch_polarity,
    )
    return Profile(
        control=config,
        deadzones=deadzones,
        gains=gains,
        exponent=exponent,
        pitch_rate=pitch_rate,
        trigger_deadzone=trigger_deadzone,
        name=name,
    )


def _namespace_for_mode(
    mode: ConnectionMode,
    bind_address: str,
    *,
    profile_name: str,
    input_source: str,
    controller_index: int,
) -> argparse.Namespace:
    """Map an explicit user selection onto the existing Pilot CLI/SDK flags."""
    argv = [
        "--transport",
        "memory" if mode == "simulation" else "udp",
        "--bind-address",
        bind_address or "auto",
        "--profile",
        profile_name if profile_name in PROFILE_BOUNDS else "fine",
        "--input",
        input_source,
        "--controller-index",
        str(controller_index),
    ]
    if mode == "udp_manual":
        argv.extend(
            [
                "--authorize-connect",
                "--authorize-control",
                "--authorize-propulsion",
                "--authorize-led",
            ]
        )
    elif mode == "udp_observe":
        argv.append("--authorize-connect")
    elif mode == "udp_recovery":
        from open_dory.recovery import RECOVERY_DISABLED_REASON

        raise SessionStateError(RECOVERY_DISABLED_REASON)
    return build_parser().parse_args(argv)


_TELEMETRY_TYPE_LABELS = (
    ("heartbeat", "HEARTBEAT"),
    ("battery", "BATTERY_STATUS"),
    ("system_status", "SYS_STATUS"),
    ("pressure", "SCALED_PRESSURE"),
    ("attitude", "ATTITUDE"),
    ("raw_imu", "RAW_IMU"),
    ("vfr_hud", "VFR_HUD"),
    ("status_text", "STATUSTEXT"),
    ("mag_cal_progress", "MAG_CAL_PROGRESS"),
    ("periodic_version", "AUTOPILOT_VERSION"),
    ("requested_version", "AUTOPILOT_VERSION_REQ"),
)


def _observed_telemetry_types(
    client: Any, extra: tuple[str, ...] = ()
) -> tuple[str, ...]:
    """Return sorted message types actually observed (not rate-inferred)."""
    found: set[str] = set(extra)
    tel = getattr(client, "telemetry", None)
    if tel is not None:
        for attr, label in _TELEMETRY_TYPE_LABELS:
            if getattr(tel, attr, None) is not None:
                found.add(label)
    return tuple(sorted(found))


def _configure_telemetry_best_effort(
    client: DoryClient,
    *,
    enhanced_telemetry: bool,
    connection: Optional[PilotConnection],
) -> None:
    """Optionally request rich telemetry without blocking control readiness."""
    if enhanced_telemetry:
        if connection is not None:
            connection.state = "Requesting telemetry"
            connection.result["telemetry_init"] = {
                "status": "requesting",
                "detail": "Requesting vehicle telemetry streams",
            }
        try:
            cfg = client.configure_telemetry(profile="rich", skip_if_active=True)
            if connection is not None:
                if cfg.requests_sent == 0:
                    connection.result["telemetry_init"] = {
                        "status": "active",
                        "requests_sent": 0,
                        "observed_messages": tuple(cfg.observed_messages),
                        "detail": "Rich telemetry already streaming (stream requests skipped)",
                    }
                else:
                    connection.result["telemetry_init"] = {
                        "status": "configured",
                        "requests_sent": int(cfg.requests_sent),
                        "observed_messages": tuple(cfg.observed_messages),
                        "detail": f"Sent {cfg.requests_sent} stream requests",
                    }
        except (ConnectionLostError, AuthorizationRequiredError):
            raise
        except Exception as exc:
            status = client.status
            if (
                status.state != "CONNECTED"
                or not status.native_connected
                or status.initialization != "READY"
            ):
                raise
            logging.warning(
                "enhanced telemetry initialization failed; continuing with control init: %s",
                exc,
                exc_info=True,
            )
            if connection is not None:
                connection.result["telemetry_init"] = {
                    "status": "failed",
                    "detail": str(exc) or type(exc).__name__,
                }
    elif connection is not None:
        connection.result["telemetry_init"] = {
            "status": "skipped",
            "detail": "Disabled by preference",
        }


def _resume_after_disarm(
    client: DoryClient,
    config: ControlConfig,
    *,
    authorize_led: bool,
    enhanced_telemetry: bool,
    timing_policy: Optional[Any] = None,
    connection: Optional[PilotConnection] = None,
) -> None:
    """Finish normal disarmed initialization after confirmed manual disarm."""
    init_started = time.monotonic()
    client.resume_disarmed_initialization(
        authorize_led=authorize_led,
        timing_policy=timing_policy,
    )
    _configure_telemetry_best_effort(
        client, enhanced_telemetry=enhanced_telemetry, connection=connection
    )
    if connection is not None:
        connection.result["initialization_seconds"] = round(
            time.monotonic() - init_started, 3
        )
        if timing_policy is not None:
            connection.result["timing_policy"] = timing_policy.mode
    client.motors.start(config, authorize_propulsion=True)


def _initialize_with_telemetry(
    client: DoryClient,
    config: ControlConfig,
    *,
    authorize_led: bool,
    enhanced_telemetry: bool,
    timing_policy: Optional[Any] = None,
    connection: Optional[PilotConnection] = None,
) -> None:
    """Progressive init: observe first, acquire control explicitly, attach/start.

    When a physical UDP vehicle reports a fresh supported armed heartbeat
    ``(128, 2, 4)``, acquires HTTP control and attaches in armed-inhibited mode
    (zero periodic ``RC_CHANNELS_OVERRIDE``; movement, pitch, lighting, and
    arming inhibited; explicit manual disarm enabled). When HTTP acquisition is
    denied or ambiguous, preserves read-only observation without retrying.
    """
    init_started = time.monotonic()
    client.connect()
    if (
        connection is not None
        and not getattr(client, "_simulated", False)
        and getattr(client, "readiness", None) is not None
        and hasattr(client, "acquire_control")
    ):
        connection.state = "Observing"
        stop_event = getattr(connection, "stop", None)
        deadline = time.monotonic() + 5.0
        hb_tuple: Optional[tuple[int, int, int]] = None
        while time.monotonic() < deadline and (
            stop_event is None or not stop_event.is_set()
        ):
            readiness = getattr(client, "readiness", None)
            if readiness is not None and readiness.heartbeat_fresh:
                hb_tuple = readiness.heartbeat_tuple
                break
            if client.status.state != "CONNECTED":
                break
            if stop_event is not None:
                stop_event.wait(0.05)
            else:
                time.sleep(0.05)
        if hb_tuple is not None and hb_tuple not in ((0, 2, 4), (128, 2, 4)):
            reason = (
                f"Vehicle reports unsupported state {hb_tuple}. Observing read-only; "
                "no HTTP acquisition or propulsion commands sent."
            )
            connection.observation_only = True
            connection.control_inhibited_reason = reason
            connection.result["acquisition"] = {
                "outcome": "not_attempted",
                "reason": reason,
            }
            return
        if hb_tuple in ((0, 2, 4), (128, 2, 4)):
            acq = client.acquire_control(authorize_control=True)
            connection.result["acquisition"] = {
                "outcome": acq.outcome,
                "reason": acq.reason,
                "remote_ownership": acq.remote_ownership,
            }
            if acq.outcome != "granted":
                if acq.outcome == "denied":
                    reason = (
                        "Control acquisition explicitly denied — observing read-only "
                        "(no automatic retry; remote ownership unknown). "
                        "Physical thruster state is unknown from telemetry alone."
                    )
                else:
                    reason = (
                        "Control ownership ambiguous — control inhibited, observing "
                        "read-only (no automatic retry; remote ownership unknown). "
                        "Physical thruster state is unknown from telemetry alone."
                    )
                connection.observation_only = True
                connection.control_inhibited_reason = reason
                return
            if hb_tuple == (128, 2, 4) and hasattr(client, "attach_armed_inhibited"):
                client.attach_armed_inhibited(config, authorize_propulsion=True)
                connection.armed_inhibited = True
                connection.result["initialization_seconds"] = round(
                    time.monotonic() - init_started, 3
                )
                return
            connection.state = "Initializing"
    if timing_policy is not None:
        client.initialize_control(
            authorize_control=True,
            authorize_led=authorize_led,
            timing_policy=timing_policy,
        )
    else:
        client.initialize_control(authorize_control=True, authorize_led=authorize_led)
    _configure_telemetry_best_effort(
        client, enhanced_telemetry=enhanced_telemetry, connection=connection
    )
    if connection is not None:
        connection.result["initialization_seconds"] = round(
            time.monotonic() - init_started, 3
        )
        if timing_policy is not None:
            connection.result["timing_policy"] = timing_policy.mode
    client.motors.start(config, authorize_propulsion=True)


class SessionCoordinator(QObject):
    """Owns background PilotConnection, PilotLogic, input polling, and Qt signals."""

    state_changed = Signal(object)  # PilotViewState
    frame_ready = Signal(object)  # QImage
    capture_feedback = Signal(str, bool)  # (message, is_error)

    def __init__(
        self,
        *,
        preferences: PreferencesStore,
        cli_args: Optional[argparse.Namespace] = None,
        profile: Optional[Profile] = None,
        log_file: Optional[str] = None,
        client_factory: Any = DoryClient,
        initialize_fn: Any = initialize,
        video_factory: Any = QtVideoPreparation,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self._store = preferences
        self.prefs: PilotPreferences = self._store.load()
        self._cli_args = cli_args
        self._log_file = log_file or ""
        self._client_factory = client_factory
        self._initialize_fn = initialize_fn
        self._video_factory = video_factory

        initial_profile_name = (
            cli_args.profile if cli_args is not None else self.prefs.startup_profile
        )
        self.profile: Profile = (
            profile if profile is not None else make_profile(initial_profile_name)
        )

        self.input_state = QtInputState()
        self.gamepad = GamepadBackend()
        self._input_source: str = (
            cli_args.input if cli_args is not None else self.prefs.input_source
        )
        self._controller_index: int = (
            cli_args.controller_index
            if cli_args is not None
            else self.prefs.controller_index
        )
        self._controller_warning: str = ""
        self._last_bind_address: str = (
            cli_args.bind_address
            if cli_args is not None
            else self.prefs.default_bind_address
        )
        self._last_mode: Optional[ConnectionMode] = None
        self._active_mode: ConnectionMode = "simulation"
        self._has_attempted = False
        self._connection: Optional[PilotConnection] = None
        self._logic: Optional[PilotLogic] = None
        self._logic_client: Any = None
        self._previous_actions = (False, False, False)
        self._prev_inhibited_disarm = False
        self._prev_inhibited_start = False
        self._last_health = 0.0
        self._closed = False
        self._last_gamepad_poll: Optional[GamepadPoll] = None
        self._last_view = PilotViewState(log_file=self._log_file)
        self._started_at = time.monotonic()
        self._recorder: Optional[VideoRecorder] = None
        self._recorder_video: Any = None
        self._capture_lock = threading.Lock()
        self._last_capture_error: str = ""
        self._last_capture_summary: str = ""
        self._last_capture_path: str = ""
        self._snapshot_threads: list[threading.Thread] = []

        if self._input_source == "gamepad":
            self._open_gamepad(self._controller_index)

        # Control loop timer (60 Hz target; SDK enforces freshness/expiry independently).
        self._control_timer = QTimer(self)
        self._control_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._control_timer.setInterval(16)
        self._control_timer.timeout.connect(self._on_control_tick)

        # UI snapshot refresh timer (15 Hz target).
        self._ui_timer = QTimer(self)
        self._ui_timer.setInterval(66)
        self._ui_timer.timeout.connect(self._emit_view_state)

        self._control_timer.start()
        self._ui_timer.start()

    @property
    def input_source(self) -> str:
        """Current active input source ('keyboard' or 'gamepad')."""
        return self._input_source

    @property
    def controller_index(self) -> int:
        """Selected SDL controller index."""
        return self._controller_index

    @property
    def active_mode(self) -> Optional[ConnectionMode]:
        """Last explicitly requested connection mode, if any."""
        return self._last_mode

    @property
    def current_view(self) -> PilotViewState:
        """Most recently published immutable view state."""
        return self._last_view

    @property
    def logic(self) -> Optional[PilotLogic]:
        """Active PilotLogic instance when connected for manual piloting."""
        return self._logic

    def _open_gamepad(self, index: int) -> bool:
        try:
            self.gamepad.open(index)
            self._controller_warning = ""
            return True
        except Exception as exc:
            self._controller_warning = str(exc)
            return False

    def list_controllers(self) -> list[dict[str, Any]]:
        """Enumerate SDL-mapped gamepads without creating a display window."""
        return self.gamepad.list_controllers()

    def set_input_source(self, source: str, controller_index: int = 0) -> None:
        """Switch input source explicitly; never silently fall back from gamepad."""
        if source not in ("keyboard", "gamepad"):
            raise ValueError("input source must be keyboard or gamepad")
        if self._logic is not None:
            self._logic.cancel("Input source changed: center controls to recover")
        self.input_state.interrupt()
        self._input_source = source
        self._controller_index = max(0, int(controller_index))
        if source == "gamepad":
            self._open_gamepad(self._controller_index)
        else:
            self.gamepad.close_device()
            self._controller_warning = ""
        self._emit_view_state()

    def update_preferences(self, prefs: PilotPreferences) -> None:
        """Save ordinary UI preferences and apply non-destructive changes."""
        self.prefs = prefs
        self._store.save(prefs)
        self._last_bind_address = prefs.default_bind_address
        if (
            prefs.input_source != self._input_source
            or prefs.controller_index != self._controller_index
        ):
            self.set_input_source(prefs.input_source, prefs.controller_index)
        else:
            self._emit_view_state()

    def reset_preferences(self) -> PilotPreferences:
        """Reset ordinary UI preferences to defaults."""
        defaults = self._store.reset()
        self.update_preferences(defaults)
        return defaults

    def start_session(
        self,
        mode: ConnectionMode,
        *,
        bind_address: Optional[str] = None,
        profile_name: Optional[str] = None,
        profile_override: Optional[Profile] = None,
        enhanced_telemetry: Optional[bool] = None,
    ) -> bool:
        """Start one explicit session attempt in a background worker."""
        if mode == "udp_recovery":
            from open_dory.recovery import RECOVERY_DISABLED_REASON

            logging.warning("blocked disabled udp_recovery session request")
            self._last_mode = None
            self._logic = None
            self._logic_client = None
            self._last_view = PilotViewState(
                connection_state="Not connected",
                session_mode="none",
                status_message=(
                    f"{RECOVERY_DISABLED_REASON}. "
                    "Use Observe Vehicle State (F7) for read-only reconnection."
                ),
                error_detail=RECOVERY_DISABLED_REASON,
                can_connect=True,
                can_observe=True,
                can_recover=False,
                controller_source=self._input_source,
                log_file=self._log_file,
                pitch_max_rc=self.profile.control.pitch_delta,
                pitch_rate=self.profile.pitch_rate,
                launch_profile=self.profile.name,
            )
            self.state_changed.emit(self._last_view)
            return False
        if self._connection is not None and (
            self._connection.busy or self._connection.blocked
        ):
            self._emit_view_state()
            return False
        if self._recorder is not None:
            self.stop_recording(quiet=False)
        effective_bind = (
            bind_address
            if bind_address is not None
            else (self._last_bind_address or "auto")
        )
        effective_profile_name = (
            profile_name
            if profile_name is not None
            else (
                self.profile.name
                if self.profile.name in PROFILE_BOUNDS
                else self.prefs.startup_profile
            )
        )
        if profile_override is not None:
            self.profile = profile_override
        elif self._cli_args is None or profile_name is not None:
            self.profile = make_profile(effective_profile_name)

        args = _namespace_for_mode(
            mode,
            effective_bind,
            profile_name=(
                self.profile.name if self.profile.name in PROFILE_BOUNDS else "fine"
            ),
            input_source=self._input_source,
            controller_index=self._controller_index,
        )
        self._last_bind_address = effective_bind
        self._last_mode = mode
        self._active_mode = mode
        self._has_attempted = True
        self._logic = None
        self._logic_client = None
        self.input_state.interrupt()

        use_telemetry = (
            bool(self.prefs.enhanced_telemetry)
            if enhanced_telemetry is None
            else bool(enhanced_telemetry)
        )
        timing_policy = None
        if (
            mode != "simulation"
            and self._cli_args is not None
            and getattr(self._cli_args, "timing_policy", "legacy") == "candidate"
        ):
            from open_dory.status import InitializationTimingPolicy

            timing_policy = InitializationTimingPolicy.evidence_based_candidate(
                simulated=False
            )
        conn_holder: list[PilotConnection] = []

        def init_fn(
            client: DoryClient, config: ControlConfig, *, authorize_led: bool
        ) -> None:
            if self._initialize_fn is not initialize:
                self._initialize_fn(client, config, authorize_led=authorize_led)
                return
            _initialize_with_telemetry(
                client,
                config,
                authorize_led=authorize_led,
                enhanced_telemetry=use_telemetry,
                timing_policy=timing_policy,
                connection=conn_holder[0] if conn_holder else None,
            )

        def resume_fn(
            client: DoryClient, config: ControlConfig, *, authorize_led: bool
        ) -> None:
            _resume_after_disarm(
                client,
                config,
                authorize_led=authorize_led,
                enhanced_telemetry=use_telemetry,
                timing_policy=timing_policy,
                connection=conn_holder[0] if conn_holder else None,
            )

        connection = PilotConnection(
            args,
            self.profile,
            self._client_factory,
            init_fn,
            self._video_factory,
            resume_after_disarm=resume_fn,
        )
        conn_holder.append(connection)
        self._connection = connection
        started = connection.start(
            recovery=False,
            observation_only=(mode == "udp_observe"),
        )
        self._emit_view_state()
        return started

    def start_from_cli(self) -> bool:
        """Honor an explicit CLI transport/mode override at launch."""
        args = self._cli_args
        if args is None:
            return False
        if args.recovery_only:
            from open_dory.recovery import RECOVERY_DISABLED_REASON

            logging.warning("blocked disabled --recovery-only CLI request")
            self._last_view = PilotViewState(
                connection_state="Not connected",
                session_mode="none",
                status_message=RECOVERY_DISABLED_REASON,
                error_detail=RECOVERY_DISABLED_REASON,
                can_connect=True,
                can_observe=True,
                can_recover=False,
                controller_source=self._input_source,
                log_file=self._log_file,
                pitch_max_rc=self.profile.control.pitch_delta,
                pitch_rate=self.profile.pitch_rate,
                launch_profile=self.profile.name,
            )
            self.state_changed.emit(self._last_view)
            return False
        if args.transport == "memory":
            mode: ConnectionMode = "simulation"
        elif (
            args.authorize_connect
            and args.authorize_control
            and args.authorize_propulsion
        ):
            mode = "udp_manual"
        elif args.authorize_connect and not args.authorize_control:
            mode = "udp_observe"
        else:
            # Explicit UDP without authorization flags stays disconnected.
            self._last_bind_address = args.bind_address
            self._emit_view_state()
            return False
        return self.start_session(
            mode,
            bind_address=args.bind_address,
            profile_override=self.profile,
        )

    def retry(self) -> bool:
        """Explicitly retry the last selected mode after previous teardown.

        Never silently escalates a disarm-only recovery session into manual
        piloting; use Connect to Dory or start_session() to explicitly authorize
        a new normal session.
        """
        if self._last_mode is None or self._last_mode == "udp_recovery":
            return False
        return self.start_session(self._last_mode, bind_address=self._last_bind_address)

    def capture_directory(self) -> Path:
        """Resolved local capture output directory (never inside repo by default)."""
        configured = self.prefs.capture_directory.strip()
        return Path(configured).expanduser() if configured else default_capture_dir()

    def _is_video_fresh(self) -> bool:
        conn = self._connection
        if conn is None or conn.video is None:
            return False
        last_at = getattr(conn.video, "last_frame_at", None)
        if last_at is None:
            return False
        return 0.0 <= time.monotonic() - float(last_at) <= VIDEO_STALE_SECONDS

    def capture_photo(self) -> bool:
        """Save the latest fresh decoded frame as a native-res PNG off the GUI thread."""
        conn = self._connection
        video = None if conn is None else conn.video
        if video is None or not self._is_video_fresh():
            self.capture_feedback.emit("No fresh video frame available.", True)
            return False
        getter: Optional[Callable[[], Any]] = getattr(video, "latest_raw", None)
        frame = getter() if getter is not None else None
        if frame is None:
            self.capture_feedback.emit("No fresh video frame available.", True)
            return False
        simulated = self._active_mode == "simulation"
        target_dir = self.capture_directory()

        def worker() -> None:
            try:
                path = save_snapshot_png(frame, target_dir, simulated=simulated)
                logging.info("local photo saved path=%s simulated=%s", path, simulated)
                with self._capture_lock:
                    self._last_capture_path = str(path)
                    self._last_capture_summary = (
                        f"Simulated photo saved ({frame.width}x{frame.height})"
                        if simulated
                        else f"Photo saved ({frame.width}x{frame.height})"
                    )
                msg = "Simulated photo saved" if simulated else "Photo saved"
                self.capture_feedback.emit(msg, False)
            except Exception as exc:
                logging.warning("photo capture failed: %s", exc)
                with self._capture_lock:
                    self._last_capture_error = f"photo: {exc}"
                self.capture_feedback.emit("Photo failed — see Diagnostics", True)

        self._snapshot_threads = [t for t in self._snapshot_threads if t.is_alive()]
        thread = threading.Thread(target=worker, name="pilot_qt.photo", daemon=True)
        self._snapshot_threads.append(thread)
        thread.start()
        return True

    def start_recording(self) -> bool:
        """Start local MP4 recording without adding control authority or sockets."""
        if self._recorder is not None and self._recorder.status.active:
            return True
        conn = self._connection
        video = None if conn is None else conn.video
        if video is None or not self._is_video_fresh():
            self.capture_feedback.emit("No fresh video frame to record.", True)
            return False
        simulated = self._active_mode == "simulation"
        recorder = VideoRecorder(self.capture_directory(), simulated=simulated)
        try:
            recorder.start()
        except Exception as exc:
            logging.warning("video recording failed to start: %s", exc)
            with self._capture_lock:
                self._last_capture_error = str(exc)
                self._last_capture_summary = "Recording failed to start"
            self.capture_feedback.emit("Recording failed — see Diagnostics", True)
            self._emit_view_state()
            return False
        self._recorder = recorder
        self._recorder_video = video
        with self._capture_lock:
            self._last_capture_error = ""
            self._last_capture_summary = "Recording in progress"
        setter = getattr(video, "set_recorder", None)
        if setter is not None:
            setter(recorder)
        label = "Recording simulated video" if simulated else "Recording started"
        self.capture_feedback.emit(label, False)
        self._emit_view_state()
        return True

    def stop_recording(self, *, quiet: bool = False) -> None:
        """Stop and finalize the active local MP4 recording."""
        recorder = self._recorder
        if recorder is None:
            return
        video = self._recorder_video
        if video is not None:
            setter = getattr(video, "set_recorder", None)
            if setter is not None:
                setter(None)
        self._recorder = None
        self._recorder_video = None
        status = recorder.stop()
        with self._capture_lock:
            if status.path is not None:
                self._last_capture_path = str(status.path)
            if status.error:
                self._last_capture_error = status.error
                self._last_capture_summary = (
                    f"Recording failed ({status.frames_written} frames written)"
                )
            elif status.path is not None and status.frames_written > 0:
                dropped = (
                    f", {status.frames_dropped} dropped"
                    if status.frames_dropped
                    else ""
                )
                prefix = "Simulated video saved" if status.simulated else "Video saved"
                self._last_capture_summary = (
                    f"{prefix} ({status.elapsed_seconds:.1f}s, "
                    f"{status.frames_written} frames{dropped}, {status.codec})"
                )
            else:
                self._last_capture_error = "No frames captured before recording stopped"
                self._last_capture_summary = "Recording incomplete (0 frames)"
        if status.error:
            logging.warning(
                "local video recording failed path=%s frames=%d dropped=%d error=%s",
                status.path,
                status.frames_written,
                status.frames_dropped,
                status.error,
            )
            if not quiet:
                self.capture_feedback.emit("Recording failed — see Diagnostics", True)
        elif status.path is not None and status.frames_written > 0:
            prefix = "Simulated video saved" if status.simulated else "Video saved"
            logging.info(
                "local video saved path=%s frames=%d dropped=%d elapsed=%.2fs codec=%s",
                status.path,
                status.frames_written,
                status.frames_dropped,
                status.elapsed_seconds,
                status.codec,
            )
            if not quiet:
                drop_note = (
                    f" ({status.frames_dropped} dropped)"
                    if status.frames_dropped
                    else ""
                )
                self.capture_feedback.emit(
                    f"{prefix} · {status.elapsed_seconds:.1f}s{drop_note}",
                    False,
                )
        else:
            if not quiet:
                self.capture_feedback.emit(
                    "Recording incomplete — no frames captured", True
                )
        self._emit_view_state()

    def toggle_recording(self) -> None:
        """Toggle local MP4 recording state."""
        if self._recorder is not None and self._recorder.status.active:
            self.stop_recording()
        else:
            self.start_recording()

    def _recording_snapshot(self) -> tuple[bool, float, int, str, str, str, str]:
        with self._capture_lock:
            cap_err = self._last_capture_error
            cap_summary = self._last_capture_summary
            cap_path = self._last_capture_path
        rec = self._recorder
        if rec is None:
            return False, 0.0, 0, cap_err, "", cap_summary, cap_path
        st = rec.status
        return (
            st.active,
            st.elapsed_seconds,
            st.frames_dropped,
            st.error or cap_err,
            "" if st.path is None else str(st.path),
            cap_summary,
            cap_path,
        )

    def cancel_or_disconnect(self) -> None:
        """Cancel an in-flight attempt or disconnect (bounded disarm when healthy)."""
        if self._recorder is not None:
            self.stop_recording(quiet=False)
        if self._connection is not None:
            self._connection.cancel()
        self._logic = None
        self.input_state.interrupt()
        self._emit_view_state()

    def start_observation(self) -> bool:
        """Start an observation-only reconnect with zero propulsion commands."""
        if self._connection is not None and (
            self._connection.busy or self._connection.blocked
        ):
            return False
        return self.start_session("udp_observe", bind_address=self._last_bind_address)

    def start_recovery(self) -> bool:
        """Disabled fail-closed stub; never starts disarm-only recovery."""
        return self.start_session("udp_recovery", bind_address=self._last_bind_address)

    def request_arm(self) -> None:
        """Explicit user-clicked arm request using existing neutral safeguards."""
        logic = self._logic
        if logic is None or self._connection is None:
            return
        state = logic.motors.status
        if state.revoked or not state.fresh or state.transition.phase != "DISARMED":
            return
        sample = self._sample_now()
        if not sample.focused or not sample.connected or sample.interrupted:
            logic.reason = "Focus window and connect controller before arming"
            self._emit_view_state()
            return
        neutral = self._is_neutral(sample)
        if not neutral:
            logic.reason = "Center sticks and release triggers before arming"
            self._emit_view_state()
            return
        try:
            if logic.token is None:
                logic.token = logic.motors.acquire_authority("manual-pilot")
            logic.number += 1
            logic.motors.submit(
                logic.token,
                MovementIntent(
                    logic.number,
                    sample.at,
                    sample.at + self.profile.control.lifetime,
                    surge=0.0,
                    yaw=0.0,
                    heave=0.0,
                ),
            )
            logic.intent = (0.0, 0.0, 0.0)
            logic.motors.arm()
            logic.recovery = True
            logic.reason = "Arming: waiting for ACK and observed state"
        except ConnectionLostError as exc:
            self._connection.fail(str(exc))
            self._logic = None
        except SessionStateError as exc:
            mstat = logic.motors.status
            if not mstat.fresh or mstat.revoked:
                self._connection.fail(str(exc))
                self._logic = None
            else:
                logic.reason = str(exc)
        self._emit_view_state()

    def request_disarm(self) -> None:
        """Explicit priority disarm request from the UI button."""
        conn = self._connection
        if conn is None:
            return
        if getattr(conn, "armed_inhibited", False) and conn.client is not None:
            try:
                conn.client.motors.disarm()
            except (ConnectionLostError, SessionStateError) as exc:
                conn.fail(str(exc))
            self._emit_view_state()
            return
        logic = self._logic
        if logic is None:
            return
        try:
            logic.disarm()
        except (ConnectionLostError, SessionStateError) as exc:
            conn.fail(str(exc))
            self._logic = None
        self._emit_view_state()

    def toggle_led(self) -> None:
        """Toggle commanded lighting when authorized; no physical ack claimed."""
        logic = self._logic
        conn = self._connection
        if logic is None or conn is None or conn.client is None:
            return
        try:
            state = logic.motors.status
            logic.motors.request_led(not state.commanded_led)
        except AuthorizationRequiredError:
            pass
        except (ConnectionLostError, SessionStateError) as exc:
            conn.fail(str(exc))
            self._logic = None
        self._emit_view_state()

    def set_mode(self, target: str) -> None:
        """Request Fine Control or Cruise using existing neutral-before-increase policy."""
        logic = self._logic
        if logic is None or target not in PROFILE_BOUNDS:
            return
        sample = self._sample_now()
        movement_neutral = self._is_movement_neutral(sample)
        logic._select_mode(target, neutral=movement_neutral)
        self._emit_view_state()

    def reset_pitch(self) -> None:
        """Explicitly center commanded pitch (not a measured vehicle angle)."""
        logic = self._logic
        if logic is None or self._connection is None:
            return
        if logic.token is None:
            logic.token = logic.motors.acquire_authority("manual-pilot")
        now = time.monotonic()
        logic.number += 1
        try:
            logic.motors.reset_pitch(
                logic.token,
                PitchUpdate(logic.number, now, now + self.profile.control.lifetime),
            )
            logic.reset_held = True
        except (ConnectionLostError, SessionStateError) as exc:
            self._connection.fail(str(exc))
            self._logic = None
        self._emit_view_state()

    def _is_movement_neutral(self, sample: InputSample) -> bool:
        try:
            return not any(
                condition(value, deadzone, self.profile.exponent)
                for value, deadzone in zip(
                    sample.axes, self.profile.deadzones, strict=True
                )
            )
        except ValueError:
            return False

    def _is_neutral(self, sample: InputSample) -> bool:
        if not self._is_movement_neutral(sample):
            return False
        try:
            up = condition(sample.pitch_up, self.profile.trigger_deadzone)
            down = condition(sample.pitch_down, self.profile.trigger_deadzone)
            return up == down == 0
        except ValueError:
            return False

    def _sample_now(self) -> InputSample:
        poll = (
            self.gamepad.poll()
            if self._input_source == "gamepad" and self.gamepad.open_device
            else None
        )
        self._last_gamepad_poll = poll
        return self.input_state.build_sample(source=self._input_source, gamepad=poll)

    def _on_control_tick(self) -> None:
        if self._closed:
            return
        sample = self._sample_now()
        now = time.monotonic()
        conn = self._connection
        if conn is None:
            self._previous_actions = (
                sample.retry_connection,
                sample.cancel_connection,
                sample.recover_disarm,
            )
            return

        actions = (
            sample.retry_connection,
            sample.cancel_connection,
            sample.recover_disarm,
        )
        if actions[1] and not self._previous_actions[1]:
            self.cancel_or_disconnect()
        elif sample.focused and not sample.interrupted:
            if actions[2] and not self._previous_actions[2] and not conn.busy:
                self.start_observation()
            elif actions[0] and not self._previous_actions[0] and not conn.busy:
                self.retry()
        self._previous_actions = actions

        client, video = conn.client, conn.video
        is_manual = not conn.observation_only and not conn.recovery
        if (
            getattr(conn, "armed_inhibited", False)
            and conn.session_ready
            and client is not None
            and client.status.state == "CONNECTED"
        ):
            # In armed-inhibited state, never instantiate PilotLogic or submit
            # movement/pitch/LED/arm commands; honor only explicit disarm inputs.
            self._logic = None
            if (
                sample.disarm and not getattr(self, "_prev_inhibited_disarm", False)
            ) or (sample.start and not getattr(self, "_prev_inhibited_start", False)):
                self.request_disarm()
            self._prev_inhibited_disarm = sample.disarm
            self._prev_inhibited_start = sample.start
        elif (
            is_manual
            and conn.session_ready
            and client is not None
            and client.status.state == "CONNECTED"
        ):
            self._prev_inhibited_disarm = False
            self._prev_inhibited_start = False
            if self._logic_client is not client:
                self._logic = PilotLogic(client.motors, self.profile)
                self._logic_client = client
            try:
                if self._logic is not None:
                    self._logic.step(sample, now)
            except (ConnectionLostError, SessionStateError) as exc:
                conn.fail(str(exc))
                self._logic = None
            except Exception:
                if conn.session_ready and client.status.state == "CONNECTED":
                    raise
        else:
            self._prev_inhibited_disarm = False
            self._prev_inhibited_start = False
            self._logic = None

        if video is not None:
            latest = video.latest()
            if latest is not None:
                self.frame_ready.emit(latest)

        # Finalize any active local recording if the session dropped or failed.
        if self._recorder is not None and (
            conn.state in ("Connection lost", "Connection failed", "Not connected")
            or (video is not None and video is not self._recorder_video)
        ):
            self.stop_recording(quiet=False)
        elif self._recorder is not None and not self._recorder.status.active:
            self.stop_recording(quiet=False)

        if client is not None and now - self._last_health >= 5.0:
            log_health(client, video)
            self._last_health = now

    def _build_view_state(self) -> PilotViewState:
        conn = self._connection
        now = time.monotonic()
        ctrl_connected = (
            True
            if self._input_source == "keyboard"
            else bool(
                self._last_gamepad_poll is not None and self._last_gamepad_poll.attached
            )
        )
        ctrl_name = (
            "Keyboard"
            if self._input_source == "keyboard"
            else str(self.gamepad.identity.get("name") or "Gamepad (disconnected)")
        )

        if conn is None:
            return PilotViewState(
                connection_state="Not connected",
                session_mode="none",
                status_message="Start Simulation (no hardware) or Connect to Dory.",
                can_connect=True,
                can_observe=True,
                can_recover=False,
                controller_source=self._input_source,
                controller_name=ctrl_name,
                controller_connected=ctrl_connected,
                controller_warning=self._controller_warning,
                log_file=self._log_file,
                pitch_max_rc=self.profile.control.pitch_delta,
                pitch_rate=self.profile.pitch_rate,
                launch_profile=self.profile.name,
            )

        session_mode = (
            "simulation"
            if self._active_mode == "simulation"
            else (
                "observation"
                if conn.observation_only
                else ("recovery" if conn.recovery else "manual")
            )
        )
        client = conn.client
        video = conn.video
        busy = conn.busy
        blocked = conn.blocked
        shutdown = conn.result.get("shutdown", {})
        shutdown_outcome = str(shutdown.get("outcome") or "")
        recovery_data = conn.result.get("recovery")
        recovery_outcome = (
            str(recovery_data.get("phase") or recovery_data.get("outcome") or "")
            if isinstance(recovery_data, dict)
            else ""
        )
        unconfirmed_disarm = shutdown_outcome in (
            "unconfirmed",
            "session_unavailable",
        ) or recovery_outcome.upper() in ("UNCONFIRMED", "REJECTED", "TIMEOUT")

        video_age = (
            None
            if video is None or video.last_frame_at is None
            else max(0.0, now - video.last_frame_at)
        )
        video_stale = video_age is None or video_age > VIDEO_STALE_SECONDS
        video_error = None if video is None else video.error
        video_frames = 0
        video_dropped = 0
        video_decode_errors = 0
        if client is not None:
            vh = client.video.health
            if vh is not None:
                video_frames = int(vh.frames_decoded)
                video_dropped = int(vh.frames_dropped)
                video_decode_errors = int(vh.decode_errors)

        battery_remaining: Optional[int] = None
        battery_voltage_mv: Optional[int] = None
        battery_age: Optional[float] = None
        battery_fresh = False
        battery_source = "none"
        battery_invalid: tuple[str, ...] = ()
        messages_received = 0
        messages_dropped = 0
        parse_errors = 0
        pressure_abs: Optional[float] = None
        pressure_age: Optional[float] = None
        pressure_fresh = False
        attitude_raw: Optional[tuple[float, float, float]] = None
        attitude_age: Optional[float] = None
        attitude_fresh = False
        heading_raw: Optional[int] = None
        heartbeat_tuple: Optional[tuple[int, int, int]] = None
        heartbeat_age: Optional[float] = None
        heartbeat_fresh = False
        led_authorized = False

        acq_info = conn.result.get("acquisition")
        if isinstance(acq_info, dict):
            acquisition_outcome = str(acq_info.get("outcome") or "not_attempted")
            acquisition_reason = str(acq_info.get("reason") or "")
        elif client is not None:
            acquisition_outcome = str(
                getattr(client.status, "acquisition", "not_attempted")
                or "not_attempted"
            )
            acquisition_reason = ""
        else:
            acquisition_outcome = "not_attempted"
            acquisition_reason = ""
        inhibited_reason = str(getattr(conn, "control_inhibited_reason", "") or "")

        telemetry_init_info = conn.result.get("telemetry_init")
        if isinstance(telemetry_init_info, dict):
            telemetry_init_status = str(
                telemetry_init_info.get("status") or "not_requested"
            )
            telemetry_init_detail = str(telemetry_init_info.get("detail") or "")
            init_observed = tuple(telemetry_init_info.get("observed_messages") or ())
        else:
            telemetry_init_status = "not_requested"
            telemetry_init_detail = ""
            init_observed = ()

        observed_types = (
            _observed_telemetry_types(client, init_observed)
            if client is not None
            else ()
        )

        if client is not None:
            cstat = client.status
            messages_received = int(cstat.messages_received)
            messages_dropped = int(cstat.messages_dropped)
            parse_errors = int(cstat.parse_errors)
            tel = client.telemetry
            if tel.heartbeat is not None:
                hb_val = tel.heartbeat.value
                heartbeat_tuple = (
                    int(hb_val.base_mode),
                    int(hb_val.custom_mode),
                    int(hb_val.system_status),
                )
                heartbeat_age = float(tel.heartbeat.age)
                heartbeat_fresh = bool(tel.heartbeat.fresh)
            if tel.battery is not None:
                battery_age = float(tel.battery.age)
                battery_fresh = bool(tel.battery.fresh)
                battery_invalid = tuple(tel.battery.invalid_fields)
                val = tel.battery.value
                if (
                    "battery_remaining" not in battery_invalid
                    and val.battery_remaining >= 0
                ):
                    battery_remaining = int(val.battery_remaining)
                    battery_source = "BATTERY_STATUS"
                if val.voltages and val.voltages[0] not in (0, 65535):
                    battery_voltage_mv = int(val.voltages[0])
                    if battery_source == "none":
                        battery_source = "BATTERY_STATUS"
            if (
                battery_remaining is None
                and battery_voltage_mv is None
                and tel.system_status is not None
            ):
                sys_val = tel.system_status.value
                sys_invalid = tuple(tel.system_status.invalid_fields)
                battery_age = float(tel.system_status.age)
                battery_fresh = bool(tel.system_status.fresh)
                battery_invalid = sys_invalid
                if (
                    "battery_remaining" not in sys_invalid
                    and sys_val.battery_remaining >= 0
                ):
                    battery_remaining = int(sys_val.battery_remaining)
                    battery_source = "SYS_STATUS"
                if sys_val.voltage_battery not in (0, 65535):
                    battery_voltage_mv = int(sys_val.voltage_battery)
                    if battery_source == "none":
                        battery_source = "SYS_STATUS"
            if tel.pressure is not None:
                pressure_abs = float(tel.pressure.value.press_abs)
                pressure_age = float(tel.pressure.age)
                pressure_fresh = bool(tel.pressure.fresh)
            if tel.attitude is not None:
                att = tel.attitude.value
                attitude_raw = (float(att.roll), float(att.pitch), float(att.yaw))
                attitude_age = float(tel.attitude.age)
                attitude_fresh = bool(tel.attitude.fresh)
            if tel.vfr_hud is not None:
                heading_raw = int(tel.vfr_hud.value.heading)
            caps = client.capabilities
            if "led" in caps:
                led_authorized = bool(caps["led"].authorized)

        logic = self._logic
        can_connect = not busy and not blocked
        can_cancel = (
            busy
            or conn.session_ready
            or (conn.state == "Recovery/disarm" and not blocked)
        )
        can_retry = (
            self._has_attempted
            and self._last_mode != "udp_recovery"
            and not busy
            and not blocked
            and not conn.session_ready
        )
        can_observe = not busy and not blocked
        can_recover = False

        (
            rec_active,
            rec_elapsed,
            rec_dropped,
            rec_err,
            rec_path,
            cap_summary,
            cap_path,
        ) = self._recording_snapshot()
        capture_avail = video is not None and not video_stale

        if (
            getattr(conn, "armed_inhibited", False)
            and client is not None
            and conn.session_ready
        ):
            mstat = client.motors.status
            phase = str(mstat.transition.phase)
            can_disarm = mstat.fresh and not mstat.revoked and phase != "DISARMING"
            status_msg = (
                "Disarm requested — waiting for sustained heartbeat confirmation "
                "(not independent physical-stop proof)."
                if phase == "DISARMING"
                else (
                    "Reconnected to armed vehicle — controls inhibited. "
                    "Press DISARM (B / Esc) to disarm."
                )
            )
            return PilotViewState(
                connection_state=conn.state,
                session_mode=session_mode,
                simulated=bool(mstat.simulated),
                status_message=status_msg,
                error_detail=conn.error,
                can_connect=False,
                can_retry=False,
                can_cancel=True,
                can_observe=False,
                can_recover=False,
                acquisition_outcome=acquisition_outcome,
                acquisition_reason=acquisition_reason,
                has_attempted=self._has_attempted,
                armed_reacquisition_available=True,
                can_arm=False,
                can_disarm=can_disarm,
                can_control_lights=False,
                can_switch_mode=False,
                can_reset_pitch=False,
                controls_enabled=True,
                observed_armed=mstat.observed_armed,
                observed_age=float(mstat.observed_age),
                heartbeat_tuple=heartbeat_tuple,
                heartbeat_age=heartbeat_age,
                heartbeat_fresh=heartbeat_fresh,
                transition_phase=phase,
                fresh=bool(mstat.fresh),
                revoked=bool(mstat.revoked),
                movement_inhibited=True,
                battery_remaining=battery_remaining,
                battery_voltage_mv=battery_voltage_mv,
                battery_age=battery_age,
                battery_fresh=battery_fresh,
                battery_source=battery_source,
                battery_invalid_fields=battery_invalid,
                telemetry_init_status=telemetry_init_status,
                telemetry_init_detail=telemetry_init_detail,
                observed_telemetry_types=observed_types,
                messages_received=messages_received,
                messages_dropped=messages_dropped,
                parse_errors=parse_errors,
                pressure_abs=pressure_abs,
                pressure_age=pressure_age,
                pressure_fresh=pressure_fresh,
                attitude_raw=attitude_raw,
                attitude_age=attitude_age,
                attitude_fresh=attitude_fresh,
                heading_raw=heading_raw,
                video_age=video_age,
                video_stale=video_stale,
                video_error=video_error,
                video_frames=video_frames,
                video_dropped=video_dropped,
                video_decode_errors=video_decode_errors,
                controller_source=self._input_source,
                controller_name=ctrl_name,
                controller_connected=ctrl_connected,
                controller_warning=self._controller_warning,
                binding=dict(conn.binding),
                shutdown_outcome=shutdown_outcome,
                recovery_outcome=recovery_outcome,
                log_file=self._log_file,
                cleanup_blocked=blocked,
                cleanup_errors=tuple(conn.cleanup_errors),
                pitch_max_rc=self.profile.control.pitch_delta,
                pitch_rate=self.profile.pitch_rate,
                launch_profile=self.profile.name,
                busy=busy,
                unconfirmed_disarm=unconfirmed_disarm,
                capture_available=capture_avail,
                recording_active=rec_active,
                recording_elapsed=rec_elapsed,
                recording_dropped=rec_dropped,
                recording_error=rec_err,
                recording_path=rec_path,
                last_capture_summary=cap_summary,
                last_capture_path=cap_path,
            )

        if logic is not None and client is not None and conn.session_ready:
            mstat = logic.motors.status
            bounds_rc = tuple(int(b[1]) for b in logic.bounds)
            phase = str(mstat.transition.phase)
            can_arm = (
                phase == "DISARMED"
                and mstat.fresh
                and not mstat.revoked
                and ctrl_connected
            )
            can_disarm = mstat.fresh and not mstat.revoked
            return PilotViewState(
                connection_state=conn.state,
                session_mode=session_mode,
                simulated=bool(mstat.simulated),
                status_message=logic.reason,
                error_detail=conn.error,
                can_connect=False,
                can_retry=False,
                can_cancel=True,
                can_observe=False,
                can_recover=False,
                acquisition_outcome=acquisition_outcome,
                acquisition_reason=acquisition_reason,
                has_attempted=self._has_attempted,
                armed_reacquisition_available=False,
                can_arm=can_arm,
                can_disarm=can_disarm,
                can_control_lights=led_authorized and mstat.fresh and not mstat.revoked,
                can_switch_mode=mstat.fresh and not mstat.revoked,
                can_reset_pitch=mstat.fresh and not mstat.revoked,
                controls_enabled=True,
                observed_armed=mstat.observed_armed,
                observed_age=float(mstat.observed_age),
                heartbeat_tuple=heartbeat_tuple,
                heartbeat_age=heartbeat_age,
                heartbeat_fresh=heartbeat_fresh,
                transition_phase=phase,
                fresh=bool(mstat.fresh),
                revoked=bool(mstat.revoked),
                movement_inhibited=bool(mstat.movement_inhibited),
                mode=logic.mode,
                pending_mode=logic.pending_mode,
                mode_feedback=logic.profile_feedback,
                bounds_rc=(bounds_rc[0], bounds_rc[1], bounds_rc[2]),
                commanded_pitch=float(mstat.commanded_pitch),
                pitch_channels=(
                    int(mstat.pitch_channels[0]),
                    int(mstat.pitch_channels[1]),
                ),
                commanded_led=bool(mstat.commanded_led),
                led_authorized=led_authorized,
                battery_remaining=battery_remaining,
                battery_voltage_mv=battery_voltage_mv,
                battery_age=battery_age,
                battery_fresh=battery_fresh,
                battery_source=battery_source,
                battery_invalid_fields=battery_invalid,
                telemetry_init_status=telemetry_init_status,
                telemetry_init_detail=telemetry_init_detail,
                observed_telemetry_types=observed_types,
                messages_received=messages_received,
                messages_dropped=messages_dropped,
                parse_errors=parse_errors,
                pressure_abs=pressure_abs,
                pressure_age=pressure_age,
                pressure_fresh=pressure_fresh,
                attitude_raw=attitude_raw,
                attitude_age=attitude_age,
                attitude_fresh=attitude_fresh,
                heading_raw=heading_raw,
                video_age=video_age,
                video_stale=video_stale,
                video_error=video_error,
                video_frames=video_frames,
                video_dropped=video_dropped,
                video_decode_errors=video_decode_errors,
                controller_source=self._input_source,
                controller_name=ctrl_name,
                controller_connected=ctrl_connected,
                controller_warning=self._controller_warning,
                intent=tuple(round(v, 3) for v in logic.intent),  # type: ignore[arg-type]
                last_rc=tuple(int(v) for v in mstat.last_transmitted_axes),  # type: ignore[arg-type]
                owner=mstat.owner,
                authority_generation=int(mstat.authority_generation),
                binding=dict(conn.binding),
                shutdown_outcome=shutdown_outcome,
                recovery_outcome=recovery_outcome,
                log_file=self._log_file,
                cleanup_blocked=blocked,
                cleanup_errors=tuple(conn.cleanup_errors),
                pitch_max_rc=self.profile.control.pitch_delta,
                pitch_rate=self.profile.pitch_rate,
                launch_profile=self.profile.name,
                busy=busy,
                unconfirmed_disarm=unconfirmed_disarm,
                capture_available=capture_avail,
                recording_active=rec_active,
                recording_elapsed=rec_elapsed,
                recording_dropped=rec_dropped,
                recording_error=rec_err,
                recording_path=rec_path,
                last_capture_summary=cap_summary,
                last_capture_path=cap_path,
            )

        if conn.state == "Recovery/disarm":
            if busy:
                status_msg = (
                    "Running restricted disarm-only recovery (cannot arm or move)..."
                )
            elif recovery_outcome.upper() == "CONFIRMED_DISARMED":
                status_msg = (
                    "Protocol disarm confirmed (not independent physical-stop "
                    "confirmation). Open Connect to Dory to authorize a fresh "
                    "normal session, or close recovery."
                )
            else:
                status_msg = (
                    conn.error
                    or "Recovery session finished; physical vehicle state unknown."
                )
        elif (
            conn.state == "Not connected"
            and session_mode == "recovery"
            and recovery_outcome
        ):
            if recovery_outcome.upper() == "CONFIRMED_DISARMED":
                status_msg = (
                    "Last recovery result: CONFIRMED_DISARMED (protocol disarm only; "
                    "physical stopping is not independently confirmed). Open Connect "
                    "to Dory to authorize a fresh normal session, or Start Simulation."
                )
            elif recovery_outcome.upper() == "NOT_STARTED":
                status_msg = (
                    "Last recovery result: disarm was not sent. "
                    "Physical vehicle state unknown."
                )
            else:
                status_msg = (
                    f"Last recovery result: {recovery_outcome}. "
                    "Physical vehicle state unknown; operator intervention required."
                )
        else:
            if inhibited_reason and conn.observation_only and conn.session_ready:
                obs_msg = inhibited_reason
            else:
                obs_msg = (
                    "Observing read-only (no HTTP or propulsion commands). "
                    + (
                        f"Heartbeat={heartbeat_tuple} age={heartbeat_age:.1f}s "
                        f"({'fresh' if heartbeat_fresh else 'stale'}). "
                        if heartbeat_tuple is not None and heartbeat_age is not None
                        else "Waiting for vehicle heartbeat. "
                    )
                    + "Physical thruster state is unknown from telemetry alone."
                )
            status_msg = conn.error or (
                obs_msg
                if conn.observation_only and conn.session_ready
                else (
                    "Connecting to vehicle..."
                    if conn.state == "Connecting"
                    else (
                        "Initializing session..."
                        if conn.state == "Initializing"
                        else (
                            "Configuring telemetry streams (may take ~30 s if not already active)..."
                            if conn.state == "Requesting telemetry"
                            else "Vehicle state unknown; unavailable is not disarmed."
                        )
                    )
                )
            )
        if unconfirmed_disarm and "unconfirmed" not in status_msg.lower():
            if (
                session_mode == "recovery"
                and recovery_outcome.upper() == "NOT_STARTED"
                and conn.error
            ):
                status_msg = (
                    f"Recovery failed before disarm was sent: {conn.error} "
                    "Physical vehicle state unknown."
                )
            else:
                status_msg = (
                    "Disarm unconfirmed; physical vehicle state unknown. "
                    "Operator intervention required."
                )
        return PilotViewState(
            connection_state=conn.state,
            session_mode=session_mode,
            simulated=bool(self._active_mode == "simulation" and conn.session_ready),
            status_message=status_msg,
            error_detail=conn.error,
            can_connect=can_connect,
            can_retry=can_retry,
            can_cancel=can_cancel,
            can_observe=can_observe,
            can_recover=can_recover,
            acquisition_outcome=acquisition_outcome,
            acquisition_reason=acquisition_reason,
            has_attempted=self._has_attempted,
            armed_reacquisition_available=False,
            controls_enabled=False,
            transition_phase=conn.state.upper().replace(" ", "_"),
            heartbeat_tuple=heartbeat_tuple,
            heartbeat_age=heartbeat_age,
            heartbeat_fresh=heartbeat_fresh,
            battery_remaining=battery_remaining,
            battery_voltage_mv=battery_voltage_mv,
            battery_age=battery_age,
            battery_fresh=battery_fresh,
            battery_source=battery_source,
            battery_invalid_fields=battery_invalid,
            telemetry_init_status=telemetry_init_status,
            telemetry_init_detail=telemetry_init_detail,
            observed_telemetry_types=observed_types,
            messages_received=messages_received,
            messages_dropped=messages_dropped,
            parse_errors=parse_errors,
            pressure_abs=pressure_abs,
            pressure_age=pressure_age,
            pressure_fresh=pressure_fresh,
            attitude_raw=attitude_raw,
            attitude_age=attitude_age,
            attitude_fresh=attitude_fresh,
            heading_raw=heading_raw,
            video_age=video_age,
            video_stale=video_stale,
            video_error=video_error,
            video_frames=video_frames,
            video_dropped=video_dropped,
            video_decode_errors=video_decode_errors,
            controller_source=self._input_source,
            controller_name=ctrl_name,
            controller_connected=ctrl_connected,
            controller_warning=self._controller_warning,
            binding=dict(conn.binding),
            shutdown_outcome=shutdown_outcome,
            recovery_outcome=recovery_outcome,
            log_file=self._log_file,
            cleanup_blocked=blocked,
            cleanup_errors=tuple(conn.cleanup_errors),
            pitch_max_rc=self.profile.control.pitch_delta,
            pitch_rate=self.profile.pitch_rate,
            launch_profile=self.profile.name,
            busy=busy,
            unconfirmed_disarm=unconfirmed_disarm,
            capture_available=capture_avail,
            recording_active=rec_active,
            recording_elapsed=rec_elapsed,
            recording_dropped=rec_dropped,
            recording_error=rec_err,
            recording_path=rec_path,
            last_capture_summary=self._last_capture_summary,
            last_capture_path=self._last_capture_path,
        )

    def _emit_view_state(self) -> None:
        if self._closed:
            return
        view = self._build_view_state()
        if view == self._last_view:
            return
        self._last_view = view
        self.state_changed.emit(view)

    def build_report(self, *, exit_code: int, reason: str) -> dict[str, Any]:
        """Produce a diagnostic exit report matching legacy Pilot structure."""
        report: dict[str, Any] = {
            "simulated": self._active_mode == "simulation",
            "mode": self._last_mode,
            "profile": asdict(self.profile),
            "runtime_control": asdict(self.profile.runtime_control),
            "controller": (
                dict(self.gamepad.identity)
                if self._input_source == "gamepad" and self.gamepad.identity
                else {"source": self._input_source}
            ),
            "log_file": self._log_file or None,
            "exit_code": exit_code,
            "termination_reason": reason,
            "duration_seconds": round(time.monotonic() - self._started_at, 3),
        }
        conn = self._connection
        if conn is not None:
            report.update(conn.result)
            report["connection_attempts"] = list(conn.history)
            report["connection_state"] = conn.state
            report["cleanup_errors"] = list(conn.cleanup_errors)
            report["cleanup_complete"] = not conn.cleanup_errors
        else:
            report["connection_state"] = "Not connected"
            report["cleanup_errors"] = []
            report["cleanup_complete"] = True
        return report

    def close(self) -> None:
        """Stop timers, close active session cleanly, and release SDL gamepad."""
        if self._closed:
            return
        self._closed = True
        self._control_timer.stop()
        self._ui_timer.stop()
        if self._recorder is not None:
            self.stop_recording(quiet=True)
        if self._connection is not None:
            self._connection.close()
        for thread in self._snapshot_threads:
            if thread.is_alive():
                thread.join(2.0)
        self._snapshot_threads.clear()
        self._logic = None
        self.gamepad.close()
