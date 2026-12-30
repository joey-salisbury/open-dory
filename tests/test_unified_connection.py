"""Offline regression tests for the unified progressive connection architecture.

Covers sustained disarm confirmation floors, armed-inhibited attachment with
zero periodic RC transmission, unconditional physical UDP restrictions, HTTP
denied-vs-ambiguous classification with observation preservation, isolated
initialization timing policy defaults, connection loss races, and unified
Connect/Reconnect UI state rendering. All tests run with sockets blocked.
"""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from open_dory import DoryClient
from open_dory._motor import (
    MIN_DISARM_CONFIRM_HEARTBEATS,
    MIN_DISARM_CONFIRM_SECONDS,
    MotorPolicy,
    MotorRuntime,
)
from open_dory.control import _classify_response, acquire_control_role
from open_dory.exceptions import (
    AuthorizationRequiredError,
    ControlAcquisitionError,
    SessionStateError,
)
from open_dory.mavlink.parser import MavlinkParser
from open_dory.motors import ControlConfig
from open_dory.status import (
    CANDIDATE_UDP_GCS_HEARTBEAT_SECONDS,
    CANDIDATE_UDP_SETTLE_SECONDS,
    DEFAULT_MEMORY_GCS_HEARTBEAT_SECONDS,
    DEFAULT_MEMORY_SETTLE_SECONDS,
    DEFAULT_UDP_GCS_HEARTBEAT_SECONDS,
    DEFAULT_UDP_SETTLE_SECONDS,
    ControlAcquisitionResult,
    InitializationTimingPolicy,
)
from tests.test_client_readiness import heartbeat


class _Clock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now


def _http_response(
    status_line: str = "HTTP/1.1 200 OK",
    body: bytes = b'{"status":0,"msg":"success","data":{"controlrole":false}}',
    extra_headers: bytes = b"",
    content_type: bytes = b"application/json",
    include_length: bool = True,
) -> bytes:
    headers = b""
    if content_type:
        headers += b"Content-Type: " + content_type + b"\r\n"
    if include_length:
        headers += f"Content-Length: {len(body)}\r\n".encode()
    headers += extra_headers
    return status_line.encode("ascii") + b"\r\n" + headers + b"\r\n" + body


def _make_runtime(*, armed_inhibited: bool = False, **kwargs):
    clock = _Clock()
    motor = MotorRuntime(
        MotorPolicy(**kwargs),
        authorize=True,
        clock=clock,
        armed_inhibited=armed_inhibited,
    )
    motor.freshness = 3.0
    sends: list[tuple[float, str, tuple[int, int, int]]] = []

    def send(kind: str, axes: tuple[int, int, int]) -> None:
        sends.append((clock(), kind, axes))

    return motor, clock, sends, send


def _hb(
    motor: MotorRuntime, clock: _Clock, base_mode: int, custom: int = 2, status: int = 4
) -> None:
    motor.observe(
        "HEARTBEAT",
        {"base_mode": base_mode, "custom_mode": custom, "system_status": status},
        clock(),
    )


def _ack(
    motor: MotorRuntime, clock: _Clock, result: int = 0, command: int = 400
) -> None:
    motor.observe("COMMAND_ACK", {"command": command, "result": result}, clock())


def _wait_for_heartbeat(
    client: DoryClient, *, armed: bool, timeout: float = 2.0
) -> None:
    deadline = time.monotonic() + timeout
    while True:
        hb = client.telemetry.heartbeat
        if hb is not None and hb.fresh and hb.value.armed is armed:
            return
        assert time.monotonic() < deadline, f"timed out waiting for armed={armed}"
        time.sleep(0.01)


# ---------------------------------------------------------------------------
# 1. Disarm confirmation hard floors & sustained post-ACK verification
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad_count", [0, 1, 2, -1, True])
def test_policy_and_config_reject_weakened_disarm_heartbeats(bad_count):
    with pytest.raises(ValueError):
        MotorPolicy(disarm_confirm_heartbeats=bad_count)
    with pytest.raises(ValueError):
        ControlConfig(disarm_confirm_heartbeats=bad_count)


