"""Socket-forbidden public control/compositor/authority integration regressions."""

import socket
import time
from dataclasses import replace
from unittest.mock import MagicMock

import pytest

from open_dory import DoryClient
from open_dory._motor_public import ContinuousRuntime
from open_dory.exceptions import AuthorizationRequiredError, SessionStateError
from open_dory.mavlink.parser import MavlinkParser
from open_dory.motors import AxisConfig, ControlConfig, MovementIntent, PitchUpdate


@pytest.fixture(autouse=True)
def no_sockets(monkeypatch):
    monkeypatch.setattr(
        socket, "socket", MagicMock(side_effect=AssertionError("socket"))
    )


def wait_for(predicate, seconds=2):
    end = time.monotonic() + seconds
    while not predicate():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.005)


@pytest.fixture
def client():
    c = DoryClient(video=True)
    c.connect()
    c.initialize_control(authorize_control=True, authorize_led=True)
    c.configure_telemetry()
    c.motors.start(authorize_propulsion=True)
    yield c
    c.close()
    assert c.close_report.complete


def submit(m, token, sequence, **axes):
    now = time.monotonic()
    m.submit(token, MovementIntent(sequence, now, now + 0.25, **axes))


def arm(c):
    m = c.motors
    token = m.acquire_authority("test")
    submit(m, token, 0)
    m.arm()
    wait_for(lambda: m.status.transition.phase == "ARMED")
    submit(m, token, 1)
    return token


def pitch(m, token, sequence, value):
    now = time.monotonic()
    m.set_pitch(token, PitchUpdate(sequence, now, now + 0.25, value))


def decode(frame):
    messages, errors = MavlinkParser(allow_v2=True).decode_datagram(
        frame, ("192.168.1.1", 14550)
    )
    assert not errors
    return messages[0]


def test_shared_rc_led_pitch_movement_and_no_expiry_renewal(client):
    c = client
    token = arm(c)
    pitch(c.motors, token, 0, 0.51)
    submit(c.motors, token, 2, surge=0.5, yaw=-1, heave=1)
    expiry = c.motors.status.intent_expires_at
    c.motors.request_led(True)
    assert c.motors.status.intent_expires_at == expiry
    wait_for(lambda: c._peer.rc_channels == (1560, 1551, 1530, 1460, 1500, 41, 0, 1525))
    assert c.video.read(1) is not None
    assert c.telemetry.attitude.fresh
    assert c.motors.status.commanded_pitch == 0.51
    wait_for(lambda: c.motors.status.movement_inhibited)
    wait_for(lambda: c._peer.rc_channels == (1500, 1551, 1500, 1500, 1500, 41, 0, 1525))
    assert c.motors.status.commanded_pitch == 0.51
    with pytest.raises(SessionStateError):
        submit(c.motors, token, 3, surge=1)
    submit(c.motors, token, 4)
    submit(c.motors, token, 5, surge=-1, yaw=1, heave=-1)
    wait_for(lambda: c._peer.rc_channels[2] == 1440)
    c.motors.cancel_movement(token)
    wait_for(lambda: c._peer.rc_channels[2] == 1500)
    assert c._peer.rc_channels[1] == 1551


def test_disarmed_led_rearm_visible_pitch_no_session_restore(client):
    c = client
    c.motors.request_led(True)
    wait_for(lambda: c._peer.led_enabled)
    token = arm(c)
    pitch(c.motors, token, 0, -0.5)
    c.motors.disarm()
    wait_for(lambda: c.motors.status.transition.phase == "DISARMED")
    assert c.motors.status.commanded_pitch == -0.5
    c.motors.request_led(False)
    submit(c.motors, token, 2)
    c.motors.arm()
    wait_for(lambda: c.motors.status.transition.phase == "ARMED")
    assert c.motors.status.commanded_pitch == -0.5
    now = time.monotonic()
    c.motors.reset_pitch(token, PitchUpdate(1, now, now + 0.25))
    assert c.motors.status.pitch_channels == (1500, 1500)
    c.motors.disarm()
    wait_for(lambda: c.motors.status.transition.phase == "DISARMED")
    with DoryClient() as other:
        other.initialize_control(authorize_control=True)
        other.motors.start(authorize_propulsion=True)
        assert other.motors.status.commanded_pitch == 0


def test_handoff_old_tokens_cannot_move_reset_or_cancel(client):
    m = client.motors
    old = arm(client)
    pitch(m, old, 0, 0.5)
    submit(m, old, 2, surge=1)
    new = m.transfer_authority(old, "programmatic")
    assert m.status.commanded_pitch == 0.5
    assert m.status.intent_expires_at is None
    for operation in (
        lambda: submit(m, old, 3),
        lambda: pitch(m, old, 1, 0),
        lambda: m.cancel_movement(old),
        lambda: m.release_authority(old),
        lambda: submit(m, replace(new), 0),
    ):
        with pytest.raises(SessionStateError):
            operation()
    with pytest.raises(SessionStateError):
        submit(m, new, 0, surge=1)
    submit(m, new, 1)
    submit(m, new, 2, heave=0.5)
    manual = m.preempt_authority("manual")
    with pytest.raises(SessionStateError):
        submit(m, new, 3)
    m.release_authority(manual)
    assert m.status.owner is None


