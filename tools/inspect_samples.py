"""Read local samples and write a probe/decode report; never alter input media.

Development helper only. Requires PyAV; contact sheets also require Pillow.
This is not the application's media adapter or a Windows performance test.
"""

import argparse
from collections import Counter
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import platform

import av


def fraction(value):
    return str(value) if value is not None else None


def inspect(path, output, make_sheet):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    report = {
        "file_name": path.name,
        "size_bytes": path.stat().st_size,
        "sha256": digest.hexdigest(),
        "streams": [],
        "decode_error": None,
    }
    thumbnails = []
    # Decoder threads log outside the calling Python thread.
    with av.logging.Capture(local=False) as logs:
        with av.open(str(path)) as container:
            report.update(
                format=container.format.name,
                container_duration_us=container.duration,
                container_start_us=container.start_time,
            )
            states = {}
            video = container.streams.video[0]
            video_start = Fraction(video.start_time or 0) * video.time_base
            duration = (
                Fraction(video.duration) * video.time_base
                if video.duration is not None
                else Fraction(container.duration or 0, av.time_base)
            )
            targets = [duration * Fraction(i, 9) for i in range(9)]
            next_target = 0
            for stream in container.streams:
                context = stream.codec_context
                info = {
                    "index": stream.index,
                    "type": stream.type,
                    "codec": context.name,
                    "profile": context.profile,
                    "time_base": fraction(stream.time_base),
                    "start_pts": stream.start_time,
                    "duration_ticks": stream.duration,
                    "declared_frames": stream.frames,
                }
                if stream.type == "video":
                    info.update(
                        width=context.width,
                        height=context.height,
                        pixel_format=context.format.name,
                        average_rate=fraction(stream.average_rate),
                        base_rate=fraction(stream.base_rate),
                        sample_aspect_ratio=fraction(stream.sample_aspect_ratio),
                    )
                elif stream.type == "audio":
                    info.update(sample_rate=context.sample_rate, channels=context.channels)
                report["streams"].append(info)
                if stream.type in ("video", "audio"):
                    states[stream.index] = {
                        "decoded_frames": 0,
                        "first_pts": None,
                        "last_pts": None,
                        "missing_pts": 0,
                        "pts_deltas": Counter(),
                        "frame_durations": Counter(),
                        "interlaced_frames": 0,
                        "key_frame_ordinals": [],
                        "samples": 0,
                    }
            try:
                selected = [s for s in container.streams if s.type in ("audio", "video")]
                for packet in container.demux(*selected):
                    state = states[packet.stream.index]
                    for frame in packet.decode():
                        ordinal = state["decoded_frames"]
                        state["decoded_frames"] += 1
                        if frame.pts is None:
                            state["missing_pts"] += 1
                        else:
                            if state["last_pts"] is not None:
                                state["pts_deltas"][frame.pts - state["last_pts"]] += 1
                            if state["first_pts"] is None:
                                state["first_pts"] = frame.pts
                            state["last_pts"] = frame.pts
                        state["frame_durations"][frame.duration] += 1
                        if packet.stream.type == "audio":
                            state["samples"] += frame.samples
                        else:
                            state["interlaced_frames"] += int(frame.interlaced_frame)
                            if frame.key_frame:
                                state["key_frame_ordinals"].append(ordinal)
                            if ordinal == 0:
                                state["first_frame_color"] = {
                                    "primaries": frame.color_primaries,
                                    "transfer": frame.color_trc,
                                    "colorspace": frame.colorspace,
                                    "range": frame.color_range,
                                    "rotation": frame.rotation,
                                }
                            relative = (
                                Fraction(frame.pts) * frame.time_base - video_start
                                if frame.pts is not None else None
                            )
                            if make_sheet and relative is not None and next_target < len(targets):
                                if relative >= targets[next_target]:
                                    picture = frame.to_image()
                                    picture.thumbnail((640, 360))
                                    thumbnails.append((float(relative), ordinal, picture))
                                    next_target += 1
            except av.FFmpegError as error:
                report["decode_error"] = str(error)
            for info in report["streams"]:
                if info["index"] in states:
                    info["decode"] = states[info["index"]]
    report["decoder_log_count"] = len(logs)
    report["decoder_logs"] = [list(row) for row in logs[:100]]
    if make_sheet and thumbnails:
        from PIL import Image, ImageDraw

        sheet = Image.new("RGB", (1920, 3 * 400), "#181818")
        draw = ImageDraw.Draw(sheet)
        for index, (seconds, ordinal, picture) in enumerate(thumbnails):
            x, y = (index % 3) * 640, (index // 3) * 400
            sheet.paste(picture, (x, y + 28))
            draw.text((x + 8, y + 8), f"{seconds:.3f}s | frame {ordinal}", fill="white")
        sheet.save(output / (path.name + ".jpg"), quality=90)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path, nargs="+")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--contact-sheets", action="store_true")
    args = parser.parse_args()
    inputs = [path.resolve(strict=True) for path in args.inputs]
    output = args.output.resolve()
    # Keep generated files away from every input directory.
    if any(output == path.parent or path.parent in output.parents for path in inputs):
        parser.error("Output must be outside input media directories")
    output.mkdir(parents=True, exist_ok=True)
    av.logging.set_level(av.logging.WARNING)
    report = {
        "schema_version": 1,
        "platform": platform.platform(),
        "python": platform.python_version(),
        "pyav": av.__version__,
        "libraries": av.library_versions,
        "scope": "Linux probe and full sequential A/V decode; no Windows/playback claims",
        "files": [inspect(path, output, args.contact_sheets) for path in inputs],
    }
    report_path = output / "sample-inspection.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(report_path)
    for item in report["files"]:
        print(item["file_name"], item["sha256"], "decode_error=", item["decode_error"])


if __name__ == "__main__":
    main()
