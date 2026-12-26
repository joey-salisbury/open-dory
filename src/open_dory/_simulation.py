"""Lightweight synthetic application-development backend, not a physics model."""

import math
import threading
import time
from collections import deque
from typing import Any, Optional


class SyntheticVideo:
    """Thread-safe, demand-generated BGR frames at up to 10 Hz; no sockets."""

    def __init__(self) -> None:
        self._condition = threading.Condition()
        self._running = False
        self._closed = False
        self._sequence = 0
        self._last = 0.0

    @property
    def running(self) -> bool:
        """Whether frame production is enabled."""
        with self._condition:
            return self._running

    @property
    def health(self) -> Any:
        """Return the same health shape as the physical video stream."""
        from open_dory.video.frame import VideoHealth

        with self._condition:
            return VideoHealth(
                frames_decoded=self._sequence,
                last_frame_time=self._last or None,
                is_receiving=self._running,
            )

    def start(self) -> None:
        """Enable frames; closed instances cannot restart."""
        with self._condition:
            if self._closed:
                raise RuntimeError("video is closed")
            self._running = True
            self._condition.notify_all()

    def stop(self) -> None:
        """Disable frames and wake waiting readers."""
        with self._condition:
            self._running = False
            self._condition.notify_all()

    def close(self) -> None:
        """Permanently disable this stream."""
        with self._condition:
            self._closed = True
            self._running = False
            self._condition.notify_all()

    def read(self, timeout: float = 1.0) -> Optional[Any]:
        """Return a moving synthetic color pattern, or None at the deadline."""
        import numpy as np

        from open_dory.video.frame import VideoFrame

        if not math.isfinite(timeout) or timeout < 0:
            raise ValueError("timeout must be finite and nonnegative")
        deadline = time.monotonic() + timeout
        with self._condition:
            if self._closed:
                raise RuntimeError("video is closed")
            while self._running:
                now = time.monotonic()
                if now - self._last >= 0.1:
                    self._last = now
                    self._sequence += 1
                    image = np.zeros((120, 160, 3), dtype=np.uint8)
                    image[:, :, 0] = np.arange(160, dtype=np.uint8)
                    image[:, :, 1] = (self._sequence * 7) % 256
                    image[40:80, (self._sequence * 3) % 120 :][:, :30, 2] = 255
                    return VideoFrame(image, now, self._sequence, 160, 120)
                remaining = deadline - now
                if remaining <= 0:
                    return None
                self._condition.wait(min(remaining, 0.1))
            return None


class SimulatedPeer:
    """Encode representative synthetic observations for the real SDK parser."""

    def __init__(self) -> None:
        from pymavlink.dialects.v20 import ardupilotmega

        self.mav = ardupilotmega.MAVLink(None, srcSystem=1, srcComponent=1)
        self.rich = False
        self.led_enabled = False
        self._next = 0.0
        self._sample = 0
        self.motor_armed = False
        self.motor_ack = True
        self.motor_state_change = True
        self.motor_result = 0
        self.motor_ack_delay = 0.02
        self.motor_state_delay = 0.05
        self.motor_events: list[tuple[float, str, Any]] = []
        self.motor_frames: Any = deque(maxlen=512)
        self.rc_channels = (1500, 1500, 1500, 1500, 1500, 1, 0, 1500)

    def consume_motor(self, frame: bytes, now: float) -> None:
        """Decode actual synthetic outbound frames; no physical dynamics model."""
        from open_dory.mavlink.parser import MavlinkParser

        messages, errors = MavlinkParser(allow_v2=True).decode_datagram(
            frame, ("192.168.1.1", 14550)
        )
        if errors or len(messages) != 1:
            raise ValueError("invalid simulated motor frame")
        self.motor_frames.append(bytes(frame))
        message = messages[0]
        if message.msg_name == "RC_CHANNELS_OVERRIDE":
            self.rc_channels = tuple(
                message.fields[f"chan{i}_raw"] for i in range(1, 9)
            )
            self.led_enabled = self.rc_channels[5] == 41
        if message.msg_name == "COMMAND_LONG":
            if message.fields["command"] != 400:
                raise ValueError("unsupported simulated motor command")
            if self.motor_ack:
                self.motor_events.append(
                    (now + self.motor_ack_delay, "ack", self.motor_result)
                )
            if self.motor_state_change and self.motor_result == 0:
                self.motor_events.append(
                    (
                        now + self.motor_state_delay,
                        "state",
                        bool(message.fields["param1"]),
                    )
                )

    def pack(self, message: Any) -> bytes:
        """Encode a synthetic message and advance the peer sequence."""
        result = bytes(message.pack(self.mav))
        self.mav.seq = (self.mav.seq + 1) % 256
        return result

    def version(self) -> bytes:
        """Return an explicitly synthetic version report."""
        return self.pack(
            self.mav.autopilot_version_encode(
                0,
                0,
                0,
                0,
                0,
                [0] * 8,
                [0] * 8,
                [0] * 8,
                0,
                0,
                0,
            )
        )

    def respond(self, kind: str) -> list[bytes]:
        """Simulate supported request outcomes; never claim hardware evidence."""
        if kind == "version":
            return [self.pack(self.mav.command_ack_encode(520, 0)), self.version()]
        if kind == "parameters":
            return [
                self.pack(
                    self.mav.param_value_encode(
                        name,
                        value,
                        9,
                        3,
                        index,
                    )
                )
                for index, (name, value) in enumerate(
                    (
                        (b"SIMULATION", 1.0),
                        (b"DEMO_GAIN", 0.5),
                        (b"DEMO_GAIN", 0.75),
                    )
                )
            ]
        if kind == "streams":
            self.rich = True
        if kind in ("led_on", "led_off"):
            self.led_enabled = kind == "led_on"
        return []

    def poll(self, now: float) -> list[bytes]:
        """Generate 5 Hz synthetic observations, independent of application reads."""
        responses = []
        pending = []
        for at, kind, value in self.motor_events:
            if at > now:
                pending.append((at, kind, value))
            elif kind == "ack":
                responses.append(self.pack(self.mav.command_ack_encode(400, value)))
            else:
                self.motor_armed = value
                responses.append(
                    self.pack(
                        self.mav.heartbeat_encode(12, 3, 128 if value else 0, 2, 4, 3)
                    )
                )
        self.motor_events = pending
        if now < self._next:
            return responses
        self._next = now + 0.2
        self._sample += 1
        x = math.sin(self._sample / 10)
        messages = [
            self.mav.heartbeat_encode(12, 3, 128 if self.motor_armed else 0, 2, 4, 3)
        ]
        if self.rich:
            messages.extend(
                [
                    self.mav.attitude_encode(0, x / 10, 0, 0, x, 0, 0),
                    self.mav.raw_imu_encode(0, 1, 2, 980, 3, 4, 5, 0, 0, 0),
                    self.mav.scaled_pressure_encode(0, 1022 + x, 0, 2450),
                    self.mav.vfr_hud_encode(0, 0, 0, 0, x, 0),
                    self.mav.sys_status_encode(
                        0, 0, 0, 0, 12000, -1, -1, 0, 0, 0, 0, 0, 0
                    ),
                    self.mav.battery_status_encode(
                        0, 0, 0, 32767, [12000] + [65535] * 9, -1, -1, -1, 80
                    ),
                    self.mav.statustext_encode(
                        6, b"SYNTHETIC: not device measurements"
                    ),
                    self.mav.mag_cal_progress_encode(0, 0, 0, 0, 0, [0] * 10, 0, 0, 0),
                ]
            )
        return responses + [self.pack(message) for message in messages]
