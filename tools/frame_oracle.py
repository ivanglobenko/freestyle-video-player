"""Author small deterministic media with independent frame IDs and PTS schedules.

No application/domain imports are allowed here: expected timestamps and picture
identities are written from the authored schedule, before decoding the result.
"""

import argparse
import binascii
from fractions import Fraction
import hashlib
import json
from pathlib import Path

import av
from PIL import Image, ImageDraw, ImageFont, __version__ as pillow_version


def picture(ordinal):
    image = Image.new("RGB", (320, 180), (25 + ordinal % 70, 42, 63))
    draw = ImageDraw.Draw(image)
    for x in range(0, 320, 16):
        top = 70 + (x // 16 * 7 + ordinal * 3) % 36
        draw.rectangle((x, top, x + 15, 110), fill=(45, 110 + ordinal % 90, 140))
    draw.text((16, 15), f"F{ordinal:06d}", font=ImageFont.load_default(size=30), fill="white")
    payload = b"\xf5" + ordinal.to_bytes(3, "big")
    payload += binascii.crc_hqx(payload, 0).to_bytes(2, "big")
    for index in range(48):
        bit = payload[index // 8] >> (7 - index % 8) & 1
        x = 16 + index * 6
        draw.rectangle((x, 130, x + 5, 157), fill="white" if bit else "black")
    return image


def write_fixture(output, name, pts, base, final_duration, compressed=False):
    extension = ".mp4" if compressed else ".mkv"
    path = output / (name + extension)
    expected = []
    durations = [b - a for a, b in zip(pts, pts[1:])] + [final_duration]
    duration_by_pts = dict(zip(pts, durations))
    # Exclusive creation prevents accidental overwriting, including media originals.
    with path.open("xb") as target:
        with av.open(target, "w", format="mp4" if compressed else "matroska") as container:
            stream = container.add_stream("libx264" if compressed else "ffv1", rate=60 if compressed else 25)
            stream.width, stream.height = 320, 180
            stream.pix_fmt = "yuv420p" if compressed else "bgr0"
            stream.time_base = stream.codec_context.time_base = base
            if compressed:
                stream.options = {"crf": "12", "preset": "veryfast",
                                  "x264-params": "keyint=12:min-keyint=12:scenecut=0:bframes=2:b-adapt=0"}
            else:
                stream.options = {"level": "3"}
            for ordinal, timestamp in enumerate(pts):
                image = picture(ordinal)
                expected.append({"ordinal": ordinal, "pts": timestamp, "duration": durations[ordinal],
                                 "rgb_sha256": hashlib.sha256(image.tobytes()).hexdigest() if not compressed else None})
                frame = av.VideoFrame.from_image(image)
                frame.pts, frame.time_base, frame.duration = timestamp, base, durations[ordinal]
                for packet in stream.encode(frame):
                    packet.duration = duration_by_pts[packet.pts]
                    container.mux(packet)
            for packet in stream.encode():
                packet.duration = duration_by_pts[packet.pts]
                container.mux(packet)
    return {"fixture_id": name, "file_name": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "time_base": [base.numerator, base.denominator], "end_pts": pts[-1] + final_duration,
            "codec": "h264" if compressed else "ffv1", "lossless_rgb": not compressed,
            "frames": expected}


def generate(output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise FileExistsError("Выберите пустой каталог для эталонных файлов")
    cfr = list(range(0, 2400, 40))
    vfr = [0]
    pattern = (499, 17, 16, 60, 40, 33, 17, 16)
    for index in range(71):
        vfr.append(vfr[-1] + pattern[index % len(pattern)])
    fixtures = [
        write_fixture(output, "cfr25_lossless", cfr, Fraction(1, 1000), 40),
        write_fixture(output, "vfr_lossless", vfr, Fraction(1, 1000), 40),
        write_fixture(output, "offset_lossless", [15000 + i * 40 for i in range(48)], Fraction(1, 1000), 40),
        write_fixture(output, "cfr60_bframes", [i * 1000 for i in range(120)], Fraction(1, 60000), 1000, True),
    ]
    report = {"schema_version": 1, "kind": "authored_frame_oracle", "pyav": av.__version__,
              "pillow": pillow_version, "libraries": av.library_versions,
              "scope": "Authored expectations; no application indexing/rounding functions used",
              "fixtures": fixtures}
    path = output / "oracle.json"
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(generate(args.output))


if __name__ == "__main__":
    main()
