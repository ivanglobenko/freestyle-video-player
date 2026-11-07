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
    args = parser.parse_args()
    import av
    import numpy as np
    args.report.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="freestyle-native-probe-") as directory:
        folder = Path(directory)
        media = folder / "native-video.mp4"
        with av.open(str(media), "w") as container:
            stream = container.add_stream("libx264", rate=25)
            stream.width, stream.height, stream.pix_fmt = 320, 180, "yuv420p"
            for index in range(250):
                pixels = np.zeros((180, 320, 3), dtype=np.uint8)
                pixels[:, :, index % 3] = 80 + index % 170
                frame = av.VideoFrame.from_ndarray(pixels, format="rgb24")
                for packet in stream.encode(frame):
                    container.mux(packet)
            for packet in stream.encode():
                container.mux(packet)
        env = {**os.environ, "QT_QPA_PLATFORM": "cocoa" if sys.platform == "darwin" else "windows" if sys.platform == "win32" else "xcb"}
        subprocess.run([str(args.executable.resolve()), str(media), "--probe", "--hwdec", "no",
                        "--diagnostics", str(args.report.resolve()), "--data-dir", str(folder / "profile")],
                       env=env, cwd=folder, timeout=240, check=True)
        report = json.loads(args.report.read_text(encoding="utf-8"))
        if not report.get("probe", {}).get("passed"):
            raise RuntimeError("Native playback probe failed")


if __name__ == "__main__":
    main()
