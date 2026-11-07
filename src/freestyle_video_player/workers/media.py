"""Spawn-safe media worker. Large indices/images are passed by artifact path."""

from freestyle_video_player.application.i18n import set_language, tr

import json


MAX_MESSAGE = 1024 * 1024


def _send(connection, value):
    payload = json.dumps({"protocol_version": 1, **value}, ensure_ascii=False).encode("utf-8")
    if len(payload) > MAX_MESSAGE:
        raise ValueError("Media result exceeds protocol limit")
    connection.send_bytes(payload)


def _receive(connection):
    value = json.loads(connection.recv_bytes(MAX_MESSAGE))
    if value.get("protocol_version") != 1:
        raise ValueError("Media protocol mismatch")
    if value.get("ui_language") in ("ru", "en", "es"):
        set_language(value["ui_language"])
    return value


def media_main(connection, cancel_event):
    from freestyle_video_player.adapters.media import Cancelled, index_source, preview, time_preview
    from freestyle_video_player.adapters.frame_index import BinaryIndex

    active_token, iterator = None, None
    running = True
    suspended = False

    def handle(message):
        nonlocal active_token, iterator, running, suspended
        token, operation = message.get("token"), message.get("op")
        if operation == "stop":
            running = False
            return
        if operation == "suspend":
            suspended = message["value"]
            return
        if operation == "index":
            if iterator is not None:
                iterator.close()
            active_token = token
            cancel_event.clear()
            iterator = index_source(message["path"], message["identity"], message["cache_dir"],
                                    cancel=cancel_event.is_set, expected_sha=message.get("sha256"),
                                    source_revision_id=message.get("source_revision_id"),
                                    prepare_index=message.get("prepare_index", False))
            return
        request_id = message.get("request_id")
        try:
            if token != active_token or cancel_event.is_set():
                raise Cancelled(tr("Устаревший запрос кадра"))
            metadata = message["metadata"]
            if message.get("saved_refs"):
                with BinaryIndex(metadata) as index:
                    index.assert_refs(message["saved_refs"])
            if operation == "time_preview":
                result = {"paths": [time_preview(message["path"], metadata, message["at"],
                                                 message["preview_dir"], cancel_event.is_set)]}
            elif operation == "preview":
                paths = [preview(message["path"], metadata, ordinal, message["preview_dir"], cancel_event.is_set)
                         for ordinal in message["ordinals"]]
                result = {"paths": paths, "ordinals": message["ordinals"]}
            elif operation == "range_preview":
                with BinaryIndex(metadata) as index:
                    bounds = index.bounds(message["source_id"], message["first"], message["last"])
                paths = [preview(message["path"], metadata, ordinal, message["preview_dir"], cancel_event.is_set)
                         for ordinal in (message["first"], message["last"])]
                result = {"bounds": bounds, "paths": paths}
            else:
                raise ValueError("Unknown media operation")
            _send(connection, {"kind": "result", "token": token, "request_id": request_id, "result": result})
        except Exception as error:
            _send(connection, {"kind": "request_error", "token": token, "request_id": request_id,
                               "message": str(error), "error_type": type(error).__name__})

    try:
        while running:
            if iterator is None:
                if not connection.poll(0.1):
                    continue
                handle(_receive(connection))
            else:
                for _ in range(16):
                    if not connection.poll():
                        break
                    handle(_receive(connection))
                    if not running:
                        break
                if not running or iterator is None:
                    continue
                if suspended:
                    connection.poll(0.05)
                    continue
                try:
                    event = next(iterator)
                    _send(connection, {"token": active_token, **event})
                except StopIteration:
                    iterator = None
                except Exception as error:
                    if not isinstance(error, Cancelled):
                        _send(connection, {"kind": "index_error", "token": active_token,
                                           "message": str(error), "error_type": type(error).__name__})
                    iterator.close()
                    iterator = None
    except (EOFError, BrokenPipeError, OSError):
        pass
    finally:
        if iterator is not None:
            iterator.close()
        connection.close()
