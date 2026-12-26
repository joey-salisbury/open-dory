"""Synthetic wire specification tests; private diagnostic oracle is not shipped."""

import pytest
from pymavlink.dialects.v20 import ardupilotmega as dialect

from open_dory.mavlink.requests import build_request, build_stream_request


def decode(raw):
    return dialect.MAVLink(None).decode(bytearray(raw))


@pytest.mark.parametrize("sequence", [0, 1, 10, 49, 99, 255, 256])
@pytest.mark.parametrize(
    "kind", ["version", "parameters", "parameter_read", "heartbeat"]
)
def test_supported_request_fields_and_sequence(kind, sequence):
    message = decode(build_request(kind, sequence))
    assert message.get_seq() == sequence % 256
    assert message.get_srcSystem() == 255
    assert message.get_srcComponent() == (1 if kind == "heartbeat" else 190)
    if kind == "version":
        assert (
            message.command,
            message.param1,
            message.target_system,
            message.target_component,
        ) == (520, 1, 1, 0)
    elif kind == "parameters":
        assert message.get_type() == "PARAM_REQUEST_LIST"
        assert (message.target_system, message.target_component) == (1, 0)
    elif kind == "parameter_read":
        assert (message.param_id, message.param_index, message.target_component) == (
            "SENSOR_CALI_STA",
            -1,
            1,
        )
    else:
        assert (message.type, message.base_mode, message.custom_mode) == (6, 0x51, 0)


@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.parametrize("sequence", [0, 49, 99, 255])
def test_led_shared_neutral_fields(enabled, sequence):
    message = decode(build_request("led_on" if enabled else "led_off", sequence))
    assert (message.target_system, message.target_component) == (1, 0)
    assert [getattr(message, f"chan{i}_raw") for i in range(1, 9)] == [
        1500,
        1500,
        1500,
        1500,
        1500,
        41 if enabled else 1,
        0,
        1500,
    ]
    assert message.get_seq() == sequence


def test_rich_stream_schedule_fields():
    expected = [(1, 1), (2, 2), (3, 2), (4, 2), (6, 2), (10, 16), (11, 16), (12, 3)]
    for round_index in range(5):
        for index, (stream, rate) in enumerate(expected):
            message = decode(build_stream_request(index, round_index * 8 + index))
            assert (
                message.req_stream_id,
                message.req_message_rate,
                message.start_stop,
            ) == (stream, rate, 1)
            assert (message.target_system, message.target_component) == (1, 0)
            assert message.get_seq() == round_index * 8 + index


def test_no_generic_command_surface():
    with pytest.raises(ValueError):
        build_request("motor")
