"""Measure offline detector scores and threshold choices on a labelled prefix.

The source is read only. --negative-until is a human annotation, not a model
prediction. Reports stay local and do not claim frame/attempt recall.
"""

import argparse
from importlib import metadata
import json
import math
import os
from pathlib import Path
import platform
import time

from freestyle_video_player.adapters.detection import analyze, validate_detector
from freestyle_video_player.adapters.files import identify
from freestyle_video_player.domain.processing import ANALYSIS_POLICY, activity_intervals, analysis_config, next_activity


def summarize(samples, config, until, negative_until=None):
    result = []
    for threshold in sorted({config["threshold"], .25, .3, .35, .4, .5}):
        hits = [s for s in samples if s["score"] is not None and s["score"] >= threshold]
        intervals = activity_intervals(samples, {**config, "threshold": threshold}, 0, until)
        result.append({"threshold": threshold, "positive_count": len(hits),
                       "false_prefix_count": sum(s["time"] < negative_until for s in hits) if negative_until is not None else None,
                       "first_positive": hits[0]["time"] if hits else None, "intervals": intervals,
                       "next_from_minutes": {str(minute): next_activity(intervals, minute * 60, 0, until)
                                             for minute in (1, 2, 3, 5, 9)}})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("media", type=Path)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="Новый каталог для отчёта")
    parser.add_argument("--sample-hz", type=float, default=1)
    parser.add_argument("--threshold", type=float, default=.25)
    parser.add_argument("--negative-until", type=float, help="По ручной разметке до этого времени каякера нет, секунды")
    args = parser.parse_args()
    if args.negative_until is not None and (not math.isfinite(args.negative_until) or args.negative_until < 0):
        parser.error("negative-until должен быть конечным неотрицательным временем")
    config = analysis_config({"sample_hz": args.sample_hz, "threshold": args.threshold})
    model = validate_detector(args.model)
    identity = identify(args.media)
    args.output.mkdir(parents=True, exist_ok=False)
    started = time.monotonic()
    report = {"schema_version": 1, "state": "running", "scope": "sampled detector scores; no attempt recall or Windows acceptance",
              "source_identity": identity, "model_sha256": model["sha256"], "policy": ANALYSIS_POLICY,
              "config": config, "negative_until": args.negative_until, "samples": [],
              "python": platform.python_version(), "platform": platform.platform(),
              "packages": {name: metadata.version(name) for name in ("av", "onnxruntime", "numpy", "Pillow")}}

    def save():
        temporary = args.output / "report.json.tmp"
        temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        os.replace(temporary, args.output / "report.json")

    def emit(samples, until, state):
        report["samples"].extend(samples)
        report.update(state=state, covered_until=until, elapsed_seconds=time.monotonic() - started)
        report["unknown_count"] = sum(s["score"] is None for s in report["samples"])
        if state == "complete":
            report["thresholds"] = summarize(report["samples"], config, until, args.negative_until)
        save()
        print(f"Проверено {until:.1f} с · {len(report['samples'])} наблюдений · {state}", flush=True)

    try:
        analyze({"path": str(args.media.absolute()), "identity": identity}, args.model, config, 0, lambda: None, emit)
    except Exception as error:
        report.update(state="error", error=str(error), elapsed_seconds=time.monotonic() - started)
        save()
        raise


if __name__ == "__main__":
    main()
