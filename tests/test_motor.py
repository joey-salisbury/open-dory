"""Private motor policy, wire and race regressions; never contact hardware."""

import socket
import threading
import time

import pytest

from open_dory import DoryClient
from open_dory._motor import MotorPolicy, MotorRuntime, motor_frame
from open_dory.exceptions import AuthorizationRequiredError, SessionStateError
from open_dory.mavlink.parser import MavlinkParser
from open_dory.mavlink.transport import UdpMavlinkTransport

PEER = ("192.168.1.1", 14550)


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def make_runtime(**kwargs):
    clock = Clock()
    motor = MotorRuntime(MotorPolicy(**kwargs), authorize=True, clock=clock)
    sends = []

    def send(kind, axes):
        sends.append((clock(), kind, axes))

    return motor, clock, sends, send


def hb(motor, clock, armed):
    motor.observe("HEARTBEAT", {"base_mode": 128 if armed else 0}, clock())


def ack(motor, clock, result=0):
    motor.observe("COMMAND_ACK", {"command": 400, "result": result}, clock())


def arm(motor, clock, send):
    motor.transition(True)
    motor.tick(send)
    motor.tick(send)
    clock.now += 0.01
    ack(motor, clock)
    hb(motor, clock, True)
    assert motor.phase == "ARMED"
    return motor.enable()


