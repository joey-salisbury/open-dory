"""Socket-free regressions for platform-specific MAVLink socket binding."""

import socket
from unittest import mock

import pytest

from open_dory.mavlink.transport import UdpMavlinkTransport


@pytest.mark.parametrize("exclusive_option", ["available", "missing", "unsupported"])
def test_exclusive_binding_option(monkeypatch, exclusive_option):
    sock = mock.Mock()
    socket_factory = mock.Mock(return_value=sock)
    monkeypatch.setattr(socket, "socket", socket_factory)
    option = 12345
    if exclusive_option == "missing":
        monkeypatch.delattr(socket, "SO_EXCLUSIVEADDRUSE", raising=False)
    else:
        monkeypatch.setattr(socket, "SO_EXCLUSIVEADDRUSE", option, raising=False)
    if exclusive_option == "unsupported":
        sock.setsockopt.side_effect = OSError("option unsupported")

    transport = UdpMavlinkTransport("127.0.0.1", 14550)
    try:
        socket_factory.assert_called_once_with(socket.AF_INET, socket.SOCK_DGRAM)
        expected = []
        if exclusive_option == "missing":
            sock.setsockopt.assert_not_called()
        else:
            expected.append(mock.call.setsockopt(socket.SOL_SOCKET, option, 1))
        expected.extend(
            [mock.call.bind(("127.0.0.1", 14550)), mock.call.settimeout(0.5)]
        )
        assert sock.mock_calls == expected
        assert not transport.closed
    finally:
        transport.close()
    sock.close.assert_called_once_with()
