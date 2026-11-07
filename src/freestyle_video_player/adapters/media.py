"""PyAV media operations called only in a dedicated worker process."""

from freestyle_video_player.application.i18n import tr

from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import time
from uuid import uuid4

import av

from freestyle_video_player.adapters.files import assert_identity, signature, SourceChanged
from freestyle_video_player.adapters.frame_index import BinaryIndex, CORRUPT, KEYFRAME, POLICY, RECORD
from freestyle_video_player.domain.clips import rational


class Cancelled(RuntimeError):
    pass


def _check(cancel):
    if cancel():
        raise Cancelled(tr("Задание отменено"))


def _publish_json(path, value):
    staging = path.with_name(path.name + "." + uuid4().hex + ".tmp")
    try:
        with staging.open("x", encoding="utf-8") as target:
            json.dump(value, target, ensure_ascii=False)
            target.flush()
            os.fsync(target.fileno())
        os.replace(staging, path)
    finally:
        staging.unlink(missing_ok=True)


def _hash_source(path, expected, metadata, cancel):
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(8 * 1024 * 1024), b""):
            _check(cancel)
            digest.update(chunk)
            yield {"kind": "progress", "metadata": dict(metadata), "stage": "hash"}
    assert_identity(path, expected)
    return digest.hexdigest()


def index_source(path, expected, cache_dir, cancel=lambda: False, expected_sha=None, source_revision_id=None,
                 prepare_index=True):
    """Yield immutable prefix descriptions; the GUI never reads a whole frame list."""
    assert_identity(path, expected)
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    with av.open(str(path)) as container:
        if not container.streams.video:
            raise ValueError(tr("В файле нет видеопотока"))
        stream = container.streams.video[0]
        stream.codec_context.thread_count = 2
        base = stream.time_base
        key = hashlib.sha256(json.dumps({"identity": signature(expected), "source_revision_id": source_revision_id,
                                        "stream": stream.index,
                                        "policy": POLICY, "av": av.__version__, "libs": av.library_versions},
                                       sort_keys=True).encode()).hexdigest()
        metadata_path = cache_dir / (key + ".json")
        metadata = {"index_key": key, "policy": POLICY, "identity": expected, "stream_index": stream.index,
                    "time_base": rational(base), "video_start_pts": stream.start_time,
                    "container_start": rational(Fraction(container.start_time or 0, av.time_base)),
                    "width": stream.codec_context.width, "height": stream.codec_context.height,
                    "sar": rational(stream.sample_aspect_ratio or Fraction(1)),
                    "codec": stream.codec_context.name,
                    "pixel_format": stream.codec_context.format.name if stream.codec_context.format else None,
                    "decoder": {"pyav": av.__version__, "libraries": av.library_versions},
                    "metadata_path": str(metadata_path), "frame_count": 0, "complete": False,
                    "end_pts": None, "sha256": None, "prepare_index": prepare_index}
        cached = None
        if metadata_path.exists():
            try:
                value = json.loads(metadata_path.read_text(encoding="utf-8"))
                if value.get("complete") and value.get("sha256") and value.get("index_key") == key:
                    candidate = Path(value["index_path"])
                    if candidate.parent == cache_dir and candidate.is_file() and candidate.stat().st_size == value["frame_count"] * RECORD.size:
                        cached = value
            except (OSError, ValueError, KeyError):
                pass
        yield {"kind": "metadata", "metadata": dict(metadata)}
        # A cached index is used only after the complete content hash agrees.
        if cached:
            actual_sha = yield from _hash_source(path, expected, metadata, cancel)
            if expected_sha and actual_sha != expected_sha:
                raise SourceChanged(tr("Содержимое исходника изменилось при совпавшем быстром отпечатке"))
            if actual_sha == cached["sha256"]:
                yield {"kind": "ready", "metadata": cached, "cache_hit": True}
                return
            # A deliberately replaced file can retain size/mtime/quick samples.
            key = hashlib.sha256((key + actual_sha).encode()).hexdigest()
            metadata_path = cache_dir / (key + ".json")
            metadata.update(index_key=key, metadata_path=str(metadata_path), sha256=actual_sha)
        if not prepare_index:
            # Normal viewing needs timestamps and short seeks, not a full decode.
            # Content verification remains separate and yields between read chunks.
            if metadata["sha256"] is None:
                metadata["sha256"] = yield from _hash_source(path, expected, metadata, cancel)
            if expected_sha and metadata["sha256"] != expected_sha:
                raise SourceChanged(tr("Содержимое исходника изменилось. Старая разметка сохранена отдельно."))
            yield {"kind": "ready", "metadata": dict(metadata), "cache_hit": False}
            return
        if expected_sha and not cached:
            actual_sha = yield from _hash_source(path, expected, metadata, cancel)
            if actual_sha != expected_sha:
                raise SourceChanged(tr("Содержимое исходника изменилось. Старая разметка сохранена отдельно."))
            metadata["sha256"] = actual_sha
        index_path = cache_dir / (key + "-" + uuid4().hex + ".bin")
        metadata["index_path"] = str(index_path)
        count, previous, last_duration, occurrence = 0, None, 0, 0
        last_report = time.monotonic()
        with index_path.open("xb") as index:
            for frame in container.decode(stream):
                if count % 16 == 0:
                    _check(cancel)
                if frame.pts is None:
                    raise ValueError(tr("Кадр без PTS: просмотр доступен, точные границы требуют проверки"))
                ticks = Fraction(frame.pts) * frame.time_base / base
                if ticks.denominator != 1:
                    raise ValueError(tr("Изменилась временная база; требуется отдельная нормализация"))
                pts = ticks.numerator
                if previous is not None and pts < previous:
                    raise ValueError(tr("Разрыв PTS требует отдельной эпохи; отметки сохранены для уточнения"))
                occurrence = occurrence + 1 if previous == pts else 0
                duration = Fraction(frame.duration or 0) * frame.time_base / base
                last_duration = int(duration) if duration.denominator == 1 else 0
                flags = (KEYFRAME if frame.key_frame else 0) | (CORRUPT if frame.is_corrupt else 0)
                index.write(RECORD.pack(pts, last_duration, flags, occurrence))
                previous = pts
                count += 1
                if count == 1 or count % 128 == 0 or time.monotonic() - last_report >= 0.5:
                    index.flush()
                    metadata["frame_count"] = count
                    _publish_json(metadata_path, metadata)
                    yield {"kind": "progress", "metadata": dict(metadata), "stage": "index"}
                    last_report = time.monotonic()
            if not count:
                raise ValueError(tr("Не найдено восстановленных видеокадров"))
            index.flush()
            os.fsync(index.fileno())
        assert_identity(path, expected)
        metadata.update(frame_count=count, complete=True, end_pts=previous + last_duration if last_duration > 0 else None)
        _publish_json(metadata_path, metadata)
        yield {"kind": "progress", "metadata": dict(metadata), "stage": "hash"}
        if metadata["sha256"] is None:
            metadata["sha256"] = yield from _hash_source(path, expected, metadata, cancel)
        _publish_json(metadata_path, metadata)
        yield {"kind": "ready", "metadata": metadata, "cache_hit": False}


