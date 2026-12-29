"""Recovery acquisition and disarm over concrete-shape UDP mocks; no sockets."""

import time

import pytest

from open_dory import DoryClient
from open_dory._simulation import SimulatedPeer


@pytest.mark.parametrize("grant", [True, False])
def test_recovery_http_grant_and_single_bounded_disarm(monkeypatch, grant):
    peer = SimulatedPeer()
    peer.motor_armed = True
    calls = []

    class Transport:
        address = ("192.168.1.21", 14550)

        def __init__(self, bind):
            assert bind == "192.168.1.21"

        def receive(self, timeout):
            return [
                (frame, ("192.168.1.1", 14550)) for frame in peer.poll(time.monotonic())
            ]

        def send(self, *args):
            raise AssertionError("recovery must use bounded disarm send only")

        def send_bounded(self, frame, endpoint):
            calls.append("disarm")
            assert endpoint == ("192.168.1.1", 14550)
            peer.consume_motor(frame, time.monotonic())

        def close(self):
            pass

    class Manager:
        accepted = False
        last_terminal_state = None

        def __init__(self, *args, **kwargs):
            pass

        def tick(self):
            self.accepted = True

        def stop(self):
            pass

    def obtain(stop, bind):
        assert not stop.is_set() and bind == "192.168.1.21"
        calls.append("http")
        if not grant:
            raise OSError("HTTP ownership ambiguous")

    monkeypatch.setattr("open_dory.mavlink.transport.UdpMavlinkTransport", Transport)
    monkeypatch.setattr("open_dory.netcode.lifecycle.NetcodeSessionManager", Manager)
    monkeypatch.setattr("open_dory.control.obtain_control", obtain)
    client = DoryClient(
        transport="udp", authorize_connect=True, bind_address="192.168.1.21"
    )
    try:
        client.connect()
        if grant:
            client.initialize_recovery(authorize_disarm=True)
            result = client.recovery.disarm(timeout=1)
            assert result.phase == "CONFIRMED_DISARMED"
            assert calls == ["http", "disarm"]
            assert len(peer.motor_frames) == 1
        else:
            with pytest.raises(OSError):
                client.initialize_recovery(authorize_disarm=True)
            assert client.status.state == "FAILED"
            assert client.status.acquisition == "ambiguous"
            assert calls == ["http"] and not peer.motor_frames
    finally:
        client.close()
