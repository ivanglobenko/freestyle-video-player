"""Build a distribution on its target OS; never cross-label a binary.

Variant "lite" (default) leaves the models out: the application downloads
them on demand (Settings → Models…). Variant "full" requires both prepared
models and bundles them for fully offline installation. Building does not install
anything on the host. Windows installer compilation uses an installed Inno Setup.
"""

import argparse
from datetime import datetime, timezone
import hashlib
from importlib import metadata
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tarfile

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "src"))
from freestyle_video_player import __version__


def sha(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for block in iter(lambda: source.read(4 * 1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def runtime_inputs(native, speech, detector, variant):
    from freestyle_video_player.adapters.speech import validate_model
    from freestyle_video_player.adapters.detection import validate_detector
    from freestyle_video_player.adapters.mpv import MpvPlayer
    if sys.platform == "win32":
        from build_windows import inventory
        report, library = inventory(native)
        native_files = [str(path.resolve()) for path in Path(native).glob("*.dll")]
        provenance = Path(native) / "native-provenance.json"
        if provenance.is_file():
            report["native_origin"] = json.loads(provenance.read_text(encoding="utf-8"))
    else:
        native = Path(native).resolve(strict=True)
        if not native.is_file():
            raise ValueError("--native must name the libmpv shared library on Linux/macOS")
        library, native_files = native, [str(native)]
        report = {"schema_version": 1, "files": [{"file_name": native.name, "sha256": sha(native), "size_bytes": native.stat().st_size}]}
    player = MpvPlayer(None, library=library, headless=True, hwdec="no")
    try:
        report["client_api"] = player.api_version
    finally:
        player.close()
    report["variant"] = variant
    if variant == "full":
        report["speech_model_digest"] = validate_model(speech)
        report["detector_model"] = validate_detector(detector)
    return report, native_files


def suffix(variant):
    return "-offline" if variant == "full" else ""


def source_archive(output):
    path = output / ("FreestyleVideoPlayer-" + __version__ + "-source.tar.gz")
    with tarfile.open(path, "w:gz") as archive:
        for relative in ("src", "tools", "packaging", "tests", "docs", ".github", "pyproject.toml", "README.md", "LICENSE", "NOTICE"):
            item = ROOT / relative
            if item.exists():
                def include(member):
                    if "__pycache__" in member.name or ".egg-info" in member.name or any(part in member.name for part in ("/fixtures/media", "/fixtures/generated")):
                        return None
                    allowed = {".py", ".md", ".json", ".toml", ".svg", ".ico", ".icns", ".yml", ".yaml", ".spec", ".iss", ".plist", ".desktop", ".txt", ".sql"}
                    if member.isdir() or (member.isfile() and (Path(member.name).suffix in allowed or Path(member.name).name in ("LICENSE", "NOTICE"))):
                        return member
                    return None
                archive.add(item, arcname="freestyle-video-player/" + relative, filter=include)
    return path


def notices(directory, native):
    directory.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / "LICENSE", directory / "LICENSE-freestyle-video-player.txt")
    packages = []
    for distribution in sorted(metadata.distributions(), key=lambda item: item.metadata["Name"].casefold()):
        name = distribution.metadata["Name"]
        packages.append({"name": name, "version": distribution.version,
                         "license_expression": distribution.metadata.get("License-Expression"),
                         "project_urls": distribution.metadata.get_all("Project-URL", [])})
        for item in distribution.files or []:
            if item.name.casefold().startswith(("license", "copying", "notice")) and ".dist-info" in str(item):
                source = distribution.locate_file(item)
                if source.is_file():
                    target = directory / name / str(item).split(".dist-info/", 1)[-1]
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(source, target)
    folder = Path(native) if Path(native).is_dir() else Path(native).parent
    for item in folder.iterdir():
        if item.is_file() and item.suffix.casefold() in (".txt", ".license", ".md"):
            target = directory / "native" / item.name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(item, target)
    write_json(directory / "build-environment.json", packages)
    (directory / "README.txt").write_text(
        "Freestyle Video Player: offline CPU distribution.\n"
        "Freestyle Video Player is licensed under GNU AGPL-3.0-or-later (LICENSE-freestyle-video-player.txt).\n"
        "See the accompanying source archive and build inventory for exact inputs.\n"
        "Python/package notices are included here; model provenance/licenses are next to each model.\n"
        "The YOLO model manifest declares AGPL-3.0; Whisper declares MIT.\n"
        "This build does not grant any additional rights over third-party components.\n", encoding="utf-8")


def windows_installer(bundle, output, variant="lite"):
    candidates = [shutil.which("iscc"), r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe", r"C:\Program Files\Inno Setup 6\ISCC.exe"]
    compiler = next((path for path in candidates if path and Path(path).is_file()), None)
    if compiler is None:
        raise ValueError("Inno Setup 6 (ISCC.exe) is required to build the Windows installer")
    subprocess.run([compiler, "/DAppVersion=" + __version__, "/DBundleDir=" + str(bundle),
                    "/DOutputDir=" + str(output), "/DVariantSuffix=" + suffix(variant), str(ROOT / "packaging/windows/installer.iss")], check=True)


def macos_dmg(app, output, work, identity, variant="lite"):
    resources = app / "Contents/Resources"
    for code, message in {"en": "Record voice notes for your selected training clips.",
                          "ru": "Запись голосовых заметок к выбранным фрагментам тренировки.",
                          "es": "Grabar notas de voz para los fragmentos de entrenamiento seleccionados."}.items():
        folder = resources / (code + ".lproj")
        folder.mkdir(exist_ok=True)
        (folder / "InfoPlist.strings").write_text('"NSMicrophoneUsageDescription" = ' + json.dumps(message, ensure_ascii=False) + ";\n", encoding="utf-8")
    subprocess.run(["codesign", "--force", "--deep", "--sign", identity or "-", "--entitlements",
                    str(ROOT / "packaging/macos/entitlements.plist"), str(app)], check=True)
    subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)], check=True)
    staging = work / "dmg"
    staging.mkdir()
    shutil.copytree(app, staging / app.name, symlinks=True)
    (staging / "Applications").symlink_to("/Applications")
    subprocess.run(["hdiutil", "create", "-volname", "Freestyle Video Player", "-srcfolder", str(staging),
                    "-ov", "-format", "UDZO", str(output / (f"FreestyleVideoPlayer-{__version__}-macos-{platform.machine()}{suffix(variant)}.dmg"))], check=True)


