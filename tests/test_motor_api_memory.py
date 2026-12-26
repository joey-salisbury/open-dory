"""Socket-forbidden entry-point coverage for the public motor walkthrough."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from examples import motor_api_memory
from open_dory import DoryClient


def test_memory_walkthrough_main(monkeypatch, capsys):
    client = DoryClient(transport="memory")
    constructor = MagicMock(return_value=client)
    monkeypatch.setattr(motor_api_memory, "DoryClient", constructor)
    confirmed = []
    wait = motor_api_memory.wait_for_phase

    def record_confirmation(motors, phase):
        wait(motors, phase)
        confirmed.append(motors.status)

    monkeypatch.setattr(motor_api_memory, "wait_for_phase", record_confirmation)
    assert motor_api_memory.main() == 0
    constructor.assert_called_once_with(transport="memory")
    output = capsys.readouterr().out
    assert "simulated=True" in output
    assert "ARMED TransitionStatus" in output
    assert "acknowledgement=0" in output
    assert "observed_armed=True" in output
    assert "commanded_axes=(15, 0, 0)" in output
    assert "owner=successor; old token is now invalid" in output
    assert "DISARMED TransitionStatus" in output
    assert "cleanup_complete=True" in output
    assert [state.transition.phase for state in confirmed] == [
        "DISARMED",
        "ARMED",
        "DISARMED",
    ]
    assert [state.observed_armed for state in confirmed] == [False, True, False]
    assert all(state.fresh for state in confirmed)
    assert client.motors.status.observed_armed is None  # invalidated by local close
    assert client.motors.status.owner is None
    assert client.close_report.complete


@pytest.mark.parametrize(
    "fresh,phase,observed",
    [(False, "ARMED", True), (True, "ARMING", True), (True, "ARMED", False)],
)
def test_transition_requires_fresh_matching_observation(
    monkeypatch, fresh, phase, observed
):
    motors = MagicMock()
    motors.status = SimpleNamespace(
        fresh=fresh,
        transition=SimpleNamespace(phase=phase, acknowledgement=0),
        observed_armed=observed,
    )
    monkeypatch.setattr(
        motor_api_memory.time, "monotonic", MagicMock(side_effect=[0, 0, 3])
    )
    monkeypatch.setattr(motor_api_memory.time, "sleep", lambda _: None)
    with pytest.raises(TimeoutError, match="not confirmed"):
        motor_api_memory.wait_for_phase(motors, "ARMED")
