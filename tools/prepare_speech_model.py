"""Explicit online preparation of a local multilingual Whisper model; app stays offline."""

import argparse
import hashlib
import json
from pathlib import Path
from urllib.request import urlopen


def prepare(output, size="small"):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    repo = "Systran/faster-whisper-" + size
    with urlopen(f"https://huggingface.co/api/models/{repo}?blobs=true", timeout=30) as response:
        metadata = json.load(response)
    revision = metadata["sha"]
    wanted = {"model.bin", "config.json", "tokenizer.json", "vocabulary.json", "vocabulary.txt", "preprocessor_config.json", "README.md"}
    files = []
    for entry in metadata["siblings"]:
        name = entry["rfilename"]
        if name not in wanted:
            continue
        path = output / name
        staging = output / (name + ".download")
        expected = entry.get("lfs", {}).get("sha256")
        if not path.exists():
            print(f"Downloading {repo}@{revision[:8]}/{name}", flush=True)
            digest = hashlib.sha256()
            with urlopen(f"https://huggingface.co/{repo}/resolve/{revision}/{name}", timeout=60) as source, staging.open("wb") as target:
                for chunk in iter(lambda: source.read(4 * 1024 * 1024), b""):
                    target.write(chunk)
                    digest.update(chunk)
            if expected and digest.hexdigest() != expected:
                raise ValueError(f"Model hash mismatch: {name}")
            staging.replace(path)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if expected and digest != expected:
            raise ValueError(f"Existing model hash mismatch: {name}")
        if not expected:
            content = path.read_bytes()
            git_hash = hashlib.sha1(b"blob " + str(len(content)).encode() + b"\0" + content).hexdigest()
            if git_hash != entry["blobId"]:
                raise ValueError(f"Model metadata mismatch: {name}")
        files.append({"path": name, "size_bytes": path.stat().st_size, "sha256": digest})
    if not {"model.bin", "config.json", "tokenizer.json"}.issubset({item["path"] for item in files}):
        raise ValueError("Incomplete upstream model")
    manifest = {"schema_version": 1, "repository": repo, "revision": revision, "files": files,
                "license_url": "https://github.com/openai/whisper/blob/main/LICENSE"}
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Prepared offline model: {output}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--size", choices=("tiny", "base", "small"), default="small")
    args = parser.parse_args()
    prepare(args.output, args.size)
