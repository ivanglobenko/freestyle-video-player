"""Compare production seek previews to sequential decode on local source files.

This checks PyAV frame selection, not native mpv rendering or Windows latency.
Sources are read only. Index artifacts and JSON reports are local and gitignored.
"""

import argparse
import hashlib
import json
from pathlib import Path
import platform
import random
import time

import av

from freestyle_video_player.adapters.files import identify
from freestyle_video_player.adapters.frame_index import BinaryIndex
from freestyle_video_player.adapters.media import _decode_ordinal, index_source


def file_hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def check(path, cache):
    started = time.monotonic()
    before = file_hash(path)
    metadata = list(index_source(path, identify(path), cache))[-1]["metadata"]
    count = metadata["frame_count"]
    targets = set([0, min(1, count - 1), min(2, count - 1), count - 1])
    targets.update(random.Random(42).sample(range(count), min(count, 12)))
    reference = {}
    with av.open(str(path)) as container:
        stream = container.streams.video[0]
        stream.codec_context.thread_count = 2
        for ordinal, frame in enumerate(container.decode(stream)):
            if ordinal in targets:
                reference[ordinal] = {"sha256": hashlib.sha256(frame.to_image().tobytes()).hexdigest(),
                                      "pts": frame.pts, "time_base": str(frame.time_base)}
    comparisons = []
    with BinaryIndex(metadata) as index:
        for ordinal in sorted(targets):
            frame = _decode_ordinal(path, metadata, ordinal, lambda: False)
            actual = {"sha256": hashlib.sha256(frame.to_image().tobytes()).hexdigest(),
                      "pts": frame.pts, "time_base": str(frame.time_base)}
            if actual != reference[ordinal]:
                raise ValueError(f"Frame mismatch: {path.name}/{ordinal}")
            comparisons.append({"ordinal": ordinal, **actual, "flags": index.record(ordinal)[2]})
    if file_hash(path) != before or metadata["sha256"] != before:
        raise ValueError("Source hash changed")
    return {"file_name": path.name, "sha256": before, "source_unchanged": True,
            "frame_count": count, "stream_index": metadata["stream_index"],
            "time_base": metadata["time_base"], "comparisons": comparisons,
            "elapsed_seconds": time.monotonic() - started}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("media", type=Path, nargs="+")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    report = {"passed": True, "scope": "PyAV selection only; same decoder, sequential reference",
              "python": platform.python_version(), "system": platform.system(), "pyav": av.__version__,
              "libraries": av.library_versions, "sources": []}
    for source in args.media:
        result = check(source, args.output / "cache")
        report["sources"].append(result)
        print(f"{source.name}: {len(result['comparisons'])} matching pictures / {result['frame_count']} indexed", flush=True)
    (args.output / "media-verification.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
