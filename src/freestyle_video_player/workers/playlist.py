"""Read camera recording dates without decoding video or blocking the GUI."""

from freestyle_video_player.application.i18n import tr

from datetime import datetime, timezone
from pathlib import Path
import re


def natural_name(value):
    return tuple((1, int(part)) if part.isdigit() else (0, part.casefold()) for part in re.split(r"(\d+)", value))


def recording_order(item):
    timestamp = item["recorded_at"]
    if timestamp is None:
        timestamp = item["identity"]["mtime_ns"] / 1e9
    return timestamp, natural_name(Path(item["path"]).name), item["path"]


def recording(path):
    import av

    path = Path(path).absolute()
    if "://" in str(path):
        raise ValueError(tr("Выберите локальные файлы"))
    timestamp, basis = path.stat().st_mtime, "file_mtime"
    try:
        with av.open(str(path)) as container:
            if not container.streams.video:
                raise ValueError(tr("В файле нет видео"))
            stream = container.streams.video[0]
            value = stream.metadata.get("creation_time") or container.metadata.get("creation_time")
            if value:
                date = datetime.fromisoformat(value.replace("Z", "+00:00"))
                if date.tzinfo is None:
                    date = date.replace(tzinfo=timezone.utc)
                timestamp, basis = date.timestamp(), "camera_creation_time"
    except (av.FFmpegError, ValueError):
        pass
    return {"path": str(path), "recorded_at": timestamp, "order_basis": basis}


def playlist_main(connection, cancel, initial):
    from freestyle_video_player.application.worker_service import receive, send

    try:
        while not cancel.is_set():
            if not connection.poll(0.1):
                continue
            message = receive(connection)
            if message["op"] == "close":
                return
            token, items, errors = message["token"], [], []
            try:
                unique = dict.fromkeys(str(Path(path).absolute()) for path in message["paths"])
                if len(unique) > 10000:
                    raise ValueError(tr("Выбрано больше 10 000 файлов"))
                for path in unique:
                    if cancel.is_set():
                        return
                    try:
                        items.append(recording(path))
                    except OSError as error:
                        errors.append({"path": path, "message": str(error)})
                items.sort(key=recording_order)
                send(connection, {"kind": "playlist", "token": token, "items": items, "errors": errors})
            except Exception as error:
                send(connection, {"kind": "error", "token": token, "message": str(error)})
    except (OSError, EOFError):
        pass