@pytest.mark.parametrize(
    "axes",
    [
        dict(surge=1),
        dict(surge=-1),
        dict(yaw=1),
        dict(yaw=-1),
        dict(heave=1),
        dict(heave=-1),
        dict(surge=1, yaw=1, heave=1),
    ],
)
def test_normalized_axes(client, axes):
    token = arm(client)
    submit(client.motors, token, 2, **axes)
    expected = (
        round(axes.get("surge", 0) * 60),
        round(axes.get("heave", 0) * 60),
        round(axes.get("yaw", 0) * 40),
    )
    wait_for(lambda: client.motors.status.last_transmitted_axes == expected)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), 1.1, True])
def test_invalid_intent(client, value):
    token = arm(client)
    with pytest.raises(ValueError):
        submit(client.motors, token, 2, surge=value)


@pytest.mark.parametrize("offset,lifetime", [(-1, 0.25), (1, 0.25), (0, 1)])
def test_stale_future_overlong(client, offset, lifetime):
    token = arm(client)
    now = time.monotonic() + offset
    with pytest.raises(ValueError):
        client.motors.submit(token, MovementIntent(2, now, now + lifetime))


def test_authorization_and_start_guards():
    c = DoryClient()
    with pytest.raises(SessionStateError):
        c.motors.start(authorize_propulsion=True)
    with c:
        c.initialize_control(authorize_control=True)
        with pytest.raises(AuthorizationRequiredError):
            c.motors.start()
        c.motors.start(authorize_propulsion=True)
        with pytest.raises(AuthorizationRequiredError):
            c.motors.request_led(True)
        with pytest.raises(SessionStateError):
            c.motors.arm()
        assert c.capabilities["motors"].supported


def runtime():
    r = ContinuousRuntime(ControlConfig(), authorize=True)
    now = [100.0]
    r.clock = lambda: now[0]
    r.next_rc = r.next_heartbeat = 100
    r.observed_at = 100
    return r, now


@pytest.mark.parametrize("state_first", [False, True])
def test_ack_state_separation_and_no_caps(state_first):
    r, now = runtime()
    token = r.acquire("test")
    r.submit_public(token, MovementIntent(0, 100, 100.25))
    r.request_transition(True)
    sends = []

    def send(kind, axes):
        sends.append(kind)
        return axes

    r.tick(send)
    now[0] += 0.02
    r.tick(send)
    assert sends == ["rc", "arm"]
    first = (
        ("HEARTBEAT", {"base_mode": 128})
        if state_first
        else ("COMMAND_ACK", {"command": 400, "result": 0})
    )
    second = (
        ("COMMAND_ACK", {"command": 400, "result": 0})
        if state_first
        else ("HEARTBEAT", {"base_mode": 128})
    )
    r.observe(*first, now[0])
    assert r.phase == "ARMING"
    r.observe(*second, now[0])
    assert r.phase == "ARMED"
    r.rc_count = 10000000
    now[0] += 10000
    r.tick(send)
    assert not r.revoked and len(r.events) <= 128


