"""Two camera timelines. Times are rational and intervals are half open."""

from copy import deepcopy
from fractions import Fraction
import math

from freestyle_video_player.application.i18n import tr
from freestyle_video_player.domain.clips import rational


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
    if len(tracks) != 2:
        raise ValueError(tr("Нужны записи двух камер"))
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
    if project["primary"] not in (0, 1):
        raise ValueError(tr("Выберите основную камеру"))
    pip = project.get("pip", {})
    project["pip"] = {}
    for key, default, minimum, maximum in (("x", 1., 0., 1.), ("y", 0., 0., 1.), ("width", .28, .15, .5)):
        number = float(pip.get(key, default))
        if not math.isfinite(number):
            raise ValueError(tr("Некорректный размер или положение второго видео"))
        project["pip"][key] = min(maximum, max(minimum, number))
    project["name"] = str(project.get("name", "")).strip()[:200] or str(tr("Две камеры"))
    return project


def automatic_offset(tracks):
    a, b = (track.get("recorded_at") for track in tracks)
    return rational(seconds(Fraction(str(b)) - Fraction(str(a)))) if a is not None and b is not None else [0, 1]


def bounds(project):
    offset = seconds(project["offset"])
    ends = [seconds(track["parts"][-1]["start"]) + seconds(track["parts"][-1]["duration"])
            for track in project["tracks"]]
    return min(Fraction(0), offset), max(ends[0], offset + ends[1])


def locate(project, camera, at):
    relative = seconds(at) - (seconds(project["offset"]) if camera else 0)
    for index, part in enumerate(project["tracks"][camera]["parts"]):
        start, end = seconds(part["start"]), seconds(part["start"]) + seconds(part["duration"])
        if start <= relative < end:
            return index, relative - start
    return None


def camera_time(project, camera, part_index, local):
    return (seconds(project["tracks"][camera]["parts"][part_index]["start"]) + seconds(local)
            + (seconds(project["offset"]) if camera else 0))


def cut_spans(project, begin, end):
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
        if cursor != end:
            raise ValueError(tr("В выбранном диапазоне нет непрерывной записи обеих камер. Измените границы фрагмента"))
        result.append(spans)
    return result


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
