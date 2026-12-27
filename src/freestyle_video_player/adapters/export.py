"""Local timestamp-resolved MP4 export; source files are read only."""

from freestyle_video_player.application.i18n import tr

from bisect import bisect_left, bisect_right
from fractions import Fraction
import json
import math
import os
from pathlib import Path
import shutil

import av
from freestyle_video_player.adapters.files import assert_identity, file_sha
from freestyle_video_player.adapters.decoding import checked_video
from freestyle_video_player.adapters.export_storage import asset_directory, directory, relative_path, storage_lock
from freestyle_video_player.domain.clips import observed_range, rational
from freestyle_video_player.domain.processing import path_component


def write_json(path, value):
    with Path(path).open("x", encoding="utf-8") as target:
        json.dump(value, target, ensure_ascii=False, indent=2, allow_nan=False)
        target.write("\n")
        target.flush()
        os.fsync(target.fileno())


class DecodeMismatch(ValueError):
    """The encoder decoded other frames than the resolved list (raised before anything is published)."""


def packet_times(container, stream, out, base, checkpoint):
    """Frame times from the demuxed packets, in display order, without decoding.

    Decoding the whole clip only to learn its frame times took longer than the clip itself
    for 1080i camera files. The encoder still checks every decoded frame against this list
    and raises DecodeMismatch, so the slow, decoding resolution remains the fallback.
    Returns None when the packets cannot be trusted for this.
    """
    entries, keys_after, extra = [], 0, 0
    for packet in container.demux(stream):
        checkpoint()
        if packet.pts is None:
            if packet.size:
                return None
            continue
        entries.append((packet.pts, packet.duration or 0, packet.is_keyframe))
        if packet.pts * base > out + base / 2:
            extra += 1
            keys_after += packet.is_keyframe
            if keys_after >= 2 or extra > 64:
                break
    first_key = next((pts for pts, _, key in entries if key), None)
    if first_key is None:
        return None
    # Frames shown before the first keyframe (open GOP) are not decodable after a seek.
    return sorted(entry for entry in entries if entry[0] >= first_key)


