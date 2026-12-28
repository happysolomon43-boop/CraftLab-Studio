"""The one physics clock: SI metres, standard gravity, at most 1/240 s per step.

Frame times are exact rationals (``24000/1001`` stays ``24000/1001``), each frame
is split into ``ceil(240 / fps)`` equal steps, and damping is restated per step so
a solver behaves the same however finely it is stepped.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from fractions import Fraction

from studio_core.types import parse_fps

STANDARD_GRAVITY = 9.80665
MAX_STEP = Fraction(1, 240)


@dataclass(frozen=True)
class Clock:
    rate: Fraction
    substeps: int

    @property
    def step(self) -> float:
        return float(1 / (self.rate * self.substeps))

    @property
    def fps(self) -> float:
        return float(self.rate)

    def time(self, frame) -> float:
        """Seconds at ``frame`` (which may be fractional, for sub-frame sampling)."""
        return float(Fraction(frame) / self.rate)


def clock(fps, *, minimum: int = 1) -> Clock:
    """``fps`` is an int, ``Fraction`` or ``"num/den"`` string, 1..240."""
    rate = parse_fps(fps).as_fraction()
    return Clock(rate, max(int(minimum), math.ceil(1 / (rate * MAX_STEP))))


def retention(damping: float, substeps: int, reference: int) -> float:
    """Per-step velocity kept, so that ``reference`` steps lose what they used to."""
    return (1.0 - damping) ** (reference / substeps)


def fps_value(fps):
    """Storage form of a frame rate: an ``int`` when whole, otherwise ``"num/den"``."""
    rate = parse_fps(fps).as_fraction()
    return rate.numerator if rate.denominator == 1 else f"{rate.numerator}/{rate.denominator}"
