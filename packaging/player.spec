"""Native build only: all three platforms include the same offline features."""
import json
import os
from pathlib import Path
import sys

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, copy_metadata

root = Path(SPECPATH).parent
config = json.loads(Path(os.environ["FVP_BUILD_CONFIG"]).read_text(encoding="utf-8"))
datas = [(str(root / "src/freestyle_video_player/data"), "freestyle_video_player/data"),
         (str(root / "src/freestyle_video_player/adapters/migrations"), "freestyle_video_player/adapters/migrations"),
         (config["inventory"], "."), (config["notices"], "notices"),
         *collect_data_files("faster_whisper", includes=["assets/*.onnx"])]
for model, directory in config["models"].items():
    folder = Path(directory)
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    entries = manifest["files"]
    names = set(entries) if isinstance(entries, dict) else {entry["path"] for entry in entries}
    for name in sorted(names | {"manifest.json", "LICENSE"}):
        path = folder / name
        if path.is_file():
            datas.append((str(path), "models/" + model))
from PySide6.QtCore import QLibraryInfo
for code in ("ru", "es"):
    path = Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)) / ("qtbase_" + code + ".qm")
    if not path.is_file():
        raise ValueError("Missing Qt translation: " + str(path))
    datas.append((str(path), "qt-translations"))
for name in ("faster-whisper", "ctranslate2", "onnxruntime", "tokenizers", "huggingface-hub"):
    datas += copy_metadata(name)
binaries = [(path, "native") for path in config["native_files"]]
binaries += collect_dynamic_libs("ctranslate2")
if sys.platform == "darwin":
    from PyInstaller.utils.hooks.qt import pyside6_library_info
    # PySide6 6.10 links the Darwin permission handlers into QtCore.abi3.so;
    # the official wheels have no separate permissions plugin directory.
    # Also collect shared plugins if a custom Qt installation supplies them.
    # pyside-setup v6.10.3: sources/pyside6/PySide6/QtCore/CMakeLists.txt:282
    permission_plugins = pyside6_library_info.collect_plugins("permissions")
    binaries += permission_plugins
if sys.platform == "linux":
    from PyInstaller.depend.bindepend import resolve_library_path
    # libmpv links these even on X11. PyInstaller otherwise assumes the host
    # has a complete Wayland desktop and excludes them from dependency scans.
    # Keep GL/EGL dispatch and the actual graphics drivers on the host.
    for name in ("libwayland-client.so.0", "libwayland-cursor.so.0", "libwayland-egl.so.1"):
        path = resolve_library_path(name)
        if path is None:
            raise ValueError("Missing Linux platform library: " + name)
        binaries.append((path, "."))
a = Analysis([str(root / "src/freestyle_video_player/__main__.py")], pathex=[str(root / "src")],
             binaries=binaries, datas=datas, hiddenimports=["PySide6.QtSvg", "PySide6.QtMultimedia", "PySide6.QtOpenGLWidgets"],
             # Optional imports (fsspec → pandas → matplotlib/scipy) are pulled in
             # whenever they happen to be installed in the build environment.
             excludes=["PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtWebEngineCore", "pytest", "torch", "ultralytics", "onnx",
                       "pandas", "scipy", "matplotlib", "tkinter", "IPython", "sympy", "cv2", "torchvision", "polars", "pyarrow"],
             noarchive=False)
pyz = PYZ(a.pure)
# The application icon: .ico for the Windows exe (and its shortcuts), .icns for the macOS bundle.
icons = root / "packaging/icons"
app_icon = str(icons / ("freestyle-icon.icns" if sys.platform == "darwin" else "freestyle-icon.ico"))
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="FreestyleVideoPlayer", debug=False, icon=app_icon,
          bootloader_ignore_signals=False, strip=False, upx=False, console=sys.platform == "linux",
          target_arch=None, codesign_identity=config.get("codesign_identity"),
          entitlements_file=str(root / "packaging/macos/entitlements.plist") if sys.platform == "darwin" else None)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="FreestyleVideoPlayer")
if sys.platform == "darwin":
    app = BUNDLE(coll, name="FreestyleVideoPlayer.app", bundle_identifier="org.freestylevideoplayer.desktop",
                 icon=str(icons / "freestyle-icon.icns"),
                 info_plist={"CFBundleName": "Freestyle Video Player", "CFBundleShortVersionString": config["version"],
                             "NSHighResolutionCapable": True,
                             "NSMicrophoneUsageDescription": "Record voice notes for the training clips you select.",
                             "LSMinimumSystemVersion": "15.0", "CFBundleLocalizations": ["en", "ru", "es"]})
