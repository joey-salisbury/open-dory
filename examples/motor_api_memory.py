"""Memory-only motor authority and transition walkthrough; never opens sockets.

Run from a checkout: python -m examples.motor_api_memory
This is an API demonstration, not a physical piloting loop or physics model.
"""

from __future__ import annotations

import time

from open_dory import DoryClient
from open_dory.motors import ControlConfig, MotorControl, MovementIntent


def wait_for_phase(motors: MotorControl, phase: str, timeout: float = 2.0) -> None:
    """Wait for a confirmed simulated state, not merely a request or ACK."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = motors.status
        if (
            status.fresh
            and status.transition.phase == phase
            and status.observed_armed == (phase == "ARMED")
        ):
            print(phase, status.transition, f"observed_armed={status.observed_armed}")
            return
        time.sleep(0.005)
    raise TimeoutError(f"simulated transition to {phase} not confirmed")


def main() -> int:
    """Initialize, acquire, arm, submit, hand off and disarm in memory only."""
    config = ControlConfig()
    with DoryClient(transport="memory") as dory:
        dory.initialize_control(authorize_control=True)
        motors = dory.motors
        motors.start(config, authorize_propulsion=True)  # selects runtime, not arm
        token = motors.acquire_authority("walkthrough")

        def submit(sequence: int, surge: float = 0.0) -> None:
            now = time.monotonic()  # original sample time; never renew cached input
            motors.submit(
                token,
                MovementIntent(sequence, now, now + config.lifetime, surge=surge),
            )

        wait_for_phase(motors, "DISARMED")
        try:
            submit(0)  # fresh neutral is required before explicit arm
            request = motors.arm()
            print(f"arm request={request}; simulated={motors.status.simulated}")
            wait_for_phase(motors, "ARMED")
            submit(1)  # fresh neutral recovery after transition
            submit(2, surge=0.25)  # normalized command, not speed or thrust
            print(f"commanded_axes={motors.status.commanded_axes}")
            print("cancel", motors.cancel_movement(token))
            token = motors.transfer_authority(token, "successor")
            print(f"owner={motors.status.owner}; old token is now invalid")
            submit(0)  # new authority has its own sequence and neutral recovery
        finally:
            motors.disarm()  # close alone is not disarm
            wait_for_phase(motors, "DISARMED")
            motors.release_authority(token)
    print(
        f"cleanup_complete={dory.close_report is not None and dory.close_report.complete}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
