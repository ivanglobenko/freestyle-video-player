"""Join camera parts into one verified timeline MP4 without changing sources."""

from fractions import Fraction
import math
import os
from pathlib import Path

import av
import numpy as np

from freestyle_video_player.application.i18n import tr
from freestyle_video_player.adapters.export import DecodeMismatch
from freestyle_video_player.adapters.files import assert_identity
from freestyle_video_player.domain.clips import rational
from freestyle_video_player.domain.multicam import seconds


def resolve_multicam(plan, checkpoint, fast=True):
    from freestyle_video_player.adapters.export import resolve_window
    from freestyle_video_player.adapters.multicam_repository import observed_span
    base = Fraction(1, 90000)
    begin, end = seconds(plan["pair"]["begin"]), seconds(plan["pair"]["end"])
    parts, mapped, pts, has_audio = [], [], [], False
    end_pts = round((end - begin) / base)
    for span in plan["spans"]:
        checkpoint()
        clip = {"observed": observed_span(span), "bounds": span.get("bounds")}
        part = resolve_window({"source": span["source"], "clip": clip}, checkpoint, fast)
        offset = seconds(span["timeline_start"]) - seconds(span["part"]["origin"]) - begin
        local = []
        for value in part["pts"]:
            at = round((value * Fraction(*part["time_base"]) + offset) / base)
            at = max(0, at) if pts or local else 0
            if at >= end_pts or (pts or local) and at <= (local[-1] if local else pts[-1]):
                raise ValueError(tr("Времена кадров частей перекрываются или фрагмент слишком короткий"))
            local.append(at)
        pts.extend(local)
        mapped.append(local)
        parts.append(part)
        with av.open(span["source"]["path"]) as source:
            has_audio |= bool(source.streams.audio)
    return {**{key: value for key, value in parts[0].items() if key not in ("pts", "end_pts", "start", "end", "time_base")},
            "time_base": rational(base), "start": [0, 1], "end": rational(end_pts * base), "end_pts": end_pts,
            "pts": pts, "parts": parts, "part_pts": mapped, "has_audio": has_audio,
            "requested_duration": rational(end - begin), "fast": all(part.get("fast") for part in parts)}


