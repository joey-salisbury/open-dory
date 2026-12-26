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
