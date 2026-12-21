import importlib.util
import json
from pathlib import Path
import subprocess
import struct
import sys
import zipfile

import pytest

from build_release import linux_packages
from prepare_windows_native import choose_asset, extract_vulkan_runtime, prepare_vulkan_runtime


def test_windows_download_chooses_baseline_dll_kit_and_rejects_ambiguity():
    assets = [{"name": value} for value in ("mpv-dev-x86_64-20261107-git-9028187538.7z",
        "mpv-dev-x86_64-v3-20261107-git-9028187538.7z", "mpv-x86_64-20261107-git-9028187538.7z")]
    assert choose_asset({"assets": assets}) == assets[0]
    with pytest.raises(ValueError):
        choose_asset({"assets": assets[1:]})
    with pytest.raises(ValueError):
        choose_asset({"assets": [assets[0], assets[0]]})


def test_windows_vulkan_loader_selects_x64_preserves_notice_and_refuses_overwrite(tmp_path):
    def pe(machine):
        data = bytearray(128)
        data[:2] = b"MZ"
        struct.pack_into("<I", data, 0x3c, 64)
        data[64:68] = b"PE\0\0"
        struct.pack_into("<H", data, 68, machine)
        return bytes(data)

    archive = tmp_path / "runtime.zip"
    with zipfile.ZipFile(archive, "w") as target:
        target.writestr("Runtime/x86/vulkan-1.dll", pe(0x14c))
        target.writestr("Runtime/x64/vulkan-1.dll", pe(0x8664))
        target.writestr("Runtime/VulkanRT-License.txt", "Runtime distribution license")
    native = tmp_path / "native"
    native.mkdir()
    extract_vulkan_runtime(archive, native)
    assert (native / "vulkan-1.dll").read_bytes() == pe(0x8664)
    assert (native / "VulkanRT-License.txt").read_text(encoding="utf-8") == "Runtime distribution license"
    with pytest.raises(FileExistsError):
        extract_vulkan_runtime(archive, native)
    with zipfile.ZipFile(archive, "w") as target:
        target.writestr("Runtime/x64/vulkan-1.dll", pe(0x14c))
        target.writestr("Runtime/VulkanRT-License.txt", "License")
    with pytest.raises(ValueError, match="x64 PE"):
        extract_vulkan_runtime(archive, native)
    assert (native / "vulkan-1.dll").read_bytes() == pe(0x8664)


def test_windows_provided_runtime_checks_pinned_hash_before_extracting(tmp_path, monkeypatch):
    archive = tmp_path / "runtime.zip"
    archive.write_bytes(b"replaced upstream archive")
    native = tmp_path / "native"
    native.mkdir()
    monkeypatch.setattr("prepare_windows_native.urlopen", lambda *args, **kwargs: pytest.fail("Provided archive must stay offline"))
    with pytest.raises(ValueError, match="checksum mismatch"):
        prepare_vulkan_runtime(tmp_path, native, archive)
    assert not list(native.iterdir())


@pytest.mark.skipif(sys.platform != "linux", reason="Debian package inspection requires Linux")
def test_linux_package_installs_a_launcher_and_preserves_bundled_layout(tmp_path):
    import shutil
    if not shutil.which("dpkg-deb"):
        pytest.skip("dpkg-deb not installed")
    # Packaging contract fixture, not an application runtime acceptance build.
    bundle = tmp_path / "FreestyleVideoPlayer"
    (bundle / "_internal/models").mkdir(parents=True)
    (bundle / "FreestyleVideoPlayer").write_text("fixture executable\n")
    (bundle / "FreestyleVideoPlayer").chmod(0o755)
    (bundle / "_internal/models/fixture.txt").write_text("model layout marker")
    output, work = tmp_path / "out", tmp_path / "work"
    output.mkdir()
    work.mkdir()
    linux_packages(bundle, output, work)
    package = next(output.glob("*.deb"))
    extracted = tmp_path / "installed"
    subprocess.run(["dpkg-deb", "-x", str(package), str(extracted)], check=True)
    assert (extracted / "opt/freestyle-video-player/_internal/models/fixture.txt").read_text(encoding="utf-8") == "model layout marker"
    assert '"$@"' in (extracted / "usr/bin/freestyle-video-player").read_text(encoding="utf-8")
    assert (extracted / "usr/share/applications/freestyle-video-player.desktop").is_file()
    assert (extracted / "usr/share/icons/hicolor/scalable/apps/freestyle-video-player.svg").is_file()
    assert not (extracted / "home").exists()


def test_native_self_test_writes_failure_report_when_engine_is_missing(tmp_path, monkeypatch):
    from freestyle_video_player.application.self_test import run
    from freestyle_video_player.adapters import mpv
    monkeypatch.setattr(mpv, "resolve_library", lambda *args: (_ for _ in ()).throw(mpv.BackendUnavailable("missing-test-engine")))
    report = tmp_path / "report.json"
    assert run(report) == 2
    assert json.loads(report.read_text(encoding="utf-8"))["error"] == "missing-test-engine"


def test_workflow_describes_all_native_targets_and_checks_installed_apps():
    if importlib.util.find_spec("yaml") is None:
        pytest.skip("YAML checker not installed")
    import yaml
    root = Path(__file__).resolve().parents[1]
    workflow = yaml.safe_load((root / ".github/workflows/build-installers.yml").read_text(encoding="utf-8"))
    assert workflow["jobs"]["installers"]["strategy"]["matrix"]["include"] == "${{ fromJSON(needs.platforms.outputs.matrix) }}"
    targets = json.loads((root / ".github/installer-targets.json").read_text(encoding="utf-8"))
    assert {target["id"] for target in targets} == {"windows-x64", "macos-arm64", "linux-x64"}
    assert workflow["permissions"] == {"contents": "read"}
    commands = "\n".join(step.get("run", "") for step in workflow["jobs"]["installers"]["steps"])
    assert "--self-test" in commands and "run_native_probe.py" in commands


def test_release_notes_link_each_installer_as_its_own_file():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    from release_notes import notes
    names = ["FreestyleVideoPlayer-1.2.3-windows-x64-setup.exe", "FreestyleVideoPlayer-1.2.3-windows-x64-offline-setup.exe",
             "FreestyleVideoPlayer-1.2.3-macos-arm64.dmg", "FreestyleVideoPlayer-1.2.3-macos-arm64-offline.dmg",
             "freestyle-video-player_1.2.3_amd64.deb", "freestyle-video-player-offline_1.2.3_amd64.deb",
             "FreestyleVideoPlayer-1.2.3-linux-x86_64.tar.gz", "FreestyleVideoPlayer-1.2.3-linux-x86_64-offline.tar.gz",
             "FreestyleVideoPlayer-1.2.3-source.tar.gz", "SHA256SUMS.txt"]
    text = notes("1.2.3", names)
    base = "https://github.com/ivanglobenko/freestyle-video-player/releases/download/v1.2.3/"
    for name in names[:8]:
        assert f"]({base}{name})" in text
    assert "source.tar.gz" not in text
    rows = [line for line in text.splitlines() if line.startswith("| ") and "/releases/" in line]
    assert len(rows) == 4 and "offline" not in rows[0].split("|")[2] and "offline" in rows[0].split("|")[3]
