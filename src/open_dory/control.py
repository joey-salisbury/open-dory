"""Bounded HTTP acquisition; local TCP close never establishes role release."""

import errno
import json
import logging
import select
import socket
import threading
import time
from typing import Any, Optional

from open_dory.exceptions import ControlAcquisitionError

_REQUEST = (
    b"POST /v1/control HTTP/1.1\r\nHost: 192.168.1.1\r\n"
    b"Content-Type: application/json\r\nContent-Length: 20\r\n"
    b"Connection: close\r\n\r\n" + b'{"control":"obtain"}'
)

_EXPLICIT_DENY_STATUSES = (
    "HTTP/1.1 401 ",
    "HTTP/1.1 403 ",
    "HTTP/1.1 409 ",
    "HTTP/1.1 423 ",
)


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate HTTP JSON member")
        result[key] = value
    return result


def _classify_response(raw: bytes) -> Optional[str]:
    """Classify a complete HTTP response as ``granted`` or ``denied``.

    Returns ``None`` while more bytes are required. Raises ``ValueError`` for
    malformed, truncated, unexpected, or otherwise ambiguous responses.
    """
    boundary = raw.find(b"\r\n\r\n")
    if boundary < 0:
        if len(raw) > 8192:
            raise ValueError("HTTP header too large")
        return None
    if boundary > 8192:
        raise ValueError("HTTP header too large")
    lines = raw[:boundary].decode("ascii").split("\r\n")
    status_line = lines[0]
    is_200 = status_line == "HTTP/1.1 200 OK"
    is_explicit_http_deny = status_line.startswith(_EXPLICIT_DENY_STATUSES)
    if not is_200 and not is_explicit_http_deny:
        raise ValueError("HTTP acquisition ambiguous/unexpected status")
    headers = {}
    for line in lines[1:]:
        name, separator, value = line.partition(":")
        name = name.lower()
        if not separator or not name or name != name.strip() or name in headers:
            raise ValueError("invalid/duplicate HTTP header")
        headers[name] = value.strip()
    if "transfer-encoding" in headers or "content-encoding" in headers:
        raise ValueError("unexpected HTTP framing/content type")
    body = raw[boundary + 4 :]
    if is_explicit_http_deny:
        if "content-length" in headers:
            length = headers["content-length"]
            if (
                not length.isascii()
                or not length.isdecimal()
                or not 0 <= int(length) <= 4096
            ):
                raise ValueError("unexpected HTTP framing/content type")
            if len(body) < int(length):
                return None
            if len(body) != int(length):
                raise ValueError("trailing HTTP bytes")
        elif body:
            raise ValueError("ambiguous HTTP denial body without Content-Length")
        return "denied"
    length = headers.get("content-length", "")
    if (
        not length.isascii()
        or not length.isdecimal()
        or not 0 < int(length) <= 4096
        or headers.get("content-type", "").lower()
        not in ("application/json", "application/json; charset=utf-8")
    ):
        raise ValueError("unexpected HTTP framing/content type")
    if len(body) < int(length):
        return None
    if len(body) != int(length):
        raise ValueError("trailing HTTP bytes")
    result = json.loads(body, object_pairs_hook=_unique)
    if not isinstance(result, dict):
        raise ValueError("HTTP acquisition ambiguous schema")
    if (
        result == {"status": 0, "msg": "success", "data": {"controlrole": True}}
        and type(result["status"]) is int
        and type(result["data"]["controlrole"]) is bool
    ):
        return "granted"
    # Explicit denial requires valid, unambiguous rejection schema.
    data = result.get("data")
    if (
        set(result.keys()) == {"status", "msg", "data"}
        and type(result["status"]) is int
        and type(result["msg"]) is str
        and isinstance(data, dict)
        and set(data.keys()) == {"controlrole"}
        and type(data["controlrole"]) is bool
        and data["controlrole"] is False
    ):
        return "denied"
    if (
        "status" in result
        and type(result["status"]) is int
        and result["status"] != 0
        and type(result.get("msg")) is str
        and (
            not isinstance(data, dict)
            or "controlrole" not in data
            or data["controlrole"] is False
        )
    ):
        return "denied"
    raise ValueError("HTTP acquisition ambiguous schema")


def _validate(raw: bytes) -> bool:
    """Validate a strict grant response (compat helper for existing callers)."""
    outcome = _classify_response(raw)
    if outcome is None:
        return False
    if outcome == "granted":
        return True
    raise ValueError("HTTP acquisition denied/unexpected status")


def _perform_obtain(stop: threading.Event, bind_address: str) -> str:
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
                outcome = _classify_response(raw)
                if outcome is not None:
                    return outcome
        raise RuntimeError("acquisition cancelled; ownership unknown")
    finally:
        sock.close()


def acquire_control_role(stop: threading.Event, bind_address: str) -> str:
    """Attempt one cancellable control acquisition and classify outcome.

    Returns ``"granted"`` on strict positive grant. Raises
    ``ControlAcquisitionError(outcome="denied", ...)`` only on explicit HTTP
    rejection, and ``ControlAcquisitionError(outcome="ambiguous", ...)`` on all
    uncertain, timed-out, cancelled, malformed, or socket-error outcomes.
    """
    try:
        outcome = _perform_obtain(stop, bind_address)
    except ControlAcquisitionError:
        raise
    except Exception as exc:
        raise ControlAcquisitionError(
            "ambiguous", str(exc) or type(exc).__name__
        ) from exc
    if outcome == "granted":
        return "granted"
    raise ControlAcquisitionError(
        "denied", "HTTP control acquisition explicitly denied"
    )


def obtain_control(stop: threading.Event, bind_address: str) -> None:
    """One cancellable transaction with absolute 10s connect/2s response bounds.

    Runs on the application's operation thread, not the maintenance worker.
    No retry, redirect, release or automatic recovery is attempted.
    """
    outcome = _perform_obtain(stop, bind_address)
    if outcome != "granted":
        raise ValueError("HTTP acquisition denied/unexpected status")
