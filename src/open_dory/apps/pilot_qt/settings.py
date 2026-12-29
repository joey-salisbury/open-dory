"""Ordinary UI preferences persistence; never stores arm, authority, or commands."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from PySide6.QtCore import QByteArray, QSettings

from open_dory.apps.pilot._logic import PROFILE_BOUNDS


@dataclass(frozen=True)
class PilotPreferences:
    """Non-safety-critical display and launch defaults only."""

    default_bind_address: str = "auto"
    enhanced_telemetry: bool = True
    input_source: str = "keyboard"
    controller_index: int = 0
    startup_profile: str = "fine"
    show_telemetry_overlay: bool = True
    show_unvalidated_telemetry: bool = False
    diagnostics_expanded: bool = False
    capture_directory: str = ""
    window_geometry: Optional[bytes] = None


def _to_bool(value: object, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "1", "yes"):
            return True
        if lowered in ("false", "0", "no"):
            return False
    return default


class PreferencesStore:
    """Explicit-allowlist QSettings wrapper.

    Armed state, motor authority tokens, commanded pitch, commanded LED,
    movement intent, and UDP authorizations are intentionally never persisted.
    """

    _ALLOWED_KEYS = (
        "connection/bind_address",
        "connection/enhanced_telemetry",
        "controls/input_source",
        "controls/controller_index",
        "controls/startup_profile",
        "display/show_telemetry_overlay",
        "display/show_unvalidated_telemetry",
        "display/diagnostics_expanded",
        "capture/directory",
        "window/geometry",
    )

    def __init__(self, settings: Optional[QSettings] = None) -> None:
        self._settings = (
            settings if settings is not None else QSettings("OpenDory", "OpenDoryPilot")
        )

    def load(self) -> PilotPreferences:
        """Load validated UI preferences, falling back to safe defaults."""
        bind = str(self._settings.value("connection/bind_address", "auto") or "auto")
        source = str(
            self._settings.value("controls/input_source", "keyboard") or "keyboard"
        )
        if source not in ("keyboard", "gamepad"):
            source = "keyboard"
        raw_index = self._settings.value("controls/controller_index", 0)
        try:
            index = int(str(raw_index))
        except (TypeError, ValueError):
            index = 0
        if index < 0:
            index = 0
        profile = str(
            self._settings.value("controls/startup_profile", "fine") or "fine"
        )
        if profile not in PROFILE_BOUNDS:
            profile = "fine"
        raw_geom = self._settings.value("window/geometry", None)
        geometry: Optional[bytes] = None
        if isinstance(raw_geom, QByteArray) and not raw_geom.isEmpty():
            geometry = bytes(raw_geom.data())
        elif isinstance(raw_geom, (bytes, bytearray)) and raw_geom:
            geometry = bytes(raw_geom)
        return PilotPreferences(
            default_bind_address=bind.strip() or "auto",
            enhanced_telemetry=_to_bool(
                self._settings.value("connection/enhanced_telemetry", True), True
            ),
            input_source=source,
            controller_index=index,
            startup_profile=profile,
            show_telemetry_overlay=_to_bool(
                self._settings.value("display/show_telemetry_overlay", True), True
            ),
            show_unvalidated_telemetry=_to_bool(
                self._settings.value("display/show_unvalidated_telemetry", False),
                False,
            ),
            diagnostics_expanded=_to_bool(
                self._settings.value("display/diagnostics_expanded", False), False
            ),
            capture_directory=str(
                self._settings.value("capture/directory", "") or ""
            ).strip(),
            window_geometry=geometry,
        )

    def save(self, prefs: PilotPreferences) -> None:
        """Persist only allowlisted UI preferences."""
        source = (
            prefs.input_source
            if prefs.input_source in ("keyboard", "gamepad")
            else "keyboard"
        )
        profile = (
            prefs.startup_profile if prefs.startup_profile in PROFILE_BOUNDS else "fine"
        )
        self._settings.setValue(
            "connection/bind_address", prefs.default_bind_address.strip() or "auto"
        )
        self._settings.setValue(
            "connection/enhanced_telemetry", bool(prefs.enhanced_telemetry)
        )
        self._settings.setValue("controls/input_source", source)
        self._settings.setValue(
            "controls/controller_index", max(0, int(prefs.controller_index))
        )
        self._settings.setValue("controls/startup_profile", profile)
        self._settings.setValue(
            "display/show_telemetry_overlay", bool(prefs.show_telemetry_overlay)
        )
        self._settings.setValue(
            "display/show_unvalidated_telemetry",
            bool(prefs.show_unvalidated_telemetry),
        )
        self._settings.setValue(
            "display/diagnostics_expanded", bool(prefs.diagnostics_expanded)
        )
        self._settings.setValue("capture/directory", prefs.capture_directory.strip())
        if prefs.window_geometry:
            self._settings.setValue(
                "window/geometry", QByteArray(prefs.window_geometry)
            )
        else:
            self._settings.remove("window/geometry")
        self._settings.sync()

    def reset(self) -> PilotPreferences:
        """Clear all stored preferences and return defaults."""
        for key in self._ALLOWED_KEYS:
            self._settings.remove(key)
        self._settings.sync()
        return PilotPreferences()
