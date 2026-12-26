"""Offline raw-frame audit regressions; no SDK parser or network transport."""

import pytest
from pymavlink.dialects.v20 import ardupilotmega as dialect

from tools.mavlink_payload_audit import audit_payload


def heartbeat(version):
    encoder = dialect.MAVLink(None, srcSystem=1, srcComponent=1)
    return bytes(
        encoder.heartbeat_encode(12, 3, 0, 2, 4, 3).pack(
            encoder, force_mavlink1=version == 1
        )
    )


@pytest.mark.parametrize("version", [1, 2])
def test_both_wire_versions_crc_and_fields(version):
    result = audit_payload(heartbeat(version))
    assert len(result["frames"]) == 1
    assert not result["uncovered_offsets"]
    frame = result["frames"][0]
    assert frame["version"] == version
    assert frame["name"] == "HEARTBEAT"
    assert (frame["system"], frame["component"]) == (1, 1)
    assert frame["fields"]["custom_mode"] == 2


def test_v2_explicit_response_not_hidden_by_v1_receiver():
    encoder = dialect.MAVLink(None, srcSystem=1, srcComponent=1)
    ack = bytes(encoder.command_ack_encode(520, 0).pack(encoder))
    result = audit_payload(heartbeat(1) + ack + heartbeat(2))
    assert [f["name"] for f in result["frames"]] == [
        "HEARTBEAT",
        "COMMAND_ACK",
        "HEARTBEAT",
    ]
    assert result["frames"][1]["version"] == 2
    assert result["frames"][1]["fields"]["command"] == 520
    assert not result["uncovered_offsets"]


@pytest.mark.parametrize("version", [1, 2])
def test_corrupt_crc_is_not_valid_evidence(version):
    raw = bytearray(heartbeat(version))
    raw[-1] ^= 1
    result = audit_payload(bytes(raw))
    assert not result["frames"]
    assert result["invalid_candidates"]
    assert result["uncovered_offsets"] == list(range(len(raw)))


@pytest.mark.parametrize("size", [1, 5, 10, 16])
def test_truncation_visible(size):
    result = audit_payload(heartbeat(2)[:size])
    assert not result["frames"]
    assert result["invalid_candidates"][0]["error"].startswith("incomplete")
    assert result["uncovered_offsets"]


def test_scan_after_noise_and_bad_candidate():
    prefix = b"noise\xfd\xffbad"
    result = audit_payload(prefix + heartbeat(1))
    assert result["frames"][0]["offset"] == len(prefix)
    assert result["uncovered_offsets"] == list(range(len(prefix)))
    assert result["invalid_candidates"]


def test_unknown_dialect_id_is_not_silent_absence():
    raw = bytearray(heartbeat(2))
    raw[7:10] = b"\xff\xff\x7f"
    result = audit_payload(bytes(raw))
    assert not result["frames"]
    assert result["invalid_candidates"][0]["error"] == "unknown dialect ID"


def test_empty_payload():
    assert audit_payload(b"") == {
        "frames": [],
        "invalid_candidates": [],
        "uncovered_offsets": [],
    }