def _decode_attempt(path, metadata, index, ordinal, anchor, reference, cancel, logs):
    with av.open(str(path)) as container:
        stream = container.streams.video[0]
        stream.codec_context.thread_count = 2
        if stream.index != metadata["stream_index"]:
            raise SourceChanged(tr("Видеопоток исходника изменился"))
        if not reference:
            container.seek(index.record(anchor)[0], stream=stream, backward=True, any_frame=False)
        absolute = 0 if reference else None
        for frame in container.decode(stream):
            _check(cancel)
            # An open GOP can retain matching PTS while its pictures lack references.
            if not reference and (frame.is_corrupt or logs):
                return None
            logs.clear()
            if frame.pts is None:
                return None
            ticks = Fraction(frame.pts) * frame.time_base / index.base
            if absolute is None:
                absolute = index._bisect(ticks, False)
                if absolute >= index.count or index.record(absolute)[0] != ticks or index.record(absolute)[3]:
                    return None
                if absolute + 1 < index.count and index.record(absolute + 1)[0] == ticks:
                    return None
            if absolute > ordinal or absolute >= index.count or index.record(absolute)[0] != ticks:
                return None
            if absolute == ordinal:
                return frame
            absolute += 1
    return None


def _decode_ordinal(path, metadata, ordinal, cancel):
    """Verify seek output against indexed PTS; ambiguous seeks fall back to source decode."""
    with BinaryIndex(metadata) as index:
        target = index.record(ordinal)
        anchor = ordinal
        while anchor > 0 and not index.record(anchor)[2] & KEYFRAME:
            anchor -= 1
        # Duplicate PTS cannot establish an absolute ordinal after seek.
        duplicate = target[3] or (ordinal + 1 < index.count and index.record(ordinal + 1)[0] == target[0])
        for reference in ((True,) if duplicate or anchor == 0 else (False, True)):
            previous_level = av.logging.get_level()
            av.logging.set_level(av.logging.ERROR)
            try:
                with av.logging.Capture(local=False) as logs:
                    result = _decode_attempt(path, metadata, index, ordinal, anchor, reference, cancel, logs)
                if result is not None:
                    return result
            except av.FFmpegError:
                if reference:
                    raise
            finally:
                av.logging.set_level(previous_level)
    raise ValueError(tr("Не удалось подтвердить кадр по индексу. Откройте исходник заново"))


