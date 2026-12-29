"""Disabled recovery fail-closed containment and heartbeat transition logging."""

import logging
import time

import pytest

from open_dory import DoryClient
from open_dory.exceptions import ConnectionLostError, SessionStateError
from open_dory.recovery import RECOVERY_DISABLED_REASON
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
@pytest.mark.parametrize("authorize", [False, True])
def test_recovery_disabled_fails_closed_without_tx(armed, authorize):
    client = ready(armed=armed)
    try:
        assert client.recovery.status.phase == "DISABLED"
        assert client.recovery.status.observed_armed is armed
        with pytest.raises(SessionStateError, match="disabled"):
            client.initialize_recovery(authorize_disarm=authorize)
        with pytest.raises(SessionStateError, match="disabled"):
            client.recovery.disarm(timeout=1)
        assert client.status.initialization == "NOT_STARTED"
        assert client.status.acquisition == "not_attempted"
        assert client.recovery.status.phase == "DISABLED"
        assert client._motor is None and client.motors._runtime is None
        assert not client._peer.motor_frames
    finally:
        client.close()


def test_recovery_send_and_transmit_guards_refuse_recovery_disarm():
    client = ready(armed=True)
    try:
        with pytest.raises(SessionStateError) as exc_info:
            client._send("recovery_disarm")
        assert str(exc_info.value) == RECOVERY_DISABLED_REASON
        with pytest.raises(SessionStateError) as exc_info:
            client._transmit("recovery_disarm")
        assert str(exc_info.value) == RECOVERY_DISABLED_REASON
        assert not client._peer.motor_frames
    finally:
        client.close()


def test_normal_initialization_rejects_armed_and_logs_tuple(caplog):
    client = ready(armed=True)
    try:
        with caplog.at_level(logging.WARNING, logger="open_dory.client"):
            with pytest.raises((SessionStateError, ConnectionLostError)) as exc_info:
                client.initialize_control(authorize_control=True)
        assert "(128, 2, 4)" in str(exc_info.value)
        assert any("(128, 2, 4)" in rec.getMessage() for rec in caplog.records)
        assert client.status.state == "FAILED"
        assert client.status.acquisition == "not_attempted"
    finally:
        client.close()


def test_heartbeat_state_transitions_logged_at_info_without_spam(caplog):
    client = DoryClient()
    client._state, client._native = "CONNECTED", True
    try:
        with caplog.at_level(logging.INFO, logger="open_dory.client"):
            now = time.monotonic()
            client._record(heartbeat(now, base_mode=0, custom_mode=2, system_status=4))
            client._record(
                heartbeat(now + 0.1, base_mode=0, custom_mode=2, system_status=4)
            )
            client._record(
                heartbeat(now + 0.2, base_mode=128, custom_mode=2, system_status=4)
            )
            client._record(
                heartbeat(now + 0.3, base_mode=128, custom_mode=2, system_status=4)
            )
        messages = [
            r.getMessage()
            for r in caplog.records
            if "heartbeat state transition" in r.getMessage()
        ]
        assert len(messages) == 2
        assert "None -> (0, 2, 4)" in messages[0]
        assert "(0, 2, 4) -> (128, 2, 4)" in messages[1]
    finally:
        client.close()