def test_uncertain_pending_arm_disarm_never_auto_rearms():
    # Case 1: arm already sent, vehicle reports armed -> disarm transmits cleanly.
    r, now = runtime()
    token = r.acquire("test")
    r.submit_public(token, MovementIntent(0, 100, 100.25))
    r.request_transition(True)
    r.tick(lambda kind, axes: axes)
    now[0] += 0.02
    r.tick(lambda kind, axes: axes)
    r.observe("HEARTBEAT", {"base_mode": 128}, now[0])
    identifier = r.request_transition(False)
    assert r.request_transition(False) == identifier
    assert r.association_uncertain
    r.tick(lambda kind, axes: axes)
    now[0] += 0.02
    r.tick(lambda kind, axes: axes)
    r.observe("COMMAND_ACK", {"command": 400, "result": 0}, now[0])
    r.observe("HEARTBEAT", {"base_mode": 0}, now[0])
    assert r.phase == "DISARMING"
    now[0] += 0.5
    r.observe("HEARTBEAT", {"base_mode": 0}, now[0])
    assert r.phase == "DISARMING"
    now[0] += 0.6  # >= 1.0 s post-ACK with 3rd distinct consistent heartbeat
    r.observe("HEARTBEAT", {"base_mode": 0}, now[0])
    assert r.phase == "DISARMED"
    assert r.disarm_outcome == "confirmed_disarmed"
    r.submit_public(token, MovementIntent(1, now[0], now[0] + 0.25))
    with pytest.raises(SessionStateError):
        r.request_transition(True)

    # Case 2: arm already sent, vehicle still reports disarmed -> disarm withheld.
    r2, now2 = runtime()
    sent2 = []
    t2 = r2.acquire("test")
    r2.submit_public(t2, MovementIntent(0, 100, 100.25))
    r2.request_transition(True)
    r2.tick(lambda kind, axes: sent2.append(kind) or axes)
    now2[0] += 0.02
    r2.tick(lambda kind, axes: sent2.append(kind) or axes)
    with pytest.raises(SessionStateError, match="withheld"):
        r2.request_transition(False)
    assert "disarm" not in sent2
    assert r2.phase == "UNCERTAIN"
    assert r2.association_uncertain
    assert r2.disarm_outcome == "refused_observed_disarmed_uncertain"

    # Case 3: arm NOT yet sent, vehicle reports disarmed -> cancels arm, zero cmd=400.
    r3, now3 = runtime()
    sent3 = []
    t3 = r3.acquire("test")
    r3.submit_public(t3, MovementIntent(0, 100, 100.25))
    r3.request_transition(True)
    r3.request_transition(False)
    r3.tick(lambda kind, axes: sent3.append(kind) or axes)
    assert "arm" not in sent3 and "disarm" not in sent3
    assert r3.phase == "DISARMED"
    assert r3.disarm_outcome == "cancelled_unsent_arm"


def test_disarm_withheld_when_disarmed_or_unknown_or_stale():
    r, now = runtime()
    r.freshness = 1.0
    sent = []
    # Already observed disarmed: no disarm frame sent, explicit outcome recorded.
    r.request_transition(False)
    r.tick(lambda kind, axes: sent.append(kind) or axes)
    assert "disarm" not in sent
    assert r.disarm_outcome == "already_observed_disarmed"
    # Stale heartbeat: refused explicitly.
    now[0] += 2.0
    with pytest.raises(SessionStateError, match="unknown or stale"):
        r.request_transition(False)
    assert r.disarm_outcome == "refused_unknown_or_stale"
    assert r.phase == "UNCERTAIN"
    # Armed vehicle transitions to disarmed between center RC and disarm tick:
    # tick must withhold disarm instead of transmitting cmd=400, param1=0.
    r2, now2 = runtime()
    sent2 = []
    t2 = r2.acquire("test")
    r2.submit_public(t2, MovementIntent(0, 100, 100.25))
    r2.request_transition(True)
    r2.tick(lambda kind, axes: sent2.append(kind) or axes)
    now2[0] += 0.02
    r2.tick(lambda kind, axes: sent2.append(kind) or axes)
    r2.observe("COMMAND_ACK", {"command": 400, "result": 0}, now2[0])
    r2.observe("HEARTBEAT", {"base_mode": 128}, now2[0])
    assert r2.phase == "ARMED"
    r2.request_transition(False)
    r2.tick(lambda kind, axes: sent2.append(kind) or axes)  # center RC
    r2.observe("HEARTBEAT", {"base_mode": 0}, now2[0])
    now2[0] += 0.02
    r2.tick(lambda kind, axes: sent2.append(kind) or axes)
    assert "disarm" not in sent2
    assert r2.disarm_outcome == "withheld_not_observed_armed"


def test_final_send_cancellation_and_pitch_adjust_once():
    r, now = runtime()
    token = r.acquire("test")
    r.phase, r.observed, r.center_due = "ARMED", True, False
    r.submit_public(token, MovementIntent(0, 100, 100.25))
    r.submit_public(token, MovementIntent(1, 100, 100.25, surge=1))
    r.update_pitch(token, PitchUpdate(0, 100, 100.25, 0.2), relative=True)
    with pytest.raises(ValueError):
        r.update_pitch(token, PitchUpdate(0, 100, 100.25, 0.2), relative=True)
    r.cancel_public(token)
    assert r.validate_send("rc", (60, 0, 0)) == (0, 0, 0)
    assert r.pitch == 0.2


@pytest.mark.parametrize(
    "config",
    [
        ControlConfig(
            surge=AxisConfig(400, 400),
            heave=AxisConfig(400, 400),
            yaw=AxisConfig(200, 200),
        ),
        ControlConfig(pitch_polarity=-1),
    ],
)
def test_extended_envelope_and_pitch_polarity(config):
    r = ContinuousRuntime(config, authorize=True)
    r.pitch = 1
    m = decode(r.encode("rc", 255, (400, -400, 200)))
    assert m.fields["chan3_raw"] == 1900
    assert m.fields["chan1_raw"] == 1100
    assert m.fields["chan8_raw"] == (m.fields["chan2_raw"] + 1500) // 2


