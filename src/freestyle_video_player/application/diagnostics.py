"""Bounded in-memory measurements; a report is written after the UI exits."""

from freestyle_video_player.application.i18n import tr

from collections import deque
from dataclasses import asdict
import importlib.metadata
import json
import math
import os
from pathlib import Path
import platform
import tempfile
import time


def percentile(values, percent=95):
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(len(ordered) * percent / 100) - 1)]


def write_report(path: Path, report: dict, protected_sources=()):
    """Publish JSON atomically and never replace one of the opened source files."""
    path = Path(path).absolute()
    for source in protected_sources:
        source = Path(source)
        if source.resolve() == path.resolve() or (source.exists() and path.exists() and source.samefile(path)):
            raise ValueError(tr("Путь диагностики совпадает с исходным видео"))
    payload = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    staging = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".diagnostics-", suffix=".tmp", delete=False) as file:
            staging = Path(file.name)
            file.write(payload)
            file.flush()
            os.fsync(file.fileno())
        os.replace(staging, path)
    finally:
        if staging is not None:
            staging.unlink(missing_ok=True)


class Diagnostics:
    def __init__(self):
        self.started = time.monotonic()
        self.last_tick = self.started
        self.delays_ms = deque(maxlen=100_000)
        self.events = deque(maxlen=10_000)
        self.memory = deque(maxlen=10_000)
        self.last_memory = 0.0
        self.total_ticks = 0
        self.total_events = 0

    def tick(self, interval=0.01):
        now = time.monotonic()
        self.delays_ms.append(max(0.0, (now - self.last_tick - interval) * 1000))
        self.last_tick = now
        self.total_ticks += 1
        if now - self.last_memory >= 1:
            self.last_memory = now
            import psutil
            try:
                process = psutil.Process()
                info = process.memory_full_info()
                # USS on Linux, private commit on Windows; do not label either RSS.
                value = getattr(info, "private", getattr(info, "uss", None))
                self.memory.append({"at_s": now - self.started, "rss_bytes": info.rss,
                                    "private_or_uss_bytes": value,
                                    "system_available_bytes": psutil.virtual_memory().available})
            except (psutil.Error, OSError):
                pass

    def record(self, event):
        self.total_events += 1
        data = asdict(event)
        # Native log text can contain source paths. Keep it out of default reports.
        if event.kind == "log":
            data["value"] = {key: event.value[key] for key in ("prefix", "level")}
        data["at_s"] = time.monotonic() - self.started
        self.events.append(data)

    def report(self):
        versions = {}
        for name in ("PySide6-Essentials", "psutil", "av"):
            try:
                versions[name] = importlib.metadata.version(name)
            except importlib.metadata.PackageNotFoundError:
                pass
        return {
            "schema_version": 1, "scope": "prototype observations; not S01/S02 acceptance",
            "platform": platform.platform(), "python": platform.python_version(), "packages": versions,
            "elapsed_s": time.monotonic() - self.started,
            "ui_timer": {"interval_ms": 10, "total_ticks": self.total_ticks,
                         "retained_ticks": len(self.delays_ms), "p95_delay_ms": percentile(self.delays_ms),
                         "max_delay_ms": max(self.delays_ms, default=None), "samples_ms": list(self.delays_ms)},
            "events": list(self.events), "total_events": self.total_events,
            "memory_samples": list(self.memory),
            "not_verified": ["displayed_frame_identity", "av_sync", "4k60", "minimum_hardware", "windows_packaging"],
        }
