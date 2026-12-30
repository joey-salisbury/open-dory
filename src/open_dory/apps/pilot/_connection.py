"""One background-owned attempt/session; expected failures never own the window."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import asdict
from typing import Any

from open_dory.apps.pilot._diagnostics import log_health
from open_dory.apps.pilot._network import select_address
from open_dory.apps.pilot._shutdown import disarm_before_close


class PilotConnection:
    """Serialize attempts and teardown, keeping blocking work off the SDL thread."""

    def __init__(
        self,
        args: Any,
        profile: Any,
        create: Any,
        initialize: Any,
        prepare: Any,
        *,
        resume_after_disarm: Any = None,
    ) -> None:
        self.args, self.profile = args, profile
        self.create, self.initialize, self.prepare = create, initialize, prepare
        self.resume_after_disarm = resume_after_disarm
        self.client: Any = None
        self.video: Any = None
        self.state = "Not connected"
        self.error = "Vehicle state unknown. Retry Connection when ready."
        self.binding: dict[str, Any] = {}
        self.stop = threading.Event()
        self.thread: Any = None
        self.closer: Any = None
        self.lock = threading.RLock()
        self.session_ready = False
        self.recovery = False
        self.observation_only = False
        self.armed_inhibited = False
        self.control_inhibited_reason = ""
        self.history: list[dict[str, Any]] = []
        self.result: dict[str, Any] = {}
        self.cleanup_errors: list[str] = []
        self.blocked = False
        self.fault = threading.Event()
        self.fault_reason = ""

    @property
    def busy(self) -> bool:
        """No new session until startup AND cancellation/cleanup have finished."""
        return bool(
            self.thread is not None
            and self.thread.is_alive()
            or self.closer is not None
            and self.closer.is_alive()
        )

    def start(self, *, recovery: bool = False, observation_only: bool = False) -> bool:
        """Explicit new attempt, never reuse a failed SDK instance or authority."""
        if recovery and observation_only:
            raise ValueError("cannot combine recovery and observation_only")
        with self.lock:
            if self.busy or self.blocked:
                return False
            if recovery:
                from open_dory.recovery import RECOVERY_DISABLED_REASON

                self.recovery = False
                self.observation_only = False
                self.state = "Not connected"
                self.error = (
                    f"{RECOVERY_DISABLED_REASON}. "
                    "Use Observe Vehicle State (F7) for read-only reconnection."
                )
                logging.warning("blocked disabled recovery attempt")
                return False
            if self.args.transport == "udp" and not (
                self.args.authorize_connect
                and (
                    observation_only
                    or (self.args.authorize_control and self.args.authorize_propulsion)
                )
            ):
                self.state = "Not connected"
                self.error = (
                    "UDP observation needs connect authorization; "
                    "normal piloting also needs control and propulsion authorization."
                )
                return False
            self.client = self.video = None
            self.stop = threading.Event()
            self.session_ready = False
            self.recovery = False
            self.observation_only = observation_only
            self.armed_inhibited = False
            self.control_inhibited_reason = ""
            self.result = {}
            self.binding = {}
            self.fault.clear()
            self.state, self.error = "Connecting", ""
            self.thread = threading.Thread(
                target=self._run, name="pilot.connection", daemon=True
            )
            self.thread.start()
            return True

    def fail(self, reason: str) -> None:
        """Suspend the UI producer immediately; worker owns failed-session close."""
        self.fault_reason = reason
        self.session_ready = False
        self.fault.set()

    def cancel(self) -> None:
        """Cancel startup by closing its client; healthy sessions disarm in worker."""
        with self.lock:
            already_cancelled = self.stop.is_set()
            self.stop.set()
            client = self.client
            if (
                not already_cancelled
                and not self.session_ready
                and client is not None
                and self.busy
                and (self.closer is None or not self.closer.is_alive())
            ):

                def close() -> None:
                    try:
                        client.close()
                    except Exception as exc:
                        self.cleanup_errors.append(f"cancel client: {exc}")
                        self.blocked = True

                self.closer = threading.Thread(
                    target=close, name="pilot.cancel", daemon=True
                )
                self.closer.start()
            elif not self.busy and not self.blocked and self.state == "Recovery/disarm":
                self.state = "Not connected"
                self.error = (
                    "Recovery session closed; physical stopping is not confirmed "
                    "from protocol disarm."
                )
            self.session_ready = False

    def _run(self) -> None:
        client = video = None
        established = False
        try:
            bind, route = (
                ("0.0.0.0", "memory: no route lookup")
                if self.args.transport == "memory"
                else select_address(self.args.bind_address)
            )
            self.binding = {
                "requested": self.args.bind_address,
                "selected": bind,
                "routing": route,
            }
            logging.info("pilot connection selection %s", self.binding)
            if self.stop.is_set():
                return
            client = self.create(
                transport=self.args.transport,
                authorize_connect=self.args.authorize_connect,
                bind_address=bind,
                video=not self.recovery,
            )
            with self.lock:
                self.client = client
                if self.stop.is_set():
                    return
            if self.recovery:
                from open_dory.exceptions import SessionStateError
                from open_dory.recovery import RECOVERY_DISABLED_REASON

                raise SessionStateError(RECOVERY_DISABLED_REASON)
            # The worker owns initialization, conversion and teardown, not SDL.
            client.connect()
            self.state = "Initializing"
            video = self.prepare(client)
            self.video = video
            if self.observation_only:
                with self.lock:
                    if self.stop.is_set():
                        return
                    established = self.session_ready = True
                    self.state = "Observing"
                while not self.stop.wait(0.05):
                    if self.fault.is_set():
                        raise RuntimeError(self.fault_reason)
                    if client.status.state == "FAILED":
                        raise RuntimeError(client.status.last_error)
                    age = client.status.heartbeat_age
                    self.state = (
                        "Observing"
                        if age is not None and age <= 3.0
                        else "Connection lost"
                    )
                return
            self.initialize(
                client,
                self.profile.runtime_control,
                authorize_led=self.args.authorize_led
                or self.args.transport == "memory",
            )
            if self.observation_only:
                # Progressive init preserved read-only observation when control
                # acquisition was denied/ambiguous or armed UDP state was seen.
                with self.lock:
                    if self.stop.is_set():
                        return
                    established = self.session_ready = True
                    self.state = "Observing"
                while not self.stop.wait(0.05):
                    if self.fault.is_set():
                        raise RuntimeError(self.fault_reason)
                    if client.status.state == "FAILED":
                        raise RuntimeError(client.status.last_error)
                    age = client.status.heartbeat_age
                    self.state = (
                        "Observing"
                        if age is not None and age <= 3.0
                        else "Connection lost"
                    )
                return
            if self.armed_inhibited:
                # Private hardware-validation candidate: reconnected to an
                # armed vehicle with movement/pitch/LED/arm inhibited and zero
                # periodic RC transmission. Operator may explicitly disarm;
                # once sustained protocol disarm confirms (0, 2, 4), resume
                # normal disarmed initialization without auto-arming or replay.
                with self.lock:
                    if self.stop.is_set():
                        return
                    established = self.session_ready = True
                    self.state = "Armed"
                resumed = False
                while not self.stop.wait(0.02):
                    if self.fault.is_set():
                        raise RuntimeError(self.fault_reason)
                    if client.status.state == "FAILED":
                        raise RuntimeError(client.status.last_error)
                    state = client.motors.status
                    if state.transition.phase == "DISARMING":
                        self.state = "Disarming"
                    elif state.transition.phase == "ARMING":
                        self.state = "Arming"
                    elif state.observed_armed is True:
                        self.state = "Armed"
                    elif (
                        state.transition.phase == "DISARMED"
                        and state.transition.disarm_outcome == "confirmed_disarmed"
                        and state.fresh
                        and state.observed_armed is False
                    ):
                        if self.resume_after_disarm is not None:
                            with self.lock:
                                if self.stop.is_set():
                                    return
                                self.session_ready = False
                                self.state = "Initializing"
                            self.resume_after_disarm(
                                client,
                                self.profile.runtime_control,
                                authorize_led=self.args.authorize_led
                                or self.args.transport == "memory",
                            )
                            with self.lock:
                                if self.stop.is_set():
                                    return
                                self.armed_inhibited = False
                                self.session_ready = True
                                self.state = "Ready/disarmed"
                            resumed = True
                            break
                        self.state = "Ready/disarmed"
                    elif not state.fresh:
                        self.state = "Connection lost"
                    else:
                        self.state = "Transition pending"
                if not resumed:
                    return
            else:
                with self.lock:
                    if self.stop.is_set():
                        return
                    established = self.session_ready = True
                    self.state = "Ready/disarmed"
            while not self.stop.wait(0.02):
                if self.fault.is_set():
                    raise RuntimeError(self.fault_reason)
                if client.status.state == "FAILED":
                    raise RuntimeError(client.status.last_error)
                state = client.motors.status
                if state.transition.phase == "DISARMING":
                    self.state = "Disarming"
                elif state.transition.phase == "ARMING":
                    self.state = "Arming"
                elif state.observed_armed is True:
                    self.state = "Armed"
                elif (
                    state.fresh
                    and state.observed_armed is False
                    and state.transition.phase == "DISARMED"
                ):
                    self.state = "Ready/disarmed"
                elif state.fresh and state.observed_armed is False:
                    self.state = "Transition pending"
                else:
                    self.state = "Connection lost"
        except Exception as exc:
            if not self.stop.is_set():
                self.state = "Connection lost" if established else "Connection failed"
                self.error = f"{exc}. Vehicle state unknown; check Dory power/Wi-Fi and Retry Connection."
                self.result["error"] = str(exc)
                logging.warning("pilot %s: %s", self.state, exc, exc_info=True)
        finally:
            self.session_ready = False
            if client is not None:
                if self.recovery and "recovery" not in self.result:
                    try:
                        self.result["recovery"] = asdict(client.recovery.status)
                    except Exception:
                        pass
                self.result["binding"] = {
                    **dict(getattr(client, "connection_details", {})),
                    **self.binding,
                }
                if self.fault.is_set():
                    # No more GUI production; failed health still prevents disarm.
                    logging.warning("control operation failed: %s", self.fault_reason)
                self.result["shutdown"] = disarm_before_close(client, None)
                try:
                    self.result["motor_before_close"] = asdict(client.motors.status)
                except Exception:
                    pass
                log_health(client, video)
            for name, resource in (("video preparation", video), ("client", client)):
                if resource is not None:
                    try:
                        resource.close()
                    except Exception as exc:
                        self.cleanup_errors.append(f"{name}: {exc}")
                        self.blocked = True
                        logging.exception("pilot cleanup failed: %s", name)
            if client is not None:
                report = getattr(client, "close_report", None)
                if report is None or not report.complete:
                    self.blocked = True
                    self.cleanup_errors.append(
                        "client cleanup not confirmed; restart Pilot before another attempt"
                    )
            if self.stop.is_set() and self.state not in (
                "Connection lost",
                "Connection failed",
            ):
                self.state = "Not connected"
                self.error = "Session closed; physical state not inferred from cleanup."
            self.history.append({"state": self.state, **self.binding, **self.result})
            del self.history[:-16]
            if self.blocked:
                self.error += (
                    " Cleanup unconfirmed; restart Pilot before another attempt."
                )

    def close(self) -> None:
        """Bounded application exit; no renderer dependency in session cleanup."""
        self.cancel()
        deadline = time.monotonic() + 12
        for thread in (self.thread, self.closer):
            if thread is not None:
                thread.join(max(0, deadline - time.monotonic()))
                if thread.is_alive():
                    self.cleanup_errors.append(f"{thread.name} did not stop")