def resolve_window(plan, checkpoint, fast=True):
    source, clip = plan["source"], plan["clip"]
    assert_identity(source["path"], source["identity"])
    observed, saved = clip["observed"], clip["bounds"]
    with av.open(source["path"]) as container:
        stream = container.streams.video[0]
        origin = Fraction(container.start_time or 0, av.time_base)
        begin, out = observed_range(observed)
        in_origin = observed.get("in_origin") if observed["kind"] == "manual" else None
        begin += Fraction(*(in_origin or observed.get("origin") or rational(origin)))
        out += Fraction(*(observed.get("origin") or rational(origin)))
        if saved:
            ref = saved["start"]
            begin = Fraction(ref["pts"] * ref["time_base_num"], ref["time_base_den"])
            ref = saved["last"]
            out = Fraction(ref["pts"] * ref["time_base_num"], ref["time_base_den"])
        stream_start = stream.start_time * stream.time_base if stream.start_time is not None else origin
    for lead_in in (2, 8):
        checkpoint()
        with av.open(source["path"]) as container:
            stream = container.streams.video[0]
            stream.codec_context.thread_count = 2
            base = stream.time_base
            if begin - lead_in > stream_start:
                container.seek(int((begin - lead_in) / base), stream=stream, backward=True)
            pts, duration, corrupt = [], [], []
            rotation = 0
            next_pts = None
            times = None
            if fast:
                # One decoded frame gives the rotation and pixel format; the rest come from packets.
                for frame in container.decode(stream):
                    rotation = frame.rotation
                    break
                if begin - lead_in > stream_start:
                    container.seek(int((begin - lead_in) / base), stream=stream, backward=True)
                else:
                    container.seek(int(stream_start / base), stream=stream, backward=True)
                times = packet_times(container, stream, out, base, checkpoint)
                if times is None:
                    return resolve_window(plan, checkpoint, fast=False)
                for value, length, _ in times:
                    if not saved and observed.get("out_exclusive") and value * base >= out - base / 2:
                        next_pts = value
                        break
                    if pts and value <= pts[-1]:
                        raise ValueError(tr("Повторные или разрывные PTS требуют отдельного профиля экспорта"))
                    if value * base > out + base / 2:
                        next_pts = value
                        break
                    pts.append(value)
                    duration.append(length)
                    corrupt.append(False)
            for frame, damaged in checked_video(container, stream) if times is None else ():
                checkpoint()
                if frame.pts is None:
                    raise ValueError(tr("Нельзя точно сохранить участок с кадрами без времени"))
                ticks = frame.pts * frame.time_base / base
                if ticks.denominator != 1:
                    raise ValueError(tr("В участке меняется временная база кадров"))
                value = int(ticks)
                if not saved and observed.get("out_exclusive") and value * base >= out - base / 2:
                    next_pts = value
                    break
                if pts and value <= pts[-1]:
                    raise ValueError(tr("Повторные или разрывные PTS требуют отдельного профиля экспорта"))
                if value * base > out + base / 2:
                    next_pts = value
                    break
                pts.append(value)
                duration.append(int((frame.duration or 0) * frame.time_base / base))
                corrupt.append(damaged)
                rotation = frame.rotation
            if not pts:
                continue
            if pts[0] * base > begin + base / 2 and begin > stream_start + base / 2:
                continue
            end = next_pts if next_pts is not None else pts[-1] + duration[-1] if duration[-1] > 0 else None
            if end is None:
                raise ValueError(tr("Не удалось подтвердить конечную границу видео"))
            if saved:
                expected_end = Fraction(*saved["end_time"])
                if end * base != expected_end:
                    raise ValueError(tr("Восстановленные кадры отличаются от сохранённых границ"))
                first = bisect_left(pts, begin / base)
            elif observed["kind"] == "retro":
                first = bisect_left(pts, max(pts[0] * base, end * base - Fraction(*observed["duration"])) / base)
            else:
                first = max(0, bisect_right(pts, begin / base + Fraction(1, 2)) - 1)
            if first >= len(pts) or any(corrupt[first:]):
                if lead_in == 2:
                    continue
                raise ValueError(tr("Выбранный участок содержит повреждённые кадры; выберите доступный диапазон"))
            selected = pts[first:]
            if saved and len(selected) != saved["end_ordinal"] - saved["start"]["display_ordinal"]:
                raise ValueError(tr("Число восстановленных кадров не совпало с сохранённым"))
            context = stream.codec_context
            if context.color_trc in (16, 18) or any(part.bits > 8 for part in context.format.components):
                raise ValueError(tr("Этот профиль сохраняет SDR 8-bit; HDR/10-bit требует отдельного профиля"))
            width, height = context.width, context.height
            if rotation % 180:
                width, height = height, width
            if width % 2 or height % 2:
                raise ValueError(tr("Профилю MP4 нужны чётные размеры кадра"))
            sar = stream.sample_aspect_ratio or Fraction(1)
            result = {"pts": selected, "end_pts": end, "time_base": rational(base),
                      "start": rational(selected[0] * base), "end": rational(end * base),
                      "stream_index": stream.index, "width": width, "height": height,
                      "rotation": rotation, "sar": rational(1 / sar if rotation % 180 else sar),
                      "rate": rational(stream.average_rate or Fraction(30)),
                      "color": {name: getattr(context, name) for name in ("color_range", "colorspace", "color_primaries", "color_trc")}}
            if fast:
                result["fast"] = True
            assert_identity(source["path"], source["identity"])
            return result
    if fast:
        return resolve_window(plan, checkpoint, fast=False)
    raise ValueError(tr("Не удалось подтвердить кадры около начала фрагмента быстрым переходом"))