@pytest.mark.parametrize("bad_seconds", [0.0, 0.5, 0.99, -1.0, float("nan"), True])
def test_policy_and_config_reject_weakened_disarm_window(bad_seconds):
    with pytest.raises(ValueError):
        MotorPolicy(disarm_confirm_seconds=bad_seconds)
    with pytest.raises(ValueError):
        ControlConfig(disarm_confirm_seconds=bad_seconds)


def test_disarm_requires_three_distinct_consistent_heartbeats_and_one_second():
    assert MIN_DISARM_CONFIRM_HEARTBEATS == 3
    assert MIN_DISARM_CONFIRM_SECONDS == 1.0
    motor, clock, sends, send = _make_runtime(armed_inhibited=True)
    motor.transition(False)
    motor.tick(send)
    assert [k for _, k, _ in sends] == ["disarm"]

    clock.now += 0.05
    _ack(motor, clock, 0)
    assert motor.phase == "DISARMING"

    # 3 distinct heartbeats within < 1.0 s must NOT confirm.
    for _ in range(3):
        clock.now += 0.2
        _hb(motor, clock, 0)
    assert motor.phase == "DISARMING"
    assert motor.disarm_confirm_count == 3

    # Duplicate timestamp does NOT count or advance window.
    _hb(motor, clock, 0)
    assert motor.phase == "DISARMING"

    # Reaching >= 1.0 s post-ACK with a fresh distinct consistent heartbeat confirms.
    clock.now += 0.5  # total since ACK: 1.1 s
    _hb(motor, clock, 0)
    assert motor.phase == "DISARMED"
    assert motor.disarm_outcome == "confirmed_disarmed"
    assert motor.snapshot()["physical_outcome"] == "unavailable"


def test_disarm_confirmation_resets_on_armed_flicker_and_inconsistent_tuple():
    motor, clock, sends, send = _make_runtime(armed_inhibited=True)
    motor.transition(False)
    motor.tick(send)
    clock.now += 0.05
    _ack(motor, clock, 0)

    # Two consistent disarmed heartbeats.
    clock.now += 0.3
    _hb(motor, clock, 0, custom=2, status=4)
    clock.now += 0.3
    _hb(motor, clock, 0, custom=2, status=4)
    assert motor.disarm_confirm_count == 2

    # Intervening armed heartbeat resets confirmation count to 0.
    clock.now += 0.2
    _hb(motor, clock, 128, custom=2, status=4)
    assert motor.disarm_confirm_count == 0
    assert motor.phase == "DISARMING"

    # Inconsistent tuple resets streak back to 1.
    clock.now += 0.3
    _hb(motor, clock, 0, custom=2, status=4)
    clock.now += 0.3
    _hb(motor, clock, 0, custom=19, status=4)
    assert motor.disarm_confirm_count == 1
    assert motor.phase == "DISARMING"

    # Complete with 2 more matching (19, 4) heartbeats (3 consecutive total).
    clock.now += 0.3
    _hb(motor, clock, 0, custom=19, status=4)
    assert motor.phase == "DISARMING"
    clock.now += 0.3
    _hb(motor, clock, 0, custom=19, status=4)
    assert motor.phase == "DISARMED"
    assert motor.disarm_outcome == "confirmed_disarmed"


