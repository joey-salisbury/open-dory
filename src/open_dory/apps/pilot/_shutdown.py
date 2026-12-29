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
    changes after a snapshot. Distinguishes already-observed disarmed, refused
    (unknown/stale/uncertain), unconfirmed timeout, and confirmed protocol disarm.
    None of these outcomes establishes independent physical stopping.
    """
    from open_dory.exceptions import SessionStateError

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
        try:
            if logic is None:
                client.motors.disarm()
            else:
                logic.disarm()
        except SessionStateError as exc:
            outcome_detail = None
            try:
                outcome_detail = getattr(
                    client.motors.status.transition, "disarm_outcome", None
                )
            except Exception:
                pass
            result.update(
                outcome="refused",
                command_sent=False,
                reason=str(exc) or type(exc).__name__,
            )
            if outcome_detail is not None:
                result["disarm_outcome"] = outcome_detail
            return result
        post = client.motors.status
        detail = getattr(post.transition, "disarm_outcome", None)
        if detail == "already_observed_disarmed" and post.observed_armed is False:
            result.update(
                outcome="already_disarmed",
                command_sent=False,
                disarm_outcome=detail,
            )
            logging.info("shutdown disarm withheld: vehicle already observed disarmed")
            return result
        if detail == "cancelled_unsent_arm":
            result.update(
                outcome="cancelled_unsent_arm",
                command_sent=False,
                disarm_outcome=detail,
            )
            logging.info("shutdown cancelled unsent arm without transmitting disarm")
            return result
        logging.info("shutdown disarm requested")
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