@pytest.fixture(autouse=True)
def no_sockets(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("real socket attempted")

    monkeypatch.setattr(socket, "socket", forbidden)


@pytest.mark.parametrize(
    "kind,sequence,hex_frame",
    [
        (
            "arm",
            1,
            "fd1f000001ffbe4c00000000803f00000000000000000000000000000000000000000000000090010154a9",
        ),
        (
            "disarm",
            2,
            "fd1f000002ffbe4c000000000000000000000000000000000000000000000000000000000000900101e79c",
        ),
    ],
)
def test_capture_exact_commands(kind, sequence, hex_frame):
    assert motor_frame(kind, sequence, (0, 0, 0)).hex() == hex_frame


@pytest.mark.parametrize("axis,channel", [(0, 3), (1, 1), (2, 4)])
@pytest.mark.parametrize("sign", [-1, 1])
def test_directional_wire(axis, channel, sign):
    values = [0, 0, 0]
    values[axis] = sign * 40
    messages, errors = MavlinkParser(allow_v2=True).decode_datagram(
        motor_frame("rc", 255, tuple(values)), PEER
    )
    assert errors == 0
    fields = messages[0].fields
    expected = [1500, 1500, 1500, 1500, 1500, 1, 0, 1500]
    expected[channel - 1] += sign * 40
    assert [fields[f"chan{i}_raw"] for i in range(1, 9)] == expected


@pytest.mark.parametrize(
    "kwargs",
    [
        {"duration": float("nan")},
        {"interval": 0},
        {"lifetime": 0.3},
        {"lifetime": 0.01},
        {"delta": True},
        {"delta": 201},
        {"frame_limit": 0},
    ],
)
def test_invalid_policy(kwargs):
    with pytest.raises(ValueError):
        MotorPolicy(**kwargs)


def test_authorization_and_no_generic_frame():
    with pytest.raises(AuthorizationRequiredError):
        MotorRuntime(MotorPolicy(), authorize=False)
    with pytest.raises(ValueError):
        motor_frame("calibrate", 0, (0, 0, 0))


@pytest.mark.parametrize("state_first", [True, False])
def test_ack_and_state_both_required(state_first):
    motor, clock, sends, send = make_runtime()
    motor.transition(True)
    with pytest.raises(SessionStateError):
        motor.submit(motor.generation, 0, clock(), clock() + 0.2, surge=1)
    motor.tick(send)
    assert sends[-1][1:] == ("rc", (0, 0, 0))
    motor.tick(send)
    clock.now += 0.01
    if state_first:
        hb(motor, clock, True)
    else:
        ack(motor, clock)
    assert motor.phase == "ARMING"
    with pytest.raises(SessionStateError):
        motor.enable()
    if state_first:
        ack(motor, clock)
    else:
        hb(motor, clock, True)
    assert motor.phase == "ARMED" and motor.inhibited


@pytest.mark.parametrize("outcome", ["missing_ack", "missing_state", "rejected"])
def test_uncertain_arm_retains_explicit_disarm(outcome):
    motor, clock, sends, send = make_runtime()
    motor.transition(True)
    motor.tick(send)
    motor.tick(send)
    clock.now += 0.01
    if outcome != "missing_ack":
        ack(motor, clock, 2 if outcome == "rejected" else 0)
    if outcome != "missing_state":
        hb(motor, clock, True)
    clock.now += 2.1
    motor.tick(send)
    assert motor.phase == "UNCERTAIN" and motor.inhibited and not motor.revoked
    if outcome != "missing_state":
        # Vehicle heartbeat reported armed (even if ACK was missing or rejected):
        # explicit disarm still transmits.
        motor.transition(False)
        motor.tick(send)
        motor.tick(send)
        assert sends[-1][1] == "disarm"
        ack(motor, clock)
        hb(motor, clock, False)
        assert motor.phase == "DISARMING"
        clock.now += 0.5
        hb(motor, clock, False)
        assert motor.phase == "DISARMING"
        clock.now += 0.6  # >= 1.0 s post-ACK with 3rd distinct consistent heartbeat
        hb(motor, clock, False)
        state = motor.snapshot()
        assert state["phase"] == "DISARMED"
        assert state["disarm_outcome"] == "confirmed_disarmed"
        assert state["association_uncertain"]
        assert state["physical_outcome"] == "unavailable"
    else:
        # Vehicle never reported armed: disarm is withheld to avoid sending
        # cmd=400, param1=0 to a vehicle reporting disarmed.
        pre_count = len(sends)
        with pytest.raises(SessionStateError, match="withheld"):
            motor.transition(False)
        motor.tick(send)
        assert not any(kind == "disarm" for _, kind, _ in sends[pre_count:])
        state = motor.snapshot()
        assert state["phase"] == "UNCERTAIN"
        assert state["disarm_outcome"] == "refused_observed_disarmed_uncertain"
        assert state["association_uncertain"]
        assert state["physical_outcome"] == "unavailable"
    with pytest.raises(SessionStateError):
        motor.transition(True)


def test_presend_and_wrong_ack_ignored():
    motor, clock, _, send = make_runtime()
    motor.transition(True)
    ack(motor, clock)
    assert motor.ack is None
    motor.tick(send)
    motor.tick(send)
    motor.observe("COMMAND_ACK", {"command": 520, "result": 0}, clock())
    motor.observe(
        "COMMAND_ACK",
        {
            "command": 400,
            "result": 0,
            "target_system": 42,
        },
        clock(),
    )
    motor.observe("COMMAND_ACK", {"command": 400, "result": 0}, clock() - 1)
    assert motor.ack is None


def test_latest_intent_expiry_handoff_and_no_catchup():
    motor, clock, sends, send = make_runtime()
    generation = arm(motor, clock, send)
    motor.submit(generation, 0, clock(), clock() + 0.2, surge=1)
    motor.submit(generation, 1, clock(), clock() + 0.2, heave=-1)
    clock.now += 0.1
    motor.tick(send)
    assert sends[-1][2] == (0, -40, 0)
    clock.now += 0.3
    motor.tick(send)
    assert sends[-1][2] == (0, 0, 0) and motor.inhibited
    assert sum(s[2] != (0, 0, 0) for s in sends) == 1
    with pytest.raises(SessionStateError):
        motor.submit(generation, 2, clock(), clock() + 0.2, surge=1)
    motor.handoff("manual")
    motor.tick(send)
    generation2 = motor.enable()
    with pytest.raises(SessionStateError):
        motor.submit(generation, 3, clock(), clock() + 0.2, surge=1)
    motor.submit(generation2, 0, clock(), clock() + 0.2, yaw=1)
    motor.cancel()
    motor.tick(send)
    assert sends[-1][2] == (0, 0, 0)


@pytest.mark.parametrize(
    "created,expires,axes",
    [
        (101, 101.2, {}),
        (99, 99.2, {}),
        (100, 100.3, {}),
        (100, 100.2, {"surge": float("nan")}),
        (100, 100.2, {"yaw": 1.1}),
    ],
)
def test_invalid_intents(created, expires, axes):
    motor, clock, _, send = make_runtime()
    generation = arm(motor, clock, send)
    with pytest.raises(ValueError):
        motor.submit(generation, 0, created, expires, **axes)


def test_cancel_does_not_wait_for_inflight_transport():
    motor, clock, sends, send = make_runtime()
    generation = arm(motor, clock, send)
    motor.submit(generation, 0, clock(), clock() + 0.2, surge=1)
    clock.now += 0.1
    entered, release = threading.Event(), threading.Event()

    def blocked(kind, axes):
        entered.set()
        assert release.wait(2)
        send(kind, axes)

    worker = threading.Thread(target=motor.tick, args=(blocked,))
    worker.start()
    assert entered.wait(1)
    start = time.monotonic()
    assert motor.cancel() is True
    assert time.monotonic() - start < 0.2
    release.set()
    worker.join(1)
    assert not worker.is_alive()
    motor.tick(send)
    assert sends[-1][2] == (0, 0, 0)
    assert motor.snapshot()["events"][-2]["generation"] == generation


def test_cancel_unsent_arm_never_arms():
    motor, _, sends, send = make_runtime()
    motor.transition(True)
    motor.cancel()
    motor.tick(send)
    assert not any(kind == "arm" for _, kind, _ in sends)


@pytest.mark.parametrize("reason", ["identity lost", "native loss", "closed"])
def test_permanent_revocation(reason):
    motor, clock, sends, send = make_runtime()
    arm(motor, clock, send)
    motor.revoke(reason)
    count = len(sends)
    hb(motor, clock, True)
    ack(motor, clock)
    motor.tick(send)
    assert len(sends) == count and motor.observed is None
    with pytest.raises(SessionStateError):
        motor.transition(False)


@pytest.mark.parametrize("budget", ["time", "frames"])
def test_budget_revocation_without_cleanup_actuation(budget):
    motor, clock, sends, send = make_runtime(frame_limit=1)
    motor.tick(send)
    if budget == "time":
        clock.now += 20
    motor.tick(send)
    assert motor.revoked and len(sends) == 1


def eventually(predicate, timeout=2):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(0.01)
    assert predicate()


def test_real_client_uncertain_arm_disarm_and_legacy_exclusion():
    with DoryClient(message_queue_size=1) as client:
        client.initialize_control(authorize_control=True, authorize_led=True)
        client._peer.motor_ack = False
        motor = client._start_motor(MotorPolicy(transition_timeout=0.1), authorize=True)
        motor.transition(True)
        eventually(lambda: motor.snapshot()["phase"] == "UNCERTAIN")
        assert client.status.state == "CONNECTED"
        with pytest.raises(SessionStateError):
            motor.enable()
        for operation in (
            lambda: client.set_led(False),
            client.request_version,
            client.read_parameters,
            client.configure_telemetry,
        ):
            with pytest.raises(SessionStateError):
                operation()
        client._peer.motor_ack = True
        motor.transition(False)
        eventually(lambda: motor.snapshot()["phase"] == "DISARMED")
        assert motor.snapshot()["association_uncertain"]
        assert client.status.messages_dropped > 0


def test_motor_entry_rejects_active_operation_and_no_authorization():
    with DoryClient() as client:
        client.initialize_control(authorize_control=True)
        with pytest.raises(AuthorizationRequiredError):
            client._start_motor(MotorPolicy())
        with client._operation:
            with pytest.raises(SessionStateError):
                client._start_motor(MotorPolicy(), authorize=True)


def test_nonblocking_transport_restores_timeout_on_wouldblock():
    calls = []

    class Sock:
        def gettimeout(self):
            return 0.01

        def setblocking(self, value):
            calls.append(("blocking", value))

        def settimeout(self, value):
            calls.append(("timeout", value))

        def sendto(self, *args):
            raise BlockingIOError("would block")

    transport = object.__new__(UdpMavlinkTransport)
    transport._closed = False
    transport._socket = Sock()
    with pytest.raises(BlockingIOError):
        transport.send_bounded(b"frame", PEER)
    assert calls == [("blocking", False), ("timeout", 0.01)]


def test_transport_failure_revokes_without_retry():
    motor, _, sends, _ = make_runtime()

    def fail(*args):
        raise BlockingIOError("would block")

    with pytest.raises(BlockingIOError):
        motor.tick(fail)
    assert motor.revoked and not motor.in_flight
    motor.tick(lambda *args: sends.append(args))
    assert sends == []


def test_handoff_requires_center_completion():
    motor, clock, sends, send = make_runtime()
    generation = arm(motor, clock, send)
    motor.submit(generation, 0, clock(), clock() + 0.2, surge=1)
    clock.now += 0.1
    motor.tick(send)
    motor.handoff("autonomous-offline-only")
    with pytest.raises(SessionStateError):
        motor.enable()
    motor.tick(send)
    assert sends[-1][2] == (0, 0, 0)
    motor.enable()


def test_final_send_boundary_rechecks_expiry_and_replacement():
    motor, clock, _, send = make_runtime()
    generation = arm(motor, clock, send)
    motor.submit(generation, 0, clock(), clock() + 0.2, surge=1)
    assert motor.validate_send("rc", (40, 0, 0)) == (40, 0, 0)
    motor.submit(generation, 1, clock(), clock() + 0.2, heave=1)
    assert motor.validate_send("rc", (40, 0, 0)) == (0, 0, 0)
    clock.now += 0.3
    assert motor.validate_send("rc", (0, 40, 0)) == (0, 0, 0)
    motor.revoke("loss")
    with pytest.raises(SessionStateError):
        motor.validate_send("rc", (0, 0, 0))


def test_heartbeat_first_simulator_and_runtime_loss(monkeypatch):
    with DoryClient(freshness_seconds=0.25) as client:
        client.initialize_control(authorize_control=True)
        client._peer.motor_state_delay = 0.01
        client._peer.motor_ack_delay = 0.05
        motor = client._start_motor(MotorPolicy(), authorize=True)
        motor.transition(True)
        eventually(lambda: motor.phase == "ARMED")
        monkeypatch.setattr(client._peer, "poll", lambda now: [])
        eventually(lambda: client.status.state == "FAILED")
        assert motor.revoked and motor.observed is None
        count = len(client._peer.motor_frames)
        monkeypatch.undo()
        motor.tick(lambda *args: pytest.fail("replay"))
        assert len(client._peer.motor_frames) == count


def test_mock_concrete_udp_motor_branch(monkeypatch):
    from open_dory._simulation import SimulatedPeer

    peer = SimulatedPeer()
    sent = []

    class Transport:
        def __init__(self, bind):
            self.responses = []

        def receive(self, timeout):
            frames = self.responses + peer.poll(time.monotonic())
            self.responses = []
            return [(frame, PEER) for frame in frames]

        def send(self, frame, endpoint):
            decoded, _ = MavlinkParser(allow_v2=True).decode_datagram(frame, endpoint)
            if decoded[0].msg_name == "COMMAND_LONG":
                self.responses.extend(peer.respond("version"))

        def send_bounded(self, frame, endpoint):
            sent.append((threading.current_thread().name, frame))
            peer.consume_motor(frame, time.monotonic())

        def close(self):
            pass

    class Manager:
        accepted = True
        last_terminal_state = None

        def __init__(self, *args, **kwargs):
            pass

        def tick(self):
            pass

        def stop(self):
            pass

    monkeypatch.setattr("open_dory.mavlink.transport.UdpMavlinkTransport", Transport)
    monkeypatch.setattr("open_dory.netcode.lifecycle.NetcodeSessionManager", Manager)
    monkeypatch.setattr(
        "open_dory.control.acquire_control_role", lambda *args: "granted"
    )
    with DoryClient(transport="udp", authorize_connect=True) as client:
        monkeypatch.setattr(client, "_wait", lambda seconds: None)
        client.initialize_control(authorize_control=True)
        motor = client._start_motor(MotorPolicy(), authorize=True)
        motor.transition(True)
        eventually(lambda: motor.phase == "ARMED")
        motor.transition(False)
        eventually(lambda: motor.phase == "DISARMED")
    assert sent and all(name == "open_dory.session" for name, _ in sent)
