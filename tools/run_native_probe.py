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
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--executable", type=Path)
    target.add_argument("--source", action="store_true", help="Run the current Python package before building an installer")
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
            media = folder / (f"Камера {file_index // 2 + 1} часть {file_index % 2 + 1}.mp4" if args.multicam else f"native-video-{file_index}.mp4")
            media_files.append(media)
            with av.open(str(media), "w") as container:
                if args.multicam:
                    camera, part = divmod(file_index, 2)
                    container.metadata["creation_time"] = (datetime(2020, 1, 2, tzinfo=timezone.utc)
                        + timedelta(seconds=part * 4 + camera)).isoformat()
                stream = container.add_stream("libx264", rate=25)
                stream.width, stream.height, stream.pix_fmt = 320, 180, "yuv420p"
                for index in range(100 if args.multicam else 250):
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
        if args.multicam:
            # CI validates the output API and transitions even without a GPU.
            # It is explicitly not acceptance on a physical Intel adapter.
            env['FVP_GPU_SW'] = 'yes'
        args.report.unlink(missing_ok=True)
        command = [sys.executable, "-m", "freestyle_video_player"] if args.source else [str(args.executable.resolve())]
        completed = subprocess.run([*command, *map(str, media_files), "--probe-multicam" if args.multicam else "--probe", "--hwdec", "no",
                        "--diagnostics", str(args.report.resolve()), "--data-dir", str(folder / "profile")],
                       env=env, cwd=folder, timeout=240, check=False)
        if args.report.is_file():
            report = json.loads(args.report.read_text(encoding="utf-8"))
        else:
            report = {}
        proof = report.get("probe", {})
        results = proof.get("results", [])
        if completed.returncode or not proof.get("passed"):
            progress_file = args.report.parent / "multicam-progress.json"
            if not results and args.multicam and progress_file.is_file():
                results = [json.loads(progress_file.read_text(encoding="utf-8"))]
            evidence = [{key: result.get(key) for key in ("kind", "current_step", "last_pixel_check", "framebuffers",
                "camera_states", "visuals")} for result in results]
            print(json.dumps({"native_failure_evidence": evidence, "exit_code": completed.returncode}), flush=True)
            failures = [step for result in results for step in result.get("steps", []) if not step.get("passed")]
            raise RuntimeError("Native playback probe failed: " + json.dumps(failures, ensure_ascii=False))
        if args.multicam and (len(results) != 1 or results[0].get("kind") != "two-camera-installed-probe"
                or len(results[0].get("steps", [])) != 49 or not all(step.get("passed") for step in results[0]["steps"])
                or len(results[0].get("exported_videos", [])) != 2):
            raise RuntimeError("Incomplete two-camera acceptance report")
        if before != {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in media_files}:
            raise RuntimeError("Native probe changed a source recording")
        print(json.dumps({"native_probe": "two-camera" if args.multicam else "single-camera", "passed": True,
                          "step_counts": [len(result.get("steps", [])) for result in results],
                          "confirmed_positions": [result.get("confirmed_positions") for result in results],
                          "sources_unchanged": True}), flush=True)


if __name__ == "__main__":
    main()
