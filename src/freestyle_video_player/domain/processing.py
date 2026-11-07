"""Serializable export names and conservative activity navigation."""

from freestyle_video_player.application.i18n import tr

import math
import re
import unicodedata


def path_component(value):
    value = unicodedata.normalize("NFC", str(value))
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", value).strip(" .")[:70].rstrip(" .")
    if not value:
        raise ValueError(tr("Для папки нужно непустое имя"))
    if value.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}:
        value = "_" + value
    return value


DEFAULT_ANALYSIS = {"roi": [0.0, 0.0, 1.0, 1.0], "threshold": 0.25,
                    "sample_hz": 0.5, "before": 2.0, "after": 3.0, "merge_gap": 2.0}
ANALYSIS_POLICY = 2


def analysis_config(values):
    config = {**DEFAULT_ANALYSIS, **values}
    roi = config["roi"]
    if (not isinstance(roi, (list, tuple)) or len(roi) != 4 or
            not all(isinstance(v, (int, float)) and math.isfinite(v) for v in roi) or
            not 0 <= roi[0] < roi[2] <= 1 or not 0 <= roi[1] < roi[3] <= 1 or
            roi[2] - roi[0] < 0.02 or roi[3] - roi[1] < 0.02):
        raise ValueError(tr("Выберите прямоугольную область воды внутри кадра"))
    for name, low, high in (("threshold", 0.05, 0.95), ("sample_hz", 0.1, 4),
                             ("before", 0, 30), ("after", 0, 30), ("merge_gap", 0, 30)):
        value = config[name]
        if not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
            raise ValueError(tr('Некорректный параметр анализа: {v0}').format(v0=name))
    return {name: config[name] for name in DEFAULT_ANALYSIS}


def activity_intervals(samples, config, start, covered_until, complete=False):
    """Single positives are retained; uncertain samples/gaps are never empty.

    Two adjacent negatives cannot erase a brief positive under foam. Padding and
    merge form the display intervals; raw observations remain available in SQL.
    """
    config = analysis_config(config)
    step = 1 / config["sample_hz"]
    active = []
    previous = start
    for sample in samples:
        t, score = sample["time"], sample.get("score")
        if t < previous or t > covered_until + step or not math.isfinite(t):
            raise ValueError(tr("Нарушен порядок наблюдений детекции"))
        if t - previous > step * 1.6:
            active.append([previous, t])
        if score is None or score >= config["threshold"]:
            active.append([max(start, t - config["before"] - step),
                           min(covered_until, t + config["after"] + step)])
        previous = t
    # A trailing unobserved range, including an analysis still in progress, is
    # unknown. Only completed coverage can be used to skip toward a known entry.
    if covered_until - previous > step * 1.6:
        active.append([previous, covered_until])
    merged = []
    for begin, end in sorted(active):
        if end <= begin:
            continue
        if merged and begin <= merged[-1][1] + config["merge_gap"]:
            merged[-1][1] = max(end, merged[-1][1])
        else:
            merged.append([begin, end])
    return merged


def next_activity(intervals, position, start, covered_until):
    if not start <= position < covered_until:
        return None
    for begin, end in intervals:
        if begin <= position < end:
            return None
        if begin > position + 0.05:
            return begin
    return None
