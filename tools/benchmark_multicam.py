"""Local two-camera CPU preview benchmark. Never modifies the source files.

Run with QT_QPA_PLATFORM=offscreen for a render/transport benchmark, or xcb
for a visible desktop. This cannot certify a different GPU/driver/OS.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import time

import av
import psutil
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QHBoxLayout, QWidget

from freestyle_video_player.adapters.mpv import MpvPlayer
from freestyle_video_player.application.multicam import MulticamController
from freestyle_video_player.application.player import PlayerController
from freestyle_video_player.domain.clips import rational
from freestyle_video_player.domain.multicam import track_from_recordings
from freestyle_video_player.ui.software_video_surface import SoftwareVideoSurface


def digest(path):
    value = hashlib.sha256()
    with path.open('rb') as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b''):
            value.update(chunk)
    return value.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('media', nargs=2, type=Path)
    parser.add_argument('--report', required=True, type=Path)
    parser.add_argument('--seconds', type=float, default=8.)
    parser.add_argument('--preview-width', type=int, default=1280)
    parser.add_argument('--fps', type=int, default=30)
    args = parser.parse_args()
    if not 1 <= args.seconds <= 60 or not 64 <= args.preview_width <= 4096 or not 1 <= args.fps <= 120:
        parser.error('Invalid duration, width or FPS')
    tracks, sources = [], []
    for supplied in args.media:
        path = supplied.resolve(strict=True)
        with av.open(str(path)) as container:
            stream = container.streams.video[0]
            duration = stream.duration * stream.time_base if stream.duration else container.duration / av.time_base
            sources.append({'name': path.name, 'width': stream.width, 'height': stream.height,
                'fps': float(stream.average_rate or stream.base_rate or 0), 'codec': stream.codec_context.name,
                'sha256': digest(path)})
        tracks.append(track_from_recordings([{'path': str(path), 'identity': {'path': str(path)},
                                             'duration': rational(duration)}]))
    app = QApplication([])
    root = QWidget()
    root.resize(3840, 1080)
    layout = QHBoxLayout(root)
    surfaces = [SoftwareVideoSurface((args.preview_width, round(args.preview_width * 9 / 16)), args.fps) for _ in range(2)]
    for surface in surfaces:
        layout.addWidget(surface)
    ports = [MpvPlayer(None, hwdec='no', software_rendering=True) for _ in range(2)]
    for surface, port in zip(surfaces, ports):
        # Measure video without depending on a host sound server. The normal
        # application/native acceptance probe separately exercises audio.
        port.command(('set', 'ao', 'null'), 0)
        surface.attach_player(port)
    controller = MulticamController([PlayerController(port) for port in ports])
    controller.set_project({'tracks': tracks, 'offset': [0, 1]})
    root.show()
    process = psutil.Process()
    start, playing_at, start_position = time.monotonic(), None, None
    cpu_at, delays, last, error = None, [], start, None
    timer = QTimer()
    def tick():
        nonlocal playing_at, start_position, cpu_at, last, error
        try:
            now = time.monotonic()
            if playing_at is not None:
                delays.append(max(0., (now - last) * 1000 - 20))
            last = now
            controller.tick()
            for camera, surface in enumerate(surfaces):
                surface.setVisible(controller.present[camera])
            if controller.error:
                raise RuntimeError(controller.error)
            if playing_at is None and not controller.waiting:
                controller.play()
                playing_at, start_position = now, controller.position
                cpu = process.cpu_times()
                cpu_at = cpu.user + cpu.system
            if playing_at is not None and now - playing_at >= args.seconds:
                app.quit()
            if now - start > args.seconds + 15:
                raise TimeoutError('Playback did not become ready')
        except Exception as exception:
            error = str(exception)
            app.quit()
    timer.timeout.connect(tick)
    timer.start(20)
    try:
        app.exec()
        cpu = process.cpu_times()
        elapsed = time.monotonic() - playing_at if playing_at else 0
        result = {'scope': 'local two-engine software presentation; no physical Windows/Intel acceptance',
            'qpa': os.environ.get('QT_QPA_PLATFORM'), 'error': error, 'sources': sources,
            'wall_s': elapsed, 'timeline_advanced_s': controller.position - (start_position or 0),
            'cpu_percent_one_core': (cpu.user + cpu.system - cpu_at) / elapsed * 100 if elapsed else None,
            'ui_delay_p95_ms': sorted(delays)[round((len(delays) - 1) * .95)] if delays else None,
            'ui_delay_max_ms': max(delays, default=None), 'sync': controller.metrics,
            'renders': [surface.performance_metrics() for surface in surfaces],
            'players': [c.state.properties for c in controller.controllers],
            'logs': list(controller.logs)}
        for source, path in zip(sources, args.media):
            if source['sha256'] != digest(path):
                raise RuntimeError('Source file changed')
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding='utf-8')
        print(json.dumps({key: result[key] for key in ('error', 'wall_s', 'timeline_advanced_s',
            'cpu_percent_one_core', 'ui_delay_p95_ms', 'sync', 'renders')}))
        return 1 if error else 0
    finally:
        timer.stop()
        controller.close()
        root.close()


if __name__ == '__main__':
    raise SystemExit(main())
