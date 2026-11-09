"""Microphone ownership, bounded PCM spool and streaming VAD in a separate process."""

from freestyle_video_player.application.i18n import tr

def voice_main(connection, cancel, initial):
    from pathlib import Path
    from queue import Empty, Full, Queue, SimpleQueue
    import os
    import threading
    import time
    import numpy as np
    from PySide6.QtCore import QCoreApplication, QTimer
    from PySide6.QtMultimedia import QAudio, QAudioFormat, QAudioSource, QMediaDevices
    from freestyle_video_player.adapters.audio import write_format, FORMATS
    from freestyle_video_player.adapters.windows_audio import remember_output_mute, restore_output_mute
    from freestyle_video_player.adapters.speech import Mono16k, Silero
    from freestyle_video_player.application.worker_service import receive, send
    from freestyle_video_player.domain.notes import SpeechEnd

    app = QCoreApplication([])
    events = SimpleQueue()

    class Spool:
        def __init__(self, note_id, directory, format):
            self.note_id, self.directory, self.format = note_id, Path(directory), format
            self.input = Queue(128)
            self.stop_requested = threading.Event()
            self.done = False
            self.reason = "manual"
            self.thread = threading.Thread(target=self.run, daemon=True)
            self.thread.start()

        def stop(self, reason):
            priorities = {"close": 1, "cancel": 1, "file_changed": 1, "overflow": 2, "device_error": 2}
            if not self.stop_requested.is_set() or priorities.get(reason, 0) > priorities.get(self.reason, 0):
                self.reason = reason
            self.stop_requested.set()

        def run(self):
            size, error, reason = 0, None, None
            try:
                write_format(self.directory, self.format)
                resampler, end = Mono16k(self.format), SpeechEnd()
                try:
                    vad, vad_error = Silero(), ""
                except Exception as problem:
                    vad, vad_error = None, str(problem)
                block = np.empty(0, dtype=np.float32)
                frame_bytes = self.format["channels"] * FORMATS[self.format["sample_format"]][1] // 8
                last_sync = last_level = time.monotonic()
                ready = False
                with (self.directory / "audio.pcm").open("xb") as target:
                    while True:
                        if self.stop_requested.is_set() and self.input.empty():
                            reason = self.reason
                            break
                        try:
                            data = self.input.get(timeout=0.05)
                        except Empty:
                            continue
                        target.write(data)
                        size += len(data)
                        if not ready:
                            target.flush()
                            os.fsync(target.fileno())
                            ready = True
                            events.put({"kind": "capture_ready", "note_id": self.note_id, "vad": vad is not None, "vad_error": vad_error})
                        samples = resampler.feed(data)
                        block = np.concatenate([block, samples])
                        if vad and not self.stop_requested.is_set():
                            while len(block) >= 512:
                                reason = end.feed(vad.probability(block[:512]))
                                block = block[512:]
                                if reason:
                                    break
                        else:
                            block = np.empty(0, dtype=np.float32)
                        if time.monotonic() - last_level >= 0.1:
                            level = min(1.0, float(np.sqrt(np.mean(samples ** 2))) * 4) if len(samples) else 0
                            events.put({"kind": "capture_level", "note_id": self.note_id, "level": level,
                                        "seconds": size / frame_bytes / self.format["sample_rate"]})
                            last_level = time.monotonic()
                        if time.monotonic() - last_sync >= 1:
                            target.flush()
                            os.fsync(target.fileno())
                            last_sync = time.monotonic()
                        if size >= self.format["sample_rate"] * frame_bytes * 60:
                            reason = "maximum"
                        if reason and not self.stop_requested.is_set():
                            self.stop(reason)
                            events.put({"kind": "capture_stop_source", "note_id": self.note_id, "reason": reason})
                    target.flush()
                    os.fsync(target.fileno())
            except Exception as problem:
                error, reason = str(problem), "device_error"
            self.done = True
            events.put({"kind": "capture_finished", "note_id": self.note_id, "reason": reason or self.reason,
                        "has_audio": size > 0, "error": error})

    class Capture:
        def __init__(self):
            self.source = self.stream = self.spool = None
            self.note_id = None
            self.started = 0
            self.received = False
            self.output_mute = None

        def devices(self):
            return [{"id": bytes(device.id()).hex(), "name": device.description()} for device in QMediaDevices.audioInputs()]

        def begin(self, message):
            if self.spool and not self.spool.done:
                raise ValueError(tr("Завершите текущую запись"))
            note = message["note"]
            self.note_id = note["id"]
            # Explicit capture fixture for automated checks; never enabled by the app.
            if initial.get("input_wave"):
                import wave
                with wave.open(initial["input_wave"], "rb") as fixture:
                    if fixture.getsampwidth() != 2:
                        raise ValueError("Capture fixture requires PCM16")
                    spec = {"sample_rate": fixture.getframerate(), "channels": fixture.getnchannels(), "sample_format": "s16"}
                self.spool = Spool(note["id"], note["recording_directory"], spec)
                current = self.spool

                def feed():
                    with wave.open(initial["input_wave"], "rb") as fixture:
                        while not current.done and not current.stop_requested.is_set():
                            data = fixture.readframes(4096)
                            if not data:
                                break
                            try:
                                current.input.put(data, timeout=0.1)
                                if initial.get("pace"):
                                    time.sleep(0.03 if initial["pace"] is True else float(initial["pace"]))
                            except Full:
                                continue
                    current.stop("manual")

                threading.Thread(target=feed, daemon=True).start()
                return
            self.output_mute = remember_output_mute()
            devices = QMediaDevices.audioInputs()
            device_id = message.get("device_id", "")
            device = next((item for item in devices if bytes(item.id()).hex() == device_id), QMediaDevices.defaultAudioInput())
            if device_id and not any(bytes(item.id()).hex() == device_id for item in devices):
                raise ValueError(tr("Выбранный микрофон недоступен. Выберите другое устройство в меню заметок"))
            if device.isNull():
                raise ValueError(tr("Микрофон не найден. Подключите устройство или добавьте текстовую заметку"))
            format = QAudioFormat()
            format.setSampleRate(16000)
            format.setChannelCount(1)
            format.setSampleFormat(QAudioFormat.SampleFormat.Int16)
            if not device.isFormatSupported(format):
                format = device.preferredFormat()
            kind = {QAudioFormat.SampleFormat.UInt8: "u8", QAudioFormat.SampleFormat.Int16: "s16",
                    QAudioFormat.SampleFormat.Int32: "s32", QAudioFormat.SampleFormat.Float: "f32"}.get(format.sampleFormat())
            if kind is None:
                raise ValueError(tr("Микрофон использует неподдерживаемый формат"))
            spec = {"sample_rate": format.sampleRate(), "channels": format.channelCount(), "sample_format": kind}
            self.spool = Spool(note["id"], note["recording_directory"], spec)
            self.source = QAudioSource(device, format, app)
            self.source.setBufferSize(format.bytesForDuration(250000))
            self.source.stateChanged.connect(self.state_changed)
            self.stream = self.source.start()
            if self.stream is None:
                self.stop("device_error")
                raise ValueError(tr("Не удалось открыть микрофон; проверьте разрешение Windows"))
            self.stream.readyRead.connect(self.read)
            self.started, self.received = time.monotonic(), False

        def read(self):
            if not self.stream or not self.spool or self.spool.done or self.spool.stop_requested.is_set():
                return
            while self.stream.bytesAvailable() > 0:
                data = bytes(self.stream.read(min(65536, self.stream.bytesAvailable())))
                if not data:
                    break
                self.received = True
                try:
                    self.spool.input.put_nowait(data)
                except Full:
                    self.stop("overflow")
                    return

        def state_changed(self, state):
            if self.source and state == QAudio.State.StoppedState and self.source.error() != QAudio.Error.NoError:
                self.stop("device_error")

        def stop(self, reason="manual"):
            try:
                if self.source and reason not in ("overflow", "device_error"):
                    self.read()
                if self.source:
                    source, self.source = self.source, None
                    self.stream = None
                    source.stop()
                    source.deleteLater()
            finally:
                try:
                    restore_output_mute(self.output_mute)
                finally:
                    if self.spool:
                        self.spool.stop(reason)

    capture = Capture()
    closing = False

    def tick():
        nonlocal closing
        try:
            if cancel.is_set():
                closing = True
                capture.stop("close")
            for _ in range(8):
                if not connection.poll():
                    break
                message = receive(connection)
                operation = message["op"]
                if operation == "close":
                    closing = True
                    capture.stop("close")
                elif operation == "devices":
                    send(connection, {"kind": "devices", "devices": capture.devices()})
                elif operation == "begin":
                    try:
                        capture.begin(message)
                    except Exception as error:
                        capture.stop("device_error")
                        # Failed starts never resume playback. Do not retain an
                        # old mute intent until a much later worker shutdown.
                        capture.output_mute = None
                        send(connection, {"kind": "capture_error", "note_id": message["note"]["id"], "message": str(error)})
                elif operation == "stop":
                    capture.stop(message.get("reason", "manual"))
            while not events.empty():
                event = events.get()
                if event["kind"] in ("capture_finished", "capture_stop_source") and event["note_id"] == capture.note_id:
                    capture.stop(event["reason"])
                    if event["kind"] == "capture_finished":
                        # Recheck after deferred Qt cleanup and spool finalization,
                        # before the parent can commit the note and resume video.
                        capture.output_mute = None
                if event["kind"] != "capture_stop_source":
                    send(connection, event)
            if capture.source and not capture.received and time.monotonic() - capture.started > 3:
                capture.stop("device_error")
            if closing and (not capture.spool or capture.spool.done):
                app.quit()
        except (OSError, EOFError, ValueError):
            capture.stop("close")
            app.quit()

    timer = QTimer()
    timer.timeout.connect(tick)
    timer.start(20)
    app.exec()
    capture.stop("close")
    if capture.spool:
        capture.spool.thread.join(2)