def test_disarm_ignores_stale_out_of_order_and_presend_ack():
    motor, clock, sends, send = _make_runtime(armed_inhibited=True)
    motor.transition(False)
    _ack(motor, clock, 0)  # pre-send ACK ignored
    assert motor.ack is None
    motor.tick(send)
    clock.now += 0.05
    _ack(motor, clock, 0)

    # Duplicate success ACK must not reset disarm_ack_at.
    first_ack_at = motor.disarm_ack_at
    clock.now += 0.4
    _ack(motor, clock, 0)
    assert motor.disarm_ack_at == first_ack_at

    # Stale heartbeat (older than freshness window) ignored.
    clock.now += 0.2
    motor.observe(
        "HEARTBEAT",
        {"base_mode": 0, "custom_mode": 2, "system_status": 4},
        clock() - 4.0,
    )
    assert motor.disarm_confirm_count == 0

    # Out-of-order heartbeat ignored.
    clock.now += 0.1
    _hb(motor, clock, 0)
    assert motor.disarm_confirm_count == 1
    motor.observe(
        "HEARTBEAT",
        {"base_mode": 0, "custom_mode": 2, "system_status": 4},
        clock() - 0.05,
    )
    assert motor.disarm_confirm_count == 1


def test_disarm_post_ack_timeout_and_revocation_on_connection_loss():
    motor, clock, sends, send = _make_runtime(armed_inhibited=True)
    motor.transition(False)
    motor.tick(send)
    clock.now += 0.05
    _ack(motor, clock, 0)
    clock.now += 0.5
    _hb(motor, clock, 0)
    # Never reaches 3 heartbeats within post-ACK confirmation timeout (5.0 s).
    clock.now += 5.1
    motor.tick(send)
    assert motor.phase == "UNCERTAIN"
    assert motor.disarm_outcome == "unconfirmed_timeout"

    motor2, clock2, _, send2 = _make_runtime(armed_inhibited=True)
    motor2.transition(False)
    motor2.tick(send2)
    motor2.revoke("connection lost")
    assert motor2.revoked is True
    assert motor2.disarm_outcome == "unconfirmed_revoked"
    assert motor2.snapshot()["physical_outcome"] == "unavailable"


# ---------------------------------------------------------------------------
# 2. Armed-inhibited attachment: zero periodic RC, explicit disarm only
# ---------------------------------------------------------------------------


def test_armed_inhibited_memory_session_emits_zero_rc_and_allows_manual_disarm():
    client = DoryClient(transport="memory")
    client.connect()
    try:
        client._peer.motor_armed = True
        _wait_for_heartbeat(client, armed=True)

        acq = client.acquire_control(authorize_control=True)
        assert acq.outcome == "granted"
        assert acq.remote_ownership == "unknown"
        assert client.readiness.armed_inhibited_eligible is True

        client.attach_armed_inhibited(authorize_propulsion=True)
        st = client.motors.status
        assert st.armed_inhibited is True
        assert st.movement_inhibited is True
        assert st.transition.phase == "ARMED"
        assert st.observed_armed is True
        assert st.owner is None
        assert st.commanded_axes == (0, 0, 0)
        assert st.last_transmitted_axes == (0, 0, 0)

        # Wait multiple scheduler cycles: ZERO frames emitted (no neutral RC!).
        time.sleep(0.35)
        assert len(client._peer.motor_frames) == 0
        assert client.motors.status.rc_count == 0

        # Non-disarm actions are rejected.
        with pytest.raises(SessionStateError):
            client.motors.arm()
        with pytest.raises(SessionStateError):
            client.motors.acquire_authority("pilot")
        with pytest.raises((AuthorizationRequiredError, SessionStateError)):
            client.motors.request_led(True)

        # Explicit manual disarm sends exactly one COMMAND_LONG(400, param1=0)
        # and zero RC_CHANNELS_OVERRIDE frames, confirming via sustained heartbeats.
        client.motors.disarm()
        deadline = time.monotonic() + 3.0
        while client.motors.status.transition.phase != "DISARMED":
            assert time.monotonic() < deadline, client.motors.status
            time.sleep(0.02)

        final = client.motors.status
        assert final.transition.disarm_outcome == "confirmed_disarmed"
        assert final.transition.disarm_confirm_count >= 3
        assert final.observed_armed is False
        assert final.rc_count == 0

        parser = MavlinkParser(allow_v2=True)
        decoded = []
        for raw in client._peer.motor_frames:
            msgs, errs = parser.decode_datagram(raw, ("192.168.1.1", 14550))
            assert errs == 0
            decoded.extend(msgs)
        assert len(decoded) == 1
        assert decoded[0].msg_name == "COMMAND_LONG"
        assert decoded[0].fields["command"] == 400
        assert decoded[0].fields["param1"] == 0.0
    finally:
        client.close()


