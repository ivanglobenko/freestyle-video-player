"""Metadata probing for camera sessions, outside the GUI and SQL owner."""

from fractions import Fraction
from pathlib import Path

from freestyle_video_player.adapters.files import identify, assert_identity
from freestyle_video_player.application.i18n import tr
from freestyle_video_player.domain.clips import rational
from freestyle_video_player.workers.playlist import recording, natural_name


def probe_recording(path):
    import av
    identity = identify(path)
    dated = recording(path)
    with av.open(str(path)) as container:
        if not container.streams.video:
            raise ValueError(tr("В файле нет видео"))
        stream = container.streams.video[0]
        origin = Fraction(container.start_time or 0, av.time_base)
        if stream.duration is not None:
            start = stream.start_time * stream.time_base if stream.start_time is not None else origin
            duration = start + stream.duration * stream.time_base - origin
        elif "mpegts" in container.format.name.split(",") and container.duration is not None:
            # TS can expose elapsed duration only at container level and zero
            # decoded-frame durations. Its large PTS origin is not footage.
            # Do not decode thousands of frames to rediscover this header.
            duration = Fraction(container.duration, av.time_base)
        else:
            # Matroska's reported duration can include a nonzero PTS origin.
            # Confirm the tail instead of treating that offset as extra footage.
            hint = Fraction(container.duration or 0, av.time_base)
            if hint > 2:
                container.seek(int(max(origin, hint - 2) / stream.time_base), stream=stream, backward=True)
            last = None
            stream.codec_context.thread_count = 2
            for index, frame in enumerate(container.decode(stream)):
                if index >= 5000:
                    raise ValueError(tr("Не удалось быстро подтвердить конец части записи"))
                if frame.pts is not None and frame.duration and not frame.is_corrupt:
                    last = (frame.pts + frame.duration) * frame.time_base
            duration = last - origin if last is not None else None
        if duration is None or duration <= 0:
            raise ValueError(tr("Не удалось определить длительность части записи"))
        result = {"path": identity["path"], "identity": identity, "duration": rational(duration),
                  "origin": rational(origin), "rate": rational(stream.average_rate or Fraction(25)),
                  "recorded_at": dated["recorded_at"] if dated["order_basis"] == "camera_creation_time" else None}
    assert_identity(path, identity)
    return result


def multicam_probe_main(connection, cancel, initial):
    from freestyle_video_player.application.worker_service import receive, send
    try:
        while not cancel.is_set():
            message = receive(connection)
            if message["op"] == "close":
                return
            try:
                if message["op"] == "thumbnail":
                    from contextlib import closing
                    from freestyle_video_player.adapters.media import index_source, time_preview
                    source = message["source"]
                    cache = Path(initial["cache"])
                    with closing(index_source(source["path"], source["identity"], cache / "frame-index",
                                              source_revision_id=source.get("id"), prepare_index=False)) as probe:
                        metadata = next(probe)["metadata"]
                    path = time_preview(source["path"], metadata, message["at"], cache / "previews", cancel.is_set)
                    send(connection, {"kind": "thumbnail", "token": message["token"], "path": path})
                    continue
                paths = list(dict.fromkeys(str(Path(path).absolute()) for path in message["paths"]))
                if not 1 <= len(paths) <= 1000:
                    raise ValueError(tr("Добавьте от 1 до 1000 частей для каждой камеры"))
                items, errors = [], []
                for index, path in enumerate(paths):
                    if cancel.is_set():
                        return
                    send(connection, {"kind": "camera_probe_started", "token": message["token"],
                                      "path": path, "index": index + 1, "count": len(paths)})
                    try:
                        items.append(probe_recording(path))
                    except Exception as error:
                        errors.append({"path": path, "message": str(error)})
                if all(item["recorded_at"] is not None for item in items):
                    items.sort(key=lambda item: (item["recorded_at"], natural_name(Path(item["path"]).name)))
                else:
                    items.sort(key=lambda item: natural_name(Path(item["path"]).name))
                send(connection, {"kind": "camera_files", "token": message["token"], "items": items, "errors": errors})
            except Exception as error:
                send(connection, {"kind": "camera_error", "token": message["token"], "message": str(error)})
    except (OSError, EOFError):
        pass
    finally:
        connection.close()
