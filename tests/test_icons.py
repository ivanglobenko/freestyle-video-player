"""Stage 5: one application icon for the window, the Windows exe/installer/shortcuts and the macOS bundle."""
from pathlib import Path
import tarfile

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
ICONS = ROOT / "packaging/icons"


def test_application_svg_is_the_new_design():
    design = (ROOT / "docs/design/ui-redesign/icon/freestyle-icon.svg").read_bytes()
    assert (ROOT / "src/freestyle_video_player/data/icon.svg").read_bytes() == design


def test_windows_ico_has_all_sizes_and_macos_icns_is_built():
    ico = Image.open(ICONS / "freestyle-icon.ico")
    assert {(16, 16), (32, 32), (256, 256)} <= set(ico.info["sizes"])
    assert (ICONS / "freestyle-icon.ico").read_bytes() == (ROOT / "docs/design/ui-redesign/icon/freestyle-icon.ico").read_bytes()
    icns = Image.open(ICONS / "freestyle-icon.icns")
    assert icns.format == "ICNS" and icns.size == (1024, 1024)


def test_exe_bundle_installer_and_shortcuts_use_the_icon():
    spec = (ROOT / "packaging/player.spec").read_text(encoding="utf-8")
    assert "icon=app_icon" in spec and 'icon=str(icons / "freestyle-icon.icns")' in spec
    assert "freestyle-icon.ico" in (ROOT / "packaging/windows/player.spec").read_text(encoding="utf-8")
    installer = (ROOT / "packaging/windows/installer.iss").read_text(encoding="utf-8")
    assert "SetupIconFile=..\\icons\\freestyle-icon.ico" in installer
    assert (ROOT / "packaging/windows" / "../icons/freestyle-icon.ico").resolve().is_file()
    shortcuts = [line for line in installer.splitlines() if line.startswith('Name: "{')]
    assert len(shortcuts) == 2 and all('IconFilename: "{app}\\FreestyleVideoPlayer.exe"' in line for line in shortcuts)


def test_source_archive_keeps_the_icons(tmp_path, monkeypatch):
    from tools import build_release
    monkeypatch.setattr(build_release, "ROOT", ROOT)
    added = []

    class Archive:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def add(self, item, arcname, filter):
            if Path(item).name != "packaging":
                return
            for path in sorted(Path(item).rglob("*")):
                member = tarfile.TarInfo(arcname + "/" + path.relative_to(item).as_posix())
                member.type = tarfile.DIRTYPE if path.is_dir() else tarfile.REGTYPE
                if filter(member):
                    added.append(member.name)

    monkeypatch.setattr(build_release.tarfile, "open", Archive)
    build_release.source_archive(tmp_path)
    assert {"freestyle-video-player/packaging/icons/freestyle-icon.ico",
            "freestyle-video-player/packaging/icons/freestyle-icon.icns"} <= set(added)


@pytest.mark.qt
def test_window_icon_loads(qapp):
    from importlib.resources import files
    from PySide6.QtGui import QIcon
    icon = QIcon(str(files("freestyle_video_player").joinpath("data/icon.svg")))
    assert not icon.isNull() and not icon.pixmap(64, 64).isNull()
