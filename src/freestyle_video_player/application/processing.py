"""UI-facing export/analysis queue; only committed coverage drives navigation."""

from freestyle_video_player.application.i18n import tr

from collections import deque
import multiprocessing as mp
from pathlib import Path
import sys
import time
from uuid import uuid4

from freestyle_video_player.application.worker_service import WorkerService
from freestyle_video_player.application.export_progress import ExportProgress
from freestyle_video_player.workers.processing import processing_main


class ProcessingCoordinator:
    def __init__(self, clips):
        self.clips = clips
        self.settings = {"export_root": "", "model_path": ""}
        self.worker = None
        self.pause = mp.get_context("spawn").Event()
        self.requests = {}
        self.queue = deque()
        self.active = None
        self.analysis = None
        self.model = None
        self.events = []
        self.closing = False
        self.close_started = None
        self.epoch = 0
        self.cancelled_requests = set()
        self.export_progress = None
        self._export_updates = {}
        self._organized_roots = set()

    @property
    def export_busy(self):
        return bool(self.export_progress and self.export_progress.busy)

    def submit(self, purpose, operation, *args):
        request = self.clips.external(operation, *args)
        self.requests[request] = purpose
        if purpose == "export_state":
            self._export_updates[request] = (args[0], args[1])
        return request

    def configure(self, values):
        self.settings = dict(values)
        if self.settings.get('export_root'):
            self.organize_exports(self.settings['export_root'])
        if not self.settings.get("model_path"):
            bases = [self.clips.root.parent]
            if getattr(sys, "_MEIPASS", None):
                bases.append(Path(sys._MEIPASS))
            if getattr(sys, "frozen", False):
                bases.append(Path(sys.executable).parent)
            self.settings["model_path"] = next((str(base / "models/yolo11s-seg") for base in bases
                                                if (base / "models/yolo11s-seg/manifest.json").is_file()), "")

    def save_settings(self, values):
        self.submit("settings", "save_processing_settings", values)

    def organize_exports(self, root, retry=False):
        root = str(Path(root).resolve())
        if not self.closing and (retry or root not in self._organized_roots):
            self.submit('organize_exports', 'exports_to_organize', root)
            self._organized_roots.add(root)

    def export(self, clip_ids, root):
        return self._export(clip_ids, root, "prepare_export", self.clips.token)

    def export_multicam(self, cut_ids, root):
        return self._export(cut_ids, root, "prepare_multicam_export")

    def export_all(self, root):
        return self._export(None, root, 'prepare_all_export', self.clips.token)

    def export_all_multicam(self, project_id, root):
        return self._export(None, root, 'prepare_all_multicam_export', project_id)

    def _export(self, clip_ids, root, operation, *prefix):
        if self.closing:
            return
        if self.export_busy:
            raise ValueError(tr("Экспорт уже идёт; дождитесь завершения или отмените его"))
        self.export_progress = ExportProgress(clip_ids or (), root)
        try:
            self.organize_exports(root)
            args = (*prefix, str(root)) if clip_ids is None else (*prefix, clip_ids, str(root))
            return self.submit("exports", operation, *args)
        except (RuntimeError, ValueError, OSError) as error:
            self.export_progress.fail(str(error))
            raise

    def analyze(self, config, start):
        if self.active or self.queue or "start_analysis" in self.requests.values():
            raise ValueError(tr("Завершите или отмените текущую обработку"))
        path = self.settings.get("model_path")
        if not path:
            raise ValueError(tr("Выберите модель через «Автопропуск → Выбрать модель…»"))
        self.queue.append({"op": "model", "id": uuid4().hex, "path": path,
                           "config": config, "start": float(start), "token": self.clips.token})

    def cancel(self):
        self._organized_roots.clear()
        if self.export_progress:
            self.export_progress.cancel()
        self.epoch += 1
        self.cancelled_requests.update(self.requests)
        if self.worker and self.active:
            self.worker.cancel.set()
        while self.queue:
            task = self.queue.popleft()
            if task["op"] == "export":
                self.submit("export_state", "export_result", task["id"], "cancelled")
            elif task["op"] == "analyze":
                self.submit("analysis_end", "end_analysis", task["id"], "cancelled")

    def cancel_exports(self):
        if not self.export_busy:
            return
        self.export_progress.cancel()
        self.cancelled_requests.update(request for request, purpose in self.requests.items() if purpose == "exports")
        if self.active and self.active["op"] == "export" and self.worker:
            self.worker.cancel.set()
        retained = deque()
        for task in self.queue:
            if task["op"] == "export":
                self.submit("export_state", "export_result", task["id"], "cancelled")
            else:
                retained.append(task)
        self.queue = retained

    def source_changed(self):
        self.analysis = None
        # Exports have an immutable source snapshot and may finish after navigation.
        self.epoch += 1
        retained = deque()
        for task in self.queue:
            if task["op"] in ("export", 'organize_exports'):
                retained.append(task)
            elif task["op"] == "analyze":
                self.submit("analysis_end", "end_analysis", task["id"], "cancelled")
        self.queue = retained
        if self.active and self.active["op"] in ("analyze", "model") and self.worker:
            self.worker.cancel.set()

    def consume(self, event):
        if event["kind"] != "repository" or event["id"] not in self.requests:
            return False
        purpose = self.requests.pop(event["id"])
        export_update = self._export_updates.pop(event["id"], None)
        cancelled = event["id"] in self.cancelled_requests
        self.cancelled_requests.discard(event["id"])
        if "error" in event:
            if self.export_progress:
                if purpose == "exports":
                    self.export_progress.fail(event["error"])
                elif export_update and export_update[1] in ("verified", "error", "cancelled"):
                    self.export_progress.receipt({"id": export_update[0], "state": "error", "error": event["error"]})
            if event.get("error_type") == "SourceChanged" and event.get("context") == self.clips.token:
                self.analysis = None
                self.clips.source_valid = False
            self.events.append({"kind": "processing_message", "message": event["error"]})
            return True
        value = event["result"]
        if purpose == "settings":
            previous_model = self.settings.get("model_path")
            self.configure(value)
            if previous_model != self.settings.get("model_path"):
                self.model = self.analysis = None
        elif purpose == "exports":
            if self.export_progress:
                self.export_progress.prepared(value)
            if cancelled or self.closing:
                for plan in value:
                    self.submit("export_state", "export_result", plan["id"], "cancelled")
                return True
            # A user export preempts analysis without throwing away saved coverage.
            if self.active and self.active["op"] == "analyze":
                self.worker.cancel.set()
            self.queue.extend({"op": "export", "id": plan["id"], "plan": plan} for plan in value)
        elif purpose == 'organize_exports':
            if not cancelled and not self.closing:
                # Each export travels separately through the bounded 1 MiB pipe.
                self.queue.extend({'op': 'organize_exports', 'id': uuid4().hex,
                                   'root': value['root'], 'jobs': [job]} for job in value['jobs'])
        elif purpose == 'organized_exports':
            self.events.append({'kind': 'processing_message',
                                'message': tr('Служебные файлы перенесены в .freestyle: {v0} экспортов').format(v0=value)})
        elif purpose == "start_analysis":
            if cancelled or self.closing or event["context"] != self.clips.token:
                self.submit("analysis_end", "end_analysis", value["id"], "cancelled")
                return True
            self.analysis = value
            self.events.append({"kind": "analysis", "value": value})
            if not value["cache_hit"] and not self.closing:
                self.queue.append({"op": "analyze", "id": value["id"], "source": value["source"],
                                   "config": value["config"], "start": value["start"],
                                   "model_path": self.settings["model_path"], "model_sha256": value["model_sha256"],
                                   "token": self.clips.token})
        elif purpose in ("analysis_chunk", "analysis_end"):
            if self.analysis and value["id"] == self.analysis["id"]:
                self.analysis = value
                self.events.append({"kind": "analysis", "value": value})
        elif purpose == "export_state":
            if self.export_progress:
                self.export_progress.receipt(value)
            if value["state"] in ("verified", "error", "cancelled"):
                self.events.append({"kind": "export", "value": value})
        elif purpose == "config":
            if event["context"] == self.clips.token:
                self.events.append({"kind": "analysis_config", "value": value})
        return True

    def poll(self, suspended=False):
        self.pause.set() if suspended else self.pause.clear()
        if self.export_progress:
            self.export_progress.paused = bool(suspended and self.export_busy and self.export_progress.state != "cancelling")
        if self.worker:
            for event in self.worker.poll():
                if event["kind"] == "worker_error":
                    event = {"kind": "processing_error", "id": (self.active or {}).get("id"),
                             "message": event["message"], "cancelled": False}
                task = self.active
                if task is None or event.get("id") != task["id"]:
                    continue
                kind = event["kind"]
                if kind == "model":
                    self.model = event["result"]
                    if task["token"] == self.clips.token and task["epoch"] == self.epoch and not self.closing:
                        self.submit("start_analysis", "start_analysis", task["token"], task["config"], self.model["sha256"], task["start"])
                    self.active = None
                elif kind == "analysis_chunk":
                    self.submit("analysis_chunk", "analysis_chunk", task["id"], event["samples"], event["covered_until"], event["state"])
                elif kind == "processing_progress":
                    if task["op"] == "export" and self.export_progress:
                        self.export_progress.update(task["id"], event["phase"], event["value"])
                    self.events.append(event)
                elif kind in ("processing_done", "processing_error"):
                    if event.get("error_type") == "SourceChanged" and task.get("token") == self.clips.token:
                        self.analysis = None
                        self.clips.source_valid = False
                    if task["op"] == "export":
                        if kind == "processing_done" and self.export_progress:
                            self.export_progress.update(task["id"], "committing")
                        state = "verified" if kind == "processing_done" else "cancelled" if event.get("cancelled") else "error"
                        self.submit("export_state", "export_result", task["id"], state, event.get("result"), event.get("message"))
                    elif task['op'] == 'organize_exports':
                        if kind == 'processing_done':
                            result = event['result']
                            if result['moved']:
                                purpose = 'organized_exports_silent' if result['errors'] else 'organized_exports'
                                self.submit(purpose, 'commit_export_paths', result['moved'])
                            if result['errors']:
                                self._organized_roots.discard(task['root'])
                                self.events.append({'kind': 'processing_message', 'message':
                                    tr('Часть служебных файлов оставлена на месте: {v0}').format(
                                        v0='; '.join(item['path'] + ': ' + item['message'] for item in result['errors'][:3]))})
                        else:
                            self._organized_roots.discard(task['root'])
                    elif task["op"] == "analyze" and kind == "processing_error":
                        self.submit("analysis_end", "end_analysis", task["id"], "cancelled" if event.get("cancelled") else "error", event["message"])
                    if kind == "processing_error":
                        self.events.append({"kind": "processing_message", "message": event["message"]})
                    self.active = None
        if not self.active and self.queue and not self.closing:
            task = self.active = self.queue.popleft()
            task["epoch"] = self.epoch
            try:
                if not self.worker or self.worker.reported_dead:
                    if self.worker:
                        self.worker.close()
                    self.worker = WorkerService(processing_main, {"pause": self.pause})
                self.worker.cancel.clear()
                if task["op"] == "export":
                    if self.export_progress:
                        self.export_progress.update(task["id"], "resolving")
                    self.submit("export_state", "export_result", task["id"], "running")
                self.worker.request(task)
            except (RuntimeError, OSError, ValueError) as error:
                self.active = None
                if task["op"] == "export":
                    self.submit("export_state", "export_result", task["id"], "error", None, str(error))
                elif task["op"] == "analyze":
                    self.submit("analysis_end", "end_analysis", task["id"], "error", str(error))
                elif task['op'] == 'organize_exports':
                    self._organized_roots.discard(task['root'])
                self.events.append({"kind": "processing_message", "message": str(error)})
        if self.closing and self.active and time.monotonic() - self.close_started > 10:
            self.worker.close()
            task, self.active = self.active, None
            if task["op"] == "export":
                self.submit("export_state", "export_result", task["id"], "error", None, tr("Обработка прервана при закрытии; проверьте staging"))
            elif task["op"] == "analyze":
                self.submit("analysis_end", "end_analysis", task["id"], "cancelled")
        result, self.events = self.events, []
        return result

    def shutdown(self):
        if not self.closing:
            self.closing = True
            self.close_started = time.monotonic()
            self.cancel()
        return not self.active and not self.requests

    def close(self):
        if self.worker:
            self.worker.close()