# ---------------------------------------------------------------------------
# 3. Armed-inhibited UDP candidate guards & resume after confirmed disarm
# ---------------------------------------------------------------------------


def test_armed_attach_udp_requires_grant_propulsion_auth_and_fresh_armed_hb():
    from open_dory.exceptions import AuthorizationRequiredError

    client = DoryClient(transport="udp", authorize_connect=True)
    client._state = "CONNECTED"
    client._native = True
    try:
        # Missing propulsion auth rejected.
        with pytest.raises(AuthorizationRequiredError):
            client.attach_armed_inhibited(authorize_propulsion=False)

        # Missing HTTP control grant rejected.
        client._record(
            heartbeat(time.monotonic(), base_mode=128, custom_mode=2, system_status=4)
        )
        with pytest.raises(SessionStateError, match="control acquisition"):
            client.attach_armed_inhibited(authorize_propulsion=True)

        # Unsupported tuple rejected even with grant.
        client._acquisition = "granted"
        client._record(
            heartbeat(time.monotonic(), base_mode=128, custom_mode=19, system_status=4)
        )
        with pytest.raises(SessionStateError, match=r"\(128, 2, 4\)"):
            client.attach_armed_inhibited(authorize_propulsion=True)

        # Fresh supported (128, 2, 4) with grant attaches in ARMED_INHIBITED mode.
        client._record(
            heartbeat(time.monotonic(), base_mode=128, custom_mode=2, system_status=4)
        )
        client.attach_armed_inhibited(authorize_propulsion=True)
        assert client.status.initialization == "ARMED_INHIBITED"
        assert client.motors.status.armed_inhibited is True
        assert client.motors.status.movement_inhibited is True
        assert client.motors.status.rc_count == 0
        # Non-disarm SDK ops remain blocked while ARMED_INHIBITED.
        with pytest.raises(SessionStateError):
            client.request_version()
        with pytest.raises(SessionStateError):
            client.read_parameters()
        with pytest.raises(AuthorizationRequiredError):
            client.set_led(True)
    finally:
        client._state = "CLOSED"


def test_armed_inhibited_resume_after_confirmed_disarm_reuses_grant():
    client = DoryClient(transport="memory")
    client.connect()
    try:
        client._peer.motor_armed = True
        _wait_for_heartbeat(client, armed=True)

        acq = client.acquire_control(authorize_control=True)
        assert acq.outcome == "granted"
        client.attach_armed_inhibited(authorize_propulsion=True)
        assert client.status.initialization == "ARMED_INHIBITED"

        # Cannot resume before manual disarm confirms.
        with pytest.raises(SessionStateError, match="confirmed sustained"):
            client.resume_disarmed_initialization()

        client.motors.disarm()
        deadline = time.monotonic() + 3.0
        while client.motors.status.transition.phase != "DISARMED":
            assert time.monotonic() < deadline, client.motors.status
            time.sleep(0.02)

        assert client.motors.status.rc_count == 0
        _wait_for_heartbeat(client, armed=False)

        # Resume normal disarmed initialization reusing the existing grant.
        init_res = client.resume_disarmed_initialization(authorize_led=True)
        assert init_res.acquisition == "granted"
        assert client.status.initialization == "READY"
        assert client.capabilities["led"].authorized is True
        # Start normal motors disarmed — no auto-arm or replay.
        client.motors.start(ControlConfig(), authorize_propulsion=True)
        st = client.motors.status
        assert st.armed_inhibited is False
        assert st.transition.phase == "DISARMED"
        assert st.observed_armed is False
        assert st.owner is None
    finally:
        client.close()


