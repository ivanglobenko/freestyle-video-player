"""Nonblocking UI-facing media supervisor, with one native decoding process."""

from freestyle_video_player.application.i18n import language, tr

import json
import multiprocessing as mp
from queue import Empty, Full, PriorityQueue, Queue
import threading
from uuid import uuid4

from freestyle_video_player.workers.media import MAX_MESSAGE, media_main


class MediaService:
    def __init__(self):
        context = mp.get_context("spawn")
        self.cancel = context.Event()
        self.connection, child_connection = context.Pipe(duplex=True)
        self.process = context.Process(target=media_main, args=(child_connection, self.cancel), name="fvp-media")
        self.process.start()
        child_connection.close()
        self.outgoing = PriorityQueue(maxsize=64)
        self.incoming = Queue(maxsize=128)
        self._progress = None
        self._lock = threading.Lock()
        self._token = None
        self._sequence = 0
        self._closed = False
        self._reported_dead = False
        self.sender = threading.Thread(target=self._send_loop, daemon=True, name="fvp-media-send")
        self.reader = threading.Thread(target=self._read_loop, daemon=True, name="fvp-media-read")
        self.sender.start()
        self.reader.start()

    def _enqueue(self, message, priority=1):
        if self._closed:
            raise RuntimeError(tr("Обработчик видео уже закрыт"))
        self._sequence += 1
        try:
            self.outgoing.put_nowait((priority, self._sequence, {"protocol_version": 1, "ui_language": language(), **message}))
        except Full as error:
            raise RuntimeError(tr("Подождите завершения подготовки кадров")) from error

    def begin(self, token, source, cache_dir, prepare_index=False):
        self.cancel.set()
        with self._lock:
            self._token, self._progress = token, None
        self._enqueue({"op": "index", "token": token, "path": source["path"], "identity": source["identity"],
                       "sha256": source.get("sha256"), "source_revision_id": source.get("id"),
                       "cache_dir": str(cache_dir), "prepare_index": prepare_index}, priority=0)

    def request(self, token, operation, payload, priority=1):
        request_id = uuid4().hex
        self._enqueue({"op": operation, "token": token, "request_id": request_id, **payload}, priority)
        return request_id

    def suspend(self, value):
        self._enqueue({"op": "suspend", "value": bool(value)}, priority=0)

    def _send_loop(self):
        while not self._closed:
            try:
                _, _, message = self.outgoing.get(timeout=0.1)
            except Empty:
                continue
            try:
                data = json.dumps(message, ensure_ascii=False).encode("utf-8")
                if len(data) > MAX_MESSAGE:
                    raise ValueError("Media request exceeds protocol limit")
                self.connection.send_bytes(data)
            except (OSError, ValueError):
                return

    def _read_loop(self):
        while not self._closed:
            try:
                message = json.loads(self.connection.recv_bytes(MAX_MESSAGE))
                if message.get("protocol_version") != 1:
                    raise ValueError("Media protocol mismatch")
                if message["kind"] == "progress":
                    with self._lock:
                        if message.get("token") == self._token:
                            self._progress = message
                else:
                    if message["kind"] in ("ready", "index_error"):
                        with self._lock:
                            if message.get("token") == self._token:
                                self._progress = None
                    while not self._closed:
                        try:
                            self.incoming.put(message, timeout=0.1)
                            break
                        except Full:
                            pass
            except (OSError, EOFError, ValueError):
                return

    def poll(self):
        result = []
        for _ in range(64):
            try:
                result.append(self.incoming.get_nowait())
            except Empty:
                break
        with self._lock:
            if self._progress is not None:
                result.append(self._progress)
                self._progress = None
        if not self._closed and not self.process.is_alive() and not self._reported_dead:
            result.append({"kind": "index_error", "token": self._token,
                           "message": tr("Обработчик видео завершился. Отметки сохранены; откройте запись заново."),
                           "error_type": "WorkerExited"})
            self._reported_dead = True
        return result

    def close(self):
        if self._closed:
            return
        self.cancel.set()
        try:
            self._enqueue({"op": "stop"}, priority=-1)
        except RuntimeError:
            pass
        self.process.join(timeout=2)
        self._closed = True
        if self.process.is_alive():
            self.process.terminate()
            self.process.join(timeout=1)
        self.connection.close()
        self.process.close()
