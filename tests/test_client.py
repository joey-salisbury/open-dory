"""Socket-free production client integration, concurrency and safety tests."""

import socket
import threading
import time
from dataclasses import FrozenInstanceError

import pytest

from open_dory import DoryClient
from open_dory.exceptions import (
    AuthorizationRequiredError,
    ConnectionLostError,
    SessionStateError,
)


@pytest.fixture(autouse=True)
def no_sockets(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("offline test attempted a socket")

    monkeypatch.setattr(socket, "socket", forbidden)


def eventually(predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline
        time.sleep(0.01)


def test_construction_and_observation():
    client = DoryClient()
    assert client.status.state == "NEW"
    assert client.close_report is None
    with client:
        assert client.status.simulated
        assert client.status.native_connected
        eventually(lambda: client.telemetry.heartbeat is not None)
        message = client.mavlink.receive_message()
        assert message.msg_name == "HEARTBEAT"
        assert message.raw_frame
        assert client.telemetry.attitude is None
        assert client.status.acquisition == "not_attempted"
        assert not client.capabilities["read_requests"].available
        with pytest.raises(AuthorizationRequiredError):
            client.read_parameters()
    assert client.status.state == "CLOSED"
    assert client.close_report.complete
    assert client.close_report.remote_ownership == "unknown"
    assert not client.telemetry.heartbeat.fresh
    with pytest.raises(SessionStateError):
        client.connect()
    client.close()


def test_physical_authorization_before_socket():
    with pytest.raises(AuthorizationRequiredError):
        DoryClient(transport="udp").connect()


def test_supported_simulated_operations_and_video():
    with DoryClient(video=True, message_queue_size=2) as client:
        first = client.video.read()
        assert first.image.shape == (120, 160, 3)
        assert client.video.health.is_receiving
        result = client.initialize_control(authorize_control=True, authorize_led=True)
        assert result.simulated and result.version.requested
        version = client.request_version()
        assert version.simulated
        inventory = client.read_parameters()
        assert inventory.complete
        assert inventory.by_index(1).name == inventory.by_index(2).name
        with pytest.raises(KeyError):
            inventory.by_index(99)
        configuration = client.configure_telemetry()
        assert configuration.requests_sent == 40
        eventually(lambda: client.telemetry.battery is not None)
        assert client.telemetry.attitude.simulated
        assert not client.telemetry.attitude.physically_validated
        assert client.set_led(True).frames_sent == 50
        assert client._peer.led_enabled
        assert client.set_led(False).physical_confirmation == "unavailable"
        assert not client._peer.led_enabled
        assert client.status.messages_dropped > 0
        with pytest.raises(FrozenInstanceError):
            client.status.state = "oops"
        with pytest.raises(TypeError):
            client.capabilities["led"] = None
        client.video.stop()
        assert not client.video.running
        client.video.start()
        assert client.video.read().sequence > first.sequence


def test_controls_need_separate_authorization():
    with DoryClient() as client:
        with pytest.raises(AuthorizationRequiredError):
            client.initialize_control()
        client.initialize_control(authorize_control=True)
        with pytest.raises(AuthorizationRequiredError):
            client.set_led(True)
        with pytest.raises(SessionStateError):
            client.initialize_control(authorize_control=True, authorize_led=True)


def test_blocking_operation_does_not_block_monitoring(monkeypatch):
    with DoryClient(video=True) as client:
        client.initialize_control(authorize_control=True)
        original = client._peer.respond

        def ignore_version(kind):
            return [] if kind == "version" else original(kind)

        monkeypatch.setattr(client._peer, "respond", ignore_version)
        errors = []

        def request():
            try:
                client.request_version(timeout=0.5)
            except Exception as exc:
                errors.append(exc)

        worker = threading.Thread(target=request)
        worker.start()
        before = client.status.messages_received
        assert client.video.read() is not None
        eventually(lambda: client.status.messages_received > before)
        assert client.telemetry.heartbeat.fresh
        worker.join(2)
        assert not worker.is_alive()
        assert errors and "version" in str(errors[0])


def test_close_cancels_active_operation_and_does_not_resume():
    client = DoryClient()
    client.connect()
    client.initialize_control(authorize_control=True, authorize_led=True)
    errors = []

    def operation():
        try:
            client.set_led(True)
        except Exception as exc:
            errors.append(exc)

    thread = threading.Thread(target=operation)
    thread.start()
    time.sleep(0.03)
    client.close()
    thread.join(2)
    assert not thread.is_alive()
    assert errors
    assert client.close_report.complete
    assert not client._thread.is_alive()
    with pytest.raises(SessionStateError):
        client.set_led(False)


def test_lost_heartbeat_revokes_and_never_resumes(monkeypatch):
    client = DoryClient(freshness_seconds=0.5)
    try:
        client.connect()
        client.initialize_control(authorize_control=True, authorize_led=True)
        monkeypatch.setattr(client._peer, "poll", lambda now: [])
        eventually(lambda: client.status.state == "FAILED")
        assert not client.capabilities["led"].available
        with pytest.raises(ConnectionLostError):
            client.set_led(False)
    finally:
        client.close()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"transport": "other"},
        {"message_queue_size": 0},
        {"freshness_seconds": float("nan")},
    ],
)
def test_invalid_constructor(kwargs):
    with pytest.raises(ValueError):
        DoryClient(**kwargs)


def test_close_before_connect_and_context_exception():
    client = DoryClient()
    client.close()
    assert client.close_report.complete
    client = DoryClient()
    with pytest.raises(ValueError), client:
        raise ValueError("application error")
    assert client.close_report.complete
