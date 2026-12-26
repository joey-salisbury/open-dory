"""Typed raw observations; no physical measurement or calibration claims.

Freshness uses local monotonic receive time. Values retain protocol raw scales;
known invalid fields are annotated, never silently promoted to physical units.
"""

from dataclasses import dataclass
from typing import Generic, Optional, TypeVar

from open_dory.mavlink.telemetry import Heartbeat
from open_dory.status import VersionInfo

T = TypeVar("T")


@dataclass(frozen=True)
class Observation(Generic[T]):
    """A typed value, age at snapshot time, provenance and known limitations."""

    value: T
    received_at: float
    age: float
    fresh: bool
    simulated: bool
    present_fields: tuple[str, ...]
    invalid_fields: tuple[str, ...] = ()
    physically_validated: bool = False


@dataclass(frozen=True)
class Attitude:
    """Raw ATTITUDE fields; angles/rates are not physically validated."""

    roll: float
    pitch: float
    yaw: float
    rollspeed: float
    pitchspeed: float
    yawspeed: float


@dataclass(frozen=True)
class RawImu:
    """Raw RAW_IMU axes, without calibration or unit conversion."""

    xacc: int
    yacc: int
    zacc: int
    xgyro: int
    ygyro: int
    zgyro: int
    xmag: int
    ymag: int
    zmag: int


@dataclass(frozen=True)
class BatteryStatus:
    """Raw battery fields; standard sentinels are retained."""

    voltages: tuple[int, ...]
    current_battery: int
    battery_remaining: int
    current_consumed: int


@dataclass(frozen=True)
class SystemStatus:
    """Raw SYS_STATUS power fields, independent of BATTERY_STATUS."""

    voltage_battery: int
    current_battery: int
    battery_remaining: int


@dataclass(frozen=True)
class ScaledPressure:
    """Raw SCALED_PRESSURE fields; no inferred depth or temperature."""

    press_abs: float
    press_diff: float
    temperature: int


@dataclass(frozen=True)
class VfrHud:
    """Raw VFR_HUD fields; airspeed/climb may carry known sentinel bits."""

    airspeed: float
    groundspeed: float
    heading: int
    throttle: int
    alt: float
    climb: float


@dataclass(frozen=True)
class StatusText:
    """Reported status text, not an instruction to the application."""

    severity: int
    text: str


@dataclass(frozen=True)
class MagCalProgress:
    """Reported calibration progress, not proof a calibration was requested."""

    cal_status: int
    completion_pct: int


@dataclass(frozen=True)
class TelemetrySnapshot:
    """Immutable latest observations; None means not observed this session."""

    heartbeat: Optional[Observation[Heartbeat]] = None
    attitude: Optional[Observation[Attitude]] = None
    raw_imu: Optional[Observation[RawImu]] = None
    battery: Optional[Observation[BatteryStatus]] = None
    system_status: Optional[Observation[SystemStatus]] = None
    pressure: Optional[Observation[ScaledPressure]] = None
    vfr_hud: Optional[Observation[VfrHud]] = None
    status_text: Optional[Observation[StatusText]] = None
    mag_cal_progress: Optional[Observation[MagCalProgress]] = None
    periodic_version: Optional[Observation[VersionInfo]] = None
    requested_version: Optional[Observation[VersionInfo]] = None
