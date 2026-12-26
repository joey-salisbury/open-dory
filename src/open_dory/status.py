"""Immutable public results for production sessions (no protocol dependencies)."""

from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class CapabilityStatus:
    """Separate implementation, authorization, readiness and unavailability."""

    supported: bool
    authorized: bool
    available: bool
    reason: str = ""


@dataclass(frozen=True)
class ClientStatus:
    """Local lifecycle and observed readiness, not proof of remote ownership."""

    state: str
    simulated: bool
    native_connected: bool
    initialization: str
    acquisition: str
    remote_ownership: str
    heartbeat_age: Optional[float]
    video_running: bool
    last_error: Optional[str]
    messages_received: int
    messages_dropped: int
    parse_errors: int


@dataclass(frozen=True)
class InitializationResult:
    """Observed processing readiness; never establishes motor authority."""

    simulated: bool
    acquisition: str
    version: "VersionInfo"


@dataclass(frozen=True)
class VersionInfo:
    """Reported fields with provenance, not an authoritative firmware identity."""

    flight_sw_version: int
    middleware_sw_version: int
    capabilities: int
    received_at: float
    requested: bool
    simulated: bool


@dataclass(frozen=True)
class Parameter:
    """One wire-indexed read-only parameter; names may collide or be truncated."""

    index: int
    name: str
    value: float
    parameter_type: int
    reported_count: int
    received_at: float


@dataclass(frozen=True)
class ParameterInventory:
    """Indexed inventory with explicit completeness and duplicate observations."""

    parameters: tuple[Parameter, ...]
    missing_indices: tuple[int, ...]
    duplicates: tuple[Parameter, ...]
    reported_counts: tuple[int, ...]
    complete: bool
    simulated: bool

    def by_index(self, index: int) -> Parameter:
        """Return a collected parameter, raising KeyError for a missing index."""
        for parameter in self.parameters:
            if parameter.index == index:
                return parameter
        raise KeyError(index)


@dataclass(frozen=True)
class TelemetryConfiguration:
    """Requested configuration; observed message names do not prove sensor truth."""

    profile: str
    requests_sent: int
    observed_messages: tuple[str, ...]
    simulated: bool


@dataclass(frozen=True)
class LedResult:
    """Local bounded transmission result, not acknowledgement of physical light."""

    enabled: bool
    frames_sent: int
    started_at: float
    finished_at: float
    simulated: bool
    physical_confirmation: str = "unavailable"


@dataclass(frozen=True)
class CloseReport:
    """Local cleanup outcomes; remote ownership remains unknown after closure."""

    complete: bool
    errors: tuple[str, ...]
    remote_ownership: str = "unknown"