# ---------------------------------------------------------------------------
# 4. HTTP denied vs ambiguous classification & observation preservation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw",
    [
        _http_response(
            body=b'{"status":0,"msg":"denied","data":{"controlrole":false}}'
        ),
        _http_response(body=b'{"status":1,"msg":"busy","data":{}}'),
        _http_response(status_line="HTTP/1.1 403 Forbidden", body=b""),
        _http_response(status_line="HTTP/1.1 401 Unauthorized", body=b""),
        _http_response(status_line="HTTP/1.1 409 Conflict", body=b""),
        _http_response(status_line="HTTP/1.1 423 Locked", body=b""),
    ],
)
def test_http_explicit_denials_classified_as_denied(raw):
    assert _classify_response(raw) == "denied"


@pytest.mark.parametrize(
    "raw",
    [
        _http_response(status_line="HTTP/1.1 302 Found", body=b""),
        _http_response(status_line="HTTP/1.1 500 Internal Server Error", body=b""),
        _http_response(status_line="HTTP/1.1 404 Not Found", body=b""),
        _http_response(
            status_line="HTTP/1.1 403 Forbidden", body=b"x", include_length=False
        ),
        _http_response(
            body=b'{"status":0,"msg":"success","data":{"controlrole":"false"}}'
        ),
        _http_response(body=b'{"status":1,"msg":"weird","data":{"controlrole":true}}'),
        _http_response(body=b'{"status":0,"msg":"success","data":{"controlrole":1}}'),
        _http_response(body=b"{not-json"),
        _http_response(extra_headers=b"Transfer-Encoding: chunked\r\n"),
        _http_response() + b"trailing",
    ],
)
def test_http_uncertain_responses_classified_as_ambiguous(raw):
    with pytest.raises((ValueError, UnicodeError)):
        _classify_response(raw)


def test_acquire_control_role_distinguishes_denied_from_ambiguous(monkeypatch):
    monkeypatch.setattr(
        "open_dory.control._perform_obtain",
        lambda stop, bind: "denied",
    )
    with pytest.raises(ControlAcquisitionError) as exc_info:
        acquire_control_role(threading.Event(), "0.0.0.0")
    assert exc_info.value.outcome == "denied"

    monkeypatch.setattr(
        "open_dory.control._perform_obtain",
        lambda stop, bind: (_ for _ in ()).throw(TimeoutError("timeout")),
    )
    with pytest.raises(ControlAcquisitionError) as exc_info:
        acquire_control_role(threading.Event(), "0.0.0.0")
    assert exc_info.value.outcome == "ambiguous"


@pytest.mark.parametrize("outcome", ["denied", "ambiguous"])
def test_client_acquire_control_preserves_observation_and_inhibits_retry(
    monkeypatch, outcome
):
    client = DoryClient(transport="udp", authorize_connect=True)
    # Simulate already-connected observation session with fresh heartbeat (no sockets).
    client._state = "CONNECTED"
    client._native = True
    client._record(
        heartbeat(time.monotonic(), base_mode=0, custom_mode=2, system_status=4)
    )
    monkeypatch.setattr(
        "open_dory.control.acquire_control_role",
        lambda stop, bind: (_ for _ in ()).throw(
            ControlAcquisitionError(outcome, f"mock {outcome}")
        ),
    )
    try:
        res = client.acquire_control(authorize_control=True)
        assert res.outcome == outcome
        assert res.remote_ownership == "unknown"
        assert client.status.state == "CONNECTED"
        assert client.status.acquisition == outcome
        assert client.status.initialization == "NOT_STARTED"
        assert client.readiness.connected is True
        assert client.readiness.acquisition == outcome
        assert client.readiness.remote_ownership == "unknown"
        # No automatic or repeated acquisition on the same client.
        with pytest.raises(SessionStateError, match="already attempted"):
            client.acquire_control(authorize_control=True)
    finally:
        client._state = "CLOSED"


# ---------------------------------------------------------------------------
# 5. Isolated InitializationTimingPolicy defaults
# ---------------------------------------------------------------------------


