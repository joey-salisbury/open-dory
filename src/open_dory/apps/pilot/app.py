"""Continuous public-SDK reference pilot; memory by default, no physics model.

Run opendory-pilot or python -m examples.manual_pilot from a source checkout.
UDP requires separate operator authorization in addition to explicit CLI flags.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import logging
import logging.handlers
import math
import queue
import sys
import threading
import time
from collections import deque
from dataclasses import asdict
from pathlib import Path
from typing import Any, Optional

from open_dory import DoryClient
from open_dory.apps.pilot._diagnostics import (
    default_log_path,
    log_environment,
    log_health,
    log_sinks,
)
from open_dory.apps.pilot._logic import PROFILE_BOUNDS, PilotLogic, Profile
from open_dory.apps.pilot._motor import initialize
from open_dory.apps.pilot._shutdown import disarm_before_close
from open_dory.apps.pilot._window import PilotWindow
from open_dory.motors import AxisConfig, ControlConfig


class NonblockingLogHandler(logging.handlers.QueueHandler):
    """Drop overloaded diagnostic records rather than block current input."""

    def __init__(self, records: queue.Queue[Any]) -> None:
        super().__init__(records)
        self.dropped = 0

    def handleError(self, record: logging.LogRecord) -> None:  # noqa: N802
        """Count logging failures without synchronous stderr on the input thread."""
        self.dropped += 1


class VideoPreparation:
    """Latest-only RGB conversion worker, never a command producer.

    SDL event pumping/display remain on the main thread. Expensive full-resolution
    conversion is outside input processing and stale prepared images are dropped.
    """

    def __init__(self, client: DoryClient) -> None:
        self.client = client
        self.frames: queue.Queue[Any] = queue.Queue(maxsize=1)
        self.stop = threading.Event()
        self.thread = threading.Thread(
            target=self._run, name="pilot.video", daemon=True
        )
        self.error: Optional[str] = None
        self.last_frame_at: Optional[float] = None
        self.max_prepare_seconds = 0.0
        self.thread.start()

    def _run(self) -> None:
        try:
            while not self.stop.is_set():
                if not self.client.video.running:
                    self.stop.wait(0.01)
                    continue
                frame = self.client.video.read(timeout=0.05)
                if frame is None:
                    continue
                at = time.monotonic()
                # Bound conversion/display work without a new imaging dependency.
                step = max(
                    1, math.ceil(frame.width / 864), math.ceil(frame.height / 480)
                )
                rgb = frame.image[::step, ::step, ::-1].copy()
                prepared = (rgb.tobytes(), (rgb.shape[1], rgb.shape[0]))
                self.last_frame_at = frame.timestamp
                self.max_prepare_seconds = max(
                    self.max_prepare_seconds, time.monotonic() - at
                )
                try:
                    self.frames.get_nowait()
                except queue.Empty:
                    pass
                self.frames.put_nowait(prepared)
        except Exception as exc:
            if not self.stop.is_set():
                self.error = str(exc)
                logging.exception(
                    "pilot video preparation stopped; control session is separate"
                )

    def latest(self) -> Any:
        """Return only the most recent prepared frame, without blocking input."""
        try:
            return self.frames.get_nowait()
        except queue.Empty:
            return None

    def close(self) -> None:
        """Join local conversion worker; report a failure rather than hide it."""
        self.stop.set()
        self.thread.join(2)
        if self.thread.is_alive():
            raise RuntimeError("video preparation worker did not stop")


def build_parser() -> argparse.ArgumentParser:
    """Build explicit transport/authorization and real shaping options."""
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--transport", choices=("memory", "udp"), default="memory")
    p.add_argument("--input", choices=("gamepad", "keyboard"), default="gamepad")
    p.add_argument("--controller-index", type=int, default=0)
    for name in ("connect", "control", "propulsion", "led"):
        p.add_argument(f"--authorize-{name}", action="store_true")
    p.add_argument("--bind-address", default="0.0.0.0")
    p.add_argument(
        "--profile",
        choices=(*PROFILE_BOUNDS, "custom"),
        default="fine",
        help="symmetric surge/heave/yaw RC bounds: fine=120/120/60 (proposed default), "
        "cruise=400/400/200; acceptance=60/60/40, "
        "precision=30/30/20, normal=200/200/100, high=400/400/200; "
        "normal/high await physical acceptance; movement profile does not change pitch",
    )
    p.add_argument("--bounds", type=int, nargs=3, metavar=("SURGE", "HEAVE", "YAW"))
    p.add_argument("--gains", type=float, nargs=3, default=(1, 1, 1))
    p.add_argument("--deadzone", type=float, nargs=3, default=(0.15, 0.15, 0.15))
    p.add_argument("--exponent", type=float, default=1)
    p.add_argument(
        "--pitch-delta",
        type=int,
        default=100,
        help="maximum commanded ch2 pitch offset in RC units, 1..230 (default: 100); not degrees",
    )
    p.add_argument(
        "--pitch-rate",
        type=float,
        default=0.4,
        help="trigger adjustment sensitivity in normalized units/second, >0..2 "
        "(default: 0.4); full-trigger RC rate = pitch-rate * pitch-delta; "
        "0.8 with delta 100 is an unvalidated candidate, not a range change",
    )
    p.add_argument("--pitch-polarity", type=int, choices=(-1, 1), default=1)
    p.add_argument("--trigger-deadzone", type=float, default=0.05)
    p.add_argument(
        "--duration",
        type=float,
        help="optional operator-selected duration; no default cap",
    )
    p.add_argument("--monitor-input", action="store_true")
    p.add_argument("--monitor-seconds", type=float, default=120)
    p.add_argument("--report", type=Path)
    logs = p.add_mutually_exclusive_group()
    logs.add_argument("--log-file", type=Path, help="override rotating diagnostic log")
    logs.add_argument(
        "--no-log-file", action="store_true", help="console diagnostics only"
    )
    p.add_argument("--log-level", choices=("INFO", "DEBUG"), default="INFO")
    return p


def status_lines(
    client: DoryClient, logic: PilotLogic, video: VideoPreparation, profile: Profile
) -> list[str]:
    """Always show commanded pitch, including disarmed/before any explicit rearm."""
    state = client.motors.status
    vehicle = client.status
    now = time.monotonic()
    age = None if video.last_frame_at is None else now - video.last_frame_at
    battery = client.telemetry.battery
    return [
        f"{'MEMORY / SYNTHETIC' if state.simulated else 'UDP'}  {vehicle.state}  "
        f"{state.transition.phase}  observed armed={state.observed_armed} age={state.observed_age:.2f}s",
        f"NEXT: {logic.reason}",
        f"MODE: {dict(fine='FINE CONTROL', cruise='CRUISE').get(logic.mode, logic.mode.upper())} "
        f"S/H/Y +/-{'/'.join(str(b[1]) for b in logic.bounds)} RC | Y / M toggles | "
        f"{logic.profile_feedback}",
        f"RETAINED COMMANDED PITCH {state.commanded_pitch:+.3f} "
        f"ch2/ch8={state.pitch_channels} (not measured angle)",
        f"Active bounds S/H/Y +/-{'/'.join(str(b[1]) for b in logic.bounds)} RC; "
        f"pitch max +/-{profile.control.pitch_delta} RC, rate {profile.pitch_rate:g}/s "
        f"({profile.pitch_rate * profile.control.pitch_delta:g} RC/s full trigger)",
        f"LED commanded={'ON' if state.commanded_led else 'OFF'}  A toggles / "
        f"authorization={client.capabilities['led'].authorized}  launch profile={profile.name}"
        + (
            " (awaiting physical acceptance)"
            if profile.name in ("normal", "high")
            else ""
        ),
        f"Intent {tuple(round(v, 2) for v in logic.intent)}  "
        f"last RC {state.last_transmitted_axes}  owner={state.owner}",
        f"Video age={age if age is None else round(age, 2)}s "
        f"{'WARNING stale/missing video' if age is None or age > 3 else ''} "
        f"{video.error or ''}",
        f"Battery raw={battery.value.battery_remaining if battery else 'unavailable'} "
        "(unvalidated); RT/LT=pitch, RS click=center; Start=toggle, B/Esc=disarm",
        "Centered RC != disarm != physical stopping. Pitch polarity provisional.",
    ]


def run(args: argparse.Namespace, profile: Profile) -> tuple[int, dict[str, Any]]:
    """Service input first; startup/conversion/log I/O never runs on input thread."""
    window: Any = None
    client: Any = None
    video: Any = None
    worker: Any = None
    logic: Any = None
    ready = threading.Event()
    errors: deque[str] = deque(maxlen=16)
    report: dict[str, Any] = dict(
        simulated=args.transport == "memory",
        profile=asdict(profile),
        runtime_control=asdict(profile.runtime_control),
    )
    samples: deque[dict[str, Any]] = deque(maxlen=128)
    timing = dict(poll=0.0, control=0.0, display=0.0, cycle=0.0)
    code = 1
    cycles = 0
    previous_at = None
    last_draw = 0.0
    last_health = 0.0
    last_status: Any = None
    reason = "normal_exit"
    primary_error = None
    cleanup_errors: list[str] = []
    try:
        window = PilotWindow(args.input, args.controller_index)
        report["controller"] = window.identity
        if not args.monitor_input:
            client = DoryClient(
                transport=args.transport,
                authorize_connect=args.authorize_connect,
                bind_address=args.bind_address,
                video=True,
            )

            def startup() -> None:
                try:
                    initialize(
                        client,
                        profile.runtime_control,
                        authorize_led=args.authorize_led or args.transport == "memory",
                    )
                except Exception as exc:
                    errors.append(str(exc))
                finally:
                    ready.set()

            worker = threading.Thread(target=startup, name="pilot.startup", daemon=True)
            worker.start()
            video = VideoPreparation(client)
        started = time.monotonic()
        while True:
            poll_at = time.monotonic()
            sample = window.poll()
            now = time.monotonic()
            timing["poll"] = max(timing["poll"], now - poll_at)
            if previous_at is not None:
                gap = sample.at - previous_at
                timing["cycle"] = max(timing["cycle"], gap)
                if gap >= 0.1:
                    samples.append(dict(at=sample.at, gap=gap, stage="input_cycle"))
            previous_at = sample.at
            cycles += 1
            if args.monitor_input:
                if now - last_draw >= 0.1:
                    logging.info("input %s", asdict(sample))
                    window.draw(
                        None,
                        ["OFFLINE INPUT MONITOR (no SDK/sockets)", str(asdict(sample))],
                    )
                    last_draw = now
                if sample.quit or now - started >= args.monitor_seconds:
                    reason = "user_exit" if sample.quit else "monitor_duration"
                    code = 0
                    break
                window.pace()
                continue
            if errors:
                raise RuntimeError(errors[0])
            if client.status.state == "FAILED":
                raise RuntimeError(client.status.last_error)
            if ready.is_set() and logic is None:
                logic = PilotLogic(client.motors, profile)
            if (
                sample.quit
                or args.duration is not None
                and now - started >= args.duration
            ):
                reason = "user_exit" if sample.quit else "duration_elapsed"
                code = 0
                break
            control_at = time.monotonic()
            if logic is not None:
                logic.step(sample, now)
            elif now - started >= 60:
                raise RuntimeError("startup deadline exhausted")
            timing["control"] = max(timing["control"], time.monotonic() - control_at)
            # Render at 20Hz while polling inputs at 60Hz. No stale sample is
            # re-submitted by the video/log workers if display stalls.
            if now - last_draw >= 0.05:
                display_at = time.monotonic()
                lines = (
                    status_lines(client, logic, video, profile)
                    if logic is not None
                    else [
                        "Initializing; input remains responsive",
                        "RETAINED PITCH: new session starts centered",
                    ]
                )
                signature = (
                    (lines[0].split("age=")[0], logic.reason)
                    if logic is not None
                    else None
                )
                if signature != last_status:
                    logging.info("pilot status %s", signature)
                    log_health(client, video)
                    last_status = signature
                window.draw(video.latest(), lines)
                elapsed = time.monotonic() - display_at
                timing["display"] = max(timing["display"], elapsed)
                if elapsed >= 0.1:
                    samples.append(dict(at=display_at, gap=elapsed, stage="display"))
                last_draw = now
            if now - last_health >= 5:
                log_health(client, video)
                last_health = now
            window.pace()
    except KeyboardInterrupt:
        reason, primary_error, code = "keyboard_interrupt", "KeyboardInterrupt", 130
        report["interrupted"] = True
    except Exception as exc:
        reason = "application_error"
        if client is not None and client.status.state == "FAILED":
            reason = "connection_lost"
        primary_error = str(exc) or type(exc).__name__
        errors.append(primary_error)
        logging.exception("Pilot failed; physical stopping is not inferred")
    finally:
        logging.info("pilot terminating reason=%s error=%s", reason, primary_error)
        shutdown = disarm_before_close(client, logic)
        report["shutdown"] = shutdown
        if shutdown["outcome"] in ("unconfirmed", "session_unavailable"):
            message = "disarm unconfirmed; physical vehicle state unknown; operator intervention required"
            errors.append(message)
            logging.error("%s: %s", message, shutdown)
        else:
            logging.info(
                "shutdown outcome=%s; physical stopping not inferred", shutdown
            )

        def cleanup(label: str, action: Any) -> None:
            try:
                action()
                logging.info("cleanup %s complete", label)
            except (Exception, KeyboardInterrupt) as exc:
                message = f"{label}: {str(exc) or type(exc).__name__}"
                cleanup_errors.append(message)
                logging.error("cleanup failed %s", message, exc_info=True)

        if client is not None:
            log_health(client, video)
            if logic is not None:
                report["selected_mode"] = logic.mode
                report["pending_mode"] = logic.pending_mode
                cleanup(
                    "motor snapshot",
                    lambda: report.update(
                        motor_before_close=asdict(client.motors.status)
                    ),
                )
        if video is not None:
            cleanup("video preparation", video.close)
        if client is not None:
            cleanup("client", client.close)
        if worker is not None:

            def join_startup() -> None:
                worker.join(3)
                if worker.is_alive():
                    raise RuntimeError("startup worker did not stop")

            cleanup("startup worker", join_startup)
        if window is not None:
            cleanup("window", window.close)
        report["cleanup_complete"] = not cleanup_errors
        if client is not None:

            def check_close_report() -> None:
                close_report = client.close_report
                if close_report is None or not close_report.complete:
                    raise RuntimeError("client cleanup not confirmed")

            cleanup("client cleanup report", check_close_report)
            report["cleanup_complete"] = not cleanup_errors
    if (errors or cleanup_errors) and code != 130:
        code = 1
    report.update(
        exit_code=code,
        termination_reason=reason,
        primary_error=primary_error,
        cleanup_errors=cleanup_errors,
        errors=list(errors),
        input_cycles=cycles,
        max_stage_seconds=timing,
        slow_cycles=list(samples),
    )
    return code, report


def main(argv: Optional[list[str]] = None) -> int:
    """Validate before resources; queue logging so file/console I/O is off input."""
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.controller_index < 0:
            raise ValueError("controller index must be nonnegative")
        for name in ("duration", "monitor_seconds"):
            value = getattr(args, name)
            if value is not None and (not math.isfinite(value) or value <= 0):
                raise ValueError(f"{name} must be finite and positive")
        if args.monitor_input and args.transport != "memory":
            raise ValueError("input monitor is offline only")
        if args.transport == "udp" and not (
            args.authorize_connect
            and args.authorize_control
            and args.authorize_propulsion
        ):
            raise ValueError(
                "UDP requires explicit connect/control/propulsion flags after approval"
            )
        if (
            args.bounds
            and args.profile != "custom"
            or args.profile == "custom"
            and not args.bounds
        ):
            raise ValueError("--bounds and --profile custom must be used together")
        limits = (
            args.bounds if args.bounds is not None else PROFILE_BOUNDS[args.profile]
        )
        config = ControlConfig(
            surge=AxisConfig(limits[0], limits[0]),
            heave=AxisConfig(limits[1], limits[1]),
            yaw=AxisConfig(limits[2], limits[2]),
            pitch_delta=args.pitch_delta,
            pitch_polarity=args.pitch_polarity,
        )
        profile = Profile(
            control=config,
            deadzones=tuple(args.deadzone),
            gains=tuple(args.gains),
            exponent=args.exponent,
            pitch_rate=args.pitch_rate,
            trigger_deadzone=args.trigger_deadzone,
            name=args.profile,
        )
        for path in (args.report,):
            if path and (path.exists() or not path.parent.exists()):
                raise ValueError("output must be a new file in an existing directory")
    except ValueError as exc:
        parser.error(str(exc))
    required = ("pygame",) if args.monitor_input else ("pygame", "av", "numpy")
    missing = [
        name
        for name in required
        if name not in sys.modules and importlib.util.find_spec(name) is None
    ]
    if missing:
        parser.error(
            f"Missing optional dependencies: {', '.join(missing)}. "
            'Install with: python -m pip install "open-dory[video,piloting]"'
        )
    path = None if args.no_log_file else args.log_file or default_log_path()
    sinks, actual_path = log_sinks(path)
    print(
        f"Pilot diagnostic log: {actual_path or 'disabled/unavailable (console only)'}",
        file=sys.stderr,
    )
    # QueueHandler uses put_nowait; overload drops logs instead of delaying input.
    records: queue.Queue[Any] = queue.Queue(maxsize=4096)
    handler = NonblockingLogHandler(records)
    root = logging.getLogger()
    previous_handlers, previous_level = root.handlers[:], root.level
    root.handlers = [handler]
    root.setLevel(getattr(logging, args.log_level))
    listener = logging.handlers.QueueListener(records, *sinks)
    listener.start()
    try:
        log_environment(args.transport)
        code, report = run(args, profile)
        report["log_file"] = None if actual_path is None else str(actual_path)
        report["log_records_dropped"] = handler.dropped
        if args.report:
            try:
                with args.report.open("x", encoding="utf-8") as stream:
                    json.dump(report, stream, indent=2)
            except OSError as exc:
                report["report_error"] = str(exc)
                code = report["exit_code"] = code or 1
                logging.exception("could not write pilot report")
        logging.info(
            "pilot exit status=%s reason=%s primary_error=%s cleanup_errors=%s dropped_logs=%s",
            code,
            report.get("termination_reason"),
            report.get("primary_error"),
            report.get("cleanup_errors"),
            handler.dropped,
        )
    finally:
        root.handlers, root.level = previous_handlers, previous_level
        # QueueListener.stop's sentinel is nonblocking; leave room if overloaded.
        while records.full():
            records.get_nowait()
        listener.stop()
        for sink in sinks:
            sink.close()
    if code:
        print(
            f"Pilot exited with status {code}; vehicle stopping is not established. Diagnostics: {actual_path or 'console only'}",
            file=sys.stderr,
        )
    print(json.dumps(report), flush=True)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
