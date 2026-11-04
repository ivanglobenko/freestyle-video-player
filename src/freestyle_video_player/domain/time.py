"""Rational time and a single-epoch presentation index for the first spike.

Discontinuities must be separated into epochs before constructing this index.
It deliberately refuses to infer missing timestamps or the final duration.
"""

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from fractions import Fraction
from typing import Literal


@dataclass(frozen=True)
class MediaTime:
    ticks: int
    time_base_num: int
    time_base_den: int

    def __post_init__(self):
        if self.time_base_num <= 0 or self.time_base_den <= 0:
            raise ValueError("Time base must be positive")
        if any(type(value) is not int for value in (self.ticks, self.time_base_num, self.time_base_den)):
            raise TypeError("Media time uses integer ticks and bases")

    @property
    def seconds(self) -> Fraction:
        return Fraction(self.ticks * self.time_base_num, self.time_base_den)

    def rescale(self, base: Fraction, rounding: Literal["floor", "ceil", "exact"] = "exact"):
        if base <= 0:
            raise ValueError("Time base must be positive")
        value = self.seconds / base
        if rounding == "exact":
            if value.denominator != 1:
                raise ValueError("Rescaling would lose time precision")
            ticks = value.numerator
        elif rounding == "floor":
            ticks = value.numerator // value.denominator
        elif rounding == "ceil":
            ticks = -(-value.numerator // value.denominator)
        else:
            raise ValueError("Unknown rounding policy")
        return MediaTime(ticks, base.numerator, base.denominator)


@dataclass(frozen=True)
class IndexedFrame:
    ordinal: int
    time: MediaTime
    pts_occurrence: int = 0


@dataclass(frozen=True)
class FrameRange:
    start_ordinal: int
    end_ordinal: int  # exclusive
    start: Fraction
    end: Fraction


class PresentationIndex:
    """An explicit presentation sequence, never `round(time * average_fps)`."""

    def __init__(self, frames: tuple[IndexedFrame, ...], end: MediaTime | None = None):
        if not frames:
            raise ValueError("An index must contain a recovered frame")
        self.frames = tuple(frames)
        self.times = tuple(frame.time.seconds for frame in frames)
        occurrences = {}
        for ordinal, frame in enumerate(frames):
            if frame.ordinal != ordinal:
                raise ValueError("Display ordinals must be contiguous")
            if ordinal and self.times[ordinal] < self.times[ordinal - 1]:
                raise ValueError("Timestamp discontinuity requires a separate epoch")
            occurrence = occurrences.get(frame.time.seconds, 0)
            if frame.pts_occurrence != occurrence:
                raise ValueError("Repeated PTS needs its presentation occurrence")
            occurrences[frame.time.seconds] = occurrence + 1
        self.end = end.seconds if end is not None else None
        if self.end is not None and self.end <= self.times[-1]:
            raise ValueError("EOF must follow the final frame")

    def at_or_after(self, time: Fraction) -> IndexedFrame | None:
        index = bisect_left(self.times, time)
        return self.frames[index] if index < len(self.frames) else None

    def at_or_before(self, time: Fraction) -> IndexedFrame | None:
        index = bisect_right(self.times, time) - 1
        return self.frames[index] if index >= 0 else None

    def step(self, ordinal: int, delta: int) -> IndexedFrame:
        if not 0 <= ordinal < len(self.frames):
            raise IndexError(ordinal)
        return self.frames[max(0, min(len(self.frames) - 1, ordinal + delta))]

    def inclusive_range(self, first: int, last: int) -> FrameRange:
        if not 0 <= first <= last < len(self.frames):
            raise ValueError("IN must not follow OUT or exceed the index")
        end = self.times[last + 1] if last + 1 < len(self.frames) else self.end
        if end is None:
            raise ValueError("The final frame duration is not known")
        if end <= self.times[first]:
            raise ValueError("This boundary is temporally ambiguous")
        return FrameRange(first, last + 1, self.times[first], end)

    def retrospective(self, last: int, duration: Fraction) -> FrameRange:
        if duration <= 0:
            raise ValueError("Retrospective duration must be positive")
        full = self.inclusive_range(0, last)
        target = max(self.times[0], full.end - duration)
        first = min(last, bisect_left(self.times, target))
        return self.inclusive_range(first, last)
