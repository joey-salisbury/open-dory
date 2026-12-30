"""Deterministic Stage 7 startup ordering regressions; no sockets or real delays."""

import socket
import sys
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from open_dory import DoryClient
from open_dory.exceptions import (
    AuthorizationRequiredError,
    ConnectionLostError,
    SessionStateError,
    TimeoutError,
)
from open_dory.mavlink.parser import MavlinkMessage, MavlinkParser

PEER = ("192.168.1.1", 14550)
# Inbound-only 7B packet 14, 2026-12-21 18:23:11.493405 UTC.
# Archive/hash and evidence limitations: docs/STAGE7_INTEGRATION_CORRECTIONS.md.
HEARTBEAT = bytes.fromhex("fe097f010100020000000c03000403dfda")


@pytest.fixture(autouse=True)
def no_sockets(monkeypatch):
    monkeypatch.setattr(
        socket, "socket", MagicMock(side_effect=AssertionError("socket"))
    )


def heartbeat(at, *, endpoint=PEER, system=1, **changes):
    messages, errors = MavlinkParser(allow_v2=True).decode_datagram(HEARTBEAT, endpoint)
    assert errors == 0 and len(messages) == 1
    fields = dict(messages[0].fields)
    fields.update(changes)
    return MavlinkMessage(0, "HEARTBEAT", system, 1, at, endpoint, fields)


@pytest.fixture
def startup(monkeypatch):
    # Isolate readiness from the later, already covered acquisition/version path.
    now = [100.0]
    monkeypatch.setattr(
        "open_dory.client.time", SimpleNamespace(monotonic=lambda: now[0])
    )
    client = DoryClient(transport="udp", authorize_connect=True)
    client._state = "CONNECTED"
    client._native = True
    obtain = MagicMock()
    version = MagicMock(return_value="version result")
    monkeypatch.setattr("open_dory.control.acquire_control_role", obtain)
    monkeypatch.setattr(client, "_request_version", version)
    monkeypatch.setattr(client, "_wait", lambda seconds: None)
    yield client, now, obtain, version
    client.close()


@pytest.mark.parametrize("initial", [None, 96.8])
def test_missing_or_stale_snapshot_waits_for_fresh_received_heartbeat(
    monkeypatch, startup, initial
):
    client, now, obtain, version = startup
    if initial is not None:
        client._record(heartbeat(initial))
        assert not client.telemetry.heartbeat.fresh
    waits = []

    def receive(remaining):
        waits.append(remaining)
        obtain.assert_not_called()
        version.assert_not_called()
        assert not client.capabilities["led"].available
        now[0] += 0.25
        client._record(heartbeat(now[0]))

    monkeypatch.setattr(client._condition, "wait", receive)
    result = client.initialize_control(authorize_control=True, readiness_timeout=2.0)
    assert waits == [2.0]
    assert result.version == "version result"
    obtain.assert_called_once()
    assert client.telemetry.heartbeat.received_at == 100.25
    assert client.telemetry.heartbeat.fresh
    assert client.status.heartbeat_age == 0


@pytest.mark.parametrize("initial", [None, 96.8])
def test_timeout_ignores_unrelated_traffic_and_never_extends_budget(
    monkeypatch, startup, initial
):
    client, now, obtain, version = startup
    if initial is not None:
        client._record(heartbeat(initial))
    waits = []

    def unrelated(remaining):
        waits.append(remaining)
        now[0] += 0.5
        client._record(heartbeat(now[0], endpoint=("192.0.2.1", 14550)))
        # A stale packet must keep its original timestamp, not become fresh
        # merely because it was copied into the typed snapshot during the wait.
        client._record(heartbeat(96.8))

    monkeypatch.setattr(client._condition, "wait", unrelated)
    with pytest.raises(TimeoutError, match="readiness timeout"):
        client.initialize_control(authorize_control=True, readiness_timeout=1)
    assert waits == [1, 0.5]
    assert client.status.state == "FAILED"
    assert client.status.acquisition == "not_attempted"
    assert client.telemetry.heartbeat.received_at == 96.8
    obtain.assert_not_called()
    version.assert_not_called()
    with pytest.raises(ConnectionLostError):
        client.initialize_control(authorize_control=True)


