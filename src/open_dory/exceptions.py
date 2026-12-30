"""Exceptions for the Chasing Dory SDK."""


class DorySDKError(Exception):
    """Base exception for all SDK errors."""


class AuthorizationRequiredError(DorySDKError):
    """An explicitly authorized physical or control operation was required."""


class SessionStateError(DorySDKError):
    """An operation is incompatible with the client's current lifecycle."""


class ConnectionLostError(DorySDKError):
    """A required session, identity or safety condition was lost."""


class ShutdownError(DorySDKError):
    """Local cleanup was incomplete; inspect the client's close_report."""


class ConnectionError(DorySDKError):
    """Raised when a connection to the ROV cannot be established."""


class ProtocolError(DorySDKError):
    """Raised when a protocol violation or malformed message is detected."""


class AuthenticationError(DorySDKError):
    """Raised when the ROV rejects authentication or authorization."""


class TimeoutError(DorySDKError):
    """Raised when an operation times out."""


class NotImplementedError(DorySDKError):
    """Raised when a feature is planned but not yet implemented."""


class ControlAcquisitionError(DorySDKError):
    """Control role acquisition failed without closing observation.

    ``outcome`` is ``"denied"`` only when the vehicle response explicitly
    rejected acquisition; uncertain, malformed, cancelled, or timed-out
    outcomes are always classified as ``"ambiguous"``.
    """

    def __init__(self, outcome: str, message: str) -> None:
        if outcome not in ("denied", "ambiguous"):
            raise ValueError("outcome must be denied or ambiguous")
        super().__init__(message)
        self.outcome = outcome
