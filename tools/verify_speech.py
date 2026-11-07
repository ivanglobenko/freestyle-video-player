"""Real offline CPU STT spawn and streaming VAD; no microphone/Windows acceptance."""

import argparse
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import time

from freestyle_video_player.application.worker_service import WorkerService
from freestyle_video_player.workers.stt import stt_main


def verify(audio, model, language, output):
    import av
    import numpy as np
    from freestyle_video_player.adapters.speech import Silero
    from freestyle_video_player.domain.notes import SpeechEnd

    output.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(audio.read_bytes()).hexdigest()
    child = WorkerService(stt_main)
    try:
        child.request({"op": "transcribe", "job": {"id": "verification", "audio_file": str(audio.absolute()),
                       "audio_sha256": digest, "model_path": str(model.absolute()), "language": language}})
        deadline = time.monotonic() + 180
        result = None
        while time.monotonic() < deadline:
            for message in child.poll():
                if message["kind"] != "stt_result":
                    raise RuntimeError(message)
                result = message["result"]
            if result:
                break
            time.sleep(0.02)
        if result is None:
            raise TimeoutError("Offline STT timed out")
    finally:
        child.close()
    chunks = []
    resampler = av.AudioResampler(format="flt", layout="mono", rate=16000)
    with av.open(str(audio)) as container:
        for frame in container.decode(audio=0):
            for value in resampler.resample(frame):
                chunks.append(np.frombuffer(value.planes[0], dtype="<f4", count=value.samples).copy())
        for value in resampler.resample(None):
            chunks.append(np.frombuffer(value.planes[0], dtype="<f4", count=value.samples).copy())
    samples = np.concatenate([*chunks, np.zeros(32000, dtype=np.float32)])
    detector, endpoint = Silero(), SpeechEnd()
    probabilities, reason = [], None
    for start in range(0, len(samples) - 511, 512):
        value = detector.probability(samples[start:start + 512])
        probabilities.append(value)
        reason = endpoint.feed(value)
        if reason:
            break
    report = {"scope": "offline STT child and Silero; same local runtime, not hardware/quality acceptance",
              "audio_sha256": digest, "source_unchanged": hashlib.sha256(audio.read_bytes()).hexdigest() == digest,
              "transcription": result, "vad": {"end_reason": reason, "speech_detected": endpoint.detected,
              "elapsed_audio_ms": endpoint.elapsed, "probabilities": probabilities},
              "packages": {name: version(name) for name in ("faster-whisper", "ctranslate2", "onnxruntime", "numpy")}}
    if not result["text"] or not endpoint.detected or reason != "silence":
        raise ValueError("No confirmed STT/VAD speech result")
    (output / "speech-verification.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"text": result["text"], "vad": reason, "speech": endpoint.detected, "elapsed_seconds": result["elapsed_seconds"]}, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audio", type=Path)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--language", choices=("auto", "ru", "en", "es"), default="auto")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    verify(args.audio, args.model, args.language, args.output)
