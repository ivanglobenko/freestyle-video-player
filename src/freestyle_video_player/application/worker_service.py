"""Bounded private JSON pipes. Blocking transport runs outside the GUI thread."""

from freestyle_video_player.application.i18n import language, set_language, tr

import json
import multiprocessing as mp
from queue import Empty, Full, Queue
import threading

MAX_MESSAGE = 1024 * 1024


def send(connection, value):
    data = json.dumps({"protocol_version": 1, **value}, ensure_ascii=False, allow_nan=False).encode()
    if len(data) > MAX_MESSAGE:
        raise ValueError("Worker message too large")
    connection.send_bytes(data)


def receive(connection):
    value = json.loads(connection.recv_bytes(MAX_MESSAGE))
    if value.get("protocol_version") != 1:
        raise ValueError("Worker protocol mismatch")
    if value.get("ui_language") in ("ru", "en", "es"):
        set_language(value["ui_language"])
    return value


class WorkerService:
    def __init__(self, target, initial=None):
        context = mp.get_context("spawn")
        self.cancel = context.Event()
        self.connection, child = context.Pipe()
        self.process = context.Process(target=target, args=(child, self.cancel, initial or {}), name="fvp-" + target.__name__)
        try:
            self.process.start()
        except BaseException:
            child.close()
            self.connection.close()
            if self.process.pid and self.process.is_alive():
                self.process.terminate()
                self.process.join(1)
            self.process.close()
            raise
        child.close()
        self.outgoing, self.incoming = Queue(64), Queue(128)
        self._level = None
        self._lock = threading.Lock()
        self.closed = self.reported_dead = False
        threading.Thread(target=self._send, daemon=True).start()
        threading.Thread(target=self._read, daemon=True).start()

    def request(self, value):
        if self.closed:
            raise RuntimeError(tr("Обработчик закрыт"))
        data = json.dumps({"protocol_version": 1, "ui_language": language(), **value}, ensure_ascii=False, allow_nan=False).encode()
        if len(data) > MAX_MESSAGE:
            raise RuntimeError(tr("Запрос превышает предел сообщения обработчика"))
        try:
            self.outgoing.put_nowait(data)
        except Full as error:
            raise RuntimeError(tr("Очередь обработчика заполнена")) from error

    def _send(self):
        while not self.closed:
            try:
                value = self.outgoing.get(timeout=0.1)
            except Empty:
                continue
            try:
                self.connection.send_bytes(value)
            except (OSError, ValueError):
                return

    def _read(self):
        while not self.closed:
            try:
                value = receive(self.connection)
                if value["kind"] == "capture_level":
                    with self._lock:
                        self._level = value
                    continue
                if value["kind"] == "capture_finished":
                    with self._lock:
                        self._level = None
                while not self.closed:
                    try:
                        self.incoming.put(value, timeout=0.1)
                        break
                    except Full:
                        pass
            except (OSError, EOFError, ValueError):
                return

    def poll(self):
        values = []
        for _ in range(64):
            try:
                values.append(self.incoming.get_nowait())
            except Empty:
                break
        if not self.closed and not self.process.is_alive() and not self.reported_dead:
            values.append({"kind": "worker_error", "message": tr("Обработчик завершился; данные сохранены для восстановления")})
            self.reported_dead = True
        with self._lock:
            if self._level:
                values.append(self._level)
                self._level = None
        return values

    def close(self):
        if self.closed:
            return
        self.cancel.set()
        try:
            self.request({"op": "close"})
        except RuntimeError:
            pass
        self.process.join(1)
        self.closed = True
        if self.process.is_alive():
            self.process.terminate()
            self.process.join(1)
        self.connection.close()
        self.process.close()