@pytest.mark.parametrize(
    "kwargs",
    [
        dict(lifetime=1),
        dict(interval=0),
        dict(pitch_delta=231),
        dict(pitch_polarity=0),
        dict(yaw=AxisConfig(201, 201)),
    ],
)
def test_invalid_config(kwargs):
    with pytest.raises(ValueError):
        ControlConfig(**kwargs)


def test_expired_intent_cannot_be_revived_before_scheduler_tick():
    r, now = runtime()
    token = r.acquire("test")
    r.phase, r.observed, r.center_due = "ARMED", True, False
    r.submit_public(token, MovementIntent(0, 100, 100.25))
    r.submit_public(token, MovementIntent(1, 100, 100.25, surge=1))
    now[0] = 100.251
    with pytest.raises(SessionStateError):
        r.submit_public(token, MovementIntent(2, now[0], now[0] + 0.25, surge=1))
    assert r.intent is None
    r.submit_public(token, MovementIntent(3, now[0], now[0] + 0.25))
    r.submit_public(token, MovementIntent(4, now[0], now[0] + 0.25, surge=1))
    assert r.intent is not None


def test_none_is_not_an_authority_token():
    r, _ = runtime()
    with pytest.raises(SessionStateError):
        r.submit_public(None, MovementIntent(0, 100, 100.25))


def test_pitch_cannot_bypass_expired_stream_before_tick():
    r, now = runtime()
    token = r.acquire("test")
    r.phase, r.observed, r.center_due = "ARMED", True, False
    r.submit_public(token, MovementIntent(0, 100, 100.25))
    now[0] = 100.251
    with pytest.raises(SessionStateError):
        r.update_pitch(token, PitchUpdate(0, now[0], now[0] + 0.25, 0.1), relative=True)
    assert r.pitch == 0


def test_cancellation_during_reserved_send_centers_before_composition():
    r, _ = runtime()
    token = r.acquire("test")
    r.phase, r.observed, r.center_due = "ARMED", True, False
    r.submit_public(token, MovementIntent(0, 100, 100.25))
    r.submit_public(token, MovementIntent(1, 100, 100.25, surge=1, heave=1, yaw=1))
    r.pitch = 0.5
    r.led = True

    def send(kind, axes):
        assert r.cancel_public(token).in_flight
        frame, actual = r.prepare_send(kind, 0, axes)
        fields = decode(frame).fields
        assert [fields[f"chan{i}_raw"] for i in (1, 3, 4)] == [1500] * 3
        assert fields["chan2_raw"] == 1550 and fields["chan6_raw"] == 41
        return actual

    r.tick(send)
    assert r.last_axes == (0, 0, 0)


def test_rejected_and_missing_ack_do_not_enable_movement():
    for result in (None, 2):
        r, now = runtime()
        token = r.acquire("test")
        r.submit_public(token, MovementIntent(0, 100, 100.25))
        r.request_transition(True)
        r.tick(lambda kind, axes: axes)
        now[0] += 0.02
        r.tick(lambda kind, axes: axes)
        r.observe("HEARTBEAT", {"base_mode": 128}, now[0])
        if result is not None:
            r.observe("COMMAND_ACK", {"command": 400, "result": result}, now[0])
        now[0] += 3
        r.tick(lambda kind, axes: axes)
        assert r.phase == "UNCERTAIN" and r.inhibited


def test_compatibility_set_led_shared_and_disarm_not_blocked(client):
    import threading

    c = client
    token = arm(c)
    pitch(c.motors, token, 0, 0.5)
    errors = []

    def light():
        try:
            c.set_led(True)
        except Exception as exc:
            errors.append(exc)

    worker = threading.Thread(target=light)
    worker.start()
    wait_for(lambda: c.motors.status.commanded_led)
    c.motors.disarm()
    wait_for(lambda: c.motors.status.transition.phase == "DISARMED")
    assert worker.is_alive()  # disarm did not wait for bounded LED accounting
    c.close()
    worker.join(2)
    assert not worker.is_alive() and c.close_report.complete
    assert c.motors.status.commanded_pitch == 0.5


def test_handoff_from_other_thread_rejects_previous_producer(client):
    import threading

    m = client.motors
    token = arm(client)
    ready = threading.Event()
    done = threading.Event()
    result = []

    def producer():
        submit(m, token, 2, surge=1)
        ready.set()
        assert done.wait(2)
        try:
            submit(m, token, 3, surge=1)
        except SessionStateError:
            result.append("rejected")

    worker = threading.Thread(target=producer)
    worker.start()
    assert ready.wait(2)
    m.preempt_authority("manual")
    done.set()
    worker.join(2)
    assert result == ["rejected"] and not worker.is_alive()
