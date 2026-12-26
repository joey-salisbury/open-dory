"""Public-API-only startup boundary for the manual reference application."""

from open_dory import DoryClient
from open_dory.motors import ControlConfig


def initialize(
    client: DoryClient, config: ControlConfig, *, authorize_led: bool
) -> None:
    """Initialize off the input thread, without a repeated telemetry inventory."""
    client.connect()
    client.initialize_control(authorize_control=True, authorize_led=authorize_led)
    client.motors.start(config, authorize_propulsion=True)
