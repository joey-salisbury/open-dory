"""Qt keyboard/focus state and displayless SDL gamepad input integration."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Any, Optional

from PySide6.QtCore import Qt

from open_dory.apps.pilot._logic import InputSample

# Movement keys match the legacy reference pilot exactly.
_KEY_BINDINGS = frozenset(
    {
        Qt.Key.Key_W,
        Qt.Key.Key_S,
        Qt.Key.Key_R,
        Qt.Key.Key_F,
        Qt.Key.Key_D,
        Qt.Key.Key_A,
        Qt.Key.Key_E,
        Qt.Key.Key_Q,
        Qt.Key.Key_C,
        Qt.Key.Key_L,
        Qt.Key.Key_M,
        Qt.Key.Key_Return,
        Qt.Key.Key_Enter,
        Qt.Key.Key_Escape,
        Qt.Key.Key_F5,
        Qt.Key.Key_F6,
        Qt.Key.Key_F7,
    }
)


@dataclass(frozen=True)
class GamepadPoll:
    """One monotonic poll from an SDL-mapped controller."""

    attached: bool
    interrupted: bool
    axes: tuple[float, float, float] = (0.0, 0.0, 0.0)
    pitch_up: float = 0.0
    pitch_down: float = 0.0
    start: bool = False
    disarm: bool = False
    pitch_reset: bool = False
    led_toggle: bool = False
    profile_toggle: bool = False


class GamepadBackend:
    """Displayless pygame-ce SDL controller reader (no second OS window).

    Uses SDL's dummy video driver solely to initialize the SDL event queue for
    hotplug/removal events while Qt owns the real desktop window, keyboard, and
    focus lifecycle.
    """

    def __init__(self) -> None:
        self._pg: Any = None
        self._controller_mod: Any = None
        self._initialized = False
        self._device: Any = None
        self.identity: dict[str, Any] = {}
        self.error: str = ""

    @property
    def available(self) -> bool:
        """True if SDL gamepad support initialized cleanly."""
        return self._initialized

    @property
    def open_device(self) -> bool:
        """True when an explicit controller index is currently opened."""
        return self._device is not None

    def initialize(self) -> bool:
        """Initialize SDL joystick/controller subsystems without a window."""
        if self._initialized:
            return True
        try:
            os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
            os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
            os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
            os.environ.setdefault("SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", "1")
            import pygame
            from pygame._sdl2 import controller

            pygame.display.init()
            pygame.joystick.init()
            controller.init()
            self._pg = pygame
            self._controller_mod = controller
            self._initialized = True
            self.error = ""
            return True
        except Exception as exc:
            self.error = f"Gamepad backend unavailable: {exc}"
            self._initialized = False
            return False

    def list_controllers(self) -> list[dict[str, Any]]:
        """Enumerate currently attached SDL-mapped game controllers."""
        if not self.initialize():
            return []
        pg = self._pg
        mod = self._controller_mod
        try:
            pg.event.pump()
        except Exception:
            pass
        found: list[dict[str, Any]] = []
        count = int(mod.get_count())
        for idx in range(count):
            try:
                if not mod.is_controller(idx):
                    continue
                dev = mod.Controller(idx)
                try:
                    joy = dev.as_joystick()
                    found.append(
                        {
                            "index": idx,
                            "name": str(dev.name),
                            "guid": str(joy.get_guid()),
                            "instance_id": int(joy.get_instance_id()),
                        }
                    )
                finally:
                    if self._device is None or idx != self.identity.get("index"):
                        dev.quit()
            except Exception:
                continue
        return found

    def open(self, index: int) -> dict[str, Any]:
        """Open one explicitly selected SDL controller index; never fall back."""
        if index < 0:
            raise ValueError("controller index must be nonnegative")
        if not self.initialize():
            raise RuntimeError(self.error or "SDL gamepad subsystem unavailable")
        self.close_device()
        mod = self._controller_mod
        try:
            self._pg.event.pump()
        except Exception:
            pass
        if index >= int(mod.get_count()) or not mod.is_controller(index):
            raise ValueError(
                f"controller index {index} absent or not SDL-mapped; "
                "connect a gamepad or select Keyboard"
            )
        device = mod.Controller(index)
        joystick = device.as_joystick()
        self._device = device
        self.identity = {
            "source": "gamepad",
            "index": index,
            "name": str(device.name),
            "guid": str(joystick.get_guid()),
            "instance_id": int(joystick.get_instance_id()),
            "mapping": str(device.get_mapping()),
        }
        self.error = ""
        return dict(self.identity)

    def poll(self) -> GamepadPoll:
        """Pump SDL events and sample current controller state."""
        if not self._initialized or self._device is None:
            return GamepadPoll(attached=False, interrupted=True)
        pg = self._pg
        try:
            events = pg.event.get()
            interrupted = any(
                e.type in (pg.CONTROLLERDEVICEREMOVED, pg.CONTROLLERDEVICEREMAPPED)
                for e in events
            )
            attached = bool(self._device.attached())
            if not attached:
                return GamepadPoll(attached=False, interrupted=True)

            def axis(code: int) -> float:
                value = self._device.get_axis(code)
                return float(value / (32768 if value < 0 else 32767))

            axes = (
                -axis(pg.CONTROLLER_AXIS_LEFTY),
                -axis(pg.CONTROLLER_AXIS_RIGHTY),
                axis(pg.CONTROLLER_AXIS_LEFTX),
            )
            return GamepadPoll(
                attached=True,
                interrupted=interrupted,
                axes=axes,
                pitch_up=max(0.0, axis(pg.CONTROLLER_AXIS_TRIGGERRIGHT)),
                pitch_down=max(0.0, axis(pg.CONTROLLER_AXIS_TRIGGERLEFT)),
                start=bool(self._device.get_button(pg.CONTROLLER_BUTTON_START)),
                disarm=bool(self._device.get_button(pg.CONTROLLER_BUTTON_B)),
                pitch_reset=bool(
                    self._device.get_button(pg.CONTROLLER_BUTTON_RIGHTSTICK)
                ),
                led_toggle=bool(self._device.get_button(pg.CONTROLLER_BUTTON_A)),
                profile_toggle=bool(self._device.get_button(pg.CONTROLLER_BUTTON_Y)),
            )
        except Exception as exc:
            self.error = str(exc)
            return GamepadPoll(attached=False, interrupted=True)

    def close_device(self) -> None:
        """Release the currently open controller without shutting down SDL."""
        if self._device is not None:
            try:
                self._device.quit()
            except Exception:
                pass
            self._device = None
            self.identity = {}

    def close(self) -> None:
        """Release controller and SDL subsystems initialized by this backend."""
        self.close_device()
        if self._initialized:
            for subsystem in (
                self._controller_mod,
                self._pg.joystick if self._pg is not None else None,
                self._pg.display if self._pg is not None else None,
            ):
                if subsystem is not None:
                    try:
                        subsystem.quit()
                    except Exception:
                        pass
            try:
                self._pg.quit()
            except Exception:
                pass
            self._initialized = False
            self._pg = None
            self._controller_mod = None


class QtInputState:
    """Authoritative Qt window focus and keyboard state for InputSample building."""

    def __init__(self) -> None:
        self._pressed: set[Qt.Key] = set()
        self._focused: bool = True
        self._minimized: bool = False
        self._pending_interruption: bool = False
        self._quit_requested: bool = False

    def key_press(self, key: int, *, is_auto_repeat: bool = False) -> bool:
        """Record a non-repeat key press; return True if handled as a pilot key."""
        qt_key = Qt.Key(key)
        if qt_key not in _KEY_BINDINGS:
            return False
        if not is_auto_repeat:
            self._pressed.add(qt_key)
        return True

    def key_release(self, key: int, *, is_auto_repeat: bool = False) -> bool:
        """Record a non-repeat key release; return True if handled as a pilot key."""
        qt_key = Qt.Key(key)
        if qt_key not in _KEY_BINDINGS:
            return False
        if not is_auto_repeat:
            self._pressed.discard(qt_key)
        return True

    def set_focused(self, focused: bool) -> None:
        """Update window focus; losing focus clears held keys and interrupts."""
        if not focused and self._focused:
            self._pending_interruption = True
            self._pressed.clear()
        self._focused = focused

    def set_minimized(self, minimized: bool) -> None:
        """Update minimized state; minimizing clears held keys and interrupts."""
        if minimized and not self._minimized:
            self._pending_interruption = True
            self._pressed.clear()
        self._minimized = minimized

    def interrupt(self) -> None:
        """Force a one-shot interruption and clear held keyboard inputs."""
        self._pending_interruption = True
        self._pressed.clear()

    def request_quit(self) -> None:
        """Mark quit requested for the next input sample."""
        self._quit_requested = True

    def reset_keys(self) -> None:
        """Clear all currently held keys without modifying focus."""
        self._pressed.clear()

    def build_sample(
        self,
        *,
        source: str,
        gamepad: Optional[GamepadPoll] = None,
        now: Optional[float] = None,
    ) -> InputSample:
        """Produce one monotonic InputSample matching legacy Pilot semantics."""
        at = time.monotonic() if now is None else now
        keys = self._pressed
        focused = self._focused and not self._minimized
        interrupted = self._pending_interruption
        self._pending_interruption = False

        disarm = Qt.Key.Key_Escape in keys
        retry = Qt.Key.Key_F5 in keys
        cancel = Qt.Key.Key_F6 in keys
        recover = Qt.Key.Key_F7 in keys
        profile_toggle = Qt.Key.Key_M in keys

        axes = (0.0, 0.0, 0.0)
        pitch_up = 0.0
        pitch_down = 0.0
        start = False
        pitch_reset = False
        led_toggle = False
        connected = source == "keyboard"

        if source == "gamepad":
            if gamepad is None:
                connected = False
                interrupted = True
            else:
                connected = gamepad.attached
                interrupted = interrupted or gamepad.interrupted or not gamepad.attached
                axes = gamepad.axes
                pitch_up = gamepad.pitch_up
                pitch_down = gamepad.pitch_down
                start = gamepad.start
                disarm = disarm or gamepad.disarm
                pitch_reset = gamepad.pitch_reset
                led_toggle = gamepad.led_toggle
                profile_toggle = profile_toggle or gamepad.profile_toggle
        else:
            surge = float(Qt.Key.Key_W in keys) - float(Qt.Key.Key_S in keys)
            heave = float(Qt.Key.Key_R in keys) - float(Qt.Key.Key_F in keys)
            yaw = float(Qt.Key.Key_D in keys) - float(Qt.Key.Key_A in keys)
            axes = (surge, heave, yaw)
            # Opposite keys are invalid, not a misleading neutral enable.
            if (
                (Qt.Key.Key_W in keys and Qt.Key.Key_S in keys)
                or (Qt.Key.Key_R in keys and Qt.Key.Key_F in keys)
                or (Qt.Key.Key_D in keys and Qt.Key.Key_A in keys)
            ):
                interrupted = True
            start = (Qt.Key.Key_Return in keys) or (Qt.Key.Key_Enter in keys)
            pitch_up = float(Qt.Key.Key_E in keys)
            pitch_down = float(Qt.Key.Key_Q in keys)
            pitch_reset = Qt.Key.Key_C in keys
            led_toggle = Qt.Key.Key_L in keys

        return InputSample(
            at=at,
            axes=axes,
            start=start,
            disarm=disarm,
            pitch_up=pitch_up,
            pitch_down=pitch_down,
            pitch_reset=pitch_reset,
            led_toggle=led_toggle,
            focused=focused,
            connected=connected,
            interrupted=interrupted,
            quit=self._quit_requested,
            retry_connection=retry,
            cancel_connection=cancel,
            recover_disarm=recover,
            profile_toggle=profile_toggle,
        )
