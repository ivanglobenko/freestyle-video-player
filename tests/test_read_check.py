import io
import json


def test_read_check_reports_every_step_and_errors(authored_media, tmp_path):
    from freestyle_video_player.workers.read_check import run_read_check

    out = io.StringIO()
    code = run_read_check([authored_media / "cfr25_lossless.mkv", tmp_path / "missing.mp4"], out)
    events = [json.loads(line) for line in out.getvalue().splitlines()]
    steps = [event["step"] for event in events]
    assert code == 1 and steps[0] == "worker_started" and steps[-1] == "finished"
    assert "done" in steps and steps.count("error") == 1