def test_initialization_timing_policy_retains_existing_defaults():
    udp = InitializationTimingPolicy.for_transport(simulated=False)
    assert udp.settle_seconds == DEFAULT_UDP_SETTLE_SECONDS == 15.0
    assert udp.gcs_heartbeat_seconds == DEFAULT_UDP_GCS_HEARTBEAT_SECONDS == 10.0
    assert udp.mode == "legacy_fixed"

    cand = InitializationTimingPolicy.evidence_based_candidate(simulated=False)
    assert cand.settle_seconds == CANDIDATE_UDP_SETTLE_SECONDS == 0.2
    assert cand.gcs_heartbeat_seconds == CANDIDATE_UDP_GCS_HEARTBEAT_SECONDS == 2.0
    assert cand.mode == "evidence_based_candidate"

    mem = InitializationTimingPolicy.for_transport(simulated=True)
    assert mem.settle_seconds == DEFAULT_MEMORY_SETTLE_SECONDS == 0.03
    assert mem.gcs_heartbeat_seconds == DEFAULT_MEMORY_GCS_HEARTBEAT_SECONDS == 0.03

    with pytest.raises(ValueError):
        InitializationTimingPolicy(mode="evidence_based")
    with pytest.raises(ValueError):
        InitializationTimingPolicy(settle_seconds=-1.0)
    with pytest.raises(ValueError):
        InitializationTimingPolicy(version_timeout_seconds=0.0)


def test_cli_exposes_no_accelerated_timing_flag_and_udp_rejects_shortened_policy():
    from open_dory.apps.pilot.app import build_parser

    with pytest.raises(SystemExit):
        build_parser().parse_args(["--timing-policy", "candidate"])

    udp_client = DoryClient(transport="udp", authorize_connect=True)
    udp_client._state = "CONNECTED"
    udp_client._native = True
    try:
        for policy in (
            InitializationTimingPolicy.evidence_based_candidate(simulated=False),
            InitializationTimingPolicy(
                settle_seconds=0.2,
                gcs_heartbeat_seconds=10.0,
                mode="legacy_fixed",
            ),
            InitializationTimingPolicy(
                settle_seconds=15.0,
                gcs_heartbeat_seconds=2.0,
                mode="legacy_fixed",
            ),
        ):
            with pytest.raises(SessionStateError, match="legacy_fixed defaults"):
                udp_client.initialize_control(
                    authorize_control=True, timing_policy=policy
                )
        assert udp_client.status.initialization == "NOT_STARTED"
        assert udp_client.status.acquisition == "not_attempted"
    finally:
        udp_client._state = "CLOSED"


# ---------------------------------------------------------------------------
# 6. Unified Connect/Reconnect UI & observation preservation on denied/ambiguous
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("outcome", ["denied", "ambiguous"])
def test_progressive_init_preserves_observation_on_acquisition_failure(outcome):
    from open_dory.apps.pilot_qt.controller import _initialize_with_telemetry

    fake_client = MagicMock()
    fake_client._simulated = False
    fake_client.status = SimpleNamespace(state="CONNECTED")
    fake_client.readiness = SimpleNamespace(
        heartbeat_fresh=True,
        heartbeat_tuple=(0, 2, 4),
    )
    fake_client.acquire_control.return_value = ControlAcquisitionResult(
        outcome=outcome, remote_ownership="unknown", reason=f"mock {outcome}"
    )
    conn = SimpleNamespace(
        state="Initializing",
        stop=threading.Event(),
        observation_only=False,
        control_inhibited_reason="",
        result={},
    )
    _initialize_with_telemetry(
        fake_client,
        ControlConfig(),
        authorize_led=False,
        enhanced_telemetry=False,
        connection=conn,
    )
    assert conn.observation_only is True
    assert conn.result["acquisition"]["outcome"] == outcome
    assert outcome in conn.control_inhibited_reason.lower()
    fake_client.initialize_control.assert_not_called()
    fake_client.motors.start.assert_not_called()


