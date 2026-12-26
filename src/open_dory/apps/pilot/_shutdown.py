"""Bounded application shutdown using existing public actuation prerequisites."""

from __future__ import annotations

import logging
import time
from typing import Any


def disarm_before_close(
    client: Any, logic: Any, seconds: float = 3.0
) -> dict[str, Any]:
    """Request disarm once while healthy; never retry or send after session loss.

    The public motor API and final transport checks remain authoritative if health
    changes after a snapshot. Confirmation is protocol state, not physical stopping.
    """
    result: dict[str, Any] = {"outcome": "not_available", "physical_state": "unknown"}
    if client is None:
        return result
    deadline = time.monotonic() + seconds
    try:
        vehicle = client.status
        if vehicle.initialization != "READY":
            result["outcome"] = (
                "session_unavailable"
                if vehicle.state == "FAILED" or vehicle.initialization == "FAILED"
                else "not_available"
            )
            return result
        # Initialization may have completed just before input processing failed.
        # Do not require the GUI's producer object to exist to request disarm.
        if logic is None:
            from open_dory.exceptions import SessionStateError

            try:
                _ = client.motors.status
            except SessionStateError:
                return result
        state = client.motors.status
        if (
            vehicle.state != "CONNECTED"
            or not vehicle.native_connected
            or vehicle.initialization != "READY"
            or not state.fresh
            or state.revoked
        ):
            result.update(outcome="session_unavailable", reason=vehicle.last_error)
            return result
        # Cancellation and disarm use the same public checks as operator input.
        # No cached sample is submitted, no authority is acquired, and no rearm.
        if logic is None:
            client.motors.disarm()
        else:
            logic.disarm()
        logging.info("shutdown disarm requested (or already observed disarmed)")
        while True:
            vehicle = client.status
            state = client.motors.status
            if (
                vehicle.state != "CONNECTED"
                or not vehicle.native_connected
                or vehicle.initialization != "READY"
                or not state.fresh
                or state.revoked
            ):
                result.update(outcome="session_unavailable", reason=vehicle.last_error)
                break
            if (
                state.transition.phase == "DISARMED"
                and state.observed_armed is False
                and not state.transition.association_uncertain
            ):
                result["outcome"] = "confirmed_disarmed"
                break
            if time.monotonic() >= deadline:
                result["outcome"] = "unconfirmed"
                break
            time.sleep(0.01)
    except (Exception, KeyboardInterrupt) as exc:
        result.update(outcome="unconfirmed", reason=str(exc) or type(exc).__name__)
    return result
