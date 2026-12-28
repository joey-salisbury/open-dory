"""Bounded HTTP acquisition; local TCP close never establishes role release."""

import errno
import json
import logging
import select
import socket
import threading
import time
from typing import Any

_REQUEST = (
    b"POST /v1/control HTTP/1.1\r\nHost: 192.168.1.1\r\n"
    b"Content-Type: application/json\r\nContent-Length: 20\r\n"
    b"Connection: close\r\n\r\n" + b'{"control":"obtain"}'
)


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate HTTP JSON member")
        result[key] = value
    return result


def _validate(raw: bytes) -> bool:
    boundary = raw.find(b"\r\n\r\n")
    if boundary < 0:
        if len(raw) > 8192:
            raise ValueError("HTTP header too large")
        return False
    if boundary > 8192:
        raise ValueError("HTTP header too large")
    lines = raw[:boundary].decode("ascii").split("\r\n")
    if lines[0] != "HTTP/1.1 200 OK":
        raise ValueError("HTTP acquisition denied/unexpected status")
    headers = {}
    for line in lines[1:]:
        name, separator, value = line.partition(":")
        name = name.lower()
        if not separator or not name or name != name.strip() or name in headers:
            raise ValueError("invalid/duplicate HTTP header")
        headers[name] = value.strip()
    length = headers.get("content-length", "")
    if (
        not length.isascii()
        or not length.isdecimal()
        or not 0 < int(length) <= 4096
        or "transfer-encoding" in headers
        or "content-encoding" in headers
        or headers.get("content-type", "").lower()
        not in ("application/json", "application/json; charset=utf-8")
    ):
        raise ValueError("unexpected HTTP framing/content type")
    body = raw[boundary + 4 :]
    if len(body) < int(length):
        return False
    if len(body) != int(length):
        raise ValueError("trailing HTTP bytes")
    result = json.loads(body, object_pairs_hook=_unique)
    if (
        result != {"status": 0, "msg": "success", "data": {"controlrole": True}}
        or type(result["status"]) is not int
        or type(result["data"]["controlrole"]) is not bool
    ):
        raise ValueError("HTTP acquisition denied/ambiguous schema")
    return True


def obtain_control(stop: threading.Event, bind_address: str) -> None:
    """One cancellable transaction with absolute 10s connect/2s response bounds.

    Runs on the application's operation thread, not the maintenance worker.
    No retry, redirect, release or automatic recovery is attempted.
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind((bind_address, 0))
        sock.setblocking(False)
        if stop.is_set():
            raise RuntimeError("acquisition cancelled")
        code = sock.connect_ex(("192.168.1.1", 80))
        if code not in (0, errno.EINPROGRESS, errno.EWOULDBLOCK, 10035, 10036):
            raise OSError(code, "HTTP connection failed")
        deadline = time.monotonic() + 10.0
        connected = False
        sent = 0
        raw = b""
        while not stop.is_set():
            if time.monotonic() >= deadline:
                raise TimeoutError("HTTP deadline exceeded; ownership unknown")
            readable, writable, exceptional = select.select(
                [sock],
                [sock] if sent < len(_REQUEST) else [],
                [sock],
                0.02,
            )
            if stop.is_set():
                break
            if exceptional:
                raise OSError("HTTP socket exception")
            if writable:
                error = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
                if error:
                    raise OSError(error, "HTTP connect/send failed")
                if sock.getpeername() != ("192.168.1.1", 80):
                    raise OSError("unexpected HTTP endpoint")
                if not connected:
                    connected = True
                    logging.getLogger(__name__).info(
                        "HTTP acquisition local_actual=%s peer=%s",
                        sock.getsockname(),
                        sock.getpeername(),
                    )
                    deadline = time.monotonic() + 2.0
                try:
                    count = sock.send(_REQUEST[sent:])
                    if count <= 0:
                        raise OSError("HTTP send closed")
                    sent += count
                except BlockingIOError:
                    pass
            if readable:
                if not connected or sent != len(_REQUEST):
                    raise OSError("premature HTTP response")
                try:
                    part = sock.recv(12300 - len(raw))
                except BlockingIOError:
                    continue
                if not part:
                    raise OSError("HTTP closed before complete grant")
                raw += part
                if _validate(raw):
                    return
        raise RuntimeError("acquisition cancelled; ownership unknown")
    finally:
        sock.close()
