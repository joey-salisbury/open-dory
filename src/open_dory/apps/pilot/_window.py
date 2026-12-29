"""Optional pygame-ce input/display boundary; never imports the SDK."""

from __future__ import annotations

import os
import textwrap
import time
from typing import Any

from open_dory.apps.pilot._logic import InputSample


class PilotWindow:
    """One Windows-capable window and one explicitly selected input device."""

    def __init__(self, source: str, index: int) -> None:
        os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
        import pygame
        from pygame._sdl2 import controller

        self.pg = pygame
        self.controllers = controller
        self.source = source
        self.device: Any = None
        self.identity: dict[str, Any] = dict(source=source)
        pygame.display.init()
        pygame.font.init()
        pygame.joystick.init()
        controller.init()
        self.screen = pygame.display.set_mode((1100, 1040))
        pygame.display.set_caption("OpenDory — MEMORY unless explicitly authorized UDP")
        self.font = pygame.font.Font(None, 24)
        self.heading = pygame.font.Font(None, 30)
        self.clock = pygame.time.Clock()
        self.image: Any = None
        self.scaled_image: Any = None
        self.text_cache: dict[str, Any] = {}
        if source == "gamepad":
            if (
                index < 0
                or index >= controller.get_count()
                or not controller.is_controller(index)
            ):
                self.close()
                raise ValueError(
                    "selected gamepad absent or not SDL-mapped; use --input keyboard explicitly"
                )
            self.device = controller.Controller(index)
            joystick = self.device.as_joystick()
            self.identity.update(
                name=self.device.name,
                guid=joystick.get_guid(),
                instance_id=joystick.get_instance_id(),
                mapping=self.device.get_mapping(),
            )

    def poll(self) -> InputSample:
        """Pump events, check attachment/focus and poll current values, not old axes."""
        pg = self.pg
        events = pg.event.get()
        interrupted = any(
            e.type
            in (
                pg.WINDOWFOCUSLOST,
                pg.WINDOWMINIMIZED,
                pg.CONTROLLERDEVICEREMOVED,
                pg.CONTROLLERDEVICEREMAPPED,
            )
            for e in events
        )
        quit_requested = any(e.type == pg.QUIT for e in events)
        focused = bool(pg.key.get_focused() and pg.display.get_active())
        keys = pg.key.get_pressed()
        attached = self.source == "keyboard"
        axes = (0.0, 0.0, 0.0)
        start = reset = led = False
        pitch_up = pitch_down = 0.0
        disarm = bool(keys[pg.K_ESCAPE])
        clicks = [
            e.pos for e in events if e.type == pg.MOUSEBUTTONDOWN and e.button == 1
        ]
        retry = bool(keys[pg.K_F5]) or any(
            pg.Rect(8, 8, 205, 36).collidepoint(pos) for pos in clicks
        )
        cancel = bool(keys[pg.K_F6]) or any(
            pg.Rect(223, 8, 205, 36).collidepoint(pos) for pos in clicks
        )
        recover = bool(keys[pg.K_F7]) or any(
            pg.Rect(438, 8, 310, 36).collidepoint(pos) for pos in clicks
        )

        profile_toggle = bool(keys[pg.K_m])
        try:
            if self.source == "gamepad":
                attached = bool(self.device.attached())
            if self.source == "gamepad" and attached:

                def axis(code: int) -> float:
                    value = self.device.get_axis(code)
                    return float(value / (32768 if value < 0 else 32767))

                axes = (
                    -axis(pg.CONTROLLER_AXIS_LEFTY),
                    -axis(pg.CONTROLLER_AXIS_RIGHTY),
                    axis(pg.CONTROLLER_AXIS_LEFTX),
                )
                start = bool(self.device.get_button(pg.CONTROLLER_BUTTON_START))
                disarm |= bool(self.device.get_button(pg.CONTROLLER_BUTTON_B))
                reset = bool(self.device.get_button(pg.CONTROLLER_BUTTON_RIGHTSTICK))
                led = bool(self.device.get_button(pg.CONTROLLER_BUTTON_A))
                profile_toggle |= bool(self.device.get_button(pg.CONTROLLER_BUTTON_Y))
                pitch_up = max(0.0, axis(pg.CONTROLLER_AXIS_TRIGGERRIGHT))
                pitch_down = max(0.0, axis(pg.CONTROLLER_AXIS_TRIGGERLEFT))
            elif self.source == "keyboard":
                axes = (
                    float(keys[pg.K_w] - keys[pg.K_s]),
                    float(keys[pg.K_r] - keys[pg.K_f]),
                    float(keys[pg.K_d] - keys[pg.K_a]),
                )
                # Opposite keys are invalid, not a misleading neutral enable.
                interrupted |= any(
                    keys[a] and keys[b]
                    for a, b in ((pg.K_w, pg.K_s), (pg.K_r, pg.K_f), (pg.K_a, pg.K_d))
                )
                start = bool(keys[pg.K_RETURN])
                pitch_up = float(keys[pg.K_e])
                pitch_down = float(keys[pg.K_q])
                reset = bool(keys[pg.K_c])
                led = bool(keys[pg.K_l])
        except pg.error:
            attached = False
            interrupted = True
        if self.source == "gamepad" and not attached:
            # No automatic rebinding of the old index to a different device.
            interrupted = True
        return InputSample(
            at=time.monotonic(),
            axes=axes,
            start=start,
            disarm=disarm,
            pitch_up=pitch_up,
            pitch_down=pitch_down,
            pitch_reset=reset,
            led_toggle=led,
            focused=focused,
            connected=attached,
            interrupted=interrupted,
            quit=quit_requested,
            retry_connection=retry,
            cancel_connection=cancel,
            recover_disarm=recover,
            profile_toggle=profile_toggle,
        )

    def draw(self, frame: Any, lines: list[str]) -> None:
        """Display preconverted RGB bytes and cached status surfaces on SDL thread."""
        pg = self.pg
        lines = [part for line in lines for part in textwrap.wrap(line, width=105)]
        self.screen.fill((15, 18, 22))
        for rect, label in (
            ((8, 8, 205, 36), "Retry Connection (F5)"),
            ((223, 8, 205, 36), "Cancel / Disconnect (F6)"),
            ((438, 8, 310, 36), "Recovery: connect + disarm (F7)"),
        ):
            pg.draw.rect(self.screen, (45, 60, 75), rect)
            self.screen.blit(
                self.font.render(label, True, (255, 255, 255)), (rect[0] + 5, 16)
            )
        if frame is not None:
            self.image = pg.image.frombuffer(frame[0], frame[1], "RGB").copy()
            self.scaled_image = pg.transform.scale(self.image, (864, 480))
        if self.scaled_image is not None:
            self.screen.blit(self.scaled_image, (0, 50))
            if any("VIDEO STALE" in text for text in lines):
                pg.draw.rect(self.screen, (100, 25, 25), (0, 50, 864, 35))
                self.screen.blit(
                    self.heading.render(
                        "STALE VIDEO — NOT LIVE", True, (255, 255, 255)
                    ),
                    (12, 55),
                )
        # Font rasterization is cached, and old telemetry strings are evicted.
        # SDL drawing still belongs on the main thread; no thread pumps stale input.
        self.text_cache = {
            text: self.text_cache[text] for text in lines if text in self.text_cache
        }
        for i, text in enumerate(lines):
            prominent = text.startswith(("NEXT:", "CONNECTION:", "MODE:"))
            if text not in self.text_cache:
                self.text_cache[text] = (
                    self.heading if prominent else self.font
                ).render(text, True, (255, 220, 90) if prominent else (235, 235, 235))
            self.screen.blit(
                self.text_cache[text],
                (8, 535 + i * 28),
            )
        pg.display.flip()

    def pace(self) -> None:
        """Target 60 Hz polling, independent of the 20 Hz drawing schedule."""
        self.clock.tick(60)

    def close(self) -> None:
        """Release local input/window resources only."""
        self.pg.quit()
