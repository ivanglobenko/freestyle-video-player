"""Serializable source-frame identity and immutable half-open clip boundaries."""

from freestyle_video_player.application.i18n import tr

from dataclasses import asdict, dataclass
from fractions import Fraction


def rational(value: Fraction) -> list[int]:
    return [value.numerator, value.denominator]


def observed_range(observed):
    end = Fraction(*observed["out"])
    begin = (Fraction(*observed["in"]) if observed["kind"] == "manual"
             else max(Fraction(0), end - Fraction(*observed["duration"])))
    return begin, end


@dataclass(frozen=True)
class FrameRef:
    source_revision_id: str
    index_key: str
    stream_index: int
    display_ordinal: int
    pts: int
    time_base_num: int
    time_base_den: int
    pts_occurrence: int = 0
    timeline_epoch: int = 0

    def __post_init__(self):
        if self.display_ordinal < 0 or self.pts_occurrence < 0 or self.timeline_epoch < 0:
            raise ValueError("Invalid frame ordinal/occurrence/epoch")
        if self.time_base_num <= 0 or self.time_base_den <= 0:
            raise ValueError("Invalid frame time base")

    @property
    def time(self):
        return Fraction(self.pts * self.time_base_num, self.time_base_den)


def validate_bounds(bounds):
    start = FrameRef(**bounds["start"])
    last = FrameRef(**bounds["last"])
    if (start.source_revision_id, start.index_key, start.stream_index, start.timeline_epoch) != (
            last.source_revision_id, last.index_key, last.stream_index, last.timeline_epoch):
        raise ValueError(tr("Границы должны принадлежать одной версии и эпохе видео"))
    if last.display_ordinal < start.display_ordinal:
        raise ValueError(tr("Конец фрагмента раньше начала"))
    end = Fraction(*bounds["end_time"])
    if end <= start.time or end <= last.time:
        raise ValueError(tr("Неоднозначная временная граница"))
    if bounds["end_ordinal"] != last.display_ordinal + 1:
        raise ValueError("OUT must be exclusive internally")
    if bounds["precision"] not in ("indexed", "provisional"):
        raise ValueError("Invalid precision")
    return start, last


def frame_dict(frame: FrameRef):
    return asdict(frame)
