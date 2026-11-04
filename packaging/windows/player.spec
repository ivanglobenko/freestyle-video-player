# Internal M2 clip prototype. Public distribution still requires ADR-009.
import os
from pathlib import Path

root = Path(SPECPATH).parents[1]
native = Path(os.environ["FVP_NATIVE_DIR"])
inventory = Path(os.environ["FVP_NATIVE_INVENTORY"])
binaries = [(str(path), "native") for path in native.iterdir() if path.suffix.lower() == ".dll"]
notices = [(str(path), "native/notices") for path in native.iterdir()
           if path.is_file() and path.suffix.lower() in (".txt", ".md", ".license")]

a = Analysis(
    [str(root / "src/freestyle_video_player/__main__.py")],
    pathex=[str(root / "src")],
    binaries=binaries,
    datas=[(str(inventory), "."), *notices,
           (str(root / "src/freestyle_video_player/adapters/migrations/0001_core.sql"), "freestyle_video_player/adapters/migrations")],
    hiddenimports=[],
    hookspath=[],
    excludes=["PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtWebEngineCore", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [], exclude_binaries=True, name="FreestyleVideoPlayer",
    debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
    console=True,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="FreestyleVideoPlayer")
