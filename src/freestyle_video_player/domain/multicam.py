"""Session timelines for one or two cameras. Times are rational and intervals are half open.

A single recording is a session with one camera track; a second camera can be
added later. Camera 1 (the second track) is shifted by ``offset``.
"""

from copy import deepcopy
from fractions import Fraction
import math
from pathlib import Path

from freestyle_video_player.application.i18n import tr
from freestyle_video_player.domain.clips import rational
from freestyle_video_player.domain.processing import next_activity


def seconds(value):
    result = Fraction(*value) if isinstance(value, (list, tuple)) else Fraction(str(value))
    if abs(result) > 366 * 86400:
        raise ValueError(tr("Время выходит за допустимый диапазон"))
    return result


def track_from_recordings(recordings, continuous=True):
    if not recordings:
        raise ValueError(tr("Добавьте хотя бы один файл для каждой камеры"))
    parts, cursor = [], Fraction(0)
    first_date = recordings[0].get("recorded_at")
    for item in recordings:
        duration = seconds(item["duration"])
        if duration <= 0:
            raise ValueError(tr("Не удалось определить длительность части записи"))
        if continuous:
            start = cursor
        else:
            if first_date is None or item.get("recorded_at") is None:
                raise ValueError(tr("Для записей с разрывами нужно время съёмки каждого файла"))
            start = seconds(Fraction(str(item["recorded_at"])) - Fraction(str(first_date)))
            if start < cursor:
                raise ValueError(tr("Времена частей перекрываются. Проверьте порядок или включите последовательные части"))
        part = deepcopy(item)
        part["start"], part["duration"] = rational(start), rational(duration)
        parts.append(part)
        cursor = start + duration
    return {"parts": parts, "continuous": bool(continuous), "recorded_at": first_date}


def validate_project(value):
    project = deepcopy(value)
    tracks = project.get("tracks", [])
    if len(tracks) not in (1, 2):
        raise ValueError(tr("Сессия содержит одну или две камеры"))
    for track in tracks:
        previous = Fraction(0)
        paths = set()
        if not 1 <= len(track.get("parts", [])) <= 1000:
            raise ValueError(tr("Добавьте от 1 до 1000 частей для каждой камеры"))
        for part in track["parts"]:
            start, duration = seconds(part["start"]), seconds(part["duration"])
            if start < previous or duration <= 0 or part["path"] in paths:
                raise ValueError(tr("Проверьте порядок, длительность и дубликаты частей"))
            if part["path"] != part["identity"]["path"] or "://" in part["path"] or "\0" in part["path"]:
                raise ValueError(tr("Выберите локальные файлы"))
            seconds(part.get("origin", [0, 1]))
            paths.add(part["path"])
            previous = start + duration
    project["offset"] = rational(seconds(project.get("offset", [0, 1])))
    project["primary"] = int(project.get("primary", 0))
    project['secondary_visible'] = bool(project.get('secondary_visible', True))
    project['activity_mode'] = project.get('activity_mode', 'normal')
    if project['activity_mode'] not in ('normal', 'speed', 'skip'):
        project['activity_mode'] = 'normal'
    if project["primary"] not in range(len(tracks)):
        raise ValueError(tr("Выберите основную камеру"))
    if len(tracks) == 1:
        project["offset"], project["secondary_visible"] = [0, 1], False
    pip = project.get("pip", {})
    project["pip"] = {}
    for key, default, minimum, maximum in (("x", 1., 0., 1.), ("y", 0., 0., 1.), ("width", .28, .15, .5)):
        number = float(pip.get(key, default))
        if not math.isfinite(number):
            raise ValueError(tr("Некорректный размер или положение второго видео"))
        project["pip"][key] = min(maximum, max(minimum, number))
    project["name"] = str(project.get("name", "")).strip()[:200] or (
        str(tr("Две камеры")) if len(tracks) == 2 else Path(tracks[0]["parts"][0]["path"]).name)
    return project


def camera_count(project):
    return len(project["tracks"])


def automatic_offset(tracks):
    if len(tracks) < 2:
        return [0, 1]
    a, b = (track.get("recorded_at") for track in tracks)
    return rational(seconds(Fraction(str(b)) - Fraction(str(a)))) if a is not None and b is not None else [0, 1]


def bounds(project):
    offset = seconds(project["offset"])
    ends = [seconds(track["parts"][-1]["start"]) + seconds(track["parts"][-1]["duration"])
            for track in project["tracks"]]
    if len(ends) == 1:
        return Fraction(0), ends[0]
    return min(Fraction(0), offset), max(ends[0], offset + ends[1])


def locate(project, camera, at):
    if camera >= len(project["tracks"]):
        return None
    relative = seconds(at) - (seconds(project["offset"]) if camera else 0)
    for index, part in enumerate(project["tracks"][camera]["parts"]):
        start, end = seconds(part["start"]), seconds(part["start"]) + seconds(part["duration"])
        if start <= relative < end:
            return index, relative - start
    return None


def camera_length(project, camera):
    """Camera time where the camera's last part ends."""
    last = project["tracks"][camera]["parts"][-1]
    return seconds(last["start"]) + seconds(last["duration"])


def frame_length(part):
    rate = seconds(part.get("rate", [25, 1]))
    return 1 / rate if rate > 0 else Fraction(1, 25)


def nearest_camera_time(project, camera, elapsed):
    """The camera time of the nearest existing frame: ``elapsed`` itself when recorded.

    Before the first part it is the first frame, after the last part (or in a
    gap between parts) the closest part edge, keeping one frame inside it.
    """
    elapsed = seconds(elapsed)
    best = None
    for part in project["tracks"][camera]["parts"]:
        start, duration = seconds(part["start"]), seconds(part["duration"])
        last = start + max(Fraction(0), duration - frame_length(part))
        value = min(max(elapsed, start), last)
        if start <= elapsed < start + duration:
            return elapsed
        if best is None or abs(value - elapsed) < abs(best - elapsed):
            best = value
    return best


