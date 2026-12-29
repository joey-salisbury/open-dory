"""Exercise the UDP client branch using socket-free concrete-shape adapters."""

import socket
import time

import pytest

from open_dory import DoryClient
from open_dory._simulation import SimulatedPeer
from open_dory.exceptions import ConnectionLostError
from open_dory.mavlink.parser import MavlinkParser


@pytest.mark.parametrize("fail_send", [False, True])
def test_udp_branch_shared_transport_and_cleanup(monkeypatch, fail_send):
    def forbidden(*args, **kwargs):
        raise AssertionError("real socket attempted")

    monkeypatch.setattr(socket, "socket", forbidden)
    peer = SimulatedPeer()
    calls = []

    class Transport:
        def __init__(self, bind):
            self.closed = False
            self.responses = []
            calls.append(("bind", bind, self))

        def receive(self, timeout):
            data = self.responses + peer.poll(time.monotonic())
            self.responses = []
            return [(frame, ("192.168.1.1", 14550)) for frame in data]

        def send(self, frame, endpoint):
            calls.append(("send", frame, endpoint))
            if fail_send:
                raise OSError("mock short send")
            messages, errors = MavlinkParser(allow_v2=True).decode_datagram(
                frame, endpoint
            )
            assert not errors
            kind = {76: "version", 21: "parameters"}.get(messages[0].msg_id)
            if kind:
                self.responses.extend(peer.respond(kind))

        def close(self):
            self.closed = True

    class Manager:
        accepted = False
        last_terminal_state = None

        def __init__(self, factory, max_attempts):
            assert max_attempts == 1
            self.stopped = False
            calls.append(("manager", self))

        def tick(self):
            self.accepted = True

        def stop(self):
            self.stopped = True

    def obtain(stop, bind):
        assert not stop.is_set()
        calls.append(("http", bind))

    monkeypatch.setattr("open_dory.mavlink.transport.UdpMavlinkTransport", Transport)
    monkeypatch.setattr("open_dory.netcode.lifecycle.NetcodeSessionManager", Manager)
    monkeypatch.setattr("open_dory.control.acquire_control_role", obtain)
    client = DoryClient(
        transport="udp", authorize_connect=True, bind_address="192.168.1.20"
    )
    try:
        client.connect()
        monkeypatch.setattr(client, "_wait", lambda seconds: None)
        if fail_send:
            with pytest.raises((OSError, ConnectionLostError)):
                client.initialize_control(authorize_control=True)
            assert client.status.state == "FAILED"
        else:
            result = client.initialize_control(authorize_control=True)
            assert not result.simulated
            assert client.read_parameters().complete
            assert client.request_version().requested
    finally:
        client.close()
    transport = next(call[2] for call in calls if call[0] == "bind")
    manager = next(call[1] for call in calls if call[0] == "manager")
    assert transport.closed and manager.stopped
    assert ("http", "192.168.1.20") in calls
    assert all(call[2] == ("192.168.1.1", 14550) for call in calls if call[0] == "send")
    assert client.close_report.complete
