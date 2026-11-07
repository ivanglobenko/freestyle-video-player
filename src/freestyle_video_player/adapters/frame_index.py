"""Compact append-only presentation index; readers map only immutable prefixes."""

from freestyle_video_player.application.i18n import tr

from fractions import Fraction
import json
import mmap
from pathlib import Path
import struct

from freestyle_video_player.domain.clips import FrameRef, frame_dict, rational, validate_bounds


RECORD = struct.Struct("<qqII")  # PTS, decoded duration, flags, occurrence
KEYFRAME, CORRUPT = 1, 2
POLICY = "pyav-presentation-v1"


class BinaryIndex:
    def __init__(self, metadata):
        self.metadata = metadata
        self.count = metadata["frame_count"]
        if self.count < 1:
            raise ValueError(tr("Кадры ещё не подготовлены"))
        self.base = Fraction(*metadata["time_base"])
        self.file = Path(metadata["index_path"]).open("rb")
        try:
            if self.file.seek(0, 2) < self.count * RECORD.size:
                raise ValueError(tr("Индекс кадров не завершён или повреждён"))
            self.data = mmap.mmap(self.file.fileno(), self.count * RECORD.size, access=mmap.ACCESS_READ)
        except Exception:
            self.file.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.data.close()
        self.file.close()

    def record(self, ordinal):
        if not 0 <= ordinal < self.count:
            raise IndexError(ordinal)
        return RECORD.unpack_from(self.data, ordinal * RECORD.size)

    def _bisect(self, timestamp, right):
        low, high = 0, self.count
        while low < high:
            mid = (low + high) // 2
            value = self.record(mid)[0]
            if value < timestamp or (right and value == timestamp):
                low = mid + 1
            else:
                high = mid
        return low

    def nearest_before(self, time):
        ticks = time / self.base
        # Player time is only an observation; snap sub-tick floating-point noise.
        nearest = round(ticks)
        if abs(ticks - nearest) <= Fraction(1, 2):
            ticks = nearest
        if ticks > self.record(self.count - 1)[0] and not self.metadata.get("complete"):
            raise ValueError(tr("Нужный участок ещё индексируется"))
        return max(0, min(self.count - 1, self._bisect(ticks, True) - 1))

    def ref(self, ordinal, source_id):
        pts, duration, flags, occurrence = self.record(ordinal)
        return FrameRef(source_id, self.metadata["index_key"], self.metadata["stream_index"],
                        ordinal, pts, self.base.numerator, self.base.denominator, occurrence)

    def assert_refs(self, refs):
        for saved in refs:
            current = self.ref(saved["display_ordinal"], saved["source_revision_id"])
            if (current.stream_index != saved["stream_index"] or current.time !=
                    Fraction(saved["pts"] * saved["time_base_num"], saved["time_base_den"]) or
                    current.pts_occurrence != saved["pts_occurrence"]):
                raise ValueError(tr("Новый декодер иначе восстановил кадры; сохранённые границы требуют проверки"))

    def bounds(self, source_id, first, last):
        if not 0 <= first <= last < self.count:
            raise ValueError(tr("Конец фрагмента раньше начала или вне индекса"))
        if last + 1 < self.count:
            end_tick = self.record(last + 1)[0]
            end_is_eof = False
        elif self.metadata.get("complete") and self.metadata.get("end_pts") is not None:
            end_tick = self.metadata["end_pts"]
            end_is_eof = True
        else:
            raise ValueError(tr("Конечная граница ещё уточняется"))
        flags = 0
        for ordinal in range(first, last + 1):
            flags |= self.record(ordinal)[2]
        result = {"start": frame_dict(self.ref(first, source_id)), "last": frame_dict(self.ref(last, source_id)),
                  "end_time": rational(end_tick * self.base), "end_ordinal": last + 1,
                  "end_is_eof": end_is_eof, "precision": "provisional" if flags & CORRUPT else "indexed"}
        validate_bounds(result)
        return result

    def resolve(self, source_id, observed):
        origin_value = observed.get("origin") or self.metadata["container_start"]
        origin = Fraction(*origin_value)
        last = self.nearest_before(origin + Fraction(*observed["out"]))
        if observed["kind"] == "retro":
            end = self.bounds(source_id, last, last)["end_time"]
            target = max(self.record(0)[0] * self.base, Fraction(*end) - Fraction(*observed["duration"]))
            first = min(last, self._bisect(target / self.base, False))
        else:
            first = self.nearest_before(Fraction(*observed["in"]) + Fraction(*(observed.get("in_origin") or origin_value)))
        return self.bounds(source_id, first, last)


def read_metadata(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))
