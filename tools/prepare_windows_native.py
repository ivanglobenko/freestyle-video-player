"""Fetch a pinned libmpv build with its GitHub asset digest for Windows CI."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
from urllib.request import Request, urlopen
import zipfile

REPOSITORY = "shinchiro/mpv-winbuild-cmake"
RELEASE = "20261107"
VULKAN_VERSION = "1.4.363.0"
VULKAN_URL = f"https://sdk.lunarg.com/sdk/download/{VULKAN_VERSION}/windows/vulkan-runtime-components.zip"
VULKAN_SHA256 = "a25a927aa8b9f0371048f1861cf88ac3b9bc9b1fb332c42d897c8ab32695769a"


def choose_asset(metadata):
    candidates = [asset for asset in metadata["assets"]
                  if re.fullmatch(r"mpv-dev-x86_64-\d{8}-git-[a-f0-9]+\.7z", asset["name"])]
    if len(candidates) != 1:
        raise ValueError("Expected exactly one baseline x86_64 libmpv archive")
    return candidates[0]


def extract_vulkan_runtime(archive, native):
    """Copy the x64 loader and its notices without installing a system runtime."""
    native = Path(native)
    with zipfile.ZipFile(archive) as source:
        loaders = [name for name in source.namelist() if name.lower().endswith("/x64/vulkan-1.dll")]
        notices = [name for name in source.namelist() if name.lower().endswith("/vulkanrt-license.txt")]
        if len(loaders) != 1 or len(notices) != 1:
            raise ValueError("Expected exactly one x64 Vulkan loader and runtime license")
        binary = source.read(loaders[0])
        offset = struct.unpack_from("<I", binary, 0x3c)[0] if len(binary) >= 64 and binary[:2] == b"MZ" else -1
        if (offset < 0 or len(binary) < offset + 6 or binary[offset:offset + 4] != b"PE\0\0" or
                struct.unpack_from("<H", binary, offset + 4)[0] != 0x8664):
            raise ValueError("Vulkan loader must be an x64 PE binary")
        for name, content in (("vulkan-1.dll", binary), ("VulkanRT-License.txt", source.read(notices[0]))):
            with (native / name).open("xb") as target:
                target.write(content)
    return hashlib.sha256(binary).hexdigest()


def prepare_vulkan_runtime(output, native, supplied=None):
    archive = Path(supplied) if supplied else output / (f"VulkanRT-X64-{VULKAN_VERSION}-Components.zip")
    if supplied is None:
        request = Request(VULKAN_URL, headers={"User-Agent": "FreestyleVideoPlayer-build"})
        with urlopen(request, timeout=60) as source, archive.open("xb") as target:
            shutil.copyfileobj(source, target)
    digest = hashlib.sha256()
    with archive.open("rb") as source:
        for block in iter(lambda: source.read(4 * 1024 * 1024), b""):
            digest.update(block)
    if digest.hexdigest() != VULKAN_SHA256:
        raise ValueError("Vulkan runtime archive checksum mismatch")
    loader_sha = extract_vulkan_runtime(archive, native)
    return {"version": VULKAN_VERSION, "url": VULKAN_URL,
            "archive_sha256": VULKAN_SHA256, "loader_sha256": loader_sha,
            "input_kind": "provided-archive" if supplied else "download"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--release", default=RELEASE)
    parser.add_argument("--sha256", help="Expected archive SHA-256 if the GitHub asset has no digest")
    parser.add_argument("--vulkan-archive", type=Path, help="Official runtime ZIP; pinned SHA-256 is still required")
    args = parser.parse_args()
    headers = {"User-Agent": "FreestyleVideoPlayer-build"}
    if os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = "Bearer " + os.environ["GITHUB_TOKEN"]
    request = Request(f"https://api.github.com/repos/{REPOSITORY}/releases/tags/{args.release}", headers=headers)
    with urlopen(request, timeout=30) as response:
        metadata = json.load(response)
    asset = choose_asset(metadata)
    digest = args.sha256 or (asset.get("digest") or "").removeprefix("sha256:")
    if not re.fullmatch("[a-f0-9]{64}", digest):
        raise ValueError("An upstream archive SHA-256 is required")
    args.output.mkdir(parents=True, exist_ok=False)
    archive = args.output / asset["name"]
    actual = hashlib.sha256()
    with urlopen(asset["browser_download_url"], timeout=60) as source, archive.open("xb") as target:
        for block in iter(lambda: source.read(4 * 1024 * 1024), b""):
            target.write(block)
            actual.update(block)
    if actual.hexdigest() != digest:
        raise ValueError("libmpv archive checksum mismatch")
    sevenzip = shutil.which("7z") or r"C:\Program Files\7-Zip\7z.exe"
    extracted = args.output / "extracted"
    subprocess.run([sevenzip, "x", "-y", "-o" + str(extracted), str(archive)], check=True)
    native = args.output / "native"
    native.mkdir()
    for path in sorted(extracted.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix.lower() == ".dll":
            destination = native / path.name
        elif path.name.lower().startswith(("license", "copying", "copyright", "notice", "readme")):
            destination = native / ("-".join(path.relative_to(extracted).parts) + ".txt")
        else:
            continue
        if destination.exists():
            raise ValueError("Ambiguous native file: " + destination.name)
        shutil.copyfile(path, destination)
    if not list(native.glob("*.dll")):
        raise ValueError("libmpv archive contains no DLLs")
    # This libmpv imports vulkan-1.dll even when headless/OpenGL playback is
    # requested. Include the loader for PCs/CI without an installed GPU runtime.
    vulkan = prepare_vulkan_runtime(args.output, native, args.vulkan_archive)
    (native / "native-provenance.json").write_text(json.dumps({"repository": REPOSITORY, "release": args.release,
        "url": asset["browser_download_url"], "archive_sha256": digest, "vulkan_runtime": vulkan}, indent=2) + "\n", encoding="utf-8")
    print(native.resolve())


if __name__ == "__main__":
    main()
