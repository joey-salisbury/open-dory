# Test fixture provenance

Run `python tools/generate_fixtures.py --check` to verify five deterministic
fixtures in `tests/fixtures/mavlink/`:

| Fixture | Construction |
|---|---|
| heartbeat_depth_hold.bin | Standard synthetic v1 heartbeat with custom mode 2 |
| heartbeat_armed_manual.bin | Synthetic heartbeat with mode 19 and armed flag |
| heartbeat_other_sys.bin | Synthetic heartbeat from another system ID |
| garbage_payload.bin | Bytes 0 through 5 |
| malformed_truncated.bin | Four-byte synthetic heartbeat prefix |

The generator uses pymavlink, not the SDK encoder or a captured input. Simple
vectors may equal historical traffic without constituting new device evidence.

Short inline native-session and arm/disarm vectors are capture-derived examples
of protocol framing/commands, retained for byte-exact interoperability regressions.
They are not whole captures, identifiers, credentials or proprietary implementation
source. Their origin is not relabeled synthetic. Raw captures and media are not
distributed with the SDK.

Segmentation tests generate standard messages to exercise every split boundary,
concatenation, corruption, reordering/loss, endpoint isolation, expiry, resource
bounds and receiver restart. Request tests check decoded fields, targets and
sequences. Such tests establish software behavior, not physical device response.