def linux_packages(bundle, output, work, variant="lite"):
    archive_name = output / (f"FreestyleVideoPlayer-{__version__}-linux-{platform.machine()}{suffix(variant)}.tar.gz")
    with tarfile.open(archive_name, "w:gz") as archive:
        archive.add(bundle, arcname=bundle.name)
    if not shutil.which("dpkg-deb"):
        raise ValueError("dpkg-deb is required to build the Linux installer")
    staging = work / "deb"
    destination = staging / "opt/freestyle-video-player"
    shutil.copytree(bundle, destination, symlinks=True)
    (staging / "usr/bin").mkdir(parents=True)
    launcher = staging / "usr/bin/freestyle-video-player"
    launcher.write_text('#!/bin/sh\nexec /opt/freestyle-video-player/FreestyleVideoPlayer "$@"\n')
    launcher.chmod(0o755)
    desktop = staging / "usr/share/applications"
    desktop.mkdir(parents=True)
    shutil.copyfile(ROOT / "packaging/linux/freestyle-video-player.desktop", desktop / "freestyle-video-player.desktop")
    icons = staging / "usr/share/icons/hicolor/scalable/apps"
    icons.mkdir(parents=True)
    shutil.copyfile(ROOT / "src/freestyle_video_player/data/icon.svg", icons / "freestyle-video-player.svg")
    docs = staging / "usr/share/doc/freestyle-video-player"
    docs.mkdir(parents=True)
    shutil.copyfile(ROOT / "LICENSE", docs / "copyright")
    control = staging / "DEBIAN"
    control.mkdir()
    architecture = {"x86_64": "amd64", "aarch64": "arm64"}[platform.machine()]
    (control / "control").write_text(
        f"Package: freestyle-video-player\nVersion: {__version__}\nArchitecture: {architecture}\n"
        "Maintainer: Freestyle Video Player contributors\nSection: video\nPriority: optional\n"
        "Depends: libc6 (>= 2.39), libgl1, libegl1, libglib2.0-0, libx11-6, libxkbcommon0, libxcb-cursor0\n"
        "Description: Offline kayaking video review, voice notes and clip export\n"
        + (" Includes the video engine and local speech/detection models.\n" if variant == "full" else
           " Includes the video engine; speech/detection models are downloaded on demand.\n"), encoding="utf-8")
    subprocess.run(["dpkg-deb", "--root-owner-group", "--build", str(staging),
                    str(output / (f"freestyle-video-player{suffix(variant)}_{__version__}_{architecture}.deb"))], check=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native", type=Path, required=True, help="Windows DLL folder, or Linux/macOS libmpv shared library")
    parser.add_argument("--speech-model", type=Path, default=ROOT / "models/weights/whisper-small")
    parser.add_argument("--detector-model", type=Path, default=ROOT / "models/weights/yolo11s-seg")
    parser.add_argument("--output", type=Path, default=ROOT / "dist/release")
    parser.add_argument("--work", type=Path, default=ROOT / "artifacts/release-build")
    parser.add_argument("--variant", choices=("lite", "full"), default="lite",
                        help="lite downloads models on demand; full bundles them")
    parser.add_argument("--codesign-identity")
    parser.add_argument("--bundle-only", action="store_true", help="Build and verify, without creating installers")
    args = parser.parse_args(argv)
    output, work = args.output.resolve(), args.work.resolve()
    # Isolate every invocation; never delete another build or existing user files.
    work.mkdir(parents=True, exist_ok=False)
    output.mkdir(parents=True, exist_ok=True)
    inventory, native_files = runtime_inputs(args.native, args.speech_model, args.detector_model, args.variant)
    if sys.platform in ("linux", "darwin"):
        # Preserve the name used by resolve_library, including when --native
        # is a symlink to a versioned library in an OS package manager.
        staging = work / "native"
        staging.mkdir()
        library = staging / ("libmpv.so.2" if sys.platform == "linux" else "libmpv.2.dylib")
        shutil.copyfile(native_files[0], library)
        native_files = [str(library)]
    inventory.update(version=__version__, created_at=datetime.now(timezone.utc).isoformat(),
                     platform=platform.platform(), architecture=platform.machine(),
                     features={"video": True, "notes": True, "speech": True, "detector": True, "languages": ["ru", "en", "es"],
                               "bundled_models": args.variant == "full"})
    report = work / "build-inventory.json"
    write_json(report, inventory)
    notice_dir = work / "notices"
    notices(notice_dir, args.native)
    config = {"version": __version__, "native_files": native_files, "inventory": str(report), "notices": str(notice_dir),
              "models": {"whisper-small": str(args.speech_model.resolve()), "yolo11s-seg": str(args.detector_model.resolve())}
                        if args.variant == "full" else {},
              "codesign_identity": args.codesign_identity}
    config_path = work / "config.json"
    write_json(config_path, config)
    subprocess.run([sys.executable, "-m", "PyInstaller", "--clean", "--noconfirm", "--workpath", str(work / "pyinstaller"),
                    "--distpath", str(work / "bundle"), str(ROOT / "packaging/player.spec")],
                   cwd=ROOT, env={**os.environ, "FVP_BUILD_CONFIG": str(config_path)}, check=True)
    bundle = work / "bundle/FreestyleVideoPlayer"
    executable = bundle / ("FreestyleVideoPlayer.exe" if sys.platform == "win32" else "FreestyleVideoPlayer")
    if sys.platform == "darwin":
        app = work / "bundle/FreestyleVideoPlayer.app"
        executable = app / "Contents/MacOS/FreestyleVideoPlayer"
    smoke_report = output / ("self-test-" + sys.platform + "-" + platform.machine() + suffix(args.variant) + ".json")
    smoke_environment = {key: value for key, value in os.environ.items()
                         if key not in ("LD_LIBRARY_PATH", "LD_PRELOAD", "DYLD_LIBRARY_PATH", "DYLD_FALLBACK_LIBRARY_PATH",
                                        "PYTHONPATH", "PYTHONHOME", "FVP_MPV_LIBRARY")}
    subprocess.run([str(executable), "--self-test", str(smoke_report)], cwd=work, timeout=180, check=True,
                   env={**smoke_environment, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"})
    if not json.loads(smoke_report.read_text(encoding="utf-8"))["passed"]:
        raise RuntimeError("Frozen application self-test failed")
    source_archive(output)
    if not args.bundle_only:
        if sys.platform == "win32":
            windows_installer(bundle, output, args.variant)
        elif sys.platform == "darwin":
            macos_dmg(app, output, work, args.codesign_identity, args.variant)
        else:
            linux_packages(bundle, output, work, args.variant)
    write_json(output / ("artifacts-" + sys.platform + "-" + platform.machine() + suffix(args.variant) + ".json"),
               {"version": __version__, "platform": sys.platform, "architecture": platform.machine(),
                "signed_identity": args.codesign_identity,
                "files": [{"name": path.name, "size_bytes": path.stat().st_size, "sha256": sha(path)}
                          for path in sorted(output.iterdir()) if path.is_file() and path.suffix != ".json"]})


if __name__ == "__main__":
    main()
