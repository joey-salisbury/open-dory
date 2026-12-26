"""Strict HTTP validation and cancellable socket adapter tests (mock sockets)."""

import threading
from unittest.mock import MagicMock

import pytest

from open_dory.control import _REQUEST, _validate, obtain_control

BODY = b'{"status":0,"msg":"success","data":{"controlrole":true}}'


def response(body=BODY, extra=b""):
    return (
        b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
        + str(len(body)).encode()
        + extra
        + b"\r\n\r\n"
        + body
    )


def test_validated_grant_and_fragments():
    raw = response()
    assert _validate(raw)
    assert not _validate(raw[:5])
    assert not _validate(raw[:-1])


@pytest.mark.parametrize(
    "raw",
    [
        response() + b"extra",
        response(extra=b"\r\nContent-Length: 56"),
        response(extra=b"\r\nTransfer-Encoding: chunked"),
        response().replace(b"200 OK", b"302 Found"),
        response(BODY.replace(b"true", b"false")),
        response(BODY.replace(b'"status":0', b'"status":false')),
        response(BODY.replace(b'"status":0', b'"status":0,"status":0')),
        b"X" * 8193,
    ],
)
def test_reject_denied_ambiguous_or_unbounded_response(raw):
    with pytest.raises((ValueError, UnicodeError)):
        _validate(raw)


def test_socket_adapter_partial_send_and_response(monkeypatch):
    sock = MagicMock()
    sock.connect_ex.return_value = 0
    sock.getsockopt.return_value = 0
    sock.getpeername.return_value = ("192.168.1.1", 80)
    sock.send.side_effect = [10, len(_REQUEST) - 10]
    raw = response()
    sock.recv.side_effect = [raw[:30], raw[30:]]
    monkeypatch.setattr("open_dory.control.socket.socket", lambda *a: sock)
    turns = iter(
        [([], [sock], []), ([], [sock], []), ([sock], [], []), ([sock], [], [])]
    )
    monkeypatch.setattr("open_dory.control.select.select", lambda *a: next(turns))
    obtain_control(threading.Event(), "0.0.0.0")
    assert sock.send.call_args_list[0].args[0] == _REQUEST
    assert sock.send.call_args_list[1].args[0] == _REQUEST[10:]
    sock.close.assert_called_once()


def test_cancel_before_connect_and_close(monkeypatch):
    sock = MagicMock()
    monkeypatch.setattr("open_dory.control.socket.socket", lambda *a: sock)
    stop = threading.Event()
    stop.set()
    with pytest.raises(RuntimeError, match="cancelled"):
        obtain_control(stop, "0.0.0.0")
    sock.connect_ex.assert_not_called()
    sock.close.assert_called_once()