def test_progressive_init_attaches_armed_inhibited_on_granted_udp():
    from open_dory.apps.pilot_qt.controller import _initialize_with_telemetry

    fake_client = MagicMock()
    fake_client._simulated = False
    fake_client.status = SimpleNamespace(state="CONNECTED")
    fake_client.readiness = SimpleNamespace(
        heartbeat_fresh=True,
        heartbeat_tuple=(128, 2, 4),
    )
    fake_client.acquire_control.return_value = ControlAcquisitionResult(
        outcome="granted", remote_ownership="unknown"
    )
    conn = SimpleNamespace(
        state="Initializing",
        stop=threading.Event(),
        observation_only=False,
        armed_inhibited=False,
        control_inhibited_reason="",
        result={},
    )
    _initialize_with_telemetry(
        fake_client,
        ControlConfig(),
        authorize_led=False,
        enhanced_telemetry=False,
        connection=conn,
    )
    assert conn.armed_inhibited is True
    assert conn.observation_only is False
    fake_client.acquire_control.assert_called_once_with(authorize_control=True)
    fake_client.attach_armed_inhibited.assert_called_once()
    fake_client.initialize_control.assert_not_called()
    fake_client.motors.start.assert_not_called()


def test_progressive_init_keeps_unsupported_udp_observation_only_without_http():
    from open_dory.apps.pilot_qt.controller import _initialize_with_telemetry

    fake_client = MagicMock()
    fake_client._simulated = False
    fake_client.status = SimpleNamespace(state="CONNECTED")
    fake_client.readiness = SimpleNamespace(
        heartbeat_fresh=True,
        heartbeat_tuple=(128, 19, 4),
    )
    conn = SimpleNamespace(
        state="Initializing",
        stop=threading.Event(),
        observation_only=False,
        armed_inhibited=False,
        control_inhibited_reason="",
        result={},
    )
    _initialize_with_telemetry(
        fake_client,
        ControlConfig(),
        authorize_led=False,
        enhanced_telemetry=False,
        connection=conn,
    )
    assert conn.observation_only is True
    assert "unsupported state" in conn.control_inhibited_reason.lower()
    fake_client.acquire_control.assert_not_called()
    fake_client.initialize_control.assert_not_called()
    fake_client.motors.start.assert_not_called()


def test_unified_connect_reconnect_and_ownership_status_rendering():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from open_dory.apps.pilot_qt.controller import PilotViewState
    from open_dory.apps.pilot_qt.video_widget import (
        StateCard,
        _status_text_and_tone,
    )

    _ = QApplication.instance() or QApplication([])
    card = StateCard()

    # Normal disconnected landing screen retains Connect to Dory + Start Simulation.
    card.update_state(
        PilotViewState(connection_state="Not connected", has_attempted=False)
    )
    assert card.connect_btn.text() == "Connect to Dory"
    assert not card.connect_btn.isHidden()
    assert not card.simulate_btn.isHidden()
    assert card.observe_btn.isHidden()

    # Connection-loss screen shows single primary Reconnect (F5) action only.
    card.update_state(
        PilotViewState(
            connection_state="Connection lost",
            has_attempted=True,
            can_retry=True,
            session_mode="manual",
        )
    )
    assert not card.retry_btn.isHidden()
    assert card.retry_btn.text() == "Reconnect (F5)"
    assert card.connect_btn.isHidden()
    assert card.simulate_btn.isHidden()
    assert card.observe_btn.isHidden()
    assert "UNKNOWN" in card.warning.text()
    assert "engaged" in card.warning.text().lower()

    # Clean disconnected state after session end stays simple landing view.
    card.update_state(
        PilotViewState(connection_state="Not connected", has_attempted=True)
    )
    assert card.connect_btn.text() == "Connect to Dory"
    assert not card.simulate_btn.isHidden()
    assert card.observe_btn.isHidden()

    denied_text, denied_tone = _status_text_and_tone(
        PilotViewState(connection_state="Observing", acquisition_outcome="denied")
    )
    ambig_text, ambig_tone = _status_text_and_tone(
        PilotViewState(connection_state="Observing", acquisition_outcome="ambiguous")
    )
    assert "Denied" in denied_text and denied_tone == "danger"
    assert "Ambiguous" in ambig_text and ambig_tone == "danger"
    assert denied_text != ambig_text


