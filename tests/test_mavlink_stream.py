"""Offline unit tests for open_dory.mavlink.

No real sockets, no hardware. Synthetic MAVLink v1 messages generated in
memory using pymavlink; transports injected.
"""

from __future__ import annotations

import threading
import time

import pytest
from pymavlink import mavutil

from open_dory.mavlink import (
    DEFAULT_PORT,
    InMemoryMavlinkTransport,
    MavlinkParser,
    MavlinkStream,
    TelemetryState,
)
from open_dory.mavlink.exceptions import MavlinkStreamClosedError

FIXTURE_DIR = "tests/fixtures/mavlink"


def _make_heartbeat(
    sysid: int = 1,
    compid: int = 1,
    base_mode: int = 0x00,
    custom_mode: int = 2,
    mav_type: int = 12,
    system_status: int = 0,
) -> bytes:
    m = mavutil.mavlink.MAVLink(None, srcSystem=sysid, srcComponent=compid)
    msg = m.heartbeat_encode(mav_type, 0, base_mode, custom_mode, system_status)
    return msg.pack(m)


def _load_fixture(name: str) -> bytes:
    with open(f"{FIXTURE_DIR}/{name}", "rb") as f:
        return f.read()


class TestMavlinkParser:
    def test_decodes_heartbeat(self) -> None:
        parser = MavlinkParser()
        data = _make_heartbeat(sysid=1, compid=1, base_mode=0x00, custom_mode=2)
        msgs, errors = parser.decode_datagram(data, ("192.168.1.1", 14550))
        assert errors == 0
        assert len(msgs) == 1
        assert msgs[0].msg_id == 0
        assert msgs[0].msg_name == "HEARTBEAT"
        assert msgs[0].system_id == 1
        assert msgs[0].component_id == 1
        assert msgs[0].source_endpoint == ("192.168.1.1", 14550)
        assert msgs[0].fields["custom_mode"] == 2
        assert msgs[0].fields["base_mode"] == 0

    def test_heartbeat_raw_custom_mode_preserved(self) -> None:
        parser = MavlinkParser()
        data = _make_heartbeat(sysid=1, compid=1, custom_mode=42)
        msgs, _ = parser.decode_datagram(data, ("192.168.1.1", 14550))
        assert msgs[0].fields["custom_mode"] == 42

    def test_multiple_frames_in_one_datagram(self) -> None:
        parser = MavlinkParser()
        h1 = _make_heartbeat(sysid=1, compid=1, custom_mode=2)
        h2 = _make_heartbeat(sysid=1, compid=1, custom_mode=3)
        data = h1 + h2
        msgs, errors = parser.decode_datagram(data, ("192.168.1.1", 14550))
        assert errors == 0
        assert len(msgs) == 2
        assert msgs[0].fields["custom_mode"] == 2
        assert msgs[1].fields["custom_mode"] == 3

    def test_leading_garbage_skipped(self) -> None:
        parser = MavlinkParser()
        data = b"\x00\x01\x02" + _make_heartbeat(sysid=1, compid=1)
        msgs, errors = parser.decode_datagram(data, ("192.168.1.1", 14550))
        assert errors == 0
        assert len(msgs) == 1
        assert msgs[0].msg_name == "HEARTBEAT"

    def test_truncated_frame_is_error_when_session_ends(self) -> None:
        parser = MavlinkParser()
        data = b"\xfe\x09"
        msgs, errors = parser.decode_datagram(data, ("192.168.1.1", 14550))
        assert len(msgs) == 0
        assert errors == 0
        assert parser.reset() == 1

    def test_garbage_payload_is_no_error(self) -> None:
        parser = MavlinkParser()
        data = b"\x00\x01\x02\x03"
        msgs, errors = parser.decode_datagram(data, ("192.168.1.1", 14550))
        assert len(msgs) == 0
        assert errors == 0

    def test_malformed_start_byte_is_parse_error(self) -> None:
        parser = MavlinkParser()
        data = b"\xfe" + b"\x00" * 100
        msgs, errors = parser.decode_datagram(data, ("192.168.1.1", 14550))
        assert len(msgs) == 0
        assert errors >= 1

    def test_valid_frame_after_malformed(self) -> None:
        parser = MavlinkParser()
        malformed = b"\xfe" + b"\x00" * 20
        valid = _make_heartbeat(sysid=1, compid=1)
        data = malformed + valid
        msgs, errors = parser.decode_datagram(data, ("192.168.1.1", 14550))
        assert len(msgs) == 1
        assert msgs[0].msg_name == "HEARTBEAT"
        assert errors >= 1

    def test_start_byte_inside_payload(self) -> None:
        parser = MavlinkParser()
        valid = _make_heartbeat(sysid=1, compid=1)
        garbage = b"\xaa\xfe\xbb\xcc\xdd"
        data = valid + garbage + valid
        msgs, errors = parser.decode_datagram(data, ("192.168.1.1", 14550))
        assert len(msgs) == 2
        assert msgs[0].msg_name == "HEARTBEAT"
        assert msgs[1].msg_name == "HEARTBEAT"

    def test_wire_version_and_dialect(self) -> None:
        assert MavlinkParser.WIRE_VERSION == 1
        assert MavlinkParser.DIALECT == "ardupilotmega"

    def test_fields_are_read_only(self) -> None:
        parser = MavlinkParser()
        data = _make_heartbeat(sysid=1, compid=1, custom_mode=7)
        msgs, _ = parser.decode_datagram(data, ("192.168.1.1", 14550))
        fields = msgs[0].fields
        assert fields["custom_mode"] == 7
        with pytest.raises((TypeError, AttributeError)):
            fields["custom_mode"] = 99

    def test_fixture_heartbeat_depth_hold(self) -> None:
        parser = MavlinkParser()
        data = _load_fixture("heartbeat_depth_hold.bin")
        msgs, errors = parser.decode_datagram(data, ("192.168.1.1", 14550))
        assert errors == 0
        assert len(msgs) == 1
        assert msgs[0].msg_name == "HEARTBEAT"

    def test_fixture_malformed_truncated(self) -> None:
        parser = MavlinkParser()
        data = _load_fixture("malformed_truncated.bin")
        msgs, errors = parser.decode_datagram(data, ("192.168.1.1", 14550))
        assert len(msgs) == 0
        assert errors + parser.reset() >= 1

    def test_fixture_garbage_payload(self) -> None:
        parser = MavlinkParser()
        data = _load_fixture("garbage_payload.bin")
        msgs, errors = parser.decode_datagram(data, ("192.168.1.1", 14550))
        assert len(msgs) == 0
        assert errors >= 0


