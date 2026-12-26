"""Minimal public-API reference application; memory backend is the default.

Run from the repository: python examples/client_demo.py --initialize --led
No GUI dependency. Blocking SDK operations run on an application worker while
the main thread consumes video, raw messages, telemetry and connection status.
"""

from __future__ import annotations

import argparse
import math
import queue
import threading
import time
from collections import Counter
from contextlib import ExitStack
from typing import Any, Callable, Optional

from open_dory import DoryClient


def build_parser() -> argparse.ArgumentParser:
    """Build explicit offline/physical execution and authorization options."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--transport", choices=("memory", "udp"), default="memory")
    parser.add_argument("--authorize-connect", action="store_true")
    parser.add_argument("--initialize", action="store_true")
    parser.add_argument("--authorize-control", action="store_true")
    parser.add_argument(
        "--led", action="store_true", help="explicit on then off demonstration"
    )
    parser.add_argument("--authorize-led", action="store_true")
    parser.add_argument(
        "--acceptance",
        choices=("7A", "7B", "7C"),
        help="focused acceptance: observation/lifecycle, read/rich, or rich plus LED",
    )
    parser.add_argument("--bind-address", default="0.0.0.0")
    parser.add_argument(
        "--duration",
        type=float,
        default=None,
        help="monitoring budget in seconds; operations cancel at expiry",
    )
    parser.add_argument("--no-video", action="store_true")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    """Run a bounded demo; return nonzero on an operation or cleanup failure."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.acceptance:
        if args.initialize or args.led or args.no_video:
            parser.error("acceptance selects operations and requires video")
        args.initialize = args.acceptance in ("7B", "7C")
        args.led = args.acceptance == "7C"
    if args.duration is None:
        args.duration = {"7A": 10.0, "7B": 120.0, "7C": 150.0}.get(args.acceptance, 5.0)
    if not math.isfinite(args.duration) or args.duration <= 0:
        parser.error("--duration must be finite and positive")
    if args.led and not args.initialize:
        parser.error("--led requires --initialize")
    if args.transport == "udp":
        if not args.authorize_connect:
            parser.error("UDP requires --authorize-connect")
        if args.initialize and not args.authorize_control:
            parser.error("physical initialization requires --authorize-control")
        if args.led and not args.authorize_led:
            parser.error("physical LED operation requires --authorize-led")

    # 7A is exactly two fresh clients, never retry/reconnect a failed instance.
    for cycle in range(2 if args.acceptance == "7A" else 1):
        print(
            f"Acceptance={args.acceptance}; cycle={cycle + 1}; duration={args.duration}"
        )
        result = run_session(args, context_exception=cycle == 1)
        if result:
            return result
    return 0


class _ContextExitCheckError(Exception):
    """Application-only exception used to verify observation context cleanup."""


