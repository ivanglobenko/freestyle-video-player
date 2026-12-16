"""CLI and frozen entry point; freeze_support precedes every GUI import."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
import multiprocessing
import os
from pathlib import Path
import sys

from freestyle_video_player import __version__


def default_data_dir():
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / "FreestyleVideoPlayer"


def log_uncaught_errors(data_dir):
    """A windowed build has no console: keep uncaught errors in logs/errors.log."""
    import traceback

    previous = sys.excepthook

    def hook(kind, value, trace):
        try:
            folder = Path(data_dir) / "logs"
            folder.mkdir(parents=True, exist_ok=True)
            log = folder / "errors.log"
            if log.is_file() and log.stat().st_size > 1024 * 1024:
                log.replace(folder / "errors.old.log")
            with log.open("a", encoding="utf-8") as stream:
                stream.write(f"--- {datetime.now(timezone.utc).isoformat()} {__version__}\n")
                stream.write("".join(traceback.format_exception(kind, value, trace)))
        except OSError:
            pass
        previous(kind, value, trace)

    sys.excepthook = hook


def main(argv=None):
    multiprocessing.freeze_support()
    # Redirected Windows streams otherwise use the active ANSI code page,
    # which cannot represent the localized help and JSON diagnostics.
    for stream in (sys.stdout, sys.stderr):
        configure = getattr(stream, "reconfigure", None)
        if configure is not None:
            configure(encoding="utf-8", errors="backslashreplace")
    parser = argparse.ArgumentParser(description="Freestyle Video Player — offline kayaking video review")
    parser.add_argument("media", nargs="*", help="Локальные видеофайлы (несколько — для --probe)")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--mpv-library", type=Path, help="Путь к x64 libmpv/mpv-2.dll")
    parser.add_argument("--hwdec", choices=("auto", "no"), default="auto")
    parser.add_argument("--data-dir", type=Path, default=default_data_dir())
    parser.add_argument("--diagnostics", type=Path, help="Локальный JSON-отчёт после закрытия окна")
    parser.add_argument("--worker-smoke", action="store_true", help="Spawn/JSON roundtrip без запуска GUI")
    parser.add_argument("--read-check", action="store_true", help="Step-by-step reading of the given camera files, as the two-camera dialog does")
    parser.add_argument("--self-test", type=Path, metavar="REPORT.json", help="Verify bundled runtimes/models without opening the GUI")
    parser.add_argument("--probe", action="store_true", help="Автоматическая проверка транспорта в видимом окне")
    parser.add_argument("--probe-multicam", action="store_true", help="Проверка двух камер на четырёх синтетических частях")
    parser.add_argument("--quit-after", type=float, help="Закрыть окно через N секунд (инструмент разработки)")
    args = parser.parse_args(argv)
    log_uncaught_errors(args.data_dir)
    is_probe = args.probe or args.probe_multicam
    if args.probe_multicam and (args.probe or len(args.media) != 4 or not args.diagnostics):
        parser.error("Для --probe-multicam нужны четыре части и --diagnostics REPORT.json")
    if args.probe_multicam and (args.data_dir / "Library/library.sqlite").exists():
        parser.error("Для --probe-multicam укажите новый каталог --data-dir")
    if args.self_test:
        from freestyle_video_player.application.self_test import run
        return run(args.self_test)
    if args.read_check:
        from freestyle_video_player.workers.read_check import run_read_check
        return run_read_check(args.media, sys.stdout)
    if args.worker_smoke:
        from freestyle_video_player.workers.probe import run_worker_probe
        try:
            result = run_worker_probe()
        except (OSError, RuntimeError, ValueError, TimeoutError, EOFError) as error:
            print(json.dumps({"passed": False, "error": str(error)}, ensure_ascii=False))
            return 2
        print(json.dumps({"passed": True, **result}, ensure_ascii=False))
        return 0
    if args.probe and (not args.media or not args.diagnostics):
        parser.error("Для --probe нужны видеофайлы и --diagnostics REPORT.json")
    if args.quit_after is not None and (not math.isfinite(args.quit_after) or args.quit_after <= 0):
        parser.error("--quit-after должен быть положительным")
    inputs = []
    if is_probe:
        # Hash before entering the event loop; opening a video in normal UI never waits on this.
        for value in args.media:
            path = Path(value)
            item = {"file_name": path.name}
            try:
                item["size_bytes"] = path.stat().st_size
                digest = hashlib.sha256()
                with path.open("rb") as source:
                    for chunk in iter(lambda: source.read(1024 * 1024), b""):
                        digest.update(chunk)
                item["sha256"] = digest.hexdigest()
            except OSError as error:
                item["input_error"] = str(error)
            inputs.append(item)
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtGui import QIcon, QSurfaceFormat
    from PySide6.QtWidgets import QApplication
    from freestyle_video_player.ui.window import PlayerWindow

    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    if sys.platform == "darwin":
        surface_format = QSurfaceFormat()
        surface_format.setVersion(3, 2)
        surface_format.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
        QSurfaceFormat.setDefaultFormat(surface_format)
    app = QApplication([sys.argv[0]])
    app.setApplicationName("FreestyleVideoPlayer")
    app.setApplicationVersion(__version__)
    from importlib.resources import files
    app.setWindowIcon(QIcon(str(files("freestyle_video_player").joinpath("data/icon.svg"))))
    window = PlayerWindow(args.data_dir, library=args.mpv_library, hwdec=args.hwdec,
                          enable_clips=not args.probe, restore_session=not args.media and not is_probe,
                          show_onboarding=not is_probe)
    window.show()
    probe_outcome = {}
    if is_probe:
        def finish(passed, results):
            probe_outcome.update(passed=passed, results=results)
            window.close()

        if args.probe_multicam:
            from freestyle_video_player.ui.multicam_probe import MulticamProbe
            window.probe = MulticamProbe(window, args.media, finish, args.diagnostics.parent)
        else:
            from freestyle_video_player.ui.probe import PlayerProbe
            window.probe = PlayerProbe(window, args.media, finish)
    elif args.media:
        QTimer.singleShot(0, lambda: window.open_videos(args.media))
    if args.quit_after:
        QTimer.singleShot(round(args.quit_after * 1000), window.close)
    app.exec()
    if is_probe and "passed" not in probe_outcome:
        probe_outcome.update(passed=False, error="Проверка прервана до завершения")
    if args.diagnostics:
        report = window.diagnostics.report()
        report.update(app_version=__version__, created_at=datetime.now(timezone.utc).isoformat(),
                      hwdec_requested=args.hwdec, probe=probe_outcome or None, inputs=inputs)
        if window.backend:
            report["mpv_client_api"] = getattr(window.backend, "api_version", "unknown")
            report["mpv_runtime"] = getattr(window.backend, "runtime_version", "unknown")
        try:
            from freestyle_video_player.application.diagnostics import write_report
            write_report(args.diagnostics, report, [*args.media, *window.opened_sources])
        except (OSError, ValueError) as error:
            print(f"Не удалось записать диагностику: {error}", file=sys.stderr)
            return 2
    return 0 if not is_probe or probe_outcome.get("passed") else 2


if __name__ == "__main__":
    raise SystemExit(main())
