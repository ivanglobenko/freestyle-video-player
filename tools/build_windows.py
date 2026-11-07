"""Build the internal Windows onedir player spike from an explicit native folder.

No binary download or global installation is performed. A build is not a public
release: native licenses/redistribution remain the ADR-009 release gate.
"""

import argparse
import ctypes
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import struct
import subprocess
import sys


def inventory(native):
    native = Path(native).resolve(strict=True)
    candidates = [path for path in native.iterdir()
                  if path.is_file() and path.name.lower() in ("mpv-2.dll", "libmpv-2.dll")]
    if len(candidates) != 1:
        raise ValueError("В native-dir нужна ровно одна mpv-2.dll или libmpv-2.dll")
    files = []
    for path in sorted(native.iterdir()):
        if not path.is_file() or path.suffix.lower() not in (".dll", ".txt", ".md", ".license"):
            continue
        if path.suffix.lower() == ".dll":
            with path.open("rb") as dll:
                header = dll.read(64)
                if len(header) < 64 or header[:2] != b"MZ":
                    raise ValueError(f"Не PE DLL: {path.name}")
                offset = struct.unpack_from("<I", header, 0x3c)[0]
                dll.seek(offset)
                pe = dll.read(6)
                if len(pe) < 6 or pe[:4] != b"PE\0\0" or struct.unpack_from("<H", pe, 4)[0] != 0x8664:
                    raise ValueError(f"Нужна DLL для x64: {path.name}")
        digest = hashlib.sha256()
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
        files.append({"file_name": path.name, "size_bytes": path.stat().st_size, "sha256": digest.hexdigest()})
    return {"schema_version": 1, "approved_for_public_distribution": False,
            "scope": "internal clips/voice/playlist/processing prototype; not full offline MVP", "files": files}, candidates[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native-dir", type=Path, required=True, help="libmpv x64 и DLL-зависимости в одном каталоге")
    parser.add_argument("--output-dir", type=Path, default=Path("dist"))
    parser.add_argument("--work-dir", type=Path, default=Path("artifacts/windows-build"))
    parser.add_argument("--speech-model", type=Path, help="Подготовленная локальная Whisper small с manifest.json")
    parser.add_argument("--detector-model", type=Path, help="Подготовленная локальная ONNX-модель с manifest.json")
    args = parser.parse_args()
    if sys.platform != "win32" or ctypes.sizeof(ctypes.c_void_p) != 8:
        parser.error("Этот Windows bundle собирается Python x64 на Windows; Linux не заменяет Windows-сборку")
    native = args.native_dir.resolve(strict=True)
    metadata, library = inventory(native)
    from freestyle_video_player.adapters.mpv import MpvPlayer
    # Check the actual loading chain before spending time freezing it.
    player = MpvPlayer(None, library=library, hwdec="no", headless=True)
    metadata["client_api"] = player.api_version
    player.close()
    metadata["python"] = platform.python_version()
    metadata["platform"] = platform.platform()
    metadata["packages"] = {name: importlib.metadata.version(name)
                            for name in ("PySide6-Essentials", "PySide6-Addons", "shiboken6", "psutil", "pyinstaller", "av", "Pillow", "faster-whisper", "ctranslate2", "onnxruntime", "numpy")}
    metadata["sqlite"] = __import__("sqlite3").sqlite_version
    if args.speech_model:
        from freestyle_video_player.adapters.speech import validate_model
        metadata["speech_model_digest"] = validate_model(args.speech_model)
    if args.detector_model:
        from freestyle_video_player.adapters.detection import validate_detector
        metadata["detector_model"] = validate_detector(args.detector_model)
    root = Path(__file__).resolve().parents[1]
    work = args.work_dir.resolve()
    work.mkdir(parents=True, exist_ok=True)
    report = work / "native-inventory.json"
    report.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    env = {**os.environ, "FVP_NATIVE_DIR": str(native), "FVP_NATIVE_INVENTORY": str(report)}
    env.pop("FVP_SPEECH_MODEL", None)
    env.pop("FVP_DETECTOR_MODEL", None)
    if args.speech_model:
        env["FVP_SPEECH_MODEL"] = str(args.speech_model.resolve())
    if args.detector_model:
        env["FVP_DETECTOR_MODEL"] = str(args.detector_model.resolve())
    subprocess.run([sys.executable, "-m", "PyInstaller", "--clean", "--noconfirm",
                    "--workpath", str(work / "pyinstaller"), "--distpath", str(args.output_dir.resolve()),
                    str(root / "packaging/windows/player.spec")], cwd=root, env=env, check=True)


if __name__ == "__main__":
    main()
