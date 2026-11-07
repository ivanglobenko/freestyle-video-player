"""One visible batch; success follows the repository's verified receipt."""

from freestyle_video_player.application.i18n import tr

from pathlib import Path
from uuid import uuid4


class ExportProgress:
    def __init__(self, clip_ids, root):
        self.id = uuid4().hex
        self.root = str(Path(root).absolute())
        self.total = len(set(clip_ids))
        self.state = "preparing"
        self.phase = "preparing"
        self.value = None
        self.paused = False
        self.jobs = {}
        self.finished = {}
        self.current = None
        self.paths = []
        self.errors = []

    @property
    def busy(self):
        return self.state in ("preparing", "queued", "running", "cancelling")

    def prepared(self, plans):
        self.jobs = {plan["id"]: index + 1 for index, plan in enumerate(plans)}
        self.total = len(self.jobs)
        if not self.jobs:
            self.fail(tr("Нет фрагментов для экспорта"))
            return
        if self.state != "cancelling":
            self.state, self.phase = "queued", "queued"

    def update(self, job_id, phase, value=None):
        if job_id not in self.jobs or job_id in self.finished:
            return
        self.current, self.phase, self.value = job_id, phase, value
        if self.state != "cancelling":
            self.state = "running"

    def cancel(self):
        if self.busy:
            self.state = "cancelling"
            self.paused = False

    def fail(self, message):
        self.state, self.paused = "error", False
        self.errors.append(message)

    def receipt(self, value):
        job_id, state = value["id"], value["state"]
        if job_id not in self.jobs or job_id in self.finished or state not in ("verified", "error", "cancelled"):
            return
        self.finished[job_id] = state
        if state == "verified" and value.get("result"):
            self.paths.append(value["result"]["video_path"])
        if state == "error":
            self.errors.append(value.get("error") or tr("Не удалось экспортировать фрагмент"))
        if len(self.finished) == self.total:
            verified = sum(state == "verified" for state in self.finished.values())
            self.state = ("complete" if verified == self.total else "partial" if verified
                          else "error" if "error" in self.finished.values() else "cancelled")
            self.paused = False

    def snapshot(self):
        return {"id": self.id, "root": self.root, "state": self.state, "phase": self.phase,
                "value": self.value, "paused": self.paused, "total": self.total,
                "current": self.jobs.get(self.current), "completed": len(self.finished),
                "verified": sum(state == "verified" for state in self.finished.values()),
                "failed": sum(state == "error" for state in self.finished.values()),
                "cancelled": sum(state == "cancelled" for state in self.finished.values()),
                "paths": list(self.paths), "error": self.errors[-1] if self.errors else ""}
