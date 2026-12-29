"""Voice lifecycle; audio COMMIT precedes resume, STT never holds the pause lease."""

from freestyle_video_player.application.i18n import tr

from collections import deque
import time

from freestyle_video_player.application.models import model_path
from freestyle_video_player.application.worker_service import WorkerService
from freestyle_video_player.workers.voice import voice_main
from freestyle_video_player.workers.stt import stt_main
from freestyle_video_player.domain.notes import note_settings


class VoiceCoordinator:
    def __init__(self, clips, capture_factory=None):
        self.clips = clips
        self.capture_factory = capture_factory or (lambda: WorkerService(voice_main))
        self.capture = self.stt = None
        self.config = {"automatic": True, "device_id": "", "model_path": ""}
        self.note_settings = note_settings()
        self.note_settings_customized = False
        from importlib.resources import files
        import json
        self.dictionary = json.loads(files("freestyle_video_player").joinpath("data/tricks.json").read_text(encoding="utf-8"))
        self.active = self.lease = None
        self.state = "idle"
        self.requests = {}
        self.queue = deque()
        self.job = None
        self.job_started = None
        self.events = []
        self.closing = False
        self.started = self._device_started = None
        self._media_state = None
        self._stop_reason = None
        self._capture_ready = False
        self.unsaved_audio = None
        self._capture_error = ""

    @property
    def busy(self):
        return self.active is not None or self.state == "preparing"

    def _submit(self, purpose, operation, *args):
        request = self.clips.external(operation, *args)
        self.requests[request] = purpose
        return request

    def configure(self, values):
        self.config = dict(values)
        self.config["model_path"] = model_path(self.config.get("model_path", ""), "whisper-small", self.clips.root.parent)

    def _status(self, state, message):
        self.state = state
        self.events.append({"kind": "voice_state", "state": state, "message": message,
                            "note_id": self.active["id"] if self.active else None})

    def record(self, clip_id, lease=None):
        if self.busy or self.closing:
            raise ValueError(tr("Сначала завершите текущую голосовую заметку"))
        if self.unsaved_audio:
            raise ValueError(tr("Сначала повторите сохранение предыдущего аудио через меню «Заметки»"))
        # A device-list timeout must not terminate a later active recording.
        self._device_started = None
        self.lease, self._stop_reason = lease, None
        self._status("preparing", tr("Подготовка микрофона…"))
        return self._submit("prepare", "prepare_note", clip_id)

    def note_for_clip(self, clip_id):
        return self._submit("show", "note_for_clip", clip_id)

    def save_note(self, note_id, revision, text, fields, partial=False):
        if partial:
            return self._submit("edit", "edit_note", note_id, revision, text, fields, True)
        return self._submit("edit", "edit_note", note_id, revision, text, fields)

    def suggestions(self):
        return self._submit("suggestions", "note_suggestions")

    def edit_names(self, add=(), remove=()):
        """Add or take out kayaker names; the new suggestions arrive as ``note_suggestions``."""
        return self._submit("suggestions", "edit_athlete_names", list(add), list(remove))

    def names(self):
        return self._submit("athlete_names", "athlete_names")

    def save_names(self, value):
        return self._submit("suggestions", "save_athlete_names", value)

    def save_settings(self, values):
        return self._submit("settings", "save_voice_settings", values)

    def save_note_settings(self, values):
        return self._submit("note_settings", "save_note_settings", values)

    def devices(self):
        if self.busy:
            raise ValueError(tr("Сначала завершите текущую запись"))
        if self._device_started is not None:
            return
        if self.capture is None or getattr(self.capture, "reported_dead", False):
            if self.capture:
                self.capture.close()
            self.capture = self.capture_factory()
        self._device_started = time.monotonic()
        self.capture.request({"op": "devices"})

    def stop(self, reason="manual"):
        self._stop_reason = reason
        if reason != "manual":
            self.lease = None
        if self.capture and self.active:
            self.capture.request({"op": "stop", "reason": reason})
        if self.busy:
            self._status("finishing", tr("Сохраняем аудио…"))

    def invalidate_resume(self):
        self.lease = None

    def retry(self, note_id):
        if note_id not in self.queue and not (self.job and self.job["note_id"] == note_id):
            if len(self.queue) >= 128:
                raise ValueError(tr("Очередь распознавания заполнена"))
            self.queue.append(note_id)

    def retry_audio(self):
        if self.unsaved_audio and not self.busy:
            self.active = self.unsaved_audio
            self._status("finalizing", tr("Повторяем сохранение аудио…"))
            self._submit("finish", "finish_note", self.active["id"], "interrupted", True)

    def consume(self, event):
        if event["kind"] != "repository" or event["id"] not in self.requests:
            return False
        purpose = self.requests.pop(event["id"])
        if "error" in event:
            if purpose == "finish" and self.active:
                if self._capture_ready:
                    self.unsaved_audio = self.active
                    if self.closing:
                        self.events.append({"kind": "voice_close_error", "message": event["error"]})
                self._submit("failed", "fail_note", self.active["id"], self._capture_error if not self._capture_ready and self._capture_error else event["error"])
            elif purpose in ("prepare", "failed"):
                self.active = self.lease = None
                self._status("idle", event["error"])
            elif purpose in ("queue", "stt_result"):
                self.job = None
            self.events.append({"kind": "voice_error", "request_id": event["id"], "message": event["error"]})
            return True
        value = event["result"]
        if purpose == "prepare":
            self.active = value
            self.events.append({"kind": "note", "note": value})
            if self._stop_reason:
                self._submit("failed", "fail_note", value["id"], tr("Запись отменена до включения микрофона"))
            else:
                try:
                    if self.capture is None or getattr(self.capture, "reported_dead", False):
                        if self.capture:
                            self.capture.close()
                        self.capture = self.capture_factory()
                    self.started = time.monotonic()
                    self._capture_ready = False
                    self._capture_error = ""
                    self.capture.request({"op": "begin", "note": value, "device_id": self.config.get("device_id", "")})
                    self._status("starting", tr("Подготовка микрофона…"))
                except (OSError, RuntimeError) as error:
                    self.lease = None
                    self._submit("failed", "fail_note", value["id"], str(error))
        elif purpose in ("finish", "failed"):
            lease, self.lease = self.lease, None
            reason = value.get("capture_reason")
            self.active = None
            self.clips.refresh()
            self.events.append({"kind": "note", "note": value})
            self._status("idle", tr("Аудио сохранено") if value.get("audio_file") else (reason or tr("Добавьте текстовую заметку")))
            if purpose == "finish":
                self.unsaved_audio = None
                if lease and reason in ("manual", "silence", "maximum", "no_speech") and not self.closing:
                    self.events.append({"kind": "resume", "lease": lease})
                if reason not in ("no_speech", "cancel", "close", "interrupted") and self._stop_reason not in ("cancel", "close") and not self.closing:
                    self.retry(value["id"])
            elif self.closing and self.unsaved_audio:
                self.retry_audio()
        elif purpose == "queue":
            self.job = value
            try:
                if self.stt is None:
                    self.stt = WorkerService(stt_main)
                self.stt.request({"op": "transcribe", "job": value})
                self.job_started = time.monotonic()
                self.clips.refresh()
                self.events.append({"kind": "stt_started", "note_id": value["note_id"]})
                self.events.append({"kind": "voice_message", "message": tr("Распознаём заметку…")})
            except (OSError, RuntimeError) as error:
                self._submit("stt_result", "finish_stt", value["id"], None, str(error))
                self.job["finishing"] = True
        elif purpose == "stt_result":
            self.job = None
            self.job_started = None
            self.clips.refresh()
            self.events.append({"kind": "note", "note": value})
        elif purpose == "settings":
            self.configure(value)
            self.events.append({"kind": "voice_settings", "values": value})
        elif purpose == "note_settings":
            self.note_settings = value
            self.note_settings_customized = True
            self.events.append({"kind": "note_settings", "values": value, "request_id": event["id"]})
        elif purpose == "suggestions":
            self.events.append({"kind": "note_suggestions", "values": value, "request_id": event["id"]})
        elif purpose == "athlete_names":
            self.events.append({"kind": "athlete_names", "values": value, "request_id": event["id"]})
        elif purpose in ("show", "edit"):
            self.clips.refresh()
            self.events.append({"kind": "note_open" if purpose == "show" else "note_saved", "note": value, "request_id": event["id"]})
        elif purpose in ("dictionary_import", "dictionary_export"):
            if isinstance(value, dict):
                self.dictionary = value
            self.events.append({"kind": "dictionary_saved", "request_id": event["id"], "message": tr("Словарь сохранён")})
        return True

    def poll(self):
        if self.clips.closed:
            return []
        if self.capture:
            for message in self.capture.poll():
                kind = message["kind"]
                if kind == "devices":
                    self._device_started = None
                    self.events.append(message)
                elif self.active and message.get("note_id", self.active["id"]) == self.active["id"]:
                    if kind == "capture_ready":
                        self._capture_ready = True
                        self._status("recording", tr("Запись — говорите: имя, трюк, описание") + (tr(" · завершение вручную") if not message["vad"] else ""))
                    elif kind == "capture_level":
                        self.events.append(message)
                    elif kind == "capture_finished":
                        self._status("finalizing", tr("Сохраняем аудио…"))
                        if message["has_audio"]:
                            self._submit("finish", "finish_note", self.active["id"], message["reason"], bool(message.get("error")))
                        else:
                            self._submit("failed", "fail_note", self.active["id"], message.get("error") or tr("Нет аудиоданных; проверьте микрофон"))
                    elif kind in ("capture_error", "worker_error"):
                        self.lease = None
                        self._capture_error = message["message"]
                        self._status("finalizing", message["message"])
                        if kind == "worker_error":
                            self._submit("finish", "finish_note", self.active["id"], "interrupted", True)
                        else:
                            self._submit("failed", "fail_note", self.active["id"], message["message"])
        now = time.monotonic()
        timed_out = self.active and self.started and self.state in ("starting", "recording", "finishing") and now - self.started > (70 if self._capture_ready else 5)
        if timed_out or (self._device_started and now - self._device_started > 5):
            self.capture.close()
            self.capture = None
            self._device_started = None
            if self.active:
                self.lease = None
                self._capture_error = tr("Микрофон не отвечает; добавьте текстовую заметку или проверьте устройство")
                self._status("finalizing", tr("Микрофон не отвечает; сохраняем доступное аудио"))
                self._submit("finish", "finish_note", self.active["id"], "device_error", True)
            else:
                self.events.append({"kind": "voice_error", "message": tr("Аудиослужба не отвечает; устройства не получены")})
        if self.stt:
            for message in self.stt.poll():
                if self.job and not self.job.get("finishing") and message.get("job_id", self.job["id"]) == self.job["id"] and message["kind"] in ("stt_result", "stt_error", "worker_error"):
                    self._submit("stt_result", "finish_stt", self.job["id"], message.get("result"), message.get("message"))
                    self.job["finishing"] = True
                if message["kind"] == "worker_error":
                    self.stt.close()
                    self.stt = None
        if self.job and not self.job.get("finishing") and self.job_started and now - self.job_started > 180:
            if self.stt:
                self.stt.close()
                self.stt = None
            self._submit("stt_result", "finish_stt", self.job["id"], None, tr("Превышено время распознавания; аудио сохранено"))
            self.job["finishing"] = True
        if self.queue and not self.busy and self.job is None and not self.closing:
            if not self.config.get("model_path"):
                self.configure(self.config)
            note_id = self.queue.popleft()
            if self.config.get("model_path"):
                self.job = {"note_id": note_id, "id": "preparing"}
                self._submit("queue", "queue_stt", note_id, self.config["model_path"])
            else:
                self.events.append({"kind": "voice_message", "model": "whisper-small",
                                    "message": tr("Аудио сохранено. Нужна модель распознавания: «Настройки → Модели…»")})
        media = self.clips.media
        suspended = bool(self.busy or self.job)
        state = (id(media), suspended)
        if media and self._media_state != state:
            media.suspend(suspended)
            self._media_state = state
        result, self.events = self.events, []
        return result

    def shutdown(self):
        if self.closing:
            return
        self.closing = True
        self.queue.clear()
        self.stop("close")
        if self.unsaved_audio and not self.busy:
            self.retry_audio()
        if self.stt:
            self.stt.close()
            self.stt = None
        self.job = None
        self._submit("interrupt", "interrupt_stt")

    @property
    def ready_to_close(self):
        return not self.busy and not self.requests and self.unsaved_audio is None

    def close(self):
        if self.capture:
            self.capture.close()
            self.capture = None
        if self.stt:
            self.stt.close()
            self.stt = None
