"""Inference adapters imported only by voice/STT children."""

from freestyle_video_player.application.i18n import tr

import hashlib
from importlib.util import find_spec
import json
from pathlib import Path
import time


def silero_path():
    return Path(find_spec("faster_whisper").origin).parent / "assets/silero_vad_v6.onnx"



# faster-whisper cuts hints past ~223 tokens, and the prompt plus max_new_tokens
# (256) must stay within Whisper's 448. Cyrillic names take several tokens each.
HINT_TOKENS = 160


def fitting_hints(text, tokenizer, budget=HINT_TOKENS):
    """The leading comma-separated hints that fit in the token budget."""
    kept, used = [], 0
    for hint in (item.strip() for item in text.split(",")):
        if not hint:
            continue
        cost = len(tokenizer.encode(" " + hint + ",", add_special_tokens=False).ids) if tokenizer else len(hint) // 2 + 1
        if used + cost > budget:
            break
        kept.append(hint)
        used += cost
    return ", ".join(kept)


class Silero:
    def __init__(self, path=None):
        import numpy as np
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.intra_op_num_threads = options.inter_op_num_threads = 1
        options.enable_cpu_mem_arena = False
        options.log_severity_level = 3
        self.session = ort.InferenceSession(str(path or silero_path()), options, providers=["CPUExecutionProvider"])
        if [item.name for item in self.session.get_inputs()] != ["input", "h", "c"]:
            raise ValueError(tr("Неподдерживаемый контракт Silero v6"))
        self.h = np.zeros((1, 1, 128), dtype=np.float32)
        self.c = self.h.copy()
        self.context = np.zeros(64, dtype=np.float32)

    def probability(self, samples):
        import numpy as np

        block = np.concatenate([self.context, samples]).reshape(1, 576)
        probability, self.h, self.c = self.session.run(None, {"input": block, "h": self.h, "c": self.c})
        self.context = samples[-64:].copy()
        return float(probability[0])


class Mono16k:
    """Stateful linear interpolation for VAD only. The original PCM is never resampled."""
    def __init__(self, format):
        self.format = format
        self.offset = self.output_count = 0
        self.last = None
        self.remainder = b""

    def feed(self, data):
        import numpy as np

        kind = self.format["sample_format"]
        channels = self.format["channels"]
        dtype, scale = {"u8": ("u1", 128), "s16": ("<i2", 32768), "s32": ("<i4", 2147483648), "f32": ("<f4", 1)}[kind]
        frame_bytes = np.dtype(dtype).itemsize * channels
        data = self.remainder + data
        size = len(data) // frame_bytes * frame_bytes
        self.remainder = data[size:]
        if not size:
            return np.empty(0, dtype=np.float32)
        values = np.frombuffer(data[:size], dtype=dtype).astype(np.float32).reshape(-1, channels).mean(axis=1)
        if kind == "u8":
            values -= 128
        values = np.nan_to_num(values / scale).clip(-1, 1)
        start = self.offset
        self.offset += len(values)
        if self.last is not None:
            values = np.concatenate(([self.last], values))
            start -= 1
        self.last = values[-1]
        rate = self.format["sample_rate"]
        limit = (self.offset - 1) * 16000 // rate
        if limit < self.output_count:
            return np.empty(0, dtype=np.float32)
        ids = np.arange(self.output_count, limit + 1, dtype=np.float64)
        positions = ids * rate / 16000 - start
        result = np.interp(positions, np.arange(len(values)), values).astype(np.float32)
        self.output_count = int(limit + 1)
        return result


def validate_model(directory):
    directory = Path(directory)
    manifest_path = directory / "manifest.json"
    if not manifest_path.is_file():
        raise ValueError(tr("Модель не подготовлена: нет manifest.json. Укажите локальную модель или подготовьте её инструментом проекта"))
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("schema_version") != 1:
        raise ValueError(tr("Неизвестный манифест модели"))
    found, digest = set(), hashlib.sha256()
    for entry in manifest["files"]:
        name = entry["path"]
        if Path(name).name != name:
            raise ValueError(tr("Некорректный путь в модели"))
        path = directory / name
        actual = hashlib.sha256()
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(4 * 1024 * 1024), b""):
                actual.update(chunk)
        if actual.hexdigest() != entry["sha256"] or path.stat().st_size != entry["size_bytes"]:
            raise ValueError(tr('Контрольная сумма модели не совпала: {v0}').format(v0=name))
        found.add(name)
        digest.update(name.encode() + actual.digest())
    if not {"model.bin", "config.json", "tokenizer.json"}.issubset(found) or not found.intersection({"vocabulary.json", "vocabulary.txt"}):
        raise ValueError(tr("Неполный комплект модели"))
    return digest.hexdigest()


class Transcriber:
    def __init__(self):
        self.model = self.key = self.digest = None

    def transcribe(self, job):
        from faster_whisper import WhisperModel
        import av
        import numpy as np

        path = Path(job["model_path"]).absolute()
        files = [path / name for name in ("manifest.json", "model.bin", "tokenizer.json", "config.json")]
        key = (str(path), tuple((item.stat().st_size, item.stat().st_mtime_ns) for item in files))
        started = time.monotonic()
        if key != self.key:
            self.model = None
            self.key = None
            self.digest = validate_model(path)
            self.model = WhisperModel(str(path), device="cpu", compute_type="int8", cpu_threads=2, num_workers=1,
                                      local_files_only=True)
            self.key = key
        audio = Path(job["audio_file"])
        if hashlib.sha256(audio.read_bytes()).hexdigest() != job["audio_sha256"]:
            raise ValueError(tr("Исходное аудио изменилось"))
        # Decode explicitly: faster-whisper 1.2.1's path decoder uses av.open
        # metadata_errors, which PyAV 19 removed. ndarray input avoids that API.
        chunks = []
        resampler = av.AudioResampler(format="flt", layout="mono", rate=16000)
        with av.open(str(audio)) as container:
            for frame in container.decode(audio=0):
                for value in resampler.resample(frame):
                    chunks.append(np.frombuffer(value.planes[0], dtype="<f4", count=value.samples).copy())
            for value in resampler.resample(None):
                chunks.append(np.frombuffer(value.planes[0], dtype="<f4", count=value.samples).copy())
        samples = np.concatenate(chunks) if chunks else np.empty(0, dtype=np.float32)
        duration = len(samples) / 16000
        if not 0 < duration <= 65:
            raise ValueError(tr("Некорректная длительность аудио"))
        hotwords = fitting_hints(job.get("hotwords", ""), getattr(self.model, "hf_tokenizer", None))
        spoken_language = job.get("language", "auto")
        prompts = {"ru": "Имя каякера, трюк, описание.", "en": "Kayaker name, trick, description.",
                   "es": "Nombre del kayakista, truco, descripción."}
        segments, info = self.model.transcribe(samples, language=None if spoken_language == "auto" else spoken_language, beam_size=3,
                                                vad_filter=False, condition_on_previous_text=False,
                                                max_new_tokens=256, hotwords=hotwords or None,
                                                initial_prompt=prompts.get(spoken_language))
        results = [{"start": item.start, "end": item.end, "text": item.text,
                    "no_speech_prob": item.no_speech_prob} for item in segments]
        text = " ".join(item["text"].strip() for item in results if item["no_speech_prob"] < 0.6).strip()
        return {"text": text, "segments": results, "language": info.language, "model_digest": self.digest,
                "elapsed_seconds": time.monotonic() - started, "compute_type": "int8", "device": "cpu"}