@pytest.mark.parametrize(
    "action", ["close", "native loss", "identity", "armed", "mode"]
)
def test_readiness_wait_cancels_on_terminal_or_unsafe_state(
    monkeypatch, startup, action
):
    client, now, obtain, version = startup
    client._record(heartbeat(96.8))

    def interrupt(remaining):
        if action == "close":
            client.close()
        elif action == "native loss":
            client._fail("native session terminated")
        else:
            changes = {
                "identity": {"system": 2},
                "armed": {"base_mode": 128},
                "mode": {"custom_mode": 9},
            }[action]
            client._record(heartbeat(now[0], **changes))

    monkeypatch.setattr(client._condition, "wait", interrupt)
    with pytest.raises((ConnectionLostError, SessionStateError)):
        client.initialize_control(authorize_control=True)
    obtain.assert_not_called()
    version.assert_not_called()
    assert not client.capabilities["led"].available


@pytest.mark.parametrize("changes", [{"base_mode": 128}, {"type": 6}, {"autopilot": 0}])
def test_preexisting_unsafe_heartbeat_is_not_waited_away(monkeypatch, startup, changes):
    client, now, obtain, version = startup
    client._record(heartbeat(now[0], **changes))
    wait = MagicMock(side_effect=AssertionError("unsafe state must fail immediately"))
    monkeypatch.setattr(client._condition, "wait", wait)
    with pytest.raises((ConnectionLostError, SessionStateError)):
        client.initialize_control(authorize_control=True)
    obtain.assert_not_called()
    wait.assert_not_called()


@pytest.mark.parametrize("budget", [0, -1, float("nan"), float("inf")])
def test_invalid_readiness_budget_does_not_consume_attempt(startup, budget):
    client, now, obtain, version = startup
    with pytest.raises(ValueError):
        client.initialize_control(authorize_control=True, readiness_timeout=budget)
    assert client.status.initialization == "NOT_STARTED"
    obtain.assert_not_called()


def test_authorization_precedes_wait(monkeypatch, startup):
    client, now, obtain, version = startup
    wait = MagicMock(side_effect=AssertionError("not authorized"))
    monkeypatch.setattr(client._condition, "wait", wait)
    with pytest.raises(AuthorizationRequiredError):
        client.initialize_control()
    wait.assert_not_called()
    obtain.assert_not_called()
    assert client.status.initialization == "NOT_STARTED"


def test_fresh_heartbeat_proceeds_without_arbitrary_delay(monkeypatch, startup):
    client, now, obtain, version = startup
    client._record(heartbeat(now[0]))
    wait = MagicMock(side_effect=AssertionError("already ready"))
    monkeypatch.setattr(client._condition, "wait", wait)
    client.initialize_control(authorize_control=True)
    wait.assert_not_called()
    obtain.assert_called_once()


def test_spurious_wake_and_fresh_packet_after_deadline_cannot_extend_wait(
    monkeypatch, startup
):
    client, now, obtain, version = startup
    waits = []

    def wake(remaining):
        waits.append(remaining)
        now[0] += 0.5
        if len(waits) == 2:
            client._record(heartbeat(now[0]))

    monkeypatch.setattr(client._condition, "wait", wake)
    with pytest.raises(TimeoutError):
        client.initialize_control(authorize_control=True, readiness_timeout=1.0)
    assert waits == [1.0, 0.5]
    obtain.assert_not_called()


@pytest.mark.parametrize("close_during_load", [False, True])
def test_slow_video_dependency_load_does_not_block_receive_or_cancellation(
    monkeypatch, close_during_load
):
    client = DoryClient(transport="udp", authorize_connect=True)
    client._state = "CONNECTED"
    client._native = True
    entered, release, recorded = (threading.Event() for _ in range(3))
    stream = MagicMock()
    errors = []

    def construct(**kwargs):
        entered.set()
        assert release.wait(3), "test did not release video dependency loading"
        return stream

    monkeypatch.setitem(
        sys.modules, "open_dory.video.stream", SimpleNamespace(VideoStream=construct)
    )

    def start():
        try:
            client.video.start()
        except Exception as exc:
            errors.append(exc)

    def receive():
        client._record(heartbeat(100.0))
        assert client.telemetry.heartbeat.received_at == 100.0
        if close_during_load:
            client.close()
        recorded.set()

    loader = threading.Thread(target=start)
    receiver = threading.Thread(target=receive)
    try:
        loader.start()
        assert entered.wait(3)
        receiver.start()
        assert recorded.wait(3), "video loading held session/receive/status lock"
        assert not release.is_set()
    finally:
        release.set()
        loader.join(3)
        if receiver.ident is not None:
            receiver.join(3)
        client.close()
    assert not loader.is_alive() and not receiver.is_alive()
    if close_during_load:
        assert len(errors) == 1 and isinstance(errors[0], SessionStateError)
        stream.start.assert_not_called()
    else:
        assert not errors
        stream.start.assert_called_once()
        assert client.close_report.complete
