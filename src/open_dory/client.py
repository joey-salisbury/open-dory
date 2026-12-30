"""Synchronous, thread-safe production client with explicit lifecycle ownership.

Blocking operations serialize on an operation lock, never on the session worker.
Telemetry, status, video and raw message consumption remain independently usable.
No network resources are allocated by construction. Memory is the default.
"""

from __future__ import annotations

import logging
import math
import queue
import struct
import threading
import time
from collections import deque
from collections.abc import Mapping
from dataclasses import fields
from types import MappingProxyType, TracebackType
from typing import Any, Optional

from open_dory import telemetry as typed
from open_dory.exceptions import (
    AuthorizationRequiredError,
    ConnectionLostError,
    ControlAcquisitionError,
    SessionStateError,
    ShutdownError,
    TimeoutError,
)
from open_dory.mavlink.parser import MavlinkMessage, MavlinkParser
from open_dory.mavlink.requests import build_request, build_stream_request
from open_dory.mavlink.telemetry import Heartbeat
from open_dory.status import (
    DEFAULT_UDP_GCS_HEARTBEAT_SECONDS,
    DEFAULT_UDP_SETTLE_SECONDS,
    CapabilityStatus,
    ClientStatus,
    CloseReport,
    ControlAcquisitionResult,
    InitializationResult,
    InitializationTimingPolicy,
    LedResult,
    Parameter,
    ParameterInventory,
    SessionReadiness,
    TelemetryConfiguration,
    VersionInfo,
)

_PEER = ("192.168.1.1", 14550)
_TYPED = {
    "ATTITUDE": ("attitude", typed.Attitude),
    "RAW_IMU": ("raw_imu", typed.RawImu),
    "BATTERY_STATUS": ("battery", typed.BatteryStatus),
    "SYS_STATUS": ("system_status", typed.SystemStatus),
    "SCALED_PRESSURE": ("pressure", typed.ScaledPressure),
    "VFR_HUD": ("vfr_hud", typed.VfrHud),
    "STATUSTEXT": ("status_text", typed.StatusText),
    "MAG_CAL_PROGRESS": ("mag_cal_progress", typed.MagCalProgress),
}
_REQUIRED_RICH_OBSERVATIONS = (
    "heartbeat",
    "attitude",
    "raw_imu",
    "pressure",
    "vfr_hud",
    "battery",
    "system_status",
)


def _seconds(value: float, name: str, *, zero: bool = False) -> float:
    if not math.isfinite(value) or value < 0 or (not zero and value == 0):
        raise ValueError(
            f"{name} must be finite and {'nonnegative' if zero else 'positive'}"
        )
    return value


class _Messages:
    """Read-only raw decoded-message view; no transport or send access."""

    def __init__(self, client: DoryClient) -> None:
        self._client = client

    def receive_message(self, timeout: float = 1.0) -> Optional[MavlinkMessage]:
        """Return the next message, None at timeout; concurrent readers share FIFO."""
        _seconds(timeout, "timeout", zero=True)
        client = self._client
        deadline = time.monotonic() + timeout
        with client._condition:
            while not client._messages:
                client._require_connected()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                client._condition.wait(remaining)
            client._require_connected()
            return client._messages.popleft()


class _Video:
    """Client-owned lazy video view, preserving start/read/stop conventions."""

    def __init__(self, client: DoryClient) -> None:
        self._client = client
        self._lock = threading.RLock()
        self._stream: Any = None

    @property
    def running(self) -> bool:
        """True when the optional receiver is running (not frame availability)."""
        with self._lock:
            return self._stream is not None and bool(self._stream.running)

    @property
    def health(self) -> Any:
        """Return video counters, or None before the stream has been started."""
        with self._lock:
            return None if self._stream is None else self._stream.health

    def start(self) -> None:
        """Start video after connection; optional dependencies load here only."""
        with self._client._condition:
            self._client._require_connected()
        with self._lock:
            stream = self._stream
        if stream is None:
            # Optional imports can be slow on first use. Do not stall session
            # reception, snapshots or close() cancellation while loading them.
            # Both stream constructors are resource-free until start().
            if self._client._simulated:
                from open_dory._simulation import SyntheticVideo

                stream = SyntheticVideo()
            else:
                from open_dory.video.stream import VideoStream

                stream = VideoStream(host=self._client._bind)
        with self._client._condition:
            # close()/session loss may have happened during dependency loading.
            self._client._require_connected()
            with self._lock:
                if self._stream is None:
                    self._stream = stream
                self._stream.start()

    def read(self, timeout: float = 1.0) -> Optional[Any]:
        """Read a BGR VideoFrame without holding client or video-view locks."""
        _seconds(timeout, "timeout", zero=True)
        with self._client._condition:
            self._client._require_connected()
        with self._lock:
            stream = self._stream
        return None if stream is None else stream.read(timeout)

    def stop(self) -> None:
        """Stop video without closing the session; later start is allowed."""
        with self._lock:
            stream = self._stream
        if stream is not None:
            stream.stop()

    def _close(self) -> None:
        with self._lock:
            stream = self._stream
        if stream is not None:
            stream.close()


