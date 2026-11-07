"""Read-only source smoke: offline presence and timestamp-resolved exports.

Outputs use a new private directory. This measures Linux/PyAV processing only;
it does not score detector recall or verify native Windows playback.
"""

import argparse
from bisect import bisect_right
from fractions import Fraction
import json
from pathlib import Path
import platform
import time

import av

from freestyle_video_player.adapters.detection import analyze, validate_detector
from freestyle_video_player.adapters.export import export_clip, file_sha
from freestyle_video_player.adapters.library import Library
from freestyle_video_player.domain.clips import rational


def check(source, output, model=None, ranges=((2, 3), (4, 5), (7, 8))):
    started = time.monotonic()
    before = file_sha(source)
    with av.open(str(source)) as container:
        stream = container.streams.video[0]
        stream.codec_context.thread_count = 2
        origin = Fraction(container.start_time or 0, av.time_base)
        times = [frame.pts * frame.time_base for frame in container.decode(stream) if frame.pts is not None]
    repository = Library(output / "Library")
    result = {"file_name": source.name, "sha256": before, "exports": []}
    try:
        snapshot = repository.bind_source(source, "smoke")
        if model:
            manifest = validate_detector(model)
            run = repository.start_analysis("smoke", {}, manifest["sha256"])
            analyze(snapshot["source"], model, {}, 0, lambda: None,
                    lambda samples, until, state: repository.analysis_chunk(run["id"], samples, until, state))
            result["analysis"] = repository.analysis_view(run["id"])
            result["model_sha256"] = manifest["sha256"]
        for start, end in ranges:
            repository.mark_in("smoke", {"at": rational(Fraction(start)), "origin": None})
            clip = repository.create_clip("smoke", {"at": rational(Fraction(end)), "origin": None})["committed_clip_id"]
            note = repository.note_for_clip(clip)
            repository.edit_note(note["id"], note["revision"], "Семпл, панам", {"athlete": "Семпл", "trick": "Pan Am"})
            plan = repository.prepare_export("smoke", [clip], output / "exports")[0]
            job = export_clip(plan)
            repository.export_result(plan["id"], "verified", job)
            metadata = json.loads(Path(job["metadata_path"]).read_text(encoding="utf-8"))
            frame_times = json.loads((Path(job["metadata_path"]).parent / metadata["assets"]["frame_times"]).read_text())
            actual = [pts * Fraction(*frame_times["time_base"]) for pts in frame_times["pts"]]
            first = max(0, bisect_right(times, origin + start) - 1)
            last = bisect_right(times, origin + end)
            expected = times[first:last]
            if actual != expected:
                raise ValueError("Export frame range differs from sequential source reference")
            result["exports"].append({"requested": [start, end], "result": job, "sequential_pts_match": True})
        if file_sha(source) != before:
            raise ValueError("Source hash changed")
        result["source_unchanged"] = True
        result["elapsed_seconds"] = time.monotonic() - started
        return result
    finally:
        repository.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("media", type=Path, nargs="+")
    parser.add_argument("--output", type=Path, required=True, help="Новый каталог для результатов")
    parser.add_argument("--model", type=Path, help="Подготовленная ONNX-модель; без параметра проверяется только экспорт")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    report = {"passed": False, "scope": "Linux PyAV/CPU smoke; no recall or Windows acceptance",
              "platform": platform.platform(), "pyav": av.__version__, "sources": []}
    try:
        for index, source in enumerate(args.media):
            result = check(source, args.output / str(index), args.model)
            report["sources"].append(result)
            print(f"{source.name}: {len(result['exports'])} exports, source unchanged", flush=True)
        report["passed"] = True
    finally:
        (args.output / "processing-verification.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