def encode_multicam(plan, resolved, output, checkpoint, progress):
    base = Fraction(*resolved["time_base"])
    begin, end = seconds(plan["pair"]["begin"]), seconds(plan["pair"]["end"])
    output_pts = resolved["pts"]
    durations = {pts: (output_pts[index + 1] if index + 1 < len(output_pts) else resolved["end_pts"]) - pts
                 for index, pts in enumerate(output_pts)}
    count, audio_cursor, silence_samples = 0, 0, 0
    rate, layout = 48000, "stereo"
    with av.open(str(output), "w", format="mp4", options={"movflags": "+faststart"}) as target:
        video_out = target.add_stream("libx264", rate=Fraction(*resolved["rate"]))
        video_out.width, video_out.height, video_out.pix_fmt = resolved["width"], resolved["height"], "yuv420p"
        video_out.time_base = video_out.codec_context.time_base = base
        video_out.sample_aspect_ratio = Fraction(*resolved["sar"])
        video_out.codec_context.thread_count = 2
        video_out.options = {"crf": "18", "preset": "veryfast", "threads": "2", "bf": "0"}
        for name, value in resolved["color"].items():
            setattr(video_out.codec_context, name, value)
        audio_out = target.add_stream("aac", rate=rate) if resolved["has_audio"] else None
        if audio_out:
            audio_out.layout, audio_out.bit_rate = layout, 192000

        def write_audio(values):
            nonlocal audio_cursor
            checkpoint()
            if not values.shape[1]:
                return
            frame = av.AudioFrame.from_ndarray(values, format="fltp", layout=layout)
            frame.pts, frame.time_base, frame.sample_rate = audio_cursor, Fraction(1, rate), rate
            audio_cursor += frame.samples
            for packet in audio_out.encode(frame):
                target.mux(packet)

        def fill_audio(until):
            nonlocal silence_samples
            while audio_out and audio_cursor < until:
                size = min(4096, until - audio_cursor)
                write_audio(np.zeros((2, size), dtype=np.float32))
                silence_samples += size

        for span, part, mapped in zip(plan["spans"], resolved["parts"], resolved["part_pts"]):
            checkpoint()
            assert_identity(span["source"]["path"], span["source"]["identity"])
            part_base = Fraction(*part["time_base"])
            origin = seconds(span["part"]["origin"])
            left, right = seconds(span["begin"]) + origin, seconds(span["end"]) + origin
            offset = seconds(span["timeline_start"]) - origin - begin
            expected = dict(zip(part["pts"], mapped))
            part_count, audio_done = 0, False
            stop_sample = round((right + offset) * rate)
            with av.open(span["source"]["path"]) as source:
                video = source.streams.video[0]
                video.codec_context.thread_count = 2
                audio = source.streams.audio[0] if source.streams.audio else None
                resampler = av.AudioResampler(format="fltp", layout=layout, rate=rate) if audio else None
                stream_start = video.start_time * video.time_base if video.start_time is not None else origin
                if left - 2 > stream_start:
                    source.seek(int((left - 2) / video.time_base), stream=video, backward=True)

                def converted_audio(frames):
                    for converted in frames:
                        checkpoint()
                        if converted.pts is None:
                            raise ValueError(tr("Аудио без времени нельзя синхронно сохранить"))
                        at = converted.pts * converted.time_base
                        first = max(0, math.ceil((left - at) * rate))
                        last = min(converted.samples, math.ceil((right - at) * rate))
                        if last <= first:
                            continue
                        start_sample = round((at + Fraction(first, rate) + offset) * rate)
                        first += max(0, audio_cursor - start_sample)
                        if first >= last:
                            continue
                        fill_audio(max(0, start_sample))
                        available = min(last - first, stop_sample - audio_cursor)
                        if available > 0:
                            write_audio(converted.to_ndarray()[:, first:first + available].copy())

                for packet in source.demux([video] + ([audio] if audio else [])):
                    checkpoint()
                    for frame in packet.decode():
                        checkpoint()
                        if packet.stream.index == video.index:
                            if frame.pts is None:
                                raise ValueError(tr("Нельзя точно сохранить участок с кадрами без времени"))
                            ticks = frame.pts * frame.time_base / part_base
                            if ticks.denominator != 1 or int(ticks) not in expected:
                                if part["pts"][0] < ticks < part["pts"][-1]:  # a frame not in the list
                                    raise DecodeMismatch(tr("Декодер иначе восстановил выбранный диапазон"))
                                continue
                            if part_count >= len(part["pts"]) or int(ticks) != part["pts"][part_count] or frame.is_corrupt:
                                raise DecodeMismatch(tr("Декодер иначе восстановил выбранный диапазон"))
                            at = expected[int(ticks)]
                            if part["rotation"]:
                                frame = av.VideoFrame.from_image(frame.to_image().rotate(part["rotation"], expand=True))
                            frame = frame.reformat(width=video_out.width, height=video_out.height, format="yuv420p")
                            frame.pts, frame.time_base, frame.pict_type, frame.duration = at, base, 0, durations[at]
                            for encoded in video_out.encode(frame):
                                encoded.duration = durations[encoded.pts]
                                target.mux(encoded)
                            count += 1
                            part_count += 1
                            if count == 1 or count % 16 == 0:
                                progress(count / len(output_pts))
                        elif audio_out:
                            if frame.pts is None or frame.is_corrupt:
                                raise ValueError(tr("Аудио без времени нельзя синхронно сохранить"))
                            if frame.pts * frame.time_base >= right:
                                audio_done = True
                                continue
                            if any(channel.name == "NONE" for channel in frame.layout.channels):
                                if len(frame.layout.channels) not in (1, 2):
                                    raise ValueError(tr("Для многоканального звука нужна указанная схема каналов"))
                                pts, time_base, sample_rate = frame.pts, frame.time_base, frame.sample_rate
                                frame = av.AudioFrame.from_ndarray(frame.to_ndarray(), format=frame.format.name,
                                    layout="mono" if len(frame.layout.channels) == 1 else "stereo")
                                frame.pts, frame.time_base, frame.sample_rate = pts, time_base, sample_rate
                            converted_audio(resampler.resample(frame))
                    if part_count == len(part["pts"]) and (audio is None or audio_done):
                        break
                if resampler:
                    converted_audio(resampler.resample(None))
                if part_count != len(part["pts"]):
                    raise DecodeMismatch(tr("Не все выбранные кадры удалось сохранить"))
            fill_audio(stop_sample)
            assert_identity(span["source"]["path"], span["source"]["identity"])
        for packet in video_out.encode():
            packet.duration = durations[packet.pts]
            target.mux(packet)
        if audio_out:
            fill_audio(round((end - begin) * rate))
            for packet in audio_out.encode():
                target.mux(packet)
    with Path(output).open("r+b") as target:
        os.fsync(target.fileno())
    return {"samples": audio_cursor, "start": [0, 1] if audio_cursor else None,
            "end": rational(Fraction(audio_cursor, rate)) if audio_cursor else None,
            "silence_samples": silence_samples}