class DoryClient:
    """One owned Dory session, simulated by default.

    Args:
        transport: ``memory`` (synthetic, no sockets) or explicitly ``udp``.
        authorize_connect: Required before any UDP socket is opened.
        video: Start optional video automatically after connecting.
        bind_address: Local native-session/MAVLink address for physical operation.
            Also passed to video, but its SDP uses 0.0.0.0 regardless; this option
            does not restrict the video receiver to a selected interface.
        message_queue_size: Bounded public message FIFO; old messages drop first.
        freshness_seconds: Local safety/freshness policy, not a device guarantee.

    Methods may be called from application worker threads. Blocking operations
    serialize; status, snapshots and video do not acquire that operation lock.
    close() cancels operations from another thread. A closed/failed instance
    never reconnects or resumes commands. See docs/API.md for contracts.
    """

    def __init__(
        self,
        *,
        transport: str = "memory",
        authorize_connect: bool = False,
        video: bool = False,
        bind_address: str = "0.0.0.0",
        message_queue_size: int = 256,
        freshness_seconds: float = 3.0,
    ) -> None:
        if transport not in ("memory", "udp"):
            raise ValueError("transport must be memory or udp")
        if (
            isinstance(message_queue_size, bool)
            or not isinstance(message_queue_size, int)
            or message_queue_size < 1
        ):
            raise ValueError("message_queue_size must be positive")
        self._simulated = transport == "memory"
        self._connect_authorized = authorize_connect
        self._auto_video = video
        self._bind = bind_address
        self._freshness = _seconds(freshness_seconds, "freshness_seconds")
        self._condition = threading.Condition(threading.RLock())
        self._operation = threading.Lock()
        self._close_lock = threading.Lock()
        self._stop = threading.Event()
        self._http_done = threading.Event()
        self._http_done.set()
        self._thread: Optional[threading.Thread] = None
        self._state = "NEW"
        self._initialization = "NOT_STARTED"
        self._acquisition = "not_attempted"
        self._native = False
        self._led_authorized = False
        self._retained_led = False
        self._error: Optional[str] = None
        self._close_report: Optional[CloseReport] = None
        self._cleanup_errors: list[str] = []
        self._messages: deque[MavlinkMessage] = deque(maxlen=message_queue_size)
        self._received = self._dropped = self._parse_errors = 0
        self._observations: dict[str, tuple[Any, MavlinkMessage, tuple[str, ...]]] = {}
        self._observation_counts: dict[str, int] = {}
        self._heartbeat: Optional[MavlinkMessage] = None
        self._last_heartbeat_state: Optional[tuple[Any, Any, Any]] = None
        self._consistent_heartbeat_count = 0
        self._acquisition_attempted = False
        self._acquisition_reason = ""
        self._timing_policy = InitializationTimingPolicy.for_transport(
            simulated=self._simulated
        )
        self._responses: list[MavlinkMessage] = []
        self._request_started: Optional[float] = None
        self._request_kind: Optional[str] = None
        self._outbound: queue.Queue[Any] = queue.Queue(maxsize=32)
        self._manager: Any = None
        self._transport: Any = None
        self._peer: Any = None
        self._sequences: dict[str, int] = {}
        self._heartbeat_until = 0.0
        self._next_heartbeat = 0.0
        self._log = logging.getLogger("open_dory.client")
        self._motor: Any = None
        from open_dory.motors import MotorControl

        self.motors = MotorControl(self)
        self.mavlink = _Messages(self)
        self.video = _Video(self)
        from open_dory.recovery import RecoveryControl

        self.recovery = RecoveryControl(self)
        self._binding: dict[str, Any] = {"requested": bind_address}

    @property
    def connection_details(self) -> Mapping[str, Any]:
        """Requested/actual local bindings; video is not interface-restricted."""
        with self._condition:
            return MappingProxyType(dict(self._binding))

    @property
    def timing_policy(self) -> InitializationTimingPolicy:
        """Return the isolated initialization timing policy for this client."""
        return self._timing_policy

    @property
    def readiness(self) -> SessionReadiness:
        """Return evidence-based readiness separated from actuation authority."""
        with self._condition:
            now = time.monotonic()
            hb = self._heartbeat
            hb_tuple: Optional[tuple[int, int, int]] = None
            hb_age: Optional[float] = None
            hb_fresh = False
            if hb is not None:
                f = hb.fields
                hb_tuple = (
                    int(f["base_mode"]),
                    int(f["custom_mode"]),
                    int(f["system_status"]),
                )
                hb_age = max(0.0, now - hb.received_at)
                hb_fresh = self._state == "CONNECTED" and hb_age <= self._freshness
            armed_inhibited_eligible = (
                self._state == "CONNECTED"
                and hb_fresh
                and hb_tuple == (128, 2, 4)
                and self._acquisition == "granted"
                and self._motor is None
            )
            return SessionReadiness(
                connected=self._state == "CONNECTED",
                heartbeat_tuple=hb_tuple,
                heartbeat_age=hb_age,
                heartbeat_fresh=hb_fresh,
                consistent_heartbeat_count=self._consistent_heartbeat_count,
                acquisition=self._acquisition,
                remote_ownership="unknown",
                initialization=self._initialization,
                armed_inhibited_eligible=armed_inhibited_eligible,
                timing_policy=self._timing_policy,
            )

    @property
    def status(self) -> ClientStatus:
        """Return an immutable local status snapshot without network I/O."""
        video_running = self.video.running
        with self._condition:
            age = (
                None
                if self._heartbeat is None
                else max(0.0, time.monotonic() - self._heartbeat.received_at)
            )
            return ClientStatus(
                self._state,
                self._simulated,
                self._native,
                self._initialization,
                self._acquisition,
                "unknown",
                age,
                video_running,
                self._error,
                self._received,
                self._dropped,
                self._parse_errors,
            )

    @property
    def capabilities(self) -> Mapping[str, CapabilityStatus]:
        """Return availability; detailed movement authority is in motors.status."""
        with self._condition:
            connected = self._state == "CONNECTED"
            fresh = self._heartbeat is not None and (
                time.monotonic() - self._heartbeat.received_at <= self._freshness
            )
            ready = connected and fresh and self._initialization == "READY"
            authorized = self._simulated or self._connect_authorized
            return MappingProxyType(
                {
                    "observation": CapabilityStatus(True, authorized, connected),
                    "video": CapabilityStatus(
                        True,
                        authorized,
                        connected,
                        "optional video dependencies required",
                    ),
                    "read_requests": CapabilityStatus(
                        True, self._initialization == "READY", ready
                    ),
                    "led": CapabilityStatus(
                        True,
                        self._led_authorized,
                        ready and self._led_authorized,
                        "tested on/off encoding only; no physical acknowledgement",
                    ),
                    "motors": CapabilityStatus(
                        True,
                        self.motors._runtime is not None,
                        ready
                        and self.motors._runtime is not None
                        and not self.motors._runtime.revoked,
                        "explicit start/authority/arm required; no physical-stop guarantee",
                    ),
                }
            )

    @property
    def telemetry(self) -> typed.TelemetrySnapshot:
        """Return frozen typed raw observations with independent message ages."""
        with self._condition:
            now = time.monotonic()
            observations = {
                name: typed.Observation(
                    value,
                    message.received_at,
                    max(0.0, now - message.received_at),
                    self._state == "CONNECTED"
                    and now - message.received_at <= self._freshness,
                    self._simulated,
                    message.present_fields or tuple(message.fields),
                    invalid,
                )
                for name, (value, message, invalid) in self._observations.items()
            }
            return typed.TelemetrySnapshot(**observations)

    @property
    def close_report(self) -> Optional[CloseReport]:
        """Return final local cleanup results, None until close() is attempted."""
        with self._condition:
            return self._close_report

    def connect(self, timeout: float = 10.0) -> None:
        """Establish observation connectivity; no HTTP or outbound MAVLink."""
        _seconds(timeout, "timeout")
        with self._operation:
            with self._condition:
                if self._state == "CONNECTED":
                    return
                if self._state != "NEW":
                    raise SessionStateError("create a new client for a new session")
                if not self._simulated and not self._connect_authorized:
                    raise AuthorizationRequiredError(
                        "UDP requires authorize_connect=True"
                    )
                self._state = "CONNECTING"
                self._thread = threading.Thread(
                    target=self._run,
                    name="open_dory.session",
                    daemon=True,
                )
                self._thread.start()
                deadline = time.monotonic() + timeout
                while self._state == "CONNECTING":
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        self._fail("connection establishment timed out")
                        raise TimeoutError("connection establishment timed out")
                    self._condition.wait(remaining)
                self._require_connected()
            if self._auto_video:
                try:
                    self.video.start()
                except Exception:
                    self.close()
                    raise

    def _require_connected(self) -> None:
        if self._state == "FAILED":
            raise ConnectionLostError(self._error or "session failed")
        if self._state != "CONNECTED":
            raise SessionStateError(f"session is {self._state}")

    def _ready(self, led: bool = False) -> None:
        self._require_connected()
        if (
            self._heartbeat is None
            or time.monotonic() - self._heartbeat.received_at > self._freshness
        ):
            raise ConnectionLostError("expected vehicle heartbeat unavailable/stale")
        if led and (
            self._initialization != "READY"
            or not self._led_authorized
            or int(self._heartbeat.fields.get("base_mode", 0)) & 128
        ):
            raise AuthorizationRequiredError("LED is not authorized and ready")

    def _fail(self, reason: str) -> None:
        with self._condition:
            if self._state in ("CLOSING", "CLOSED"):
                return
            self._error = reason
            if self._motor is not None:
                self._motor.revoke(reason)
            self._state = "FAILED"
            self._native = False
            self._led_authorized = False
            if self._initialization != "NOT_STARTED":
                self._initialization = "FAILED"
            self._stop.set()
            self._condition.notify_all()

    def _record(self, message: MavlinkMessage) -> None:
        with self._condition:
            if (
                message.source_endpoint == _PEER
                and (message.system_id, message.component_id) != (1, 1)
                and message.msg_name == "HEARTBEAT"
                and self._initialization
                in (
                    "INITIALIZING",
                    "READY",
                    "ARMED_INHIBITED",
                    "RECOVERY_INITIALIZING",
                    "RECOVERY_READY",
                )
            ):
                self._fail("vehicle identity changed on active endpoint")
                return
            if message.source_endpoint != _PEER or (
                message.system_id,
                message.component_id,
            ) != (1, 1):
                return
            self._received += 1
            if len(self._messages) == self._messages.maxlen:
                self._dropped += 1
            # Legacy MavlinkMessage permits attribute assignment. Give public
            # consumers their own envelope so they cannot mutate safety state.
            self._messages.append(
                MavlinkMessage(
                    message.msg_id,
                    message.msg_name,
                    message.system_id,
                    message.component_id,
                    message.received_at,
                    message.source_endpoint,
                    dict(message.fields),
                    message.raw_frame,
                    message.present_fields,
                )
            )
            f = message.fields
            if message.msg_name == "HEARTBEAT":
                hb_state = (
                    f.get("base_mode"),
                    f.get("custom_mode"),
                    f.get("system_status"),
                )
                if f.get("type") != 12 or f.get("autopilot") not in (1, 3):
                    self._log.warning(
                        "heartbeat identity mismatch type=%s autopilot=%s state=%s",
                        f.get("type"),
                        f.get("autopilot"),
                        hb_state,
                    )
                    self._fail("expected vehicle identity changed")
                    return
                if hb_state != self._last_heartbeat_state:
                    self._log.info(
                        "heartbeat state transition %s -> %s init=%s",
                        self._last_heartbeat_state,
                        hb_state,
                        self._initialization,
                    )
                    self._last_heartbeat_state = hb_state
                    self._consistent_heartbeat_count = 1
                else:
                    self._consistent_heartbeat_count += 1
                if self._initialization in (
                    "INITIALIZING",
                    "READY",
                    "ARMED_INHIBITED",
                    "RECOVERY_INITIALIZING",
                    "RECOVERY_READY",
                ) and (
                    f.get("base_mode")
                    not in (
                        (0, 128)
                        if self._motor is not None
                        or self._initialization.startswith("RECOVERY_")
                        else (0,)
                    )
                    or f.get("custom_mode") != 2
                    or f.get("system_status") != 4
                ):
                    self._log.warning(
                        "unsupported vehicle control state hb=%s init=%s",
                        hb_state,
                        self._initialization,
                    )
                    self._fail("unsupported vehicle control state; control revoked")
                    return
                self._heartbeat = message
                value = Heartbeat(
                    1,
                    1,
                    int(f["base_mode"]),
                    int(f["custom_mode"]),
                    int(f["system_status"]),
                    int(f["mavlink_version"]),
                    bool(int(f["base_mode"]) & 128),
                    message.received_at,
                )
                self._observations["heartbeat"] = (value, message, ())
                self._observation_counts["heartbeat"] = (
                    self._observation_counts.get("heartbeat", 0) + 1
                )
            elif message.msg_name in _TYPED:
                name, model = _TYPED[message.msg_name]
                value = model(**{field.name: f[field.name] for field in fields(model)})
                invalid = tuple(
                    name
                    for name in ("airspeed", "climb")
                    if message.msg_name == "VFR_HUD"
                    and struct.pack("<f", float(f[name])) == bytes.fromhex("efbeadde")
                )
                if message.msg_name in ("BATTERY_STATUS", "SYS_STATUS"):
                    invalid += tuple(
                        field
                        for field in ("current_battery", "battery_remaining")
                        if f.get(field) == -1
                    )
                if message.msg_name == "BATTERY_STATUS" and 65535 in f["voltages"]:
                    invalid += ("voltages",)
                self._observations[name] = (value, message, invalid)
                self._observation_counts[name] = (
                    self._observation_counts.get(name, 0) + 1
                )
            elif message.msg_name == "AUTOPILOT_VERSION":
                if self._request_kind != "version" or self._request_started is None:
                    self._observations["periodic_version"] = (
                        self._version(message, False),
                        message,
                        (),
                    )
            if self._motor is not None:
                self._motor.observe(message.msg_name, dict(f), message.received_at)
            self.recovery._observe(message.msg_name, dict(f), message.received_at)
            if (
                self._request_started is not None
                and message.received_at >= self._request_started
                and message.msg_name
                in ("COMMAND_ACK", "AUTOPILOT_VERSION", "PARAM_VALUE")
            ):
                if len(self._responses) >= 4096:
                    self._fail("request response capacity exceeded")
                else:
                    self._responses.append(message)
            self._condition.notify_all()

    def _version(self, message: MavlinkMessage, requested: bool) -> VersionInfo:
        f = message.fields
        return VersionInfo(
            int(f["flight_sw_version"]),
            int(f["middleware_sw_version"]),
            int(f["capabilities"]),
            message.received_at,
            requested,
            self._simulated,
        )

    def _run(self) -> None:
        try:
            parser = MavlinkParser(allow_v2=True)
            if self._simulated:
                from open_dory._simulation import SimulatedPeer

                self._peer = SimulatedPeer()
            else:
                from open_dory.mavlink.transport import UdpMavlinkTransport
                from open_dory.netcode.lifecycle import NetcodeSessionManager
                from open_dory.netcode.transport import UdpTransport

                self._transport = UdpMavlinkTransport(self._bind)
                self._manager = NetcodeSessionManager(
                    lambda: UdpTransport(self._bind),
                    max_attempts=1,
                )
                with self._condition:
                    self._binding["mavlink_actual"] = getattr(
                        self._transport, "address", None
                    )
                    self._binding["video_binding"] = (
                        "SDP wildcard; not interface-restricted"
                    )
                self._log.info("connection binding %s", dict(self._binding))
            next_tick = time.monotonic()
            started = next_tick
            previous_tick = next_tick
            while not self._stop.is_set():
                now = time.monotonic()
                if now - previous_tick >= 0.25:
                    self._log.warning(
                        "session worker local scheduling gap=%.3fs", now - previous_tick
                    )
                previous_tick = now
                if self._manager is not None and now >= next_tick:
                    self._manager.tick()
                    next_tick = now + 0.5
                    if self._manager.last_terminal_state is not None:
                        raise ConnectionLostError(
                            f"native session terminated: {self._manager.last_terminal_state}"
                        )
                    session = getattr(self._manager, "session", None)
                    if session is not None:
                        address = getattr(session, "local_address", None)
                        if address and self._binding.get("native_actual") != address:
                            with self._condition:
                                self._binding["native_actual"] = address
                            self._log.info("native actual binding=%s", address)
                with self._condition:
                    accepted = self._simulated and now - started >= 0.05
                    if self._manager is not None:
                        accepted = self._manager.accepted
                    if accepted and self._state == "CONNECTING":
                        self._native = True
                        self._state = "CONNECTED"
                        self._log.info("native session accepted")
                        self._condition.notify_all()
                    if self._initialization in (
                        "READY",
                        "ARMED_INHIBITED",
                        "RECOVERY_READY",
                    ):
                        self._ready()
                if self._peer is not None:
                    datagrams = [(frame, _PEER) for frame in self._peer.poll(now)]
                else:
                    datagrams = self._transport.receive(0.01)
                for data, endpoint in datagrams:
                    if self._stop.is_set():
                        break
                    messages, errors = parser.decode_datagram(data, endpoint)
                    with self._condition:
                        self._parse_errors += errors
                    for message in messages:
                        if self._stop.is_set():
                            break
                        self._record(message)
                with self._condition:
                    self._parse_errors += parser.expire_incomplete()
                    if now < self._heartbeat_until and now >= self._next_heartbeat:
                        self._transmit("heartbeat")
                        self._next_heartbeat = now + 1.0
                    try:
                        kind, sequence, event, result = self._outbound.get_nowait()
                    except queue.Empty:
                        pass
                    else:
                        try:
                            self._ready(led=kind.startswith("led_"))
                            self._request_started = (
                                time.monotonic()
                                if kind in ("version", "parameters")
                                else self._request_started
                            )
                            self._transmit(kind, sequence)
                        except Exception as exc:
                            result.append(exc)
                            raise
                        finally:
                            event.set()
                # Motor reservation/cancellation uses a separate short lock.
                # Never hold the client condition or motor lock during sends.
                if self._motor is not None:
                    self._motor.tick(self._motor_send)
                self._stop.wait(0.01)
        except Exception as exc:
            self._log.error("session terminated: %s", exc)
            self._fail(str(exc))
        finally:
            try:
                self.video._close()
            except Exception as exc:
                with self._condition:
                    self._cleanup_errors.append(f"video: {exc}")
            for label, cleanup in (
                ("native", None if self._manager is None else self._manager.stop),
                ("MAVLink", None if self._transport is None else self._transport.close),
            ):
                if cleanup is not None:
                    try:
                        cleanup()
                    except Exception as exc:
                        with self._condition:
                            self._cleanup_errors.append(f"{label}: {exc}")
            with self._condition:
                self._native = False
                self._condition.notify_all()

    def _transmit(self, kind: str, sequence: Optional[int] = None) -> None:
        if self._stop.is_set():
            raise SessionStateError("session stopping; send cancelled")
        if sequence is None:
            sequence = self._sequences.get(kind, 0)
            self._sequences[kind] = (sequence + 1) % 256
        if kind == "recovery_disarm":
            from open_dory.recovery import RECOVERY_DISABLED_REASON

            raise SessionStateError(RECOVERY_DISABLED_REASON)
        if self._initialization.startswith("RECOVERY_"):
            raise SessionStateError("recovery session is disabled")
        if kind.startswith("stream:"):
            frame = build_stream_request(int(kind.split(":")[1]), sequence)
        else:
            frame = build_request(kind, sequence)
        if self._simulated:
            parser = MavlinkParser(allow_v2=True)
            for response in self._peer.respond(
                "streams" if kind.startswith("stream:") else kind
            ):
                messages, _ = parser.decode_datagram(response, _PEER)
                for message in messages:
                    self._record(message)
        else:
            self._transport.send(frame, _PEER)
        self._log.debug(
            "MAVLink send kind=%s simulated=%s frame=%s",
            kind,
            self._simulated,
            frame.hex(),
        )

    def _send(self, kind: str, sequence: Optional[int] = None) -> None:
        if kind == "recovery_disarm":
            from open_dory.recovery import RECOVERY_DISABLED_REASON

            raise SessionStateError(RECOVERY_DISABLED_REASON)
        event = threading.Event()
        result: list[Exception] = []
        with self._condition:
            self._ready(led=kind.startswith("led_"))
            if self._initialization.startswith("RECOVERY_"):
                raise SessionStateError("recovery session is disabled")
            self._outbound.put_nowait((kind, sequence, event, result))
        while not event.wait(0.05):
            with self._condition:
                self._require_connected()
        if result:
            raise result[0]

    def _wait(self, seconds: float) -> None:
        deadline = time.monotonic() + seconds
        with self._condition:
            while time.monotonic() < deadline:
                self._require_connected()
                self._condition.wait(min(0.1, deadline - time.monotonic()))

    def _wait_for_fresh_heartbeat(
        self, readiness_timeout: float, *, require_disarmed: bool
    ) -> tuple[Any, Any, Any]:
        """Wait for a fresh vehicle heartbeat under ``self._condition``."""
        deadline = time.monotonic() + readiness_timeout
        while True:
            self._require_connected()
            now = time.monotonic()
            if self._heartbeat is not None:
                f = self._heartbeat.fields
                hb_state = (
                    f.get("base_mode"),
                    f.get("custom_mode"),
                    f.get("system_status"),
                )
                if require_disarmed and hb_state != (0, 2, 4):
                    self._log.warning(
                        "initialize_control rejected vehicle state hb=%s",
                        hb_state,
                    )
                    raise SessionStateError(
                        "vehicle not in tested disarmed initialization "
                        f"state: {hb_state}"
                    )
            remaining = deadline - now
            if remaining <= 0:
                raise TimeoutError(
                    "fresh expected heartbeat unavailable before readiness timeout"
                )
            if (
                self._heartbeat is not None
                and now - self._heartbeat.received_at <= self._freshness
            ):
                return (
                    self._heartbeat.fields.get("base_mode"),
                    self._heartbeat.fields.get("custom_mode"),
                    self._heartbeat.fields.get("system_status"),
                )
            self._condition.wait(remaining)

    def acquire_control(
        self,
        *,
        authorize_control: bool = False,
        readiness_timeout: float = 5.0,
    ) -> ControlAcquisitionResult:
        """Explicitly attempt HTTP control acquisition once while preserving observation.

        Returns ``outcome="granted"``, ``"denied"``, or ``"ambiguous"``.
        Explicit rejection sets ``"denied"``; uncertain, malformed, cancelled,
        or timed-out outcomes set ``"ambiguous"``. When denied or ambiguous,
        the session stays ``CONNECTED`` for read-only observation and inhibits
        control without retrying acquisition or assuming ownership release.
        """
        _seconds(readiness_timeout, "readiness_timeout")
        with self._operation:
            if not authorize_control:
                raise AuthorizationRequiredError("authorize_control=True required")
            with self._condition:
                self._require_connected()
                if self._acquisition_attempted:
                    raise SessionStateError(
                        "control acquisition already attempted on this session; "
                        "no automatic retry"
                    )
                self._wait_for_fresh_heartbeat(
                    readiness_timeout, require_disarmed=False
                )
                self._acquisition_attempted = True
                self._acquisition = "ambiguous"
                self._acquisition_reason = ""
                self._http_done.clear()
            if self._simulated:
                with self._condition:
                    self._http_done.set()
                    self._require_connected()
                    self._acquisition = "granted"
                    return ControlAcquisitionResult(
                        outcome="granted",
                        remote_ownership="unknown",
                        simulated=True,
                    )
            from open_dory.control import acquire_control_role

            try:
                acquire_control_role(self._stop, self._bind)
            except ControlAcquisitionError as exc:
                with self._condition:
                    if self._state == "CONNECTED":
                        self._acquisition = exc.outcome
                        self._acquisition_reason = str(exc)
                self._log.warning(
                    "control acquisition %s (observation preserved): %s",
                    exc.outcome,
                    exc,
                )
                return ControlAcquisitionResult(
                    outcome=exc.outcome,
                    remote_ownership="unknown",
                    reason=str(exc),
                    simulated=False,
                )
            finally:
                self._http_done.set()
            with self._condition:
                self._require_connected()
                self._acquisition = "granted"
                self._acquisition_reason = ""
            return ControlAcquisitionResult(
                outcome="granted",
                remote_ownership="unknown",
                simulated=False,
            )

    def initialize_control(
        self,
        *,
        authorize_control: bool = False,
        authorize_led: bool = False,
        readiness_timeout: float = 5.0,
        timing_policy: Optional[InitializationTimingPolicy] = None,
    ) -> InitializationResult:
        """Explicitly obtain role and initialize supported processing, once/session.

        Waits up to readiness_timeout seconds for a fresh expected disarmed
        heartbeat ``(0, 2, 4)`` before any HTTP/MAVLink acquisition (if not
        already acquired via ``acquire_control()``). Uses the isolated
        ``InitializationTimingPolicy`` (retaining the 15 s settle and 10 s
        GCS-heartbeat defaults on UDP; accelerated on memory). Neither result
        establishes exclusive remote ownership. Failed/ambiguous initialization
        cannot be retried on this client.
        """
        _seconds(readiness_timeout, "readiness_timeout")
        policy = self._timing_policy if timing_policy is None else timing_policy
        if (not self._simulated or self._transport is not None) and (
            policy.mode != "legacy_fixed"
            or policy.settle_seconds < DEFAULT_UDP_SETTLE_SECONDS
            or policy.gcs_heartbeat_seconds < DEFAULT_UDP_GCS_HEARTBEAT_SECONDS
        ):
            raise SessionStateError(
                "unvalidated accelerated initialization timing is unavailable on "
                "physical UDP sessions in v0.1.0; legacy_fixed defaults "
                f"({DEFAULT_UDP_SETTLE_SECONDS:.0f}s/{DEFAULT_UDP_GCS_HEARTBEAT_SECONDS:.0f}s) apply"
            )
        with self._operation:
            if not authorize_control:
                raise AuthorizationRequiredError("authorize_control=True required")
            with self._condition:
                self._require_connected()
                if self._initialization != "NOT_STARTED":
                    raise SessionStateError("initialization already attempted")
                self._initialization = "INITIALIZING"
            try:
                with self._condition:
                    self._wait_for_fresh_heartbeat(
                        readiness_timeout, require_disarmed=True
                    )
                    self._ready()
                    already_granted = self._acquisition == "granted"
                    if not already_granted:
                        if self._acquisition_attempted:
                            raise ControlAcquisitionError(
                                (
                                    self._acquisition
                                    if self._acquisition in ("denied", "ambiguous")
                                    else "ambiguous"
                                ),
                                self._acquisition_reason
                                or f"control acquisition previously {self._acquisition}",
                            )
                        self._acquisition_attempted = True
                        self._acquisition = "ambiguous"
                        self._http_done.clear()
                if not already_granted:
                    if not self._simulated:
                        from open_dory.control import acquire_control_role

                        try:
                            acquire_control_role(self._stop, self._bind)
                        except ControlAcquisitionError as exc:
                            with self._condition:
                                self._acquisition = exc.outcome
                                self._acquisition_reason = str(exc)
                            raise
                        finally:
                            self._http_done.set()
                    else:
                        self._http_done.set()
                    with self._condition:
                        self._require_connected()
                        self._acquisition = "granted"
                self._wait(policy.settle_seconds)
                with self._condition:
                    self._heartbeat_until = time.monotonic() + (
                        0.1
                        if self._simulated and policy.gcs_heartbeat_seconds <= 0.1
                        else policy.gcs_heartbeat_seconds + 1.0
                    )
                self._wait(policy.gcs_heartbeat_seconds)
                version = self._request_version(policy.version_timeout_seconds)
                with self._condition:
                    self._require_connected()
                    self._initialization = "READY"
                    self._led_authorized = authorize_led
                    self._timing_policy = policy
                return InitializationResult(self._simulated, self._acquisition, version)
            except Exception as exc:
                with self._condition:
                    if self._state not in ("CLOSING", "CLOSED"):
                        self._fail(f"initialization failed: {exc}")
                raise

    def attach_armed_inhibited(
        self,
        config: Optional[Any] = None,
        *,
        authorize_propulsion: bool = False,
    ) -> None:
        """Attach armed-inhibited runtime for explicit manual disarm.

        Private hardware-validation candidate: supports both ``memory`` and
        authorized ``udp`` sessions when HTTP control acquisition has already
        succeeded (``acquisition == "granted"``) and the vehicle reports a fresh
        supported armed heartbeat ``(128, 2, 4)``. Never emits periodic
        ``RC_CHANNELS_OVERRIDE`` (including neutral vectors), never arms, never
        auto-disarms, and never replays prior commands. Movement, pitch,
        lighting, and arming remain inhibited until explicit manual disarm
        confirms and ``resume_disarmed_initialization()`` completes.
        """
        from open_dory._motor_public import ContinuousRuntime
        from open_dory.motors import ControlConfig

        if config is not None and not isinstance(config, ControlConfig):
            raise ValueError("ControlConfig required")
        if authorize_propulsion is not True:
            raise AuthorizationRequiredError(
                "explicit propulsion authorization required"
            )
        if not self._operation.acquire(blocking=False):
            raise SessionStateError("another operation is active")
        try:
            with self._condition:
                self._require_connected()
                if self._acquisition != "granted":
                    raise SessionStateError(
                        "explicit control acquisition required before attachment"
                    )
                if self._motor is not None or not self._outbound.empty():
                    raise SessionStateError(
                        "motor runtime already selected/work pending"
                    )
                if (
                    self._heartbeat is None
                    or time.monotonic() - self._heartbeat.received_at > self._freshness
                ):
                    raise ConnectionLostError(
                        "fresh vehicle heartbeat required for armed-inhibited attachment"
                    )
                f = self._heartbeat.fields
                hb_state = (
                    f.get("base_mode"),
                    f.get("custom_mode"),
                    f.get("system_status"),
                )
                if hb_state != (128, 2, 4):
                    raise SessionStateError(
                        f"armed-inhibited attachment requires fresh armed state (128, 2, 4), got {hb_state}"
                    )
                runtime = ContinuousRuntime(
                    config or ControlConfig(),
                    authorize=authorize_propulsion,
                    armed_inhibited=True,
                )
                runtime.observed_at = self._heartbeat.received_at
                runtime.freshness = self._freshness
                runtime.led = self._retained_led
                self.motors._runtime = runtime
                self._motor = runtime
                self._initialization = "ARMED_INHIBITED"
                self._heartbeat_until = 0.0
                self._led_authorized = False
        finally:
            self._operation.release()

    def resume_disarmed_initialization(
        self,
        *,
        authorize_led: bool = False,
        readiness_timeout: float = 5.0,
        timing_policy: Optional[InitializationTimingPolicy] = None,
    ) -> InitializationResult:
        """Finish normal disarmed initialization after confirmed manual disarm.

        Reuses the already-granted HTTP control acquisition without repeating
        acquisition, automatically arming, or replaying prior commands.
        """
        _seconds(readiness_timeout, "readiness_timeout")
        with self._condition:
            self._require_connected()
            if self._initialization != "ARMED_INHIBITED":
                raise SessionStateError(
                    "session is not in armed-inhibited attachment state"
                )
            if self._acquisition != "granted":
                raise SessionStateError("control acquisition grant required")
            motor = self._motor
            if (
                motor is None
                or not motor.armed_inhibited
                or motor.revoked
                or motor.phase != "DISARMED"
                or motor.disarm_outcome != "confirmed_disarmed"
            ):
                raise SessionStateError(
                    "confirmed sustained protocol disarm required before resuming "
                    "normal initialization"
                )
            if (
                self._heartbeat is None
                or time.monotonic() - self._heartbeat.received_at > self._freshness
            ):
                raise ConnectionLostError("fresh disarmed heartbeat required")
            f = self._heartbeat.fields
            hb_state = (
                f.get("base_mode"),
                f.get("custom_mode"),
                f.get("system_status"),
            )
            if hb_state != (0, 2, 4):
                raise SessionStateError(
                    f"normal initialization requires disarmed state (0, 2, 4), got {hb_state}"
                )
            self._motor = None
            self.motors._runtime = None
            self._initialization = "NOT_STARTED"
        return self.initialize_control(
            authorize_control=True,
            authorize_led=authorize_led,
            readiness_timeout=readiness_timeout,
            timing_policy=timing_policy,
        )

    def initialize_recovery(
        self, *, authorize_disarm: bool = False, readiness_timeout: float = 5.0
    ) -> None:
        """Disabled fail-closed stub; never acquires HTTP control or sends disarm.

        Automatic connect-and-disarm recovery is disabled following an observed
        unexpected-propulsion event when ``COMMAND_LONG(400, param1=0)`` was sent
        to a vehicle reporting disarmed. Use ``connect()`` for observation-only
        reconnection without propulsion-affecting commands.
        """
        from open_dory.recovery import RECOVERY_DISABLED_REASON

        del authorize_disarm, readiness_timeout
        raise SessionStateError(RECOVERY_DISABLED_REASON)

    def _begin_request(self, kind: str) -> None:
        with self._condition:
            if self._motor is not None:
                raise SessionStateError("read requests excluded during motor run")
            self._ready()
            self._responses = []
            self._request_started = None
            self._request_kind = kind

    def _end_request(self) -> None:
        with self._condition:
            self._request_started = None
            self._request_kind = None
            self._heartbeat_until = 0.0

    def _request_version(self, timeout: float) -> VersionInfo:
        self._begin_request("version")
        try:
            with self._condition:
                self._heartbeat_until = time.monotonic() + timeout
            self._send("version", 0)
            deadline = time.monotonic() + timeout
            with self._condition:
                while True:
                    self._require_connected()
                    acks = [
                        m
                        for m in self._responses
                        if m.msg_name == "COMMAND_ACK"
                        and m.fields.get("command") == 520
                        and m.fields.get("target_system", 0) in (0, 255)
                        and m.fields.get("target_component", 0) in (0, 190)
                    ]
                    versions = [
                        m for m in self._responses if m.msg_name == "AUTOPILOT_VERSION"
                    ]
                    if acks and acks[-1].fields.get("result") != 0:
                        raise SessionStateError("version request rejected")
                    if acks and versions:
                        message = versions[-1]
                        value = self._version(message, True)
                        self._observations["requested_version"] = (value, message, ())
                        return value
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError(
                            "accepted ACK and associated version not received"
                        )
                    self._condition.wait(remaining)
        finally:
            self._end_request()

    def _require_initialized(self) -> None:
        with self._condition:
            self._ready()
            if self._initialization != "READY":
                raise AuthorizationRequiredError("initialize_control first")

    def request_version(self, timeout: float = 5.0) -> VersionInfo:
        """Request reported version fields; periodic reports remain separate."""
        _seconds(timeout, "timeout")
        self._exclude_motor()
        with self._operation:
            self._require_initialized()
            return self._request_version(timeout)

    def read_parameters(self, timeout: float = 10.0) -> ParameterInventory:
        """Collect an indexed read-only list; return explicit partial completeness."""
        _seconds(timeout, "timeout")
        self._exclude_motor()
        with self._operation:
            self._require_initialized()
            return self._read_parameters(timeout)

    def _read_parameters(self, timeout: float) -> ParameterInventory:
        self._begin_request("parameters")
        try:
            with self._condition:
                self._heartbeat_until = time.monotonic() + timeout
            self._send("parameters", 0)
            self._send("parameter_read", 1)
            deadline = time.monotonic() + timeout
            with self._condition:
                while True:
                    self._require_connected()
                    parameters: dict[int, Parameter] = {}
                    duplicates: list[Parameter] = []
                    counts: set[int] = set()
                    for message in self._responses:
                        if message.msg_name != "PARAM_VALUE":
                            continue
                        f = message.fields
                        parameter = Parameter(
                            int(f["param_index"]),
                            str(f["param_id"]),
                            float(f["param_value"]),
                            int(f["param_type"]),
                            int(f["param_count"]),
                            message.received_at,
                        )
                        counts.add(parameter.reported_count)
                        if parameter.index in parameters:
                            duplicates.append(parameter)
                        parameters[parameter.index] = parameter
                    expected = max(counts, default=0)
                    missing = tuple(i for i in range(expected) if i not in parameters)
                    complete = (
                        bool(counts)
                        and len(counts) == 1
                        and not missing
                        and all(0 <= i < expected for i in parameters)
                    )
                    if complete or time.monotonic() >= deadline:
                        return ParameterInventory(
                            tuple(parameters[i] for i in sorted(parameters)),
                            missing,
                            tuple(duplicates),
                            tuple(sorted(counts)),
                            complete,
                            self._simulated,
                        )
                    self._condition.wait(deadline - time.monotonic())
        finally:
            self._end_request()

    def _rich_telemetry_active(self) -> bool:
        """True when all core rich stream types are freshly streaming (>=2 receipts).

        Distinguishes multi-sample active streaming from a single stray message
        or stale prior observation. Does not claim physical sensor validity.
        """
        now = time.monotonic()
        for key in _REQUIRED_RICH_OBSERVATIONS:
            entry = self._observations.get(key)
            if entry is None:
                return False
            if self._observation_counts.get(key, 0) < 2:
                return False
            if not (0 <= now - entry[1].received_at <= self._freshness):
                return False
        return True

    def configure_telemetry(
        self, profile: str = "rich", *, skip_if_active: bool = False
    ) -> TelemetryConfiguration:
        """Send the bounded OEM rich profile; requested rates are not guarantees.

        Preserves conservative parameter-before-RDS ordering. When
        ``skip_if_active=True``, skips parameter read and stream requests if all
        core rich telemetry types have already been freshly received multiple
        times during this session (returning ``requests_sent=0``). No background
        renewal, retry campaign or physical sensor interpretation is introduced.
        """
        if profile != "rich":
            raise ValueError("only the rich profile is supported")
        self._exclude_motor()
        with self._operation:
            self._require_initialized()
            if skip_if_active:
                with self._condition:
                    if self._rich_telemetry_active():
                        observed = tuple(sorted({m.msg_name for m in self._messages}))
                        return TelemetryConfiguration(
                            profile, 0, observed, self._simulated
                        )
            self._read_parameters(0.1 if self._simulated else 10.0)
            with self._condition:
                self._heartbeat_until = time.monotonic() + (
                    1.0 if self._simulated else 20.0
                )
            sent = 0
            for round_index in range(5):
                for index in range(8):
                    self._send(f"stream:{index}", round_index * 8 + index)
                    sent += 1
                self._wait(0.01 if self._simulated else 4.0)
            with self._condition:
                observed = tuple(sorted({m.msg_name for m in self._messages}))
            return TelemetryConfiguration(profile, sent, observed, self._simulated)

    def set_led(self, enabled: bool) -> LedResult:
        """Transmit tested on/off encoding for five seconds at approximately 10 Hz.

        Memory mode accelerates the same 50-frame schedule. Serializes with other
        operations; close/loss cancels it. During public motor control, account
        shared RC frames instead of sending a competing centered LED stream.
        No physical acknowledgement or automatic cleanup/off frame exists.
        """
        if type(enabled) is not bool:
            raise ValueError("enabled must be bool")
        if self.motors._runtime is not None:
            # Compatibility blocking operation accounts shared frames, never
            # queues a centered lighting stream or blocks the RC writer.
            with self._operation:
                self.motors.request_led(enabled)
                started = time.monotonic()
                count = self.motors.status.rc_count
                deadline = started + 5.0
                while time.monotonic() < deadline:
                    self._wait(min(0.02, max(0.0, deadline - time.monotonic())))
                    if self.motors.status.rc_count - count >= 50:
                        break
                return LedResult(
                    enabled,
                    min(50, self.motors.status.rc_count - count),
                    started,
                    time.monotonic(),
                    self._simulated,
                )
        self._exclude_motor()
        with self._operation:
            with self._condition:
                self._exclude_motor()
                self._ready(led=True)
            interval = 0.002 if self._simulated else 0.1
            started = time.monotonic()
            next_due = started
            deadline = started + (10.0 if self._simulated else 5.0)
            sent = 0
            for _index in range(50):
                if next_due >= deadline:
                    break
                self._wait(max(0.0, next_due - time.monotonic()))
                if time.monotonic() >= deadline:
                    break
                frame_started = time.monotonic()
                self._send(
                    "led_on" if enabled else "led_off", self._sequences.get("rc", 0)
                )
                self._retained_led = enabled
                self._sequences["rc"] = (self._sequences.get("rc", 0) + 1) % 256
                sent += 1
                # Never catch up by sending a burst after a scheduling delay.
                next_due = max(next_due + interval, frame_started + interval)
            self._wait(
                interval if self._simulated else max(0.0, deadline - time.monotonic())
            )
            return LedResult(enabled, sent, started, time.monotonic(), self._simulated)

    def close(self) -> None:
        """Cancel operations and close resources; raise if local cleanup is incomplete."""
        with self._close_lock:
            with self._condition:
                if self._state == "CLOSED":
                    return
                self._state = "CLOSING"
                if self._motor is not None:
                    self._motor.revoke("client closed; physical state unknown")
                self._led_authorized = False
                self._stop.set()
                self._condition.notify_all()
            errors: list[str] = []
            if not self._http_done.wait(1.0):
                errors.append("HTTP operation did not finish cancellation")
            try:
                self.video._close()
            except Exception as exc:
                errors.append(f"video: {exc}")
            thread = self._thread
            if thread is not None:
                thread.join(6.0)
                if thread.is_alive():
                    errors.append("session worker did not terminate")
            with self._condition:
                errors.extend(self._cleanup_errors)
                self._close_report = CloseReport(not errors, tuple(errors))
                self._state = "CLOSED" if not errors else "FAILED"
                self._native = False
                self._condition.notify_all()
            if errors:
                raise ShutdownError("; ".join(errors))

    def _exclude_motor(self) -> None:
        with self._condition:
            if self._motor is not None:
                raise SessionStateError("operation excluded during motor run")

    def _start_motor(self, policy: Any, *, authorize: bool = False) -> Any:
        """Private diagnostic hook; never changes ordinary public-client guards."""
        from open_dory._motor import MotorRuntime

        if not self._operation.acquire(blocking=False):
            raise SessionStateError("another operation is active")
        try:
            with self._condition:
                self._require_initialized()
                if self._motor is not None or not self._outbound.empty():
                    raise SessionStateError(
                        "motor run already selected or work pending"
                    )
                if (
                    self._heartbeat is None
                    or self._heartbeat.fields.get("base_mode") != 0
                ):
                    raise SessionStateError("motor entry requires disarmed vehicle")
                self._motor = MotorRuntime(policy, authorize=authorize)
                return self._motor
        finally:
            self._operation.release()

    def _start_public_motor(
        self,
        config: Any,
        authorize: bool,
        *,
        allow_armed_attach: bool = False,
    ) -> None:
        from open_dory._motor_public import ContinuousRuntime

        if not self._operation.acquire(blocking=False):
            raise SessionStateError("another operation is active")
        try:
            with self._condition:
                self._require_initialized()
                if self._motor is not None or not self._outbound.empty():
                    raise SessionStateError(
                        "motor runtime already selected/work pending"
                    )
                if self._heartbeat is None:
                    raise SessionStateError("motor entry requires fresh heartbeat")
                base_mode = self._heartbeat.fields["base_mode"]
                if base_mode != 0 and not (
                    allow_armed_attach
                    and base_mode == 128
                    and self._acquisition == "granted"
                ):
                    raise SessionStateError("motor entry requires disarmed vehicle")
                armed_inhibited = bool(allow_armed_attach and base_mode == 128)
                runtime = ContinuousRuntime(
                    config,
                    authorize=authorize,
                    armed_inhibited=armed_inhibited,
                )
                runtime.observed_at = self._heartbeat.received_at
                runtime.freshness = self._freshness
                runtime.led = self._retained_led
                self.motors._runtime = runtime
                self._motor = runtime
                if armed_inhibited:
                    self._initialization = "ARMED_INHIBITED"
                    self._led_authorized = False
                self._heartbeat_until = 0.0
        finally:
            self._operation.release()

    def _motor_send(
        self, kind: str, axes: tuple[int, int, int]
    ) -> tuple[int, int, int]:
        from open_dory._motor import motor_frame

        # Final healthy-session check. No application lock spans transport I/O.
        with self._condition:
            self._ready()
            if self._stop.is_set():
                raise SessionStateError("session stopping")
            key = "rc" if kind == "rc" else "motor_command"
            sequence = self._sequences.get(key, 1 if key == "motor_command" else 0)
            self._sequences[key] = (sequence + 1) % 256
        axes = self._motor.validate_send(kind, axes)
        if kind == "heartbeat":
            frame = build_request("heartbeat", sequence)
        elif self.motors._runtime is not None:
            frame, axes = self.motors._runtime.prepare_send(kind, sequence, axes)
        else:
            frame = motor_frame(kind, sequence, axes)
        if self._simulated:
            self._peer.consume_motor(frame, time.monotonic())
        else:
            self._transport.send_bounded(frame, _PEER)
        self._log.debug("motor send kind=%s frame=%s", kind, frame.hex())
        return axes

    def __enter__(self) -> DoryClient:
        """Connect and return this client."""
        try:
            self.connect()
        except BaseException:
            self.close()
            raise
        return self

    def __exit__(
        self,
        exc_type: Optional[type[BaseException]],
        exc_value: Optional[BaseException],
        traceback: Optional[TracebackType],
    ) -> None:
        """Close without masking an application exception; inspect close_report."""
        try:
            self.close()
        except ShutdownError:
            if exc_type is None:
                raise
            self._log.exception("cleanup failed while handling application exception")