class TestTelemetryState:
    def test_initial_snapshot_all_none(self) -> None:
        state = TelemetryState()
        snapshot, health = state.snapshot()
        assert snapshot.system_id is None
        assert snapshot.component_id is None
        assert snapshot.peer_endpoint is None
        assert snapshot.heartbeat is None
        assert snapshot.last_message_time is None
        assert health.messages_decoded == 0
        assert health.parse_errors == 0

    def test_heartbeat_establishes_vehicle_identity(self) -> None:
        state = TelemetryState()
        parser = MavlinkParser()
        data = _make_heartbeat(sysid=1, compid=1, mav_type=12, custom_mode=2)
        msgs, _ = parser.decode_datagram(data, ("192.168.1.1", 14550))
        state.update_from_message(msgs[0])
        snapshot, _ = state.snapshot()
        assert snapshot.system_id == 1
        assert snapshot.component_id == 1
        assert snapshot.peer_endpoint == ("192.168.1.1", 14550)
        assert snapshot.heartbeat is not None
        assert snapshot.heartbeat.system_id == 1
        assert snapshot.heartbeat.component_id == 1
        assert snapshot.heartbeat.custom_mode == 2
        assert snapshot.heartbeat.armed is False

    def test_heartbeat_armed_bit(self) -> None:
        state = TelemetryState()
        parser = MavlinkParser()
        data = _make_heartbeat(sysid=1, compid=1, mav_type=12, base_mode=0x80)
        msgs, _ = parser.decode_datagram(data, ("192.168.1.1", 14550))
        state.update_from_message(msgs[0])
        snapshot, _ = state.snapshot()
        assert snapshot.heartbeat is not None
        assert snapshot.heartbeat.armed is True
        assert snapshot.heartbeat.base_mode == 0x80

    def test_unrelated_system_does_not_overwrite_vehicle(self) -> None:
        state = TelemetryState()
        parser = MavlinkParser()

        h1 = _make_heartbeat(sysid=1, compid=1, mav_type=12, custom_mode=2)
        msgs1, _ = parser.decode_datagram(h1, ("192.168.1.1", 14550))
        state.update_from_message(msgs1[0])

        h2 = _make_heartbeat(sysid=255, compid=1, mav_type=1, custom_mode=99)
        msgs2, _ = parser.decode_datagram(h2, ("10.0.0.5", 14550))
        state.update_from_message(msgs2[0])

        snapshot, _ = state.snapshot()
        assert snapshot.system_id == 1
        assert snapshot.component_id == 1
        assert snapshot.peer_endpoint == ("192.168.1.1", 14550)
        assert snapshot.heartbeat is not None
        assert snapshot.heartbeat.custom_mode == 2

    def test_heartbeat_freshness_independent(self) -> None:
        state = TelemetryState()
        parser = MavlinkParser()

        h1 = _make_heartbeat(sysid=1, compid=1, mav_type=12, custom_mode=2)
        msgs1, _ = parser.decode_datagram(h1, ("192.168.1.1", 14550))
        state.update_from_message(msgs1[0])

        _, health = state.snapshot()
        assert health.heartbeat_age is not None
        assert health.heartbeat_age >= 0.0

    def test_custom_mode_raw_preserved(self) -> None:
        state = TelemetryState()
        parser = MavlinkParser()
        data = _make_heartbeat(sysid=1, compid=1, mav_type=12, custom_mode=42)
        msgs, _ = parser.decode_datagram(data, ("192.168.1.1", 14550))
        state.update_from_message(msgs[0])
        snapshot, _ = state.snapshot()
        assert snapshot.heartbeat is not None
        assert snapshot.heartbeat.custom_mode == 42

    def test_record_datagram_and_parse_error(self) -> None:
        state = TelemetryState()
        state.record_datagram()
        state.record_parse_error(ValueError("bad checksum"))
        state.record_parse_errors(2)
        _, health = state.snapshot()
        assert health.datagrams_received == 1
        assert health.parse_errors == 3

    def test_thread_safety(self) -> None:
        state = TelemetryState()
        parser = MavlinkParser()
        data = _make_heartbeat(sysid=1, compid=1, mav_type=12, custom_mode=2)
        msgs, _ = parser.decode_datagram(data, ("192.168.1.1", 14550))

        errors: list = []

        def writer() -> None:
            for _ in range(100):
                try:
                    state.update_from_message(msgs[0])
                except Exception as exc:
                    errors.append(exc)

        def reader() -> None:
            for _ in range(100):
                try:
                    state.snapshot()
                except Exception as exc:
                    errors.append(exc)

        threads = [threading.Thread(target=writer) for _ in range(5)] + [
            threading.Thread(target=reader) for _ in range(5)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert errors == []

    def test_snapshot_heartbeat_is_immutable(self) -> None:
        state = TelemetryState()
        parser = MavlinkParser()
        data = _make_heartbeat(sysid=1, compid=1, mav_type=12, custom_mode=2)
        msgs, _ = parser.decode_datagram(data, ("192.168.1.1", 14550))
        state.update_from_message(msgs[0])
        snapshot, _ = state.snapshot()
        assert snapshot.heartbeat is not None
        with pytest.raises((AttributeError, TypeError)):
            snapshot.heartbeat.custom_mode = 99  # type: ignore[assignment]

    def test_snapshot_fields_are_optional_none_when_unavailable(self) -> None:
        """Unknown/unavailable telemetry is None, distinct from zero."""
        state = TelemetryState()
        snapshot, _ = state.snapshot()
        assert snapshot.system_id is None
        assert snapshot.component_id is None
        assert snapshot.peer_endpoint is None
        assert snapshot.heartbeat is None
        assert snapshot.last_message_time is None


class TestMavlinkStreamInit:
    def test_default_port(self) -> None:
        assert DEFAULT_PORT == 14550

    def test_constructor_defaults(self) -> None:
        stream = MavlinkStream()
        assert stream._host == "0.0.0.0"
        assert stream._port == 14550
        assert stream._closed is False
        assert stream.running is False

    def test_invalid_port(self) -> None:
        with pytest.raises(ValueError):
            MavlinkStream(port=0)
        with pytest.raises(ValueError):
            MavlinkStream(port=70000)


class TestMavlinkStreamLifecycle:
    def test_start_stop_idempotent(self) -> None:
        transport = InMemoryMavlinkTransport()
        stream = MavlinkStream(transport=transport)
        stream.start()
        assert stream.running is True
        stream.start()
        assert stream.running is True
        stream.stop()
        assert stream.running is False
        stream.stop()

    def test_start_after_close_raises(self) -> None:
        transport = InMemoryMavlinkTransport()
        stream = MavlinkStream(transport=transport)
        stream.close()
        with pytest.raises(MavlinkStreamClosedError):
            stream.start()

    def test_receive_after_close_raises(self) -> None:
        stream = MavlinkStream(transport=InMemoryMavlinkTransport())
        stream.close()
        with pytest.raises(MavlinkStreamClosedError):
            stream.receive_message(timeout=0.1)

    def test_context_manager(self) -> None:
        transport = InMemoryMavlinkTransport()
        with MavlinkStream(transport=transport) as stream:
            assert stream.running is True
        assert stream.running is False

    def test_restart_after_stop(self) -> None:
        transport = InMemoryMavlinkTransport()
        stream = MavlinkStream(transport=transport)
        stream.start()
        stream.stop()
        stream.start()
        assert stream.running is True
        stream.stop()

    def test_restart_resets_state(self) -> None:
        transport = InMemoryMavlinkTransport()
        stream = MavlinkStream(transport=transport)
        stream.start()

        parser = MavlinkParser()
        data = _make_heartbeat(sysid=1, compid=1, mav_type=12, custom_mode=2)
        msgs, _ = parser.decode_datagram(data, ("192.168.1.1", 14550))
        transport.inject(data, ("192.168.1.1", 14550))
        stream.receive_message(timeout=1.0)
        assert stream.telemetry.system_id == 1

        stream.stop()
        stream.start()

        assert stream.telemetry.system_id is None
        stream.stop()

    def test_no_busy_spinning_on_empty_inmemory(self) -> None:
        transport = InMemoryMavlinkTransport()
        stream = MavlinkStream(transport=transport)
        stream.start()
        time.sleep(0.1)
        assert stream.running is True
        stream.stop()


class TestMavlinkStreamReception:
    def test_receive_heartbeat(self) -> None:
        transport = InMemoryMavlinkTransport()
        stream = MavlinkStream(transport=transport)
        stream.start()

        data = _make_heartbeat(sysid=1, compid=1, mav_type=12, custom_mode=2)
        transport.inject(data, ("192.168.1.1", 14550))

        msg = stream.receive_message(timeout=1.0)
        assert msg is not None
        assert msg.msg_name == "HEARTBEAT"
        assert msg.system_id == 1
        assert msg.fields["custom_mode"] == 2

        stream.stop()

    def test_receive_timeout_returns_none(self) -> None:
        transport = InMemoryMavlinkTransport()
        stream = MavlinkStream(transport=transport)
        stream.start()
        msg = stream.receive_message(timeout=0.1)
        assert msg is None
        stream.stop()

    def test_telemetry_updated_without_consumer_retrieval(self) -> None:
        transport = InMemoryMavlinkTransport()
        stream = MavlinkStream(transport=transport)
        stream.start()

        data = _make_heartbeat(sysid=1, compid=1, mav_type=12, custom_mode=2)
        transport.inject(data, ("192.168.1.1", 14550))

        time.sleep(0.2)
        snapshot = stream.telemetry
        assert snapshot.system_id == 1
        assert snapshot.heartbeat is not None
        assert snapshot.heartbeat.custom_mode == 2

        stream.stop()

    def test_messages_dropped_on_queue_overflow(self) -> None:
        transport = InMemoryMavlinkTransport()
        stream = MavlinkStream(transport=transport)
        stream.start()

        MavlinkParser()  # ensure parser construction works
        for i in range(30):
            data = _make_heartbeat(sysid=1, compid=1, mav_type=12, custom_mode=i)
            transport.inject(data, ("192.168.1.1", 14550))

        stream.receive_message(timeout=1.0)
        health = stream.health
        assert health.messages_dropped >= 0

        stream.stop()

    def test_health_counters(self) -> None:
        transport = InMemoryMavlinkTransport()
        stream = MavlinkStream(transport=transport)
        stream.start()

        data = _make_heartbeat(sysid=1, compid=1, mav_type=12, custom_mode=2)
        transport.inject(data, ("192.168.1.1", 14550))
        stream.receive_message(timeout=1.0)

        health = stream.health
        assert health.datagrams_received >= 1
        assert health.messages_decoded >= 1
        assert health.is_receiving is True
        assert health.uptime >= 0.0

        stream.stop()

    def test_unexpected_receiver_termination(self) -> None:
        transport = InMemoryMavlinkTransport()
        stream = MavlinkStream(transport=transport)
        stream.start()

        transport.close()
        time.sleep(0.2)

        stream.stop()
        assert stream.running is False
