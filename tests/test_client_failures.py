"""Production failure injection with no physical resources."""

import threading
import time

import pytest

from open_dory import DoryClient
from open_dory.exceptions import ConnectionLostError, ShutdownError, TimeoutError
from open_dory.mavlink.parser import MavlinkMessage


def test_public_message_mutation_cannot_modify_safety_state():
    with DoryClient() as client:
        message = client.mavlink.receive_message()
        message.received_at = -1
        assert client.telemetry.heartbeat.received_at > 0


def test_parameter_partial_timeout(monkeypatch):
    with DoryClient() as client:
        client.initialize_control(authorize_control=True)
        original = client._peer.respond
        monkeypatch.setattr(
            client._peer,
            "respond",
            lambda kind: (
                original(kind)[:1] if kind == "parameters" else original(kind)
            ),
        )
        result = client.read_parameters(timeout=0.05)
        assert not result.complete and result.missing_indices == (1, 2)


def test_initialization_failure_stops_session(monkeypatch):
    from open_dory._simulation import SimulatedPeer

    original = SimulatedPeer.respond
    monkeypatch.setattr(
        SimulatedPeer,
        "respond",
        lambda self, kind: ([] if kind == "version" else original(self, kind)),
    )
    client = DoryClient()
    try:
        client.connect()
        monkeypatch.setattr(
            client,
            "_request_version",
            lambda timeout: (_ for _ in ()).throw(TimeoutError("reply lost")),
        )
        with pytest.raises(TimeoutError):
            client.initialize_control(authorize_control=True)
        assert client.status.state == "FAILED"
        assert client.status.remote_ownership == "unknown"
        assert not client.capabilities["led"].available
    finally:
        client.close()


@pytest.mark.parametrize(
    "fields, identity",
    [
        (
            {
                "type": 12,
                "autopilot": 3,
                "base_mode": 128,
                "custom_mode": 2,
                "system_status": 4,
            },
            1,
        ),
        (
            {
                "type": 12,
                "autopilot": 3,
                "base_mode": 0,
                "custom_mode": 9,
                "system_status": 4,
            },
            1,
        ),
        (
            {
                "type": 12,
                "autopilot": 3,
                "base_mode": 0,
                "custom_mode": 2,
                "system_status": 4,
            },
            2,
        ),
    ],
)
def test_control_state_or_identity_change_revokes(fields, identity):
    client = DoryClient()
    try:
        client.connect()
        client.initialize_control(authorize_control=True, authorize_led=True)
        client._record(
            MavlinkMessage(
                0,
                "HEARTBEAT",
                identity,
                1,
                time.monotonic(),
                ("192.168.1.1", 14550),
                fields,
            )
        )
        assert client.status.state == "FAILED"
        with pytest.raises(ConnectionLostError):
            client.set_led(False)
    finally:
        client.close()


def test_cleanup_failure_report_and_other_cleanup(monkeypatch):
    client = DoryClient(video=True)
    client.connect()

    def fail():
        raise RuntimeError("video cleanup failure")

    monkeypatch.setattr(client.video, "_close", fail)
    with pytest.raises(ShutdownError):
        client.close()
    assert not client.close_report.complete
    assert not client._thread.is_alive()
    assert client.status.state == "FAILED"


def test_connect_status_transition_from_worker():
    client = DoryClient()
    observed = [client.status.state]
    worker = threading.Thread(target=client.connect)
    worker.start()
    while worker.is_alive():
        observed.append(client.status.state)
        time.sleep(0.001)
    worker.join()
    observed.append(client.status.state)
    client.close()
    assert "NEW" in observed and "CONNECTING" in observed and "CONNECTED" in observed
