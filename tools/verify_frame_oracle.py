"""Decode authored media and check picture IDs, PTS and lossless RGB hashes.

This reader does not use the generator's barcode writer or production timeline.
"""

import argparse
import binascii
from fractions import Fraction
import hashlib
import json
from pathlib import Path

import av


def read_picture_id(image):
    payload = bytearray(6)
    for index in range(48):
        rgb = image.getpixel((19 + index * 6, 142))
        bit = int(sum(rgb) >= 3 * 128)
        payload[index // 8] |= bit << (7 - index % 8)
    if payload[0] != 0xf5 or int.from_bytes(payload[-2:], "big") != binascii.crc_hqx(payload[:4], 0):
        raise ValueError("Frame picture ID checksum failed")
    return int.from_bytes(payload[1:4], "big")


def verify(path):
    path = Path(path)
    oracle = json.loads(path.read_text(encoding="utf-8"))
    results = []
    for fixture in oracle["fixtures"]:
        media = path.parent / fixture["file_name"]
        if hashlib.sha256(media.read_bytes()).hexdigest() != fixture["sha256"]:
            raise ValueError(f"Fixture hash mismatch: {media.name}")
        base = Fraction(*fixture["time_base"])
        count, picture_types = 0, set()
        with av.open(str(media)) as container:
            for frame in container.decode(video=0):
                if count >= len(fixture["frames"]):
                    raise ValueError("Unexpected additional decoded frame")
                expected = fixture["frames"][count]
                image = frame.to_image()
                if read_picture_id(image) != expected["ordinal"]:
                    raise ValueError(f"Picture identity/order mismatch: {media.name}/{count}")
                if frame.pts is None or frame.pts * frame.time_base != expected["pts"] * base:
                    raise ValueError(f"PTS mismatch: {media.name}/{count}")
                if frame.duration * frame.time_base != expected["duration"] * base:
                    raise ValueError(f"Frame duration mismatch: {media.name}/{count}")
                if expected["rgb_sha256"] and hashlib.sha256(image.tobytes()).hexdigest() != expected["rgb_sha256"]:
                    raise ValueError(f"Lossless RGB mismatch: {media.name}/{count}")
                if frame.is_corrupt:
                    raise ValueError(f"Corrupt authored frame: {media.name}/{count}")
                picture_types.add(int(frame.pict_type))
                count += 1
        if count != len(fixture["frames"]):
            raise ValueError(f"Missing frames: {media.name}: {count}")
        if fixture["fixture_id"] == "cfr60_bframes" and 3 not in picture_types:
            raise ValueError("The B-frame fixture contains no decoded B-frames")
        results.append({"fixture_id": fixture["fixture_id"], "verified_frames": count,
                        "picture_types": sorted(picture_types)})
    return {"passed": True, "scope": "fixture integrity only; not player/Windows/export acceptance", "fixtures": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("oracle", type=Path)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    report = verify(args.oracle)
    payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(payload, encoding="utf-8")
    print(payload)


if __name__ == "__main__":
    main()
