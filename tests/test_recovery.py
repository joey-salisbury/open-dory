"""Restricted recovery uses the real parser/session worker, never live sockets."""

import threading
import time

import pytest

from open_dory import DoryClient
from open_dory.exceptions import (
    AuthorizationRequiredError,
    ConnectionLostError,
    SessionStateError,
    TimeoutError,
)
from open_dory.mavlink.parser import MavlinkParser
from open_dory.motors import MovementIntent, PitchUpdate
from tests.test_client_readiness import heartbeat


def ready(*, armed=True):
    client = DoryClient()
    client.connect()
    client._peer.motor_armed = armed
    deadline = time.monotonic() + 1
    while (
        client.telemetry.heartbeat is None
        or client.telemetry.heartbeat.value.armed != armed
    ):
        assert time.monotonic() < deadline
        time.sleep(0.01)
    return client


@pytest.mark.parametrize("armed", [True, False])
def test_recovery_disarm_no_normal_runtime_or_rc(armed):
    client = ready(armed=armed)
    try:
        client.initialize_recovery(authorize_disarm=True)
        assert not client.capabilities["motors"].available
        assert not client.capabilities["led"].authorized
        assert client.recovery.status.observed_armed is armed
        assert not client._peer.motor_frames
        result = client.recovery.disarm(timeout=1)
        assert result.phase == "CONFIRMED_DISARMED"
        assert result.acknowledgement == 0 and result.observed_armed is False
        assert result.physical_state == "unknown"
        assert client._motor is None and client.motors._runtime is None
        frames = list(client._peer.motor_frames)
        assert len(frames) == 1
        messages, errors = MavlinkParser(allow_v2=True).decode_datagram(
            frames[0], ("192.168.1.1", 14550)
        )
        assert errors == 0
        assert messages[0].msg_name == "COMMAND_LONG"
        assert messages[0].fields["command"] == 400
        assert messages[0].fields["param1"] == 0
        with pytest.raises(SessionStateError):
            client.recovery.disarm()
    finally:
        client.close()


def test_recovery_rejects_every_normal_control_entry():
    client = ready()
    try:
        with pytest.raises(AuthorizationRequiredError):
            client.initialize_recovery()
        assert client.status.initialization == "NOT_STARTED"
        client.initialize_recovery(authorize_disarm=True)
        operations = [
            lambda: client.initialize_control(authorize_control=True),
            lambda: client.motors.start(authorize_propulsion=True),
            client.motors.arm,
            lambda: client.motors.acquire_authority("forbidden"),
            lambda: client.motors.submit(None, MovementIntent(1, 0, 1)),
            lambda: client.motors.adjust_pitch(None, PitchUpdate(1, 0, 1)),
            lambda: client.motors.request_led(True),
            client.request_version,
            client.read_parameters,
            lambda: client.set_led(True),
            lambda: client.configure_telemetry("rich"),
            lambda: client._send("led_on"),
        ]
        for operation in operations:
            with pytest.raises((SessionStateError, AuthorizationRequiredError)):
                operation()
        assert not client._peer.motor_frames
    finally:
        client.close()


def test_normal_initialization_still_rejects_armed():
    client = ready()
    try:
        with pytest.raises((SessionStateError, ConnectionLostError)):
            client.initialize_control(authorize_control=True)
        assert client.status.state == "FAILED"
        assert client.status.acquisition == "not_attempted"
    finally:
        client.close()


@pytest.mark.parametrize("failure", ["ack", "state", "rejected"])
def test_recovery_unconfirmed_is_bounded_and_never_retries(failure):
    client = ready()
    try:
        client.initialize_recovery(authorize_disarm=True)
        if failure == "ack":
            client._peer.motor_ack = False
        elif failure == "state":
            client._peer.motor_state_change = False
        else:
            client._peer.motor_result = 2
        with pytest.raises((TimeoutError, SessionStateError)):
            client.recovery.disarm(timeout=0.2)
        assert client.recovery.status.phase == "UNCONFIRMED"
        assert len(client._peer.motor_frames) == 1
        with pytest.raises(SessionStateError):
            client.recovery.disarm()
    finally:
        client.close()
    assert client.recovery.status.observed_armed is None


@pytest.mark.parametrize(
    "changes",
    [
        {"base_mode": 128, "custom_mode": 9},
        {"type": 6},
        {"autopilot": 0},
        {"system": 2},
    ],
)
def test_recovery_rejects_unsupported_state_or_identity(changes):
    client = DoryClient()
    client._state, client._native = "CONNECTED", True
    client._record(heartbeat(time.monotonic(), **changes))
    try:
        with pytest.raises((SessionStateError, ConnectionLostError, TimeoutError)):
            client.initialize_recovery(authorize_disarm=True, readiness_timeout=0.03)
        assert client.status.acquisition == "not_attempted"
        assert client._motor is None
    finally:
        client.close()


def test_recovery_absent_heartbeat_timeout_and_close_cancel():
    client = DoryClient()
    client._state, client._native = "CONNECTED", True
    try:
        with pytest.raises(TimeoutError):
            client.initialize_recovery(authorize_disarm=True, readiness_timeout=0.02)
        assert client.status.acquisition == "not_attempted"
    finally:
        client.close()
    client = ready()
    client.initialize_recovery(authorize_disarm=True)
    client._peer.motor_ack = client._peer.motor_state_change = False
    errors = []

    def disarm():
        try:
            client.recovery.disarm(timeout=2)
        except Exception as exc:
            errors.append(exc)

    worker = threading.Thread(target=disarm)
    worker.start()
    deadline = time.monotonic() + 1
    while not client._peer.motor_frames:
        assert time.monotonic() < deadline
        time.sleep(0.005)
    client.close()
    worker.join(1)
    assert not worker.is_alive() and errors
    assert len(client._peer.motor_frames) == 1
    assert client.recovery.status.observed_armed is None