def run_session(args: argparse.Namespace, *, context_exception: bool = False) -> int:
    """Run one session using only public SDK interfaces, without retry."""
    client = DoryClient(
        transport=args.transport,
        authorize_connect=args.authorize_connect,
        video=not args.no_video,
        bind_address=args.bind_address,
    )
    reports: queue.Queue[str] = queue.Queue()
    failures: list[BaseException] = []
    worker: Optional[threading.Thread] = None
    phase_lock = threading.Lock()
    phase = "observation"
    evidence: dict[str, Counter[str]] = {}

    def operation(
        name: str, function: Callable[..., Any], *values: Any, **options: Any
    ) -> Any:
        nonlocal phase
        with phase_lock:
            phase = name
        reports.put(f"BEGIN {name}; monotonic={time.monotonic()}")
        result = function(*values, **options)
        reports.put(f"{name}: {result}")
        return result

    def operate() -> None:
        nonlocal phase
        try:
            operation(
                "initialized",
                client.initialize_control,
                authorize_control=True,
                authorize_led=args.led,
            )
            operation("version", client.request_version)
            inventory = operation("parameters", client.read_parameters)
            if args.acceptance and not inventory.complete:
                raise RuntimeError("incomplete parameter inventory; no continuation")
            operation("telemetry configuration", client.configure_telemetry)
            if args.led:
                if args.acceptance:
                    snapshot = client.telemetry
                    health = client.video.health
                    if (
                        snapshot.attitude is None
                        or not snapshot.attitude.fresh
                        or health is None
                        or health.last_frame_time is None
                        or time.monotonic() - health.last_frame_time > 3.0
                    ):
                        raise RuntimeError(
                            "fresh rich telemetry/video required before LED"
                        )
                operation("LED on", client.set_led, True)
                operation("LED off", client.set_led, False)
            with phase_lock:
                phase = "post-operations"
        except BaseException as exc:
            failures.append(exc)
            reports.put(f"operation ended: {exc}")

    try:
        with ExitStack() as stack:
            if context_exception:
                stack.enter_context(client)
            else:
                client.connect()
            print(f"Connected; simulated={client.status.simulated}")
            print(f"Connected status; monotonic={time.monotonic()}; {client.status}")
            print(f"Capabilities: {dict(client.capabilities)}")
            if args.initialize:
                worker = threading.Thread(target=operate, name="demo.operations")
                worker.start()
            deadline = time.monotonic() + args.duration
            monitor_started = deadline - args.duration
            first_frame = True
            next_status = 0.0
            while time.monotonic() < deadline:
                while not reports.empty():
                    print(reports.get_nowait())
                with phase_lock:
                    current_phase = phase
                counts = evidence.setdefault(current_phase, Counter())
                frame = None if args.no_video else client.video.read(timeout=0.01)
                message = client.mavlink.receive_message(timeout=0.01)
                if frame is not None:
                    counts["video_frames"] += 1
                    if first_frame:
                        print(
                            f"first video frame; monotonic={time.monotonic()}; "
                            f"monitor_elapsed={time.monotonic() - monitor_started}; "
                            f"decode_age={time.monotonic() - frame.timestamp}"
                        )
                        first_frame = False
                if message is not None:
                    counts[message.msg_name] += 1
                    if message.msg_name == "HEARTBEAT" and counts["HEARTBEAT"] == 1:
                        print(f"heartbeat envelope: {message}")
                if time.monotonic() >= next_status:
                    print(f"phase={current_phase}; monotonic={time.monotonic()}")
                    print(f"status={client.status}")
                    print(f"telemetry={client.telemetry}")
                    print(f"video health={client.video.health}")
                    if frame is not None:
                        print(
                            f"video_sequence={frame.sequence}; BGR_shape={frame.image.shape}; "
                            f"decode_age={time.monotonic() - frame.timestamp}"
                        )
                    next_status = time.monotonic() + 1.0
                if failures or client.status.state == "FAILED":
                    raise RuntimeError("operation/session failed; no continuation")
            if worker is not None and worker.is_alive():
                raise RuntimeError("duration expired before operations completed")
            if args.acceptance:
                total = sum(evidence.values(), Counter())
                if not total["HEARTBEAT"] or not total["video_frames"]:
                    raise RuntimeError("missing heartbeat/video acceptance evidence")
                if args.initialize and not total["ATTITUDE"]:
                    raise RuntimeError("missing rich telemetry acceptance evidence")
                for name in ("LED on", "LED off") if args.led else ():
                    counts = evidence.get(name, Counter())
                    if not all(
                        counts[key] for key in ("video_frames", "HEARTBEAT", "ATTITUDE")
                    ):
                        raise RuntimeError(
                            f"missing concurrent reception during {name}"
                        )
            if context_exception:
                raise _ContextExitCheckError(
                    "planned application exception; observation only"
                )
    except _ContextExitCheckError:
        print(f"Context exception cleanup: {client.close_report}")
        if client.close_report is None or not client.close_report.complete:
            failures.append(RuntimeError("context cleanup incomplete"))
    except KeyboardInterrupt:
        failures.append(KeyboardInterrupt())
        print("Interrupted; cancelling locally (no automatic LED-off/release)")
    except Exception as exc:
        failures.append(exc)
        print(f"Session error: {exc}")
    finally:
        try:
            client.close()
        except Exception as exc:
            failures.append(exc)
            print(f"Cleanup error: {exc}")
        if worker is not None:
            worker.join(3.0)
            if worker.is_alive():
                failures.append(RuntimeError("application worker did not terminate"))
        while not reports.empty():
            print(reports.get_nowait())
        print(f"Cleanup: {client.close_report}")
        print(f"Receive evidence by phase (not lossless capture): {evidence}")
        if client.close_report is None or not client.close_report.complete:
            failures.append(RuntimeError("cleanup incomplete"))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
