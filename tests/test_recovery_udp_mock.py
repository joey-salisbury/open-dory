"""Disabled recovery performs zero HTTP or MAVLink TX over concrete UDP mocks."""

import time

import pytest

from open_dory import DoryClient
from open_dory._simulation import SimulatedPeer
from open_dory.exceptions import SessionStateError


@pytest.mark.parametrize("armed", [True, False])
def test_disabled_recovery_and_observation_send_zero_http_or_mavlink(
    monkeypatch, armed
):
    peer = SimulatedPeer()
    peer.motor_armed = armed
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
            calls.append("send")
            raise AssertionError("observation/disabled recovery must not send MAVLink")

        def send_bounded(self, *args):
            calls.append("send_bounded")
            raise AssertionError("observation/disabled recovery must not send MAVLink")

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
        calls.append("http")
        raise AssertionError("observation/disabled recovery must not acquire HTTP")

    monkeypatch.setattr("open_dory.mavlink.transport.UdpMavlinkTransport", Transport)
    monkeypatch.setattr("open_dory.netcode.lifecycle.NetcodeSessionManager", Manager)
    monkeypatch.setattr("open_dory.control.obtain_control", obtain)
    client = DoryClient(
        transport="udp", authorize_connect=True, bind_address="192.168.1.21"
    )
    try:
        client.connect()
        with pytest.raises(SessionStateError, match="disabled"):
            client.initialize_recovery(authorize_disarm=True)
        with pytest.raises(SessionStateError, match="disabled"):
            client.recovery.disarm(timeout=1)
        assert client.status.state == "CONNECTED"
        assert client.status.initialization == "NOT_STARTED"
        assert client.status.acquisition == "not_attempted"
        assert client.recovery.status.phase == "DISABLED"
        assert calls == [] and not peer.motor_frames
    finally:
        client.close()
