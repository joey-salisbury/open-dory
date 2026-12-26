"""Exceptions for the Chasing Dory MAVLink module."""

from __future__ import annotations

from open_dory.exceptions import DorySDKError


class MavlinkError(DorySDKError):
    """Base exception for all MAVLink module errors."""


class MavlinkStartupError(MavlinkError):
    """Raised when the MAVLink stream cannot be started."""


class MavlinkStreamClosedError(MavlinkError):
    """Raised when operating on a closed MAVLink stream."""


class MavlinkParseError(MavlinkError):
    """Raised on unrecoverable MAVLink parsing failures."""
