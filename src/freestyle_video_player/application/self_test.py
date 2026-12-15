"""Verify the installed CPU runtimes and models without network or user data."""

import hashlib
import json
import math
from pathlib import Path
import platform
import sys
import tempfile
import time
import wave


def model_root():
    bases = [Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)), Path(sys.executable).parent]
    bases.append(Path(__file__).resolve().parents[3] / "models/weights")
    for base in bases:
        for candidate in (base / "models", base):
            if (candidate / "whisper-small/manifest.json").is_file() and (candidate / "yolo11s-seg/manifest.json").is_file():
                return candidate
    if build_variant() == "lite":
        return None
    raise FileNotFoundError("Both bundled models (Whisper small and YOLO11) are required")


def build_variant():
    """"full" bundles the models; "lite" downloads them on demand."""
    inventory = Path(getattr(sys, "_MEIPASS", "")) / "build-inventory.json"
    if getattr(sys, "frozen", False) and inventory.is_file():
        return json.loads(inventory.read_text(encoding="utf-8")).get("variant", "full")
    return "full"


def run(report_path):
    from freestyle_video_player import __version__
    result = {"version": __version__, "platform": platform.platform(), "architecture": platform.machine(),
              "frozen": bool(getattr(sys, "frozen", False)), "passed": False, "checks": {}}
    checks = result["checks"]
    try:
        from freestyle_video_player.adapters.mpv import MpvPlayer
        player = MpvPlayer(None, headless=True, hwdec="no")
        checks["libmpv"] = player.api_version
        checks["libmpv_path"] = player.library_path
        if getattr(sys, "frozen", False) and not Path(player.library_path).resolve().is_relative_to(Path(sys._MEIPASS).resolve()):
            player.close()
            raise ValueError("Self-test requires bundled libmpv, not a system installation")
        player.close()
        from freestyle_video_player.adapters.speech import Silero, validate_model
        from freestyle_video_player.adapters.detection import PresenceDetector
        import numpy as np
        from PIL import Image
        models = model_root()
        checks["variant"] = build_variant()
        checks["silero_probability"] = Silero().probability(np.zeros(512, dtype=np.float32))
        if models is None:
            # Lite build: models are downloaded later. Check that the pinned
            # catalog is complete and that both inference runtimes load.
            from freestyle_video_player.adapters import model_store
            import ctranslate2
            import onnxruntime
            checks["model_catalog"] = {name: model_store.download_size(name) for name in model_store.catalog()}
            if set(checks["model_catalog"]) != {"whisper-small", "yolo11s-seg"}:
                raise ValueError("Incomplete model download catalog")
            checks["runtimes"] = {"ctranslate2": ctranslate2.__version__, "onnxruntime": onnxruntime.__version__}
        else:
            checks["whisper_digest"] = validate_model(models / "whisper-small")
            detector = PresenceDetector(models / "yolo11s-seg")
            checks["yolo_confidence"] = detector.score(Image.new("RGB", (640, 640)), [0, 0, 1, 1])
            del detector
        if not all(math.isfinite(checks[name]) and 0 <= checks[name] <= 1 for name in ("silero_probability", "yolo_confidence") if name in checks):
            raise ValueError("Model inference returned invalid confidence")
        from freestyle_video_player.workers.probe import run_worker_probe
        checks["spawn"] = run_worker_probe()
        from freestyle_video_player.application.worker_service import WorkerService
        from freestyle_video_player.workers.stt import stt_main
        import av
        with tempfile.TemporaryDirectory(prefix="freestyle-self-test-") as directory:
            folder = Path(directory)
            audio = folder / "silence.wav"
            with wave.open(str(audio), "wb") as target:
                target.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                target.writeframes(b"\0\0" * 8000)
            if models is not None:
                worker = WorkerService(stt_main)
                try:
                    worker.request({"op": "transcribe", "job": {"id": "self-test", "audio_file": str(audio),
                        "audio_sha256": hashlib.sha256(audio.read_bytes()).hexdigest(),
                        "model_path": str(models / "whisper-small"), "language": "en"}})
                    deadline = time.monotonic() + 120
                    while time.monotonic() < deadline:
                        messages = worker.poll()
                        terminal = next((value for value in messages if value["kind"] in ("stt_result", "stt_error", "worker_error")), None)
                        if terminal:
                            if terminal["kind"] != "stt_result":
                                raise RuntimeError(terminal.get("message", "Speech worker failed"))
                            checks["speech_cpu_inference"] = {key: terminal["result"][key] for key in ("compute_type", "device", "elapsed_seconds")}
                            break
                        time.sleep(.02)
                    else:
                        raise TimeoutError("Speech worker self-test timed out")
                finally:
                    worker.close()
            video = folder / "encoder.mp4"
            with av.open(str(video), "w") as container:
                stream = container.add_stream("libx264", rate=10)
                stream.width = stream.height = 32
                stream.pix_fmt = "yuv420p"
                for _ in range(2):
                    frame = av.VideoFrame.from_ndarray(np.zeros((32, 32, 3), dtype=np.uint8), format="rgb24")
                    for packet in stream.encode(frame):
                        container.mux(packet)
                for packet in stream.encode():
                    container.mux(packet)
            with av.open(str(video)) as container:
                count = sum(1 for _ in container.decode(video=0))
            if count != 2:
                raise ValueError("Bundled encoder/decoder roundtrip failed")
            checks["h264_frames"] = count
            av.codec.Codec("aac", "w")
            checks["aac_encoder"] = True
        from PySide6.QtCore import QCoreApplication, QLibraryInfo, QTranslator
        app = QCoreApplication.instance() or QCoreApplication([])
        from PySide6 import QtMultimedia
        checks["qt_multimedia"] = QtMultimedia.__name__
        base = Path(getattr(sys, "_MEIPASS", "")) / "qt-translations"
        for code in ("es", "ru"):
            translator = QTranslator(app)
            if not (translator.load("qtbase_" + code, str(base)) or
                    translator.load("qtbase_" + code, QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath))):
                raise ValueError("Missing Qt translations: " + code)
        from freestyle_video_player.application.i18n import catalog
        if any(not entry.get(code) for entry in catalog().values() for code in ("en", "es")):
            raise ValueError("Incomplete application translations")
        checks["translations"] = ["ru", "en", "es"]
        result["passed"] = True
    except Exception as error:
        result["error"] = str(error)
    report = Path(report_path)
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0 if result["passed"] else 2
