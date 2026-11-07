"""Clip workflow coordinator. It polls bounded services and emits plain UI events."""

from freestyle_video_player.application.i18n import tr

from fractions import Fraction
from pathlib import Path
from uuid import uuid4

from freestyle_video_player.application.media_service import MediaService
from freestyle_video_player.application.repository_service import RepositoryService
from freestyle_video_player.domain.clips import observed_range, rational


class ClipCoordinator:
    def __init__(self, root, prepare_index=False):
        self.root = Path(root).absolute()
        self.prepare_index = prepare_index
        self.repository = RepositoryService(self.root)
        self.media = None
        self.ready = False
        self.closed = False
        self.closing = False
        self.token = None
        self.snapshot = None
        self.metadata = None
        self.draft_intent = None
        self.source_valid = True
        self.pending_user = 0
        self._draft_pending = 0
        self._contexts = {}
        self._media_requests = {}
        self._thumb_busy = set()
        self._thumb_failed = {}
        self._index_busy = False
        self._next_index = None
        self._checkpoint_busy = False
        self._next_checkpoint = None
        self._relink = None

    def _submit(self, operation, *args, purpose=None, draft=False, user=False, **kwargs):
        request_id = self.repository.submit(operation, *args, context=self.token, **kwargs)
        self._contexts[request_id] = {"purpose": purpose, "draft": draft, "user": user}
        if draft:
            self._draft_pending += 1
        if user:
            self.pending_user += 1
        return request_id

    def _start_media(self):
        if self.media is None or self.media._reported_dead:
            if self.media:
                self.media.close()
            self.media = MediaService()

    def open(self, path):
        if self.media:
            self.media.cancel.set()
        self.token = uuid4().hex
        self.snapshot = self.metadata = None
        self.draft_intent = None
        self.source_valid = True
        self._thumb_busy.clear()
        self._thumb_failed.clear()
        self._next_index = None
        self._relink = None
        if self.ready:
            self._submit("bind_source", str(path), self.token, purpose="bind")
        else:
            # Submission order guarantees startup precedes bind, without blocking the GUI.
            self._submit("bind_source", str(path), self.token, purpose="bind")
        return self.token

    def mark_in(self, point):
        self.draft_intent = point
        self._submit("mark_in", self.token, point, draft=True, user=True)

    def finish(self, point):
        request = self._submit("create_clip", self.token, point, draft=True, user=True)
        self.draft_intent = None
        return request

    def retro(self, point, duration):
        return self._submit("create_clip", self.token, point, duration, user=True)

    def external(self, operation, *args, **kwargs):
        return self._submit(operation, *args, purpose="external", **kwargs)

    def refresh(self):
        if self.token and not self.closing:
            self._submit("view_token", self.token)

    def cancel_draft(self):
        self._submit("cancel_draft", self.token, draft=True, user=True)
        self.draft_intent = None

    def undo(self):
        self._submit("undo", self.token, draft=True, user=True)

    def trim(self, clip_id, revision, bounds):
        return self._submit("trim_clip", self.token, clip_id, revision, bounds, user=True)

    def save_shortcuts(self, values):
        return self._submit("save_shortcuts", values, purpose="shortcuts", user=True)

    def checkpoint(self, position, speed, retro):
        if not self.token or not self.ready or self.closing:
            return
        payload = {"token": self.token, "position": position, "speed": speed, "retro": retro}
        if self._checkpoint_busy:
            self._next_checkpoint = payload
        else:
            self._checkpoint_busy = True
            self._submit("checkpoint", purpose="checkpoint", **payload)

    def preview_range(self, first, last, saved_bounds=None):
        if not self.snapshot or not self.metadata or not self.source_valid:
            raise ValueError(tr("Дождитесь подготовки кадров исходника"))
        payload = {"path": self.snapshot["source"]["path"], "source_id": self.snapshot["source"]["id"],
                   "metadata": self.metadata, "first": first, "last": last,
                   "preview_dir": str(self.root / "cache/previews")}
        if saved_bounds:
            payload["saved_refs"] = [saved_bounds["start"], saved_bounds["last"]]
        request_id = self.media.request(self.token, "range_preview", payload)
        self._media_requests[request_id] = {"purpose": "editor"}
        return request_id

    def preview_time(self, position):
        if not self.snapshot or not self.metadata or not self.source_valid:
            raise ValueError(tr("Дождитесь открытия записи"))
        origin = Fraction(*self.metadata["container_start"])
        payload = {"path": self.snapshot["source"]["path"], "metadata": self.metadata,
                   "at": rational(origin + Fraction(str(position))),
                   "preview_dir": str(self.root / "cache/previews")}
        request_id = self.media.request(self.token, "time_preview", payload)
        self._media_requests[request_id] = {"purpose": "editor"}
        return request_id

    def backup(self):
        return self._submit("backup", purpose="backup", user=True)

    def page(self, delta):
        return self._submit("set_page", self.token, delta)

    def relink(self, path):
        if not self.snapshot:
            raise ValueError(tr("Нет сессии для восстановления исходника"))
        self._submit("prepare_relink", self.snapshot["source"]["id"], path, purpose="prepare_relink", user=True)

    def _apply(self, snapshot):
        self.snapshot = snapshot
        for clip in snapshot["clips"]:
            clip["thumbnail_error"] = self._thumb_failed.get((clip["id"], clip["current_revision"]), "")
        if not self._draft_pending:
            self.draft_intent = snapshot["session"]["draft"]

    def _accept_index(self, metadata):
        if metadata.get("frame_count", 0) < 1 and not metadata.get("sha256"):
            return
        if self._index_busy:
            self._next_index = metadata
            return
        self._index_busy = True
        self._submit("accept_index", self.token, metadata, purpose="index")

    def _thumbnails(self):
        if self.closing or not self.snapshot or not self.metadata or not self.source_valid or self._relink:
            return
        for clip in self.snapshot["clips"]:
            key = (clip["id"], clip["current_revision"])
            if len(self._thumb_busy) >= 4:
                break
            if clip["thumbnail_path"] or key in self._thumb_busy or key in self._thumb_failed:
                continue
            if clip["bounds"]:
                start = clip["bounds"]["start"]
                at = Fraction(start["pts"] * start["time_base_num"], start["time_base_den"])
            else:
                observed = clip["observed"]
                begin, _ = observed_range(observed)
                origin = observed.get("in_origin") if observed["kind"] == "manual" else None
                at = begin + Fraction(*(origin or observed.get("origin") or self.metadata["container_start"]))
            payload = {"path": self.snapshot["source"]["path"], "metadata": self.metadata,
                       "at": rational(at), "preview_dir": str(self.root / "cache/previews")}
            request_id = self.media.request(self.token, "time_preview", payload, priority=2)
            self._media_requests[request_id] = {"purpose": "thumbnail", "clip": key}
            self._thumb_busy.add(key)

    def _thumbnail_error(self, key, message, events):
        self._thumb_busy.discard(key)
        self._thumb_failed[key] = message
        if self.snapshot:
            self._apply(self.snapshot)
            events.append({"kind": "snapshot", "snapshot": self.snapshot})

    def poll(self):
        events = []
        for message in self.repository.poll():
            context = self._contexts.pop(message["id"], {})
            if context.get("draft"):
                self._draft_pending -= 1
            if context.get("user"):
                self.pending_user -= 1
            operation, purpose = message["operation"], context.get("purpose")
            if purpose == "external":
                events.append({"kind": "repository", **message})
                continue
            if operation == "close":
                self.repository.finish_close("error" not in message)
                self.closed = "error" not in message
                self.closing = False
                events.append({"kind": "closed" if self.closed else "error", "message": message.get("error", "")})
                continue
            if operation == "startup":
                if "error" in message:
                    events.append({"kind": "library_error", "message": message["error"]})
                else:
                    self.ready = True
                    events.append({"kind": "startup", **message["result"]})
                continue
            # Old generations may finish durable writes, but never update a new view.
            active = message["context"] == self.token
            if purpose == "index":
                self._index_busy = False
            if purpose == "checkpoint":
                self._checkpoint_busy = False
            if "error" in message:
                if active:
                    if message.get("error_type") == "SourceChanged":
                        self.source_valid = False
                        self._submit("flag_changed", self.token)
                    events.append({"kind": "error", "request_id": message["id"], "message": message["error"]})
                    if operation in ("mark_in", "cancel_draft", "create_clip", "trim_clip", "undo") and not self.closing:
                        self._submit("view_token", self.token)
                if active and purpose == "thumbnail":
                    key = context["clip"]
                    self._thumbnail_error(key, message["error"], events)
                continue
            if not active:
                continue
            value = message["result"]
            if purpose == "shortcuts":
                events.append({"kind": "shortcuts_saved", "values": value})
            elif purpose == "backup":
                events.append({"kind": "backup_saved", "path": value})
            elif purpose == "prepare_relink":
                self._relink = value
                self._start_media()
                self.metadata = None
                self.source_valid = True
                self.media.begin(self.token, value, self.root / "cache/frame-index", self.prepare_index)
                events.append({"kind": "status", "message": tr("Проверяем выбранный исходник…")})
            elif isinstance(value, dict) and value.get("session"):
                self._apply(value)
                if purpose == "bind":
                    self._start_media()
                    self.media.begin(self.token, value["source"], self.root / "cache/frame-index", self.prepare_index)
                    events.append({"kind": "source_bound", "snapshot": value})
                elif purpose == "relink_commit":
                    self._relink = None
                    events.append({"kind": "relinked", "snapshot": value})
                    if self.metadata:
                        self._accept_index(self.metadata)
                elif purpose == "thumbnail":
                    self._thumb_busy.discard(context["clip"])
                events.append({"kind": "snapshot", "snapshot": value})
                if operation == "create_clip":
                    events.append({"kind": "clip_saved", "clip_id": value["committed_clip_id"], "request_id": message["id"]})
                elif operation in ("mark_in", "cancel_draft", "undo", "trim_clip"):
                    events.append({"kind": "saved", "operation": operation, "request_id": message["id"]})
            if purpose == "index" and self._next_index is not None and not self.closing:
                metadata, self._next_index = self._next_index, None
                self._accept_index(metadata)
            if purpose == "checkpoint" and self._next_checkpoint and not self.closing:
                payload, self._next_checkpoint = self._next_checkpoint, None
                if payload["token"] == self.token:
                    self.checkpoint(payload["position"], payload["speed"], payload["retro"])
        if self.closed:
            return events
        if self.media:
            for message in self.media.poll():
                request = self._media_requests.pop(message.get("request_id"), None)
                if message.get("token") != self.token or self.closing:
                    continue
                kind = message["kind"]
                if kind in ("metadata", "progress", "ready"):
                    metadata = message["metadata"]
                    if self.metadata is None or metadata["frame_count"] >= self.metadata["frame_count"]:
                        self.metadata = metadata
                    if self._relink:
                        if metadata.get("sha256") and not self._relink.get("committing"):
                            self._relink["committing"] = True
                            self._submit("commit_relink", self._relink["id"], self._relink["path"],
                                         self._relink["identity"], metadata["sha256"], self.token, purpose="relink_commit")
                    elif self.snapshot and (metadata["frame_count"] or metadata.get("sha256")):
                        self._accept_index(metadata)
                    events.append({"kind": "index_progress", "metadata": self.metadata,
                                   "stage": message.get("stage", "ready" if kind == "ready" else "index")})
                elif kind in ("index_error", "request_error"):
                    if request and request["purpose"] == "thumbnail":
                        self._thumbnail_error(request["clip"], message["message"], events)
                    if message.get("error_type") == "SourceChanged":
                        self.source_valid = False
                        if self._relink:
                            self._relink = None
                            self.metadata = None
                        else:
                            self._submit("flag_changed", self.token)
                    elif message.get("error_type") == "WorkerExited":
                        self.source_valid = False
                    if not request or request["purpose"] != "thumbnail":
                        events.append({"kind": "preview_error" if request else "media_error",
                                       "request_id": message.get("request_id"), "message": message["message"]})
                elif kind == "result" and request:
                    if request["purpose"] == "thumbnail":
                        clip_id, revision = request["clip"]
                        rid = self._submit("attach_thumbnail", clip_id, revision, message["result"]["paths"][0], purpose="thumbnail")
                        self._contexts[rid]["clip"] = request["clip"]
                    else:
                        events.append({"kind": "preview", "request_id": message["request_id"], **message["result"]})
        if not self.closing and not self._index_busy and self._next_index and self.snapshot:
            metadata, self._next_index = self._next_index, None
            self._accept_index(metadata)
        if not self.closing and not self._checkpoint_busy and self._next_checkpoint:
            payload, self._next_checkpoint = self._next_checkpoint, None
            if payload["token"] == self.token:
                self.checkpoint(payload["position"], payload["speed"], payload["retro"])
        if not self.closing:
            self._thumbnails()
        return events

    def close(self, checkpoint=None):
        if not self.closing and not self.closed:
            self.closing = True
            self.repository.close_async(checkpoint)

    def stop_media(self):
        if self.media:
            self.media.close()