def preview(path, metadata, ordinal, cache_dir, cancel=lambda: False):
    assert_identity(path, metadata["identity"])
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    output = cache_dir / f"{metadata['index_key']}-{ordinal}.png"
    if not output.exists():
        frame = _decode_ordinal(path, metadata, ordinal, cancel)
        _save_preview(path, metadata, frame, output, cancel)
    return str(output)


def _save_preview(path, metadata, frame, output, cancel):
    _check(cancel)
    sar = Fraction(*metadata["sar"])
    width = max(1, round(frame.width * sar))
    height = frame.height
    scale = min(1, 960 / width, 540 / height)
    width, height = max(1, round(width * scale)), max(1, round(height * scale))
    image = frame.reformat(width=width, height=height, format="rgb24").to_image()
    if frame.rotation:
        image = image.rotate(frame.rotation, expand=True)
    staging = output.with_name(output.name + "." + uuid4().hex + ".tmp")
    try:
        image.save(staging, format="PNG")
        assert_identity(path, metadata["identity"])
        os.replace(staging, output)
    finally:
        staging.unlink(missing_ok=True)
    # Only disposable previews are evicted; durable thumbnails live elsewhere.
    files = sorted(output.parent.glob("*.png"), key=lambda item: item.stat().st_mtime_ns)
    for old in files[:-64]:
        if old != output:
            old.unlink(missing_ok=True)


def time_preview(path, metadata, at, cache_dir, cancel=lambda: False):
    """An illustrative thumbnail near a timestamp, independent of frame ordinals.

    Seek within the container index and decode only a bounded local GOP. Failure
    never falls back to decoding the whole training video from its beginning.
    This image does not establish a FrameRef or change saved clip boundaries.
    """
    assert_identity(path, metadata["identity"])
    _check(cancel)
    target = Fraction(*at)
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    output = cache_dir / f"{metadata['index_key']}-time-v1-{target.numerator}-{target.denominator}.png"
    if output.exists():
        return str(output)
    started = time.monotonic()
    decoded = 0
    for lead_in in (0, 2):
        _check(cancel)
        with av.open(str(path)) as container:
            stream = container.streams.video[0]
            stream.codec_context.thread_count = 2
            if stream.index != metadata["stream_index"]:
                raise SourceChanged(tr("Видеопоток исходника изменился"))
            beginning = (stream.start_time * stream.time_base if stream.start_time is not None
                         else Fraction(*metadata["container_start"]))
            seek_at = target - lead_in
            if seek_at > beginning:
                container.seek(int(seek_at / stream.time_base), stream=stream, backward=True, any_frame=False)
            previous_level = av.logging.get_level()
            av.logging.set_level(av.logging.ERROR)
            try:
                with av.logging.Capture(local=False) as logs:
                    tainted = False
                    nearby = None
                    for count, frame in enumerate(container.decode(stream), 1):
                        _check(cancel)
                        decoded += 1
                        if decoded > 2000 or time.monotonic() - started > 15:
                            raise ValueError(tr("Превышено время получения миниатюры; время клипа сохранено"))
                        damaged = bool(frame.is_corrupt or logs)
                        logs.clear()
                        at_frame = frame.pts * frame.time_base if frame.pts is not None else None
                        if not lead_in and (damaged or (count == 1 and at_frame is not None and at_frame > target)):
                            # Open GOP / TS seeking can omit references or land too late.
                            # Retry with a short pre-roll, never the whole source.
                            break
                        if damaged:
                            tainted = True
                        elif frame.key_frame:
                            tainted = False
                        if not damaged and not tainted and at_frame is not None and 0 < target - at_frame <= 1:
                            nearby = frame
                        if at_frame is not None and at_frame >= target:
                            if damaged or tainted:
                                break
                            _save_preview(path, metadata, frame, output, cancel)
                            return str(output)
                    if lead_in and nearby is not None:
                        # A damaged final packet can prevent the requested image.
                        # A nearby clean thumbnail still illustrates the clip;
                        # it never changes the saved time or claims frame precision.
                        _save_preview(path, metadata, nearby, output, cancel)
                        return str(output)
            finally:
                av.logging.set_level(previous_level)
    raise ValueError(tr("Не удалось получить миниатюру быстрым переходом. Клип и его время сохранены."))
