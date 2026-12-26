"""Codec acceptance tests: byte-exact fixtures, CRC, sequences.

All frames and vectors are the documented §11.1 canonical fixtures,
reproduced against real captured traffic (Exp 2 / Exp 3).  Assertions
referencing a fixture are `[VERIFIED]` capture evidence, not simulated
behavior.
"""

from __future__ import annotations

import json

import pytest

from open_dory.netcode.codec import (
    MAX_PAYLOAD_OUT,
    Packet,
    Rejection,
    crc32_netcode,
    decode_packet,
    encode_keepalive,
    encode_payload,
    encode_request,
    encode_response,
    sequence_bytes_required,
)
from open_dory.netcode.protocol import (
    CHALLENGE_CONTENT_SIZE,
    RESPONSE_CONTENT_SIZE,
    PacketType,
    RejectReason,
)

REQUEST_HEX = (
    "00434920312e302e30006e6574636f64653a2069676e6f72656420636f6e6e654150502003ed89d6"
)
CHALLENGE_E2_HEX = "8201000000000000804c010000000000000100000000000000241003f8664cdf19"
CHALLENGE_E3_HEX = "820100000000000080740000000000000001000000000000001e8fa82be6e02c92"
RESPONSE_E2_HEX = "1301415050204c010000000000000100000000000000241003f800890aab"
RESPONSE_E3_HEX = "130141505020740000000000000001000000000000001e8fa82b8025f920"
KEEPALIVE_CS_1_HEX = "140200000000000000001409b300"
KEEPALIVE_CS_296_HEX = "242801000000000000000032abb47d"
KEEPALIVE_SC_1_HEX = "1400010000000200000087e9e648"

TRY_CONNECT = b'{"id":0,"address":"192.168.1.88:1000"}'
ACCEPTANCE = b'{"id":1,"ackTo":0}'


def _frame(hex_text: str) -> bytes:
    return bytes.fromhex(hex_text)


def test_crc32_check_value_matches_documented_vector():
    assert crc32_netcode(b"123456789") == 0x2DFD2D88


def test_crc32_all_fixtures_pass_trailer():
    for hex_text in (
        REQUEST_HEX,
        CHALLENGE_E2_HEX,
        CHALLENGE_E3_HEX,
        RESPONSE_E2_HEX,
        RESPONSE_E3_HEX,
        KEEPALIVE_CS_1_HEX,
        KEEPALIVE_CS_296_HEX,
        KEEPALIVE_SC_1_HEX,
    ):
        frame = _frame(hex_text)
        assert crc32_netcode(frame[:-4]) == int.from_bytes(frame[-4:], "little")


def test_corrupted_trailer_is_rejected():
    frame = bytearray(_frame(CHALLENGE_E2_HEX))
    frame[-1] ^= 0xFF
    result = decode_packet(bytes(frame))
    assert isinstance(result, Rejection)
    assert result.reason == RejectReason.CHECKSUM


def test_encode_request_is_byte_exact_fixture():
    assert encode_request().hex() == REQUEST_HEX
    assert len(encode_request()) == 40  # server parser demands exactly 40 [SOURCE]


def test_encode_response_matches_captured_fixtures():
    challenge2 = bytes.fromhex(CHALLENGE_E2_HEX)[9:29]
    challenge3 = bytes.fromhex(CHALLENGE_E3_HEX)[9:29]
    assert encode_response(1, challenge2).hex() == RESPONSE_E2_HEX
    assert encode_response(1, challenge3).hex() == RESPONSE_E3_HEX


def test_response_echo_rule_is_challenge_verbatim():
    for challenge_hex, response_hex in (
        (CHALLENGE_E2_HEX, RESPONSE_E2_HEX),
        (CHALLENGE_E3_HEX, RESPONSE_E3_HEX),
    ):
        challenge = bytes.fromhex(challenge_hex)
        response = bytes.fromhex(response_hex)
        assert response[2:-4] == b"APP " + challenge[9:29]
        assert len(response[2:-4]) == RESPONSE_CONTENT_SIZE


def test_keepalive_fields_and_2_byte_sequence_crossover():
    assert encode_keepalive(2).hex() == KEEPALIVE_CS_1_HEX
    assert encode_keepalive(296, 0, 0).hex() == KEEPALIVE_CS_296_HEX
    frame = encode_keepalive(0, 1, 2)
    assert frame[2:-4] == bytes.fromhex("0100000002000000")


def test_try_connect_body_matches_capture():
    assert encode_payload(3, TRY_CONNECT)[1 + 1 : -4] == TRY_CONNECT
    assert json.loads(TRY_CONNECT.decode()) == {"id": 0, "address": "192.168.1.88:1000"}


def test_acceptance_body_matches_capture():
    frame = encode_payload(0, ACCEPTANCE)
    assert frame[2:-4] == ACCEPTANCE
    assert json.loads(ACCEPTANCE.decode()) == {"id": 1, "ackTo": 0}


def test_payload_size_gates():
    with pytest.raises(ValueError):
        encode_payload(0, b"")
    with pytest.raises(ValueError):
        encode_payload(0, bytes(MAX_PAYLOAD_OUT + 1))


def test_sequence_bytes_required_rule():
    assert sequence_bytes_required(0) == 1
    assert sequence_bytes_required(255) == 1
    assert sequence_bytes_required(256) == 2
    assert sequence_bytes_required(65535) == 2
    assert sequence_bytes_required(65536) == 3
    assert sequence_bytes_required(2**56) == 8
    with pytest.raises(ValueError):
        sequence_bytes_required(-1)
    with pytest.raises(ValueError):
        sequence_bytes_required(2**64)


def test_decode_rejects_zero_sequence_bytes_for_non_request():
    frame = bytes((0x04,)) + b"\x00" * 12
    result = decode_packet(frame)
    assert isinstance(result, Rejection)
    assert result.reason == RejectReason.SEQUENCE_BYTES


def test_decode_too_small():
    assert decode_packet(b"\x00\x01\x02\x03").reason == RejectReason.TOO_SMALL


def test_decode_type_unknown():
    assert (
        decode_packet(bytes((0x0F,)) + b"\x00\x00\x00\x00").reason
        == RejectReason.TYPE_UNKNOWN
    )


def test_decode_type_not_allowed_for_client():
    assert decode_packet(encode_request()).reason == RejectReason.TYPE_NOT_ALLOWED


def test_decode_truncated():
    # 5-byte minimum passes, but nseq=8 claims 8 seq bytes -> truncated
    result = decode_packet(bytes((0x82,)) + b"\x00" * 4)
    assert isinstance(result, Rejection)
    assert result.reason == RejectReason.TRUNCATED


def test_decode_challenge_exact_size():
    result = decode_packet(_frame(CHALLENGE_E2_HEX))
    assert isinstance(result, Packet)
    assert result.packet_type == PacketType.CHALLENGE
    assert len(result.content) == CHALLENGE_CONTENT_SIZE
