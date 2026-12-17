# Internal processing prototype. Public distribution still requires ADR-009.
import os
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, copy_metadata

root = Path(SPECPATH).parents[1]
native = Path(os.environ["FVP_NATIVE_DIR"])
inventory = Path(os.environ["FVP_NATIVE_INVENTORY"])
binaries = [(str(path), "native") for path in native.iterdir() if path.suffix.lower() == ".dll"]
binaries += collect_dynamic_libs("ctranslate2")
notices = [(str(path), "native/notices") for path in native.iterdir()
           if path.is_file() and path.suffix.lower() in (".txt", ".md", ".license")]

a = Analysis(
    [str(root / "src/freestyle_video_player/__main__.py")],
    pathex=[str(root / "src")],
    binaries=binaries,
    datas=[(str(inventory), "."), *notices,
           *[(str(path), "freestyle_video_player/adapters/migrations") for path in (root / "src/freestyle_video_player/adapters/migrations").glob("*.sql")],
           (str(root / "src/freestyle_video_player/data/tricks.json"), "freestyle_video_player/data"),
           *collect_data_files("faster_whisper", includes=["assets/*.onnx"]),
           *copy_metadata("faster-whisper"), *copy_metadata("ctranslate2"),
           *([(os.environ["FVP_SPEECH_MODEL"], "models/whisper-small")] if os.environ.get("FVP_SPEECH_MODEL") else []),
           *([(os.environ["FVP_DETECTOR_MODEL"], "models/yolo11s-seg")] if os.environ.get("FVP_DETECTOR_MODEL") else [])],
    hiddenimports=[],
    hookspath=[],
    excludes=["PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtWebEngineCore", "pytest", "torch", "ultralytics", "onnx"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [], exclude_binaries=True, name="FreestyleVideoPlayer",
    icon=str(root / "packaging/icons/freestyle-icon.ico"), debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
    console=True,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="FreestyleVideoPlayer")