def encode_mp4(plan, resolved, output, checkpoint, progress):
    start, end, base = Fraction(*resolved["start"]), Fraction(*resolved["end"]), Fraction(*resolved["time_base"])
    times = resolved["pts"]
    expected = {pts: i for i, pts in enumerate(times)}
    durations = {pts - times[0]: (times[i + 1] if i + 1 < len(times) else resolved["end_pts"]) - pts for i, pts in enumerate(times)}
    count = 0
    audio_end = False
    audio_written = {"samples": 0, "start": None, "end": None}
    with av.open(plan["source"]["path"]) as source, av.open(str(output), "w", format="mp4", options={"movflags": "+faststart"}) as target:
        video = source.streams.video[0]
        video.codec_context.thread_count = 2
        stream = target.add_stream("libx264", rate=Fraction(*resolved["rate"]))
        stream.width, stream.height, stream.pix_fmt = resolved["width"], resolved["height"], "yuv420p"
        stream.time_base = stream.codec_context.time_base = base
        stream.codec_context.thread_count = 2
        stream.sample_aspect_ratio = Fraction(*resolved["sar"])
        stream.options = {"crf": "18", "preset": "veryfast", "threads": "2", "bf": "0"}
        for name, value in resolved["color"].items():
            setattr(stream.codec_context, name, value)
        audio = source.streams.audio[0] if source.streams.audio else None
        audio_stream = None
        resampler = None
        if audio:
            rate = audio.codec_context.sample_rate or 48000
            layout = audio.codec_context.layout.name
            channels = audio.codec_context.layout.channels
            if any(channel.name == "NONE" for channel in channels):
                if len(channels) not in (1, 2):
                    raise ValueError(tr("Для многоканального звука нужна указанная схема каналов"))
                layout = "mono" if len(channels) == 1 else "stereo"
            audio_stream = target.add_stream("aac", rate=rate)
            audio_stream.layout = layout
            audio_stream.bit_rate = max(128000, 96000 * len(audio.codec_context.layout.channels))
            resampler = av.AudioResampler(format="fltp", layout=layout, rate=rate)
        beginning = video.start_time * video.time_base if video.start_time is not None else Fraction(source.start_time or 0, av.time_base)
        if start - 8 > beginning:
            source.seek(int((start - 8) / video.time_base), stream=video, backward=True)

        def mux_video(frame):
            nonlocal count
            ticks = frame.pts * frame.time_base / base
            if ticks.denominator != 1 or int(ticks) not in expected:
                if times[0] < ticks < times[-1]:
                    raise DecodeMismatch(tr("Декодер иначе восстановил выбранный диапазон"))  # a frame not in the list
                return
            pts = int(ticks)
            if expected[pts] != count or frame.is_corrupt:
                raise DecodeMismatch(tr("Декодер иначе восстановил выбранный диапазон"))
            if resolved["rotation"]:
                frame = av.VideoFrame.from_image(frame.to_image().rotate(resolved["rotation"], expand=True))
            frame.pts, frame.time_base = pts - times[0], base
            frame.pict_type = 0
            frame.duration = durations[frame.pts]
            for packet in stream.encode(frame):
                packet.duration = durations[packet.pts]
                target.mux(packet)
            count += 1
            if count == 1 or count % 16 == 0:
                progress(count / len(times))

        def mux_converted(converted_frames):
            for converted in converted_frames:
                when = converted.pts * converted.time_base
                first = max(0, math.ceil((start - when) * rate))
                last = min(converted.samples, math.ceil((end - when) * rate))
                if last <= first:
                    continue
                values = converted.to_ndarray()[:, first:last].copy()
                trimmed = av.AudioFrame.from_ndarray(values, format="fltp", layout=layout)
                trimmed.sample_rate, trimmed.time_base = rate, Fraction(1, rate)
                trimmed.pts = round((when + Fraction(first, rate) - start) * rate)
                begin = Fraction(trimmed.pts, rate)
                finish = begin + Fraction(trimmed.samples, rate)
                if audio_written["start"] is None:
                    audio_written["start"] = rational(begin)
                audio_written["end"] = rational(finish)
                audio_written["samples"] += trimmed.samples
                for packet in audio_stream.encode(trimmed):
                    target.mux(packet)

        def mux_audio(frame):
            nonlocal audio_end
            if frame.pts is None:
                raise ValueError(tr("Аудио без времени нельзя синхронно сохранить"))
            at = frame.pts * frame.time_base
            if at >= end:
                audio_end = True
                return
            if frame.layout.name != layout and any(channel.name == "NONE" for channel in frame.layout.channels):
                # Some PCM containers store only the number of channels. Give
                # mono/stereo their conventional positions before resampling.
                original_pts, original_base = frame.pts, frame.time_base
                original_rate = frame.sample_rate
                frame = av.AudioFrame.from_ndarray(frame.to_ndarray(), format=frame.format.name, layout=layout)
                frame.pts, frame.time_base, frame.sample_rate = original_pts, original_base, original_rate
            mux_converted(resampler.resample(frame))

        for packet in source.demux([video] + ([audio] if audio else [])):
            checkpoint()
            for frame in packet.decode():
                checkpoint()
                if packet.stream.index == video.index:
                    if frame.pts is not None and frame.pts * frame.time_base <= end:
                        mux_video(frame)
                elif audio_stream:
                    mux_audio(frame)
            if count == len(times) and (audio is None or audio_end):
                break
        if count != len(times):
            raise DecodeMismatch(tr("Не все выбранные кадры удалось сохранить"))
        for packet in stream.encode():
            packet.duration = durations[packet.pts]
            target.mux(packet)
        if audio_stream:
            mux_converted(resampler.resample(None))
            for packet in audio_stream.encode():
                target.mux(packet)
    # Windows FlushFileBuffers requires a writable handle. This is the job's
    # completed staging output; opening r+b preserves all encoded bytes.
    with Path(output).open("r+b") as video_file:
        os.fsync(video_file.fileno())
    return audio_written


