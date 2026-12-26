"""Narrow OEM wire producers promoted from documented validated interactions.

Evidence: experimental-results-14-repeat.md and experimental-results-15.md.
Only LED values 41/1 are exposed; there is no generic command/channel API.
"""

from typing import Any

STREAMS = ((1, 1), (2, 2), (3, 2), (4, 2), (6, 2), (10, 16), (11, 16), (12, 3))


def encoder(component: int = 190, sequence: int = 0) -> Any:
    """Create an isolated v2 OEM encoder without changing global dialect state."""
    from pymavlink.dialects.v20 import ardupilotmega

    result = ardupilotmega.MAVLink(None, srcSystem=255, srcComponent=component)
    result.seq = sequence % 256
    return result


def build_request(kind: str, sequence: int = 0) -> bytes:
    """Encode only the supported read requests, heartbeat or LED boolean state."""
    mav = encoder(1 if kind == "heartbeat" else 190, sequence)
    if kind == "heartbeat":
        message = mav.heartbeat_encode(6, 0, 0x51, 0, 0, 3)
    elif kind == "version":
        message = mav.command_long_encode(1, 0, 520, 0, 1, 0, 0, 0, 0, 0, 0)
    elif kind == "parameters":
        message = mav.param_request_list_encode(1, 0)
    elif kind == "parameter_read":
        message = mav.param_request_read_encode(1, 1, b"SENSOR_CALI_STA", -1)
    elif kind in ("led_on", "led_off"):
        message = mav.rc_channels_override_encode(
            1,
            0,
            1500,
            1500,
            1500,
            1500,
            1500,
            41 if kind == "led_on" else 1,
            0,
            1500,
        )
    else:
        raise ValueError("unsupported production request")
    return bytes(message.pack(mav))


def build_stream_request(index: int, sequence: int) -> bytes:
    """Encode one documented rich-profile stream request."""
    stream, rate = STREAMS[index]
    mav = encoder(sequence=sequence)
    return bytes(mav.request_data_stream_encode(1, 0, stream, rate, 1).pack(mav))
