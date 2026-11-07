"""Treat damaged/open GOP pictures as unknown until a clean keyframe."""

import av


def checked_video(container, stream):
    previous_level = av.logging.get_level()
    av.logging.set_level(av.logging.ERROR)
    try:
        with av.logging.Capture(local=False) as logs:
            tainted = False
            for frame in container.decode(stream):
                damaged = bool(frame.is_corrupt or logs)
                logs.clear()
                if damaged:
                    tainted = True
                elif frame.key_frame:
                    tainted = False
                yield frame, damaged or tainted
    finally:
        av.logging.set_level(previous_level)
