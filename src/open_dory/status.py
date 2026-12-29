"""Immutable public results for production sessions (no protocol dependencies)."""

import math
from dataclasses import dataclass
from typing import Optional

DEFAULT_UDP_SETTLE_SECONDS = 15.0
DEFAULT_UDP_GCS_HEARTBEAT_SECONDS = 10.0
CANDIDATE_UDP_SETTLE_SECONDS = 0.2
CANDIDATE_UDP_GCS_HEARTBEAT_SECONDS = 2.0
DEFAULT_MEMORY_SETTLE_SECONDS = 0.03
DEFAULT_MEMORY_GCS_HEARTBEAT_SECONDS = 0.03
DEFAULT_VERSION_TIMEOUT_SECONDS = 5.0
DEFAULT_READINESS_TIMEOUT_SECONDS = 5.0


@dataclass(frozen=True)
class InitializationTimingPolicy:
    """Isolated initialization wait policy; defaults remain unreduced pending validation.

    The 15 s settle wait and 10 s GCS-heartbeat wait originated as experimental
    observation windows, not proven firmware prerequisites. Keep defaults
    unchanged until cold-start and warm-reconnect hardware validation completes.
    ``mode="evidence_based_candidate"`` mirrors captured OEM cold-start timing
    (HTTP grant -> ~0.2 s -> GCS HB -> ~1.6 s -> cmd 520 + params) as an
    explicit opt-in candidate for supervised physical validation.
    """

    settle_seconds: float = DEFAULT_UDP_SETTLE_SECONDS
    gcs_heartbeat_seconds: float = DEFAULT_UDP_GCS_HEARTBEAT_SECONDS
    version_timeout_seconds: float = DEFAULT_VERSION_TIMEOUT_SECONDS
    readiness_timeout_seconds: float = DEFAULT_READINESS_TIMEOUT_SECONDS
    mode: str = "legacy_fixed"

    def __post_init__(self) -> None:
        for name in ("settle_seconds", "gcs_heartbeat_seconds"):
            value = getattr(self, name)
            if isinstance(value, bool) or not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} must be finite and nonnegative")
        for name in ("version_timeout_seconds", "readiness_timeout_seconds"):
            value = getattr(self, name)
            if isinstance(value, bool) or not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be finite and positive")
        if self.mode not in ("legacy_fixed", "evidence_based_candidate"):
            raise ValueError(
                "mode must be 'legacy_fixed' or 'evidence_based_candidate'"
            )

    @classmethod
    def for_transport(cls, *, simulated: bool) -> "InitializationTimingPolicy":
        """Return default timing policy for memory or UDP sessions."""
        if simulated:
            return cls(
                settle_seconds=DEFAULT_MEMORY_SETTLE_SECONDS,
                gcs_heartbeat_seconds=DEFAULT_MEMORY_GCS_HEARTBEAT_SECONDS,
            )
        return cls()

    @classmethod
    def evidence_based_candidate(
        cls, *, simulated: bool = False
    ) -> "InitializationTimingPolicy":
        """Return the shortened OEM-evidenced timing candidate (not default)."""
        if simulated:
            return cls(
                settle_seconds=DEFAULT_MEMORY_SETTLE_SECONDS,
                gcs_heartbeat_seconds=DEFAULT_MEMORY_GCS_HEARTBEAT_SECONDS,
                mode="evidence_based_candidate",
            )
        return cls(
            settle_seconds=CANDIDATE_UDP_SETTLE_SECONDS,
            gcs_heartbeat_seconds=CANDIDATE_UDP_GCS_HEARTBEAT_SECONDS,
            mode="evidence_based_candidate",
        )


@dataclass(frozen=True)
class ControlAcquisitionResult:
    """Outcome of explicit control-role acquisition; never proves exclusivity."""

    outcome: str  # "granted" | "denied" | "ambiguous"
    remote_ownership: str = "unknown"
    reason: str = ""
    simulated: bool = False


@dataclass(frozen=True)
class SessionReadiness:
    """Evidence-based readiness projection separated from actuation authority."""

    connected: bool
    heartbeat_tuple: Optional[tuple[int, int, int]]
    heartbeat_age: Optional[float]
    heartbeat_fresh: bool
    consistent_heartbeat_count: int
    acquisition: str
    remote_ownership: str
    initialization: str
    armed_inhibited_eligible: bool
    timing_policy: InitializationTimingPolicy
    physical_state: str = "unknown"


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