def verify_mp4(path, resolved, checkpoint, expected_audio=None, progress=lambda value: None):
    """Check the written file against the plan from its packets, without decoding.

    The encoder already decoded and checked every source frame it wrote; this
    pass confirms the file holds exactly those frames at their times, and the
    sound, at a small fraction of a second full decode's cost.
    """
    expected = [(pts - resolved["pts"][0]) * Fraction(*resolved["time_base"]) for pts in resolved["pts"]]
    shown = []
    audio_frames = 0
    audio_start = audio_end = None
    audio_rate = None
    with av.open(str(path)) as container:
        stream = container.streams.video[0]
        tick = stream.time_base
        audio = container.streams.audio[0] if container.streams.audio else None
        for packet in container.demux(*(item for item in (stream, audio) if item is not None)):
            checkpoint()
            if packet.size == 0:
                continue  # end-of-stream marker, not a frame
            if packet.pts is None or packet.is_corrupt:
                raise ValueError(tr("Экспорт содержит повреждённый кадр") if packet.stream is stream
                                 else tr("Экспорт содержит аудио без времени или с повреждением"))
            at = packet.pts * packet.time_base
            if packet.stream is stream:
                shown.append(at)
                if len(shown) % 64 == 0:
                    progress(min(1, len(shown) / max(len(expected), 1)))
                continue
            audio_rate = audio.codec_context.sample_rate
            length = (packet.duration or 0) * packet.time_base
            if length <= 0:
                raise ValueError(tr("Экспорт содержит аудио без времени или с повреждением"))
            audio_start = at if audio_start is None else min(audio_start, at)
            audio_end = at + length if audio_end is None else max(audio_end, at + length)
        shown.sort()
        if len(shown) != len(expected) or any(abs(a - b) > tick for a, b in zip(shown, expected)):
            raise ValueError(tr("Число или времена экспортированных кадров не совпали"))
        wanted_duration = Fraction(*resolved["end"]) - Fraction(*resolved["start"])
        if stream.duration is None or abs(stream.duration * tick - wanted_duration) > tick:
            raise ValueError(tr("Конечная граница экспортированного видео не совпала"))
    if audio_start is not None:
        # AAC encoder priming before zero is not sound; it is dropped on playback.
        audio_start = max(audio_start, Fraction(0))
        audio_frames = round((audio_end - audio_start) * audio_rate)
    if expected_audio and expected_audio["samples"]:
        # AAC packets include encoder padding. Compare the packet endpoints and
        # sample count with the PCM sent to the encoder, within two packets.
        if audio_start is None or audio_end is None:
            raise ValueError(tr("При экспорте потеряна звуковая дорожка"))
        tolerance = Fraction(2048, audio_rate)
        if (abs(audio_start - Fraction(*expected_audio["start"])) > tolerance or
                abs(audio_end - Fraction(*expected_audio["end"])) > tolerance or
                abs(audio_frames - expected_audio["samples"]) > 2048):
            raise ValueError(tr("Границы или длительность экспортированного аудио не совпали"))
    progress(1)
    return {"video_frames": len(shown), "duration": rational(wanted_duration),
            "audio_decoded_samples": audio_frames, "audio_input": expected_audio,
            "audio_timing_tolerance_samples": 2048 if expected_audio and expected_audio["samples"] else None,
            "video_pts_verified": True, "full_decode": False}