def camera_time(project, camera, part_index, local):
    return (seconds(project["tracks"][camera]["parts"][part_index]["start"]) + seconds(local)
            + (seconds(project["offset"]) if camera else 0))


def presence_spans(project, runs, cameras):
    """Review-timeline seconds [(begin, end)] where the analysis of ``cameras`` saw a kayaker, merged.

    ``runs[camera][part]`` are the analysis runs (part-local intervals); unchecked time is not included.
    """
    spans = []
    for camera in cameras:
        parts = project["tracks"][camera]["parts"]
        for index, run in enumerate(runs[camera] if camera < len(runs) else []):
            if not run or index >= len(parts):
                continue
            limit = min(float(seconds(parts[index]["duration"])), float(run["covered_until"]))
            base = float(camera_time(project, camera, index, 0))
            for begin, end in run["intervals"]:
                begin, end = max(0., float(begin)), min(limit, float(end))
                if end > begin:
                    spans.append((base + begin, base + end))
    merged = []
    for begin, end in sorted(spans):
        if merged and begin <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((begin, end))
    return merged


def activity_navigation(project, camera, runs, at):
    """Skip only committed empty coverage, including contiguous camera parts."""
    location = locate(project, camera, at)
    if location is None:
        return 'gap', None
    index, local = location
    parts = project['tracks'][camera]['parts']
    empty_here = False
    for current in range(index, len(parts)):
        part = parts[current]
        run = runs[current] if current < len(runs) else None
        duration = float(seconds(part['duration']))
        position = float(local) if current == index else 0.
        if not run:
            return ('empty' if empty_here else 'missing'), None
        if not run['start'] <= position < run['covered_until']:
            return ('empty' if empty_here else 'uncovered'), None
        unknown = any(begin <= position < end for begin, end in run.get('unknown_intervals', []))
        active = any(begin <= position < end for begin, end in run['intervals'])
        if unknown or active:
            if empty_here:
                return 'empty', float(camera_time(project, camera, current, position))
            return ('unknown' if unknown else 'active'), None
        empty_here = True
        # A padded activity entry just ahead is reached by normal playback.
        # Do not jump past it to a later entry or the next recording part.
        if any(position < begin <= position + .05 and begin < duration for begin, end in run['intervals']):
            return 'empty', None
        target = next_activity(run['intervals'], position, run['start'], min(duration, run['covered_until']))
        if target is not None and target < duration:
            return 'empty', float(camera_time(project, camera, current, target))
        if run['covered_until'] < duration - 1e-6 or current + 1 == len(parts):
            return 'empty', None
        following = parts[current + 1]
        if seconds(following['start']) != seconds(part['start']) + seconds(part['duration']):
            return 'empty', None
    return 'empty', None


def cut_spans(project, begin, end):
    """Per camera, the parts covering [begin, end); [] for a camera that does not record all of it.

    A fragment needs one camera recording throughout; a camera that stopped or
    had not started yet is left out instead of refusing the fragment.
    """
    begin, end = seconds(begin), seconds(end)
    if end <= begin or end - begin > 86400:
        raise ValueError(tr("Конец должен быть позже начала; фрагмент — не длиннее суток"))
    result = []
    for camera, track in enumerate(project["tracks"]):
        cursor, spans = begin, []
        offset = seconds(project["offset"]) if camera else Fraction(0)
        for part in track["parts"]:
            start = seconds(part["start"]) + offset
            stop = start + seconds(part["duration"])
            left, right = max(begin, start), min(end, stop)
            if right <= left:
                continue
            if left > cursor:
                break
            spans.append({"part": deepcopy(part), "begin": rational(left - start),
                          "end": rational(right - start), "timeline_start": rational(start)})
            cursor = right
        result.append(spans if cursor == end else [])
    if not any(result):
        raise ValueError(tr("В выбранном диапазоне нет непрерывной записи ни одной камеры. Измените границы фрагмента")
                         if len(project["tracks"]) == 2 else tr("В выбранном диапазоне нет непрерывной записи. Измените границы фрагмента"))
    return result


def recorded_cameras(spans):
    """Indexes of the cameras a fragment holds."""
    return [camera for camera, parts in enumerate(spans) if parts]


def anchor_span(spans):
    """The first span of the first camera the fragment holds."""
    return next(parts[0] for parts in spans if parts)


def clock_text(value, milliseconds=False):
    value = seconds(value)
    sign = "−" if value < 0 else ""
    ticks = round(abs(value) * 1000)
    total, ms = divmod(ticks, 1000)
    hours, remainder = divmod(total, 3600)
    minutes, second = divmod(remainder, 60)
    return f"{sign}{hours:02d}:{minutes:02d}:{second:02d}" + (f".{ms:03d}" if milliseconds else "")


def parse_clock(value):
    value = value.strip().replace("−", "-").replace(",", ".")
    sign = -1 if value.startswith("-") else 1
    fields = value.lstrip("+-").split(":")
    try:
        if not 1 <= len(fields) <= 3 or any(not field for field in fields):
            raise ValueError()
        numbers = [Fraction(field) for field in fields]
        if any(item < 0 for item in numbers) or any(item >= 60 for item in numbers[1:]):
            raise ValueError()
        if any(item.denominator != 1 for item in numbers[:-1]):
            raise ValueError()
        return seconds(sign * sum(number * 60 ** index for index, number in enumerate(reversed(numbers))))
    except (ValueError, ZeroDivisionError):
        raise ValueError(tr("Введите время в формате ЧЧ:ММ:СС.ммм")) from None
