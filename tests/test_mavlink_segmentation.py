"""Synthetic segmentation regressions, not replayed physical capture evidence."""

import queue
import time

import pytest
from pymavlink.dialects.v20 import ardupilotmega as dialect

from open_dory.mavlink.parser import MavlinkParser
from open_dory.mavlink.stream import MavlinkStream
from open_dory.mavlink.transport import InMemoryMavlinkTransport
from tools.mavlink_payload_audit import audit_payload

SOURCE = ("192.0.2.1", 14550)


def frame(version=1):
    encoder = dialect.MAVLink(None, srcSystem=1, srcComponent=1)
    return bytes(
        encoder.param_value_encode(b"SYNTHETIC", 12.5, 9, 99, 42).pack(
            encoder, force_mavlink1=version == 1
        )
    )


@pytest.mark.parametrize("version", [1, 2])
def test_every_boundary_byte_fragments_and_concatenation(version):
    raw = frame(version)
    for cut in range(1, len(raw)):
        parser = MavlinkParser(allow_v2=version == 2)
        assert parser.decode_datagram(raw[:cut], SOURCE) == ([], 0)
        messages, errors = parser.decode_datagram(raw[cut:] + raw, SOURCE)
        assert errors == 0 and len(messages) == 2
        assert messages[0].fields["param_value"] == 12.5
        assert parser.pending_bytes == parser.reset() == 0
        assert audit_payload(raw[:cut])["uncovered_offsets"]
    parser = MavlinkParser(allow_v2=version == 2)
    for byte in raw[:-1]:
        assert parser.decode_datagram(bytes([byte]), SOURCE) == ([], 0)
    assert len(parser.decode_datagram(raw[-1:], SOURCE)[0]) == 1


@pytest.mark.parametrize("version", [1, 2])
def test_corrupt_fragment_and_recovery(version):
    raw = frame(version)
    parser = MavlinkParser(allow_v2=version == 2, strict_noise=True)
    assert parser.decode_datagram(raw[:1], SOURCE) == ([], 0)
    messages, errors = parser.decode_datagram(
        raw[1:-1] + bytes([raw[-1] ^ 1]) + raw + raw, SOURCE
    )
    assert errors > 0 and len(messages) == 2


@pytest.mark.parametrize("reordered", [False, True])
def test_missing_or_reordered_fragments(reordered):
    raw = frame()
    pieces = [raw[:6], raw[6:10], raw[10:]]
    pieces = [pieces[1], pieces[0], pieces[2]] if reordered else [pieces[0], pieces[2]]
    parser = MavlinkParser(strict_noise=True)
    messages, errors = [], 0
    for piece in pieces:
        found, count = parser.decode_datagram(piece, SOURCE)
        messages.extend(found)
        errors += count
    errors += parser.reset()
    assert not messages and errors > 0


@pytest.mark.parametrize("other", [("192.0.2.2", 14550), (SOURCE[0], 14551)])
def test_endpoint_isolation(other):
    raw = frame()
    parser = MavlinkParser()
    parser.decode_datagram(raw[:1], SOURCE)
    assert not parser.decode_datagram(raw[1:], other)[0]
    assert parser.pending_bytes == 1
    assert len(parser.decode_datagram(raw[1:], SOURCE)[0]) == 1


def test_absolute_expiry_no_extension_and_completion_timestamp():
    now = [10.0]
    parser = MavlinkParser(clock=lambda: now[0])
    raw = frame()
    parser.decode_datagram(raw[:1], SOURCE)
    now[0] = 10.4
    parser.decode_datagram(raw[1:2], SOURCE)
    now[0] = 10.5
    assert parser.expire_incomplete() == 1
    assert parser.incomplete_frames == 1 and parser.expire_incomplete() == 0
    assert not parser.decode_datagram(raw[2:], SOURCE)[0]
    parser.decode_datagram(raw[:1], SOURCE)
    now[0] = 10.6
    assert parser.decode_datagram(raw[1:], SOURCE)[0][0].received_at == 10.6


def test_source_eviction_and_large_datagram_bounds():
    parser = MavlinkParser(max_pending_sources=2)
    assert parser.decode_datagram(b"\xfe", SOURCE) == ([], 0)
    assert parser.decode_datagram(b"\xfe", ("192.0.2.2", 1)) == ([], 0)
    assert parser.decode_datagram(b"\xfe", ("192.0.2.3", 1)) == ([], 1)
    assert parser.reset() == 2 and parser.reset() == 0
    partial = b"\xfe\xff\x00\x01\x01\x00" + bytes(256)
    parser.decode_datagram(partial, SOURCE)
    assert parser.pending_bytes == 262
    parser.reset()
    messages, errors = parser.decode_datagram(frame() * 1000 + b"\xfe", SOURCE)
    assert len(messages) == 1000 and errors == 0 and parser.pending_bytes == 1


@pytest.mark.parametrize(
    "kwargs",
    [
        {"incomplete_timeout": 0},
        {"incomplete_timeout": float("nan")},
        {"incomplete_timeout": float("inf")},
        {"max_pending_sources": 0},
    ],
)
def test_invalid_resource_policy(kwargs):
    with pytest.raises(ValueError):
        MavlinkParser(**kwargs)


def wait_for(predicate):
    deadline = time.monotonic() + 3
    while not predicate() and time.monotonic() < deadline:
        time.sleep(0.005)
    assert predicate()


def test_receiver_split_inventory_expiry_stop_restart():
    transport = InMemoryMavlinkTransport()
    parser = MavlinkParser(incomplete_timeout=0.02)
    stream = MavlinkStream(transport=transport, parser=parser)
    stream._queue = queue.Queue(maxsize=4096)
    raw = frame()
    try:
        stream.start()
        transport.inject(b"\xfe", SOURCE)
        wait_for(lambda: stream.health.incomplete_frames == 1)
        stream.stop()
        assert parser.pending_bytes == 0
        stream.start()
        for _ in range(100):
            transport.inject(raw[:7], SOURCE)
            transport.inject(raw[7:] + raw, SOURCE)
        wait_for(lambda: stream.health.messages_decoded == 200)
        stream.stop()
        assert stream.health.datagrams_received == 200
        assert stream.health.messages_dropped == stream.health.parse_errors == 0
        assert all(
            stream.receive_message(timeout=0).fields["param_index"] == 42
            for _ in range(200)
        )
    finally:
        stream.close()
        transport.close()
    assert not stream.running and parser.pending_bytes == 0
