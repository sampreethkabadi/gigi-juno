"""Lifelike eyes while Juno waits: random blinks and short glances around.

Pure timing logic, no drawing: `IdleEyes.frame(now)` says which eye sprite to
show right now, as (expression, index) where index counts into that
expression's frames (the adapter maps it to the real sprite). Events start at their
planned times, so a slow screen just skips frames instead of changing the rhythm.

What it does, like a person sitting and waiting:
  * blinks every 2.5-5.5 s, sometimes twice in a row
  * every 3.5-8 s glances left, right, down or up, holds 0.6-1.6 s, comes back
  * often blinks when the eyes come back to the middle
"""

from __future__ import annotations

import random
from typing import Optional, Tuple

BLINK_FRAME_S = 0.045  # 7 blink frames -> about 0.3 s, a natural blink
BLINK_FRAMES = 7
GLIDE_S = 0.12  # time on the halfway look frame when moving the eyes

LOOKS = (("look_left", 0.35), ("look_right", 0.35), ("look_down", 0.2), ("look_up", 0.1))
LOOK_FRAMES = {"look_left": 2, "look_right": 2, "look_down": 1, "look_up": 1}

Frame = Tuple[str, int]


class IdleEyes:
    def __init__(self, now: float, rng: Optional[random.Random] = None,
                 looks: Tuple[str, ...] = ("look_left", "look_right", "look_down", "look_up")):
        self.rng = rng or random.Random()
        self.looks = [(n, w) for n, w in LOOKS if n in looks]
        self.reset(now)

    def reset(self, now: float) -> None:
        """Start fresh with eyes open and centred (call after Juno speaks)."""
        self.blink_at = now + self.rng.uniform(1.5, 3.5)
        self.blink_start = self.blink_end = -1.0
        self.look_at = now + self.rng.uniform(2.0, 5.0)
        self.look: Optional[str] = None
        self.look_start = self.look_end = -1.0

    # -- planning --
    def _start_blink(self, now: float, double_ok: bool = True) -> None:
        self.blink_start = now
        self.blink_end = now + BLINK_FRAMES * BLINK_FRAME_S
        gap = self.rng.uniform(0.15, 0.3) if double_ok and self.rng.random() < 0.2 else None
        self.blink_at = (self.blink_end + gap) if gap else (self.blink_end + self.rng.uniform(2.5, 5.5))

    def _start_look(self, now: float) -> None:
        if not self.looks:
            self.look_at = now + 10.0
            return
        r, acc = self.rng.random() * sum(w for _, w in self.looks), 0.0
        for name, w in self.looks:
            acc += w
            if r <= acc:
                break
        self.look = name
        self.look_start = now
        self.look_end = now + self.rng.uniform(0.6, 1.6)

    @staticmethod
    def _due(planned: float, now: float) -> float:
        """Start an event at its planned time (keeps the rhythm on a slow screen),
        unless the screen was busy for a long while (then start now)."""
        return planned if now - planned < 1.0 else now

    def frame(self, now: float) -> Frame:
        # glance bookkeeping
        if self.look is None and now >= self.look_at and now >= self.blink_end:
            self._start_look(self._due(max(self.look_at, self.blink_end), now))
        if self.look is not None and now >= self.look_end + GLIDE_S:
            back = self._due(self.look_end + GLIDE_S, now)
            self.look = None
            self.look_at = back + self.rng.uniform(3.5, 8.0)
            if self.rng.random() < 0.5:  # people often blink as their eyes come back
                self._start_blink(back, double_ok=False)

        # blinking wins while it lasts (no blinks mid-glance: blink frames look straight ahead)
        if now >= self.blink_at and now >= self.blink_end and self.look is None:
            self._start_blink(self._due(max(self.blink_at, self.blink_end), now))
        if self.blink_end > 0 and self.blink_start <= now < self.blink_end:
            i = min(BLINK_FRAMES - 1, int((now - self.blink_start) / BLINK_FRAME_S))
            return ("blink", i)

        if self.look is not None:
            n = LOOK_FRAMES[self.look]
            gliding = now < self.look_start + GLIDE_S or now >= self.look_end
            return (self.look, 0 if (gliding and n > 1) else n - 1)
        return ("idle", 0)
