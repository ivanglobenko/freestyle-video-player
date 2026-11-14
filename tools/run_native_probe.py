"""Exercise an installed native player using synthetic media, never user files."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--executable", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--multicam", action="store_true")
    args = parser.parse_args()
    import av
    import numpy as np
    args.report.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="freestyle-native-probe-") as directory:
        folder = Path(directory)
        from datetime import datetime, timedelta, timezone
        import hashlib
        media_files = []
        for file_index in range(4 if args.multicam else 1):
            media = folder / f"native-video-{file_index}.mp4"
            media_files.append(media)
            with av.open(str(media), "w") as container:
                if args.multicam:
                    camera, part = divmod(file_index, 2)
                    container.metadata["creation_time"] = (datetime(2020, 1, 2, tzinfo=timezone.utc)
                        + timedelta(seconds=part * 2 + camera)).isoformat()
                stream = container.add_stream("libx264", rate=25)
                stream.width, stream.height, stream.pix_fmt = 320, 180, "yuv420p"
                for index in range(50 if args.multicam else 250):
                    pixels = np.zeros((180, 320, 3), dtype=np.uint8)
                    if args.multicam:
                        pixels[:, :] = (180, 12, 12) if camera == 0 else (12, 180, 12)
                        pixels[:, (index * 5) % 300:(index * 5) % 300 + 8] = 230
                    else:
                        pixels[:, :, index % 3] = 80 + index % 170
                    frame = av.VideoFrame.from_ndarray(pixels, format="rgb24")
                    for packet in stream.encode(frame):
                        container.mux(packet)
                for packet in stream.encode():
                    container.mux(packet)
        before = {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in media_files}
        env = {**os.environ, "QT_QPA_PLATFORM": "cocoa" if sys.platform == "darwin" else "windows" if sys.platform == "win32" else "xcb"}
        subprocess.run([str(args.executable.resolve()), *map(str, media_files), "--probe-multicam" if args.multicam else "--probe", "--hwdec", "no",
                        "--diagnostics", str(args.report.resolve()), "--data-dir", str(folder / "profile")],
                       env=env, cwd=folder, timeout=240, check=True)
        report = json.loads(args.report.read_text(encoding="utf-8"))
        if not report.get("probe", {}).get("passed"):
            raise RuntimeError("Native playback probe failed")
        if before != {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in media_files}:
            raise RuntimeError("Native probe changed a source recording")


if __name__ == "__main__":
    main()
