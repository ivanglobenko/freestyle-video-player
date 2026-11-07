"""Original PCM spools and WAV publication; no microphone or inference imports."""

from freestyle_video_player.application.i18n import tr

import hashlib
import json
import os
from pathlib import Path
import struct

FORMATS = {"u8": (1, 8), "s16": (1, 16), "s32": (1, 32), "f32": (3, 32)}


def audio_format(value):
    rate, channels, kind = value["sample_rate"], value["channels"], value["sample_format"]
    if not isinstance(rate, int) or not 8000 <= rate <= 192000 or not isinstance(channels, int) or not 1 <= channels <= 8 or kind not in FORMATS:
        raise ValueError(tr("Неподдерживаемый формат записи"))
    return rate, channels, kind


def write_format(directory, value):
    audio_format(value)
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    staging = directory / "format.tmp"
    with staging.open("w", encoding="utf-8") as target:
        json.dump(value, target)
        target.flush()
        os.fsync(target.fileno())
    os.replace(staging, directory / "format.json")


def spool_to_wav(directory, target):
    directory, target = Path(directory), Path(target)
    value = json.loads((directory / "format.json").read_text(encoding="utf-8"))
    rate, channels, kind = audio_format(value)
    code, bits = FORMATS[kind]
    frame_bytes = channels * bits // 8
    size = (directory / "audio.pcm").stat().st_size
    size -= size % frame_bytes
    if not size or size > rate * frame_bytes * 65:
        raise ValueError(tr("Аудио пустое или превышает ограничение записи"))
    fmt = struct.pack("<HHIIHH", code, channels, rate, rate * frame_bytes, frame_bytes, bits)
    fact = b"fact" + struct.pack("<II", 4, size // frame_bytes) if code == 3 else b""
    header = b"fmt " + struct.pack("<I", len(fmt)) + fmt + fact + b"data" + struct.pack("<I", size)
    target.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    with target.open("xb") as output, (directory / "audio.pcm").open("rb") as source:
        prelude = b"RIFF" + struct.pack("<I", 4 + len(header) + size + size % 2) + b"WAVE" + header
        output.write(prelude)
        digest.update(prelude)
        remaining = size
        while remaining:
            chunk = source.read(min(1024 * 1024, remaining))
            if not chunk:
                raise ValueError(tr("PCM изменился во время сохранения"))
            output.write(chunk)
            digest.update(chunk)
            remaining -= len(chunk)
        if size % 2:
            output.write(b"\0")
            digest.update(b"\0")
        output.flush()
        os.fsync(output.fileno())
    return {"sha256": digest.hexdigest(), "frames": size // frame_bytes, "format": value,
            "size_bytes": target.stat().st_size}
