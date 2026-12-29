"""Offline COCO presence adapter; no Torch, downloads, or identity recognition."""

from freestyle_video_player.application.i18n import tr

from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path

import av
import numpy as np
from PIL import Image

from freestyle_video_player.adapters.files import assert_identity
from freestyle_video_player.adapters.decoding import checked_video
from freestyle_video_player.domain.processing import analysis_config


def presence_confidences(raw, classes=(0, 8, 37)):
    """COCO best-class decoding, matching the checkpoint's prediction pipeline.

    Channels after the 80 class scores are mask coefficients, not detections.
    NMS cannot remove the highest score of a class, so binary presence needs
    only best-class selection and the maximum of the requested classes.
    """
    if raw.ndim != 3 or raw.shape[0] != 1 or raw.shape[1] < 84 or not raw.shape[2]:
        raise ValueError(tr("Неизвестный формат результата детектора"))
    scores = raw[0, 4:84, :]
    if not np.isfinite(scores).all():
        raise ValueError(tr("Детектор вернул неопределённую уверенность; покрытие остановлено"))
    winners = scores.argmax(axis=0)
    confidence = scores.max(axis=0)
    return {cls: float(np.clip(confidence[winners == cls].max(initial=0), 0, 1)) for cls in classes}


def validate_detector(folder, checkpoint=lambda: None):
    folder = Path(folder).resolve()
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    if (manifest.get("schema_version") != 1 or manifest.get("kind") != "yolo11-seg-coco-presence" or
            manifest.get("input_size") != 640 or manifest.get("classes") != [0, 8, 37]):
        raise ValueError(tr("Нужна подготовленная модель YOLO11 для поиска каякера"))
    for name in ("model.onnx", "LICENSE"):
        digest = hashlib.sha256()
        with (folder / name).open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                checkpoint()
                digest.update(chunk)
        if digest.hexdigest() != manifest.get("files", {}).get(name):
            raise ValueError(tr('Контрольная сумма модели не совпала: {v0}').format(v0=name))
    return {**manifest, "model_path": str(folder / "model.onnx"), "sha256": manifest["files"]["model.onnx"]}


class PresenceDetector:
    def __init__(self, folder):
        import onnxruntime as ort
        self.manifest = validate_detector(folder)
        options = ort.SessionOptions()
        options.intra_op_num_threads, options.inter_op_num_threads = 2, 1
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.session = ort.InferenceSession(self.manifest["model_path"], sess_options=options,
                                            providers=["CPUExecutionProvider"])
        self.input = self.session.get_inputs()[0].name
        self.output = self.session.get_outputs()[0].name

    def score(self, image, roi):
        left, top, right, bottom = roi
        x, y = min(image.width - 1, round(left * image.width)), min(image.height - 1, round(top * image.height))
        image = image.crop((x, y, max(x + 1, round(right * image.width)), max(y + 1, round(bottom * image.height))))
        size = self.manifest["input_size"]
        scale = min(size / image.width, size / image.height)
        scaled = image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))), Image.Resampling.BILINEAR)
        letterbox = Image.new("RGB", (size, size), (114, 114, 114))
        letterbox.paste(scaled, ((size - scaled.width) // 2, (size - scaled.height) // 2))
        value = np.ascontiguousarray(np.asarray(letterbox).transpose(2, 0, 1)[None], dtype=np.float32) / 255
        raw = self.session.run([self.output], {self.input: value})[0]
        return max(presence_confidences(raw, self.manifest["classes"]).values(), default=0.0)


def display_image(frame, stream):
    sar = stream.sample_aspect_ratio or Fraction(1)
    width, height = max(1, round(frame.width * sar)), frame.height
    scale = min(1, 960 / width, 540 / height)
    image = frame.reformat(width=max(1, round(width * scale)), height=max(1, round(height * scale)), format="rgb24").to_image()
    return image.rotate(frame.rotation, expand=True) if frame.rotation else image


REORDER_TOLERANCE = 3.0  # seconds a decoder may release a frame late


def decoder_threads():
    """Most cores decode; two stay free so playback stays smooth meanwhile."""
    return max(2, min(8, (os.cpu_count() or 2) - 2))


def keyframes_suffice(path, start, step, seconds=30, gaps=8):
    """Demux (no decode) the start of the region: True when every keyframe gap fits one sample step."""
    with av.open(path) as container:
        stream = container.streams.video[0]
        origin = Fraction(container.start_time or 0, av.time_base)
        if start > 0:
            container.seek(int((origin + Fraction(str(start))) / stream.time_base), stream=stream, backward=True)
        keys = []
        for packet in container.demux(stream):
            if packet.pts is None:
                continue
            t = float(packet.pts * packet.time_base - origin)
            if packet.is_keyframe:
                keys.append(t)
                if len(keys) > gaps:
                    break
            if keys and t - keys[0] > seconds:
                break
    pairs = list(zip(keys, keys[1:]))
    return len(pairs) >= 2 and all(0 < later - earlier <= step for earlier, later in pairs)


def analyze(source, folder, config, start, checkpoint, emit, detector=None):
    """Sequential decode is explicit analysis only; samples use actual PTS.

    The model looks at no more than 4 frames a second, so frames no other
    frame refers to are never decoded, and when the camera writes keyframes
    at least once per sample step only keyframes are decoded. Should a later
    keyframe gap exceed the step, decoding returns to all reference frames.
    """
    config = analysis_config(config)
    assert_identity(source["path"], source["identity"])
    detector = detector or PresenceDetector(folder)
    step = 1 / config["sample_hz"]
    chunk, covered, next_time = [], float(start), float(start)
    keys_only = keyframes_suffice(source["path"], start, step)
    with av.open(source["path"]) as container:
        stream = container.streams.video[0]
        context = stream.codec_context
        context.thread_count, context.thread_type = decoder_threads(), "AUTO"
        context.skip_frame = "NONKEY" if keys_only else "NONREF"
        origin = Fraction(container.start_time or 0, av.time_base)
        if start > 2:
            container.seek(int((origin + Fraction(str(start - 2))) / stream.time_base), stream=stream, backward=True)
        previous = None
        for frame, damaged in checked_video(container, stream):
            checkpoint()
            if frame.pts is None:
                raise ValueError(tr("Кадр без времени: дальнейшее покрытие неизвестно"))
            t = float(frame.pts * frame.time_base - origin)
            if previous is not None and t < previous:
                # Decoding keyframes only, the H.264 decoder can release a frame
                # after a later one (AVCHD .MTS: the first keyframe comes after
                # the second). Such a late frame lies inside covered time and is
                # skipped; only a real jump back means the timeline is broken.
                if previous - t > REORDER_TOLERANCE:
                    raise ValueError(tr("Разрыв времени: дальнейшее покрытие неизвестно"))
                continue
            if keys_only and previous is not None and t - previous > step:
                keys_only, context.skip_frame = False, "NONREF"
            previous = t
            if t + 1e-7 < next_time:
                continue
            covered = max(covered, t)
            score = None if damaged else detector.score(display_image(frame, stream), config["roi"])
            chunk.append({"time": t, "score": score})
            # Decoded frames land off the sample grid: keep the grid so the
            # average rate stays as set, never closer than half a step.
            next_time = max(next_time + step, t + step / 2)
            if len(chunk) >= 8:
                assert_identity(source["path"], source["identity"])
                emit(chunk, covered, "running")
                chunk = []
        assert_identity(source["path"], source["identity"])
        # Coverage ends at the last observed video timestamp, not guessed duration.
        emit(chunk, covered, "complete")
