"""Persistent window policy and serialized session ownership, all offline."""

import threading
import time

import pytest

from open_dory import DoryClient
from open_dory.apps.pilot import app
from open_dory.apps.pilot._connection import PilotConnection
from open_dory.apps.pilot._logic import InputSample, Profile
from open_dory.apps.pilot._network import select_address


def wait_for(predicate, seconds=3):
    deadline = time.monotonic() + seconds
    while not predicate():
        assert time.monotonic() < deadline
        time.sleep(0.005)


def connection(create=DoryClient, initialize=app.initialize):
    args = app.build_parser().parse_args([])
    return PilotConnection(args, Profile(), create, initialize, app.VideoPreparation)


def test_failed_attempt_retry_new_session_and_loss_cleanup():
    clients = []

    def create(**kwargs):
        c = DoryClient(**kwargs)
        clients.append(c)
        if len(clients) == 1:
            c.connect = lambda: (_ for _ in ()).throw(OSError("Dory powered off"))
        return c

    manager = connection(create)
    try:
        assert manager.start()
        wait_for(lambda: not manager.busy)
        assert manager.state == "Connection failed"
        assert "powered off" in manager.error
        assert manager.start()
        wait_for(lambda: manager.session_ready)
        assert not manager.start()  # Ready session cannot overlap a retry.
        clients[-1]._fail("mock native loss")
        wait_for(lambda: not manager.busy)
        assert manager.state == "Connection lost"
        assert clients[-1].motors.status.revoked
        assert clients[-1].close_report.complete
        assert manager.result["shutdown"]["outcome"] == "session_unavailable"
        assert len(clients) == 2
    finally:
        manager.close()


def test_cancel_initialization_is_responsive_and_serialized():
    entered = threading.Event()

    def initialize(client, *args, **kwargs):
        client.connect()
        entered.set()
        assert client._stop.wait(2)
        raise RuntimeError("cancelled")

    manager = connection(initialize=initialize)
    assert manager.start()
    assert entered.wait(1)
    at = time.monotonic()
    manager.cancel()
    assert time.monotonic() - at < 0.2
    manager.close()
    assert not manager.busy
    assert manager.state == "Not connected"
    assert manager.client.close_report.complete


def test_window_keeps_polling_failed_or_initializing_attempt(monkeypatch):
    polled = []

    class Window:
        identity = {}

        def __init__(self, *args):
            self.closed = False

        def poll(self):
            polled.append(time.monotonic())
            return InputSample(polled[-1], quit=len(polled) > 25)

        def draw(self, frame, lines):
            assert not any("observed armed=False" in s for s in lines)

        def pace(self):
            time.sleep(0.005)

        def close(self):
            self.closed = True

    monkeypatch.setattr(app, "PilotWindow", Window)
    monkeypatch.setattr(
        app,
        "DoryClient",
        lambda **kwargs: (_ for _ in ()).throw(OSError("no interface")),
    )
    args = app.build_parser().parse_args([])
    code, report = app.run(args, Profile())
    assert code == 0
    assert len(polled) == 26
    assert report["connection_state"] == "Connection failed"
    assert report["connection_attempts"][0]["error"] == "no interface"


def test_explicit_binding_bypasses_route_lookup():
    assert select_address("192.168.1.21")[0] == "192.168.1.21"
    assert select_address("0.0.0.0")[0] == "0.0.0.0"
    with pytest.raises(ValueError):
        select_address("127.0.0.1")


def test_route_selection_changes_per_attempt_and_rejects_internet(monkeypatch):
    addresses = iter(["192.168.110.76", "192.168.1.20", "192.168.1.21"])

    class Socket:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def connect(self, peer):
            assert peer == ("192.168.1.1", 40000)

        def getsockname(self):
            return next(addresses), 12345

    monkeypatch.setattr(
        "open_dory.apps.pilot._network.socket.socket", lambda *args: Socket()
    )
    with pytest.raises(OSError, match="No Dory-subnet route"):
        select_address("auto")
    assert select_address("auto")[0] == "192.168.1.20"
    assert select_address("auto")[0] == "192.168.1.21"


def test_recovery_attempt_never_creates_normal_authority_or_video():
    clients = []

    def create(**kwargs):
        assert not kwargs["video"]
        client = DoryClient(**kwargs)
        connect = client.connect

        def armed_connect():
            connect()
            client._peer.motor_armed = True

        client.connect = armed_connect
        clients.append(client)
        return client

    manager = connection(create)
    assert manager.start(recovery=True)
    wait_for(lambda: not manager.busy)
    assert manager.result["recovery"]["phase"] == "CONFIRMED_DISARMED"
    assert manager.state == "Recovery/disarm"
    assert clients[0]._motor is None
    assert clients[0].close_report.complete
    assert len(clients[0]._peer.motor_frames) == 1

    # Closing a completed recovery session transitions cleanly to Not connected
    # while preserving the recovery outcome for operator review.
    manager.cancel()
    assert manager.state == "Not connected"
    assert manager.result["recovery"]["phase"] == "CONFIRMED_DISARMED"
    assert not manager.blocked


def test_failed_and_pre_disarm_recovery_record_true_outcome():
    # Case 1: initialize_recovery fails before disarm is ever sent.
    def create_pre_fail(**kwargs):
        client = DoryClient(**kwargs)
        client.initialize_recovery = lambda **kw: (_ for _ in ()).throw(
            RuntimeError("unsupported armed state")
        )
        return client

    manager = connection(create_pre_fail)
    assert manager.start(recovery=True)
    wait_for(lambda: not manager.busy)
    assert manager.state == "Connection failed"
    assert manager.result["recovery"]["phase"] == "NOT_STARTED"
    assert clients_closed(manager)

    # Case 2: disarm times out / fails after initialize_recovery succeeds.
    def create_disarm_fail(**kwargs):
        client = DoryClient(**kwargs)
        connect = client.connect

        def armed_connect():
            connect()
            client._peer.motor_armed = True

        client.connect = armed_connect
        init_rec = client.initialize_recovery

        def init_then_fail(**kw):
            init_rec(**kw)

            def fail_disarm(**dkw):
                client.recovery._phase = "UNCONFIRMED"
                raise TimeoutError("recovery disarm unconfirmed")

            client.recovery.disarm = fail_disarm

        client.initialize_recovery = init_then_fail
        return client

    manager = connection(create_disarm_fail)
    assert manager.start(recovery=True)
    wait_for(lambda: not manager.busy)
    assert manager.state == "Connection failed"
    assert manager.result["recovery"]["phase"] == "UNCONFIRMED"
    assert clients_closed(manager)


def clients_closed(manager):
    return manager.client is not None and manager.client.close_report.complete
