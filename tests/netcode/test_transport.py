"""Tests for the concrete ``UdpTransport`` adapter.

Uses a mocked socket so no real network I/O (and no live packets) occur.
The transport is verified to bind non-blocking, drain on receive, send
fire-and-forget, close cleanly, and raise after close.
"""

from __future__ import annotations

from unittest import mock

import pytest

from open_dory.netcode.transport import (
    DatagramTransport,
    TransportClosedError,
    UdpTransport,
)


def _make_transport(address=("127.0.0.1", 12345)):
    with mock.patch("open_dory.netcode.transport.socket.socket") as mock_socket:
        instance = mock_socket.return_value
        instance.getsockname.return_value = address
        transport = UdpTransport("127.0.0.1")
    return transport, instance


def test_transport_is_datagram_transport():
    transport, _ = _make_transport()
    assert isinstance(transport, DatagramTransport)


def test_bind_and_address():
    transport, instance = _make_transport(("10.0.0.2", 31415))
    instance.bind.assert_called_once_with(("127.0.0.1", 0))
    instance.setblocking.assert_called_once_with(False)
    assert transport.address == ("10.0.0.2", 31415)
    assert not transport.closed


def test_send_calls_sendto():
    transport, instance = _make_transport()
    transport.send(b"hello", ("192.168.1.1", 40000))
    instance.sendto.assert_called_once_with(b"hello", ("192.168.1.1", 40000))


def test_receive_drains_until_blocking():
    transport, instance = _make_transport()
    instance.recvfrom.side_effect = [
        (b"one", ("192.168.1.1", 40000)),
        (b"two", ("192.168.1.1", 40000)),
        BlockingIOError(),
    ]
    received = transport.receive()
    assert received == [
        (b"one", ("192.168.1.1", 40000)),
        (b"two", ("192.168.1.1", 40000)),
    ]


def test_receive_oserror_stops_draining():
    transport, instance = _make_transport()
    instance.recvfrom.side_effect = [
        (b"one", ("192.168.1.1", 40000)),
        OSError("network down"),
    ]
    received = transport.receive()
    assert received == [(b"one", ("192.168.1.1", 40000))]


def test_close_closes_socket():
    transport, instance = _make_transport()
    transport.close()
    assert transport.closed
    instance.close.assert_called_once()


def test_close_is_idempotent():
    transport, instance = _make_transport()
    transport.close()
    transport.close()
    instance.close.assert_called_once()


def test_operations_raise_after_close():
    transport, instance = _make_transport()
    transport.close()
    with pytest.raises(TransportClosedError):
        transport.send(b"x", ("192.168.1.1", 40000))
    with pytest.raises(TransportClosedError):
        transport.receive()
