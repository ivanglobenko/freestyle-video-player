"""Step-by-step diagnosis of reading camera files, as the two-camera dialog does.

``FreestyleVideoPlayer --read-check FILE...`` reads each file in a spawned
worker (like the dialog) and reports every step with its elapsed time. A step
that does not finish within ``step_timeout`` is reported as stuck.
"""

import json
import multiprocessing as mp
import time


def _step(sender, name, **extra):
    sender.send_bytes(json.dumps({"step": name, "at": time.monotonic(), **extra}, default=str).encode())


def _check_child(sender, paths):
    try:
        import av
        from freestyle_video_player.adapters.files import identify
        from freestyle_video_player.workers.multicam import probe_recording
        from freestyle_video_player.workers.playlist import recording

        _step(sender, "worker_started", pyav=av.__version__)
        for path in paths:
            try:
                _step(sender, "identify", path=path)
                identify(path)
                _step(sender, "creation_time", path=path)
                recording(path)
                _step(sender, "open", path=path)
                with av.open(str(path)) as container:
                    streams = [{"type": s.type, "codec": s.codec_context.name, "duration": s.duration}
                               for s in container.streams]
                    info = {"format": container.format.name, "duration": container.duration, "streams": streams}
                _step(sender, "opened", path=path, info=info)
                _step(sender, "probe", path=path)
                result = probe_recording(path)
                _step(sender, "done", path=path, duration=result["duration"], recorded_at=result["recorded_at"])
            except Exception as error:  # report and continue with the next file
                _step(sender, "error", path=path, error=f"{type(error).__name__}: {error}")
        _step(sender, "finished")
    finally:
        sender.close()


def run_read_check(paths, out, step_timeout=90.0):
    """Writes one JSON line per step to ``out``; returns 0 if all files were read."""
    context = mp.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    child = context.Process(target=_check_child, args=(sender, [str(path) for path in paths]),
                            name="fvp-read-check")
    started = time.monotonic()
    child.start()
    sender.close()
    last, failed = {"step": "spawn"}, False
    try:
        while True:
            if not receiver.poll(step_timeout):
                out.write(json.dumps({"stuck": last, "waited_s": step_timeout}, ensure_ascii=False) + "\n")
                return 2
            try:
                event = json.loads(receiver.recv_bytes())
            except EOFError:
                out.write(json.dumps({"worker_exited": child.exitcode, "after": last}, ensure_ascii=False) + "\n")
                return 2
            event["elapsed_s"] = round(event.pop("at") - started, 2)
            last = event
            failed |= event["step"] == "error"
            out.write(json.dumps(event, ensure_ascii=False) + "\n")
            out.flush()
            if event["step"] == "finished":
                return 1 if failed else 0
    finally:
        receiver.close()
        if child.is_alive():
            child.terminate()
            child.join(timeout=2)