@pytest.mark.parametrize("state", ["Arming", "Disarming", "Transition pending"])
def test_motor_transition_states_keep_live_viewport_and_no_false_stale_banner(state):
    pytest.importorskip("PySide6")
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QApplication

    from open_dory.apps.pilot_qt.controller import PilotViewState
    from open_dory.apps.pilot_qt.video_widget import VideoViewport

    _ = QApplication.instance() or QApplication([])
    viewport = VideoViewport()
    try:
        frame = QImage(160, 120, QImage.Format.Format_BGR888)
        frame.fill(0)
        viewport.set_frame(frame)

        # Fresh video during Arming/Disarming/Transition pending stays live.
        viewport.update_state(
            PilotViewState(
                connection_state=state,
                session_mode="manual",
                controls_enabled=True,
                video_stale=False,
                video_age=0.1,
            )
        )
        assert viewport.state_card.isHidden()
        assert viewport.stale_banner.isHidden()

        # Genuine stale video during transition STILL shows stale warning.
        viewport.update_state(
            PilotViewState(
                connection_state=state,
                session_mode="manual",
                controls_enabled=True,
                video_stale=True,
                video_age=4.2,
            )
        )
        assert viewport.state_card.isHidden()
        assert not viewport.stale_banner.isHidden()

        # Genuine connection loss DOES show simplified Reconnect (F5) card.
        viewport.update_state(
            PilotViewState(
                connection_state="Connection lost",
                session_mode="manual",
                can_retry=True,
                video_stale=True,
                video_age=4.5,
            )
        )
        assert not viewport.state_card.isHidden()
        assert not viewport.state_card.retry_btn.isHidden()
        assert viewport.state_card.retry_btn.text() == "Reconnect (F5)"
        assert viewport.state_card.observe_btn.isHidden()
        assert viewport.state_card.simulate_btn.isHidden()

        # Genuine unconfirmed disarm keeps warning card visible.
        viewport.update_state(
            PilotViewState(
                connection_state="Disarming",
                session_mode="manual",
                unconfirmed_disarm=True,
                can_retry=True,
                video_stale=False,
                video_age=0.1,
            )
        )
        assert not viewport.state_card.isHidden()
        assert "UNKNOWN" in viewport.state_card.warning.text()
    finally:
        viewport.close()


def test_reconnect_button_and_f5_invoke_same_workflow_and_dialog_keeps_observe(
    tmp_path,
):
    pytest.importorskip("PySide6")
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from open_dory.apps.pilot_qt.controller import SessionCoordinator
    from open_dory.apps.pilot_qt.dialogs import ConnectDialog
    from open_dory.apps.pilot_qt.settings import PreferencesStore
    from open_dory.apps.pilot_qt.widgets import FooterBar

    _ = QApplication.instance() or QApplication([])
    dlg = ConnectDialog()
    assert dlg.observe_radio.isEnabled()
    dlg.observe_radio.setChecked(True)
    assert dlg.selected_mode() == "udp_observe"
    assert not dlg.recovery_radio.isEnabled()
    dlg.close()

    footer = FooterBar()
    assert footer.retry_btn.text() == "Reconnect (F5)"
    assert footer.observe_btn.isHidden()
    footer.close()

    store = PreferencesStore(
        QSettings(str(tmp_path / "f5.ini"), QSettings.Format.IniFormat)
    )
    coord = SessionCoordinator(preferences=store)
    calls = []
    coord._last_mode = "udp_manual"
    coord.start_session = lambda mode, **kw: calls.append((mode, kw)) or True  # type: ignore[method-assign]
    try:
        # Both footer/card Reconnect (F5) button and F5 key invoke retry().
        assert coord.retry() is True
        assert calls == [("udp_manual", {"bind_address": coord._last_bind_address})]
    finally:
        coord.close()
