"""Offline regression tests for production lifecycle ownership."""

from dataclasses import FrozenInstanceError

import pytest

from open_dory.mavlink.telemetry import TelemetrySnapshot
from open_dory.mavlink.transport import InMemoryMavlinkTransport
from open_dory.netcode.lifecycle import NetcodeSessionManager
from open_dory.netcode.session import NetcodeSession
from open_dory.netcode.transport import InMemoryNetwork


def test_failed_factory_consumes_bounded_attempt():
    calls = []

    def factory():
        calls.append(True)
        raise OSError("bind failed")

    manager = NetcodeSessionManager(factory, max_attempts=1)
    manager.tick()
    manager.tick()
    assert len(calls) == manager.attempts == 1


def test_native_close_releases_transport_after_send_failure(monkeypatch):
    transport = InMemoryNetwork().connect(("127.0.0.1", 1))
    session = NetcodeSession(transport)
    session.prepare_connect("192.168.1.1:40000")

    def fail(*args):
        raise OSError("send failed")

    monkeypatch.setattr(transport, "send", fail)
    with pytest.raises(OSError):
        session.close()
    assert session.closed and transport.closed
    session.close()


def test_snapshot_and_memory_send():
    with pytest.raises(FrozenInstanceError):
        TelemetrySnapshot().system_id = 2
    transport = InMemoryMavlinkTransport()
    transport.send(b"frame", ("127.0.0.1", 1))
    assert transport.sent == [(b"frame", ("127.0.0.1", 1))]
    transport.close()
    with pytest.raises(RuntimeError):
        transport.send(b"frame", ("127.0.0.1", 1))