def publish_copy(source, destination, checkpoint):
    """Exclusive creation works on NTFS and removable media; never overwrites."""
    with Path(source).open("rb") as reader, Path(destination).open("xb") as writer:
        for chunk in iter(lambda: reader.read(1024 * 1024), b""):
            checkpoint()
            writer.write(chunk)
        writer.flush()
        os.fsync(writer.fileno())
    if file_sha(source, checkpoint) != file_sha(destination, checkpoint):
        raise ValueError(tr("Контрольная сумма опубликованного файла не совпала"))


def without_fast_flag(resolved):
    """Keep the flag only at the top level, so the saved frame-time parts stay as before."""
    for part in resolved.get("parts", ()):
        part.pop("fast", None)
    resolved["fast"] = bool(resolved.get("fast"))
    return resolved


def export_clip(plan, checkpoint=lambda: None, emit=lambda *args: None):
    with storage_lock(plan['export_root']):
        return _export_clip(plan, checkpoint, emit)


def _export_clip(plan, checkpoint, emit):
    source, note = plan["source"], plan["note"]
    assert_identity(source["path"], source["identity"])
    root = Path(plan["export_root"]).resolve()
    root.mkdir(parents=True, exist_ok=True)
    destination = root
    for value in (note["fields"]["athlete"], note["fields"].get("trick", "").strip() or plan.get("unclassified_trick_folder", tr("Без трюка"))):
        destination = destination / path_component(value)
        if destination.exists() and not destination.resolve().is_relative_to(root):
            raise ValueError(tr("Каталог сохранения указывает за пределы выбранной папки"))
        destination.mkdir(exist_ok=True)
    assets_destination = asset_directory(root, plan['id'])
    staging_root = directory(root, '.freestyle/staging')
    staging = staging_root / plan["id"]
    staging.mkdir(parents=True, exist_ok=False)
    camera_suffix = (f"_cam{plan['pair']['camera'] + 1}" if plan.get("kind") == "multicam"
                     and plan["pair"].get("cameras", 2) > 1 else "")
    base_name = f"{path_component(Path(source['path']).stem)[:42]}_{plan['clip']['id'][:8]}{camera_suffix}_r{plan['clip']['current_revision']}_{plan['id'][:8]}"
    video_name = base_name + ".mp4"
    emit("resolving", None)
    paired = plan.get("kind") == "multicam"
    if paired:
        from freestyle_video_player.adapters.multicam_export import resolve_multicam as resolve, encode_multicam as encoder
    else:
        resolve, encoder = resolve_window, encode_mp4
    resolved = without_fast_flag(resolve(plan, checkpoint))
    emit("encoding", 0)
    try:
        audio_written = encoder(plan, resolved, staging / video_name, checkpoint, lambda value: emit("encoding", value))
    except DecodeMismatch:
        if not resolved["fast"]:
            raise
        # The packets did not describe what the decoder shows (damage, odd stream):
        # resolve by decoding, which also names a damaged range, and encode again.
        (staging / video_name).unlink(missing_ok=True)
        emit("resolving", None)
        resolved = without_fast_flag(resolve(plan, checkpoint, fast=False))
        emit("encoding", 0)
        audio_written = encoder(plan, resolved, staging / video_name, checkpoint, lambda value: emit("encoding", value))
    resolved.pop("fast")  # how the frames were found is not part of the manifest
    emit("encoding", 1)
    emit("verifying", 0)
    verification = verify_mp4(staging / video_name, resolved, checkpoint, audio_written, lambda value: emit("verifying", value))
    emit("publishing", None)
    assert_identity(source["path"], source["identity"])
    if paired:
        for span in plan["spans"]:
            assert_identity(span["source"]["path"], span["source"]["identity"])
    files = [video_name]
    assets = {}
    for key, name in (("audio_file", base_name + ".note.wav"),):
        if note.get(key):
            expected = note.get("audio_sha256")
            publish_copy(note[key], staging / name, checkpoint)
            if expected and file_sha(staging / name, checkpoint) != expected:
                raise ValueError(tr("Исходное аудио заметки изменилось"))
            files.append(name)
            assets["note_audio"] = name
    if plan["clip"].get("thumbnail_path"):
        name = base_name + ".thumb.png"
        publish_copy(plan["clip"]["thumbnail_path"], staging / name, checkpoint)
        files.append(name)
        assets["thumbnail"] = name
    # Frame times remain outside the IPC payload even for long clips.
    frames_name = base_name + ".frames.json"
    frame_times = {"time_base": resolved["time_base"], "pts": resolved["pts"], "end_pts": resolved["end_pts"]}
    if paired:
        frame_times["parts"] = [{"source": span["source"], "resolved": part} for span, part in zip(plan["spans"], resolved["parts"])]
    write_json(staging / frames_name, frame_times)
    files.append(frames_name)
    assets["frame_times"] = frames_name
    metadata_name = 'manifest.json'
    video_relative = relative_path(destination / video_name, assets_destination)
    manifest = {"schema_version": 2, "kind": "freestyle-video-player-export", "job_id": plan["id"],
                'path_base': 'manifest', "video": video_relative, "profile": plan["profile"], "clip": plan["clip"], "note": note,
                "source": source, "dictionary": plan["dictionary"], "note_settings": plan.get("note_settings"),
                "resolved": {key: value for key, value in resolved.items() if key not in ("pts", "parts", "part_pts")},
                "verification": verification, "assets": assets,
                "files": {video_relative if name == video_name else name: file_sha(staging / name, checkpoint) for name in files}}
    if paired:
        manifest["pair"] = plan["pair"]
    write_json(staging / metadata_name, manifest)
    # The hidden manifest is the final completion marker. Interrupted publication is
    # never registered as verified and can be inspected in the staging folder.
    for name in [*files, metadata_name]:
        checkpoint()
        folder = destination if name == video_name else assets_destination
        publish_copy(staging / name, folder / name, checkpoint)
    result = {"video_path": str(destination / video_name), "metadata_path": str(assets_destination / metadata_name),
              "video_sha256": manifest["files"][video_relative], "verification": verification,
              "metadata_sha256": file_sha(assets_destination / metadata_name, checkpoint)}
    shutil.rmtree(staging)  # Only this job's private, successfully published staging.
    return result
