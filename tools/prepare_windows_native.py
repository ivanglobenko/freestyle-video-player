"""Fetch a pinned libmpv build with its GitHub asset digest for Windows CI."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from urllib.request import Request, urlopen

REPOSITORY = "shinchiro/mpv-winbuild-cmake"
RELEASE = "20261107"


def choose_asset(metadata):
    candidates = [asset for asset in metadata["assets"]
                  if re.fullmatch(r"mpv-dev-x86_64-\d{8}-git-[a-f0-9]+\.7z", asset["name"])]
    if len(candidates) != 1:
        raise ValueError("Expected exactly one baseline x86_64 libmpv archive")
    return candidates[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--release", default=RELEASE)
    parser.add_argument("--sha256", help="Expected archive SHA-256 if the GitHub asset has no digest")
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
    (native / "native-provenance.json").write_text(json.dumps({"repository": REPOSITORY, "release": args.release,
        "url": asset["browser_download_url"], "archive_sha256": digest}, indent=2) + "\n", encoding="utf-8")
    print(native.resolve())


if __name__ == "__main__":
    main()
