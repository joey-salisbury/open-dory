"""Offline MAVLink v1/v2 inventory independent of the SDK receiver.

Accepts raw UDP payloads, never opens sockets. CRC validity is not signature
authentication, vehicle processing evidence, or proof of capture completeness.
"""

from __future__ import annotations

from typing import Any

from pymavlink.dialects.v20 import ardupilotmega as dialect


def audit_payload(payload: bytes) -> dict[str, Any]:
    """Scan every byte offset for complete CRC-valid v1/v2 frames.

    Include v2 signature trailers in frame bounds without authenticating them.
    Unknown dialect IDs and incomplete/invalid candidates remain visible, not
    silently classified as absent traffic. Uncovered bytes require review.
    """
    frames = []
    candidates = []
    covered: set[int] = set()
    for offset, magic in enumerate(payload):
        if magic not in (0xFE, 0xFD):
            continue
        version = 1 if magic == 0xFE else 2
        header = 6 if version == 1 else 10
        remaining = payload[offset:]
        candidate = {"offset": offset, "version": version}
        if len(remaining) < header:
            candidates.append(dict(candidate, error="incomplete header"))
            continue
        signed = version == 2 and bool(remaining[2] & 1)
        size = header + remaining[1] + 2 + (13 if signed else 0)
        if len(remaining) < size:
            candidates.append(dict(candidate, error="incomplete frame"))
            continue
        raw = remaining[:size]
        msg_id = raw[5] if version == 1 else int.from_bytes(raw[7:10], "little")
        if msg_id not in dialect.mavlink_map:
            candidates.append(dict(candidate, error="unknown dialect ID", id=msg_id))
            continue
        try:
            message = dialect.MAVLink(None).decode(bytearray(raw))
        except Exception as exc:
            candidates.append(dict(candidate, error=str(exc), id=msg_id))
            continue
        covered.update(range(offset, offset + size))
        frames.append(
            dict(
                candidate,
                size=size,
                payload_length=raw[1],
                signed=signed,
                incompat_flags=raw[2] if version == 2 else 0,
                compat_flags=raw[3] if version == 2 else 0,
                id=msg_id,
                name=message.get_type(),
                system=message.get_srcSystem(),
                component=message.get_srcComponent(),
                sequence=message.get_seq(),
                fields=message.to_dict(),
                hex=raw.hex(),
                crc=raw[header + raw[1] : header + raw[1] + 2].hex(),
            )
        )
    return {
        "frames": frames,
        "invalid_candidates": candidates,
        "uncovered_offsets": [i for i in range(len(payload)) if i not in covered],
    }
