"""OpenDory: independent Python interfaces for the CHASING DORY underwater ROV.

This package provides a clean, documented interface to the Chasing Dory ROV,
enabling third-party applications to access video, telemetry, device state,
and control capabilities without requiring the official Chasing mobile application.

Current status: v0.1.0 release with qualified supervised-manual acceptance.
``DoryClient`` is the synchronous, memory-default public session owner.
Optional video and MAVLink dependencies are loaded only when needed.
"""

from typing import Any

__version__ = "0.1.0"

__all__ = [
    "__version__",
    "DoryClient",
    "AxisConfig",
    "ControlConfig",
    "MovementIntent",
    "PitchUpdate",
    "ControlToken",
    "MotorStatus",
    "TransitionStatus",
    "CancellationResult",
    "MotorControl",
]


def __getattr__(name: str) -> Any:
    """Load the client lazily; importing the package never opens resources."""
    if name == "DoryClient":
        from open_dory.client import DoryClient

        return DoryClient
    if name in __all__ and name != "__version__":
        from open_dory import motors

        return getattr(motors, name)
    raise AttributeError(name)
