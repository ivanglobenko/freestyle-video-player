"""Paired cuts and immutable camera snapshots, using the library's SQL owner."""

from copy import deepcopy
from fractions import Fraction
import json
import hashlib
import os
from pathlib import Path
from uuid import uuid4

from freestyle_video_player.application.i18n import tr
from freestyle_video_player.adapters.files import SourceChanged, assert_identity, signature
from freestyle_video_player.domain.catalog import MARKS
from freestyle_video_player.domain.clips import FrameRef, observed_range, rational
from freestyle_video_player.domain.multicam import anchor_span, validate_project, cut_spans, recorded_cameras, seconds, track_from_recordings
from freestyle_video_player.domain.notes import apply_note_defaults, validate_required_fields
from freestyle_video_player.domain.processing import ANALYSIS_POLICY, analysis_config


def pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def observed_span(span):
    return {"kind": "manual", "in": span["begin"], "out": span["end"],
            "origin": span["part"]["origin"], "in_origin": span["part"]["origin"], "out_exclusive": True}


def saved_range(bounds, part):
    origin = seconds(part["origin"])
    return FrameRef(**bounds["start"]).time - origin, Fraction(*bounds["end_time"]) - origin


class MulticamRepository:
    def multicam_projects(self):
        # Creation order is stable, so "next/previous recording" follows the
        # order in which recordings were opened, not the last checkpoint.
        items = [dict(row) for row in self.connection.execute(
            "SELECT id,name FROM multicam_projects ORDER BY created_at, rowid")]
        legacy = [{"path": row["path"], "name": Path(row["path"]).name, "clips": row["clips"],
                   "source_id": row["source_revision_id"]}
                  for row in self.connection.execute(
            "SELECT s.path, s.source_revision_id, count(*) AS clips, max(c.created_at) AS latest FROM clips c "
            "JOIN sessions s ON s.id=c.session_id WHERE c.deleted_at IS NULL "
            "AND NOT EXISTS (SELECT 1 FROM multicam_cuts m WHERE m.clip_id=c.id) "
            "GROUP BY s.id ORDER BY latest DESC")]
        queue = self._setting("review_queue", [])
        if len(queue) > 1:
            order = {project_id: index for index, project_id in enumerate(queue)}
            items.sort(key=lambda item: order.get(item["id"], len(queue)))
        return {"items": items, "last": self._setting("last_multicam"), "legacy": legacy, "queue": queue}

    def open_review_queue(self, recordings):
        ids, errors = [], []
        for recording in recordings:
            try:
                ids.append(self.open_single_camera(recording)["id"])
            except (OSError, ValueError) as error:
                errors.append(f"{recording['path']}: {error}")
        if not ids:
            raise ValueError("\n".join(errors))
        with self.transaction():
            self._set("review_queue", list(dict.fromkeys(ids)))
            self._set("last_multicam", ids[0])
        return {"project": self.multicam_project(ids[0]), "errors": errors}

    def select_review_project(self, project_id):
        project = self.multicam_project(project_id)
        with self.transaction():
            self._set("last_multicam", project_id)
        return project

    def library_catalog(self):
        """Every training (session) and every saved fragment, for the catalog.

        Read from the database only: no recording is opened, so fragments of
        missing files are listed too, marked unavailable.
        """
        locations = self._setting("review_locations", {})
        marks = self._setting("clip_marks", {})
        present = {}

        def exists(path):
            if path not in present:
                present[path] = Path(path).is_file()
            return present[path]

        def thumbnail(value):
            try:
                return str(self._asset_path(value, "assets/thumbnails")) if value else None
            except ValueError:
                return None

        def note_values(row):
            fields = json.loads(row["fields_json"]) if row["fields_json"] else {}
            chosen = marks.get(row["clip_id"], ())
            return {key: str(fields.get(key) or "") for key in ("athlete", "trick", "direction", "rating", "description")} | {
                "text": row["edited_text"] or ""} | {mark: mark in chosen for mark in MARKS}

        trainings = []
        for row in self.connection.execute("SELECT id,name,config_json,created_at FROM multicam_projects ORDER BY created_at, rowid"):
            project = self._review_timeline(json.loads(row["config_json"]), locations)
            parts = [part for track in project["tracks"] for part in track["parts"]]
            recorded = project["tracks"][0].get("recorded_at")
            trainings.append({"id": row["id"], "name": row["name"], "spot": str(project.get("spot") or ""),
                              "recorded_at": recorded, "created_at": row["created_at"], "cameras": len(project["tracks"]),
                              "available": all(exists(part["path"]) for part in parts)})
        clip_columns = ("c.id AS clip_id, c.created_at, a.final_path AS thumbnail, n.fields_json, n.edited_text "
                        "FROM clips c LEFT JOIN clip_thumbnails t ON t.clip_id=c.id AND t.revision=c.current_revision "
                        "LEFT JOIN artifacts a ON a.id=t.artifact_id AND a.state='ready' "
                        "LEFT JOIN notes n ON n.id=(SELECT id FROM notes WHERE clip_id=c.id ORDER BY created_at DESC LIMIT 1) ")
        cards = []
        for row in self.connection.execute(
                "SELECT m.id AS cut_id, m.project_id, m.begin_json, m.spans_json, " + clip_columns +
                "JOIN multicam_cuts m ON m.clip_id=c.id WHERE c.deleted_at IS NULL"):
            paths = [locations.get(self._location_key(span["part"]), span["part"])["path"]
                     for camera in json.loads(row["spans_json"]) for span in camera]
            cards.append({"clip_id": row["clip_id"], "cut_id": row["cut_id"], "project_id": row["project_id"], "legacy": None,
                          "begin": float(seconds(json.loads(row["begin_json"]))), "created_at": row["created_at"],
                          "thumbnail_path": thumbnail(row["thumbnail"]), "available": all(exists(path) for path in paths),
                          **note_values(row)})
        legacy = {}
        for row in self.connection.execute(
                "SELECT s.path, s.source_revision_id, r.observed_json, " + clip_columns +
                "JOIN sessions s ON s.id=c.session_id JOIN clip_revisions r ON r.clip_id=c.id AND r.revision=c.current_revision "
                "WHERE c.deleted_at IS NULL AND NOT EXISTS (SELECT 1 FROM multicam_cuts m WHERE m.clip_id=c.id)"):
            key = row["source_revision_id"]
            if key not in legacy:
                legacy[key] = {"id": "legacy:" + key, "name": Path(row["path"]).name, "spot": "", "recorded_at": None,
                               "created_at": row["created_at"], "cameras": 1, "available": exists(row["path"]),
                               "legacy": {"path": row["path"], "id": key}}
                trainings.append(legacy[key])
            legacy[key]["created_at"] = min(legacy[key]["created_at"], row["created_at"])
            cards.append({"clip_id": row["clip_id"], "cut_id": None, "project_id": legacy[key]["id"],
                          "legacy": legacy[key]["legacy"], "begin": float(observed_range(json.loads(row["observed_json"]))[0]),
                          "created_at": row["created_at"], "thumbnail_path": thumbnail(row["thumbnail"]),
                          "available": exists(row["path"]), **note_values(row)})
        return {"trainings": trainings, "cards": cards}

    def set_clip_mark(self, clip_id, mark, value):
        """Mark a fragment «Избранное» or «Для анализа»; kept with the settings, the schema stays."""
        if mark not in MARKS:
            raise ValueError(tr("Неизвестная отметка фрагмента"))
        if self.connection.execute("SELECT 1 FROM clips WHERE id=? AND deleted_at IS NULL", (clip_id,)).fetchone() is None:
            raise ValueError(tr("Фрагмент не найден"))
        with self.transaction():
            marks = self._setting("clip_marks", {})
            chosen = [item for item in marks.get(clip_id, []) if item != mark] + ([mark] if value else [])
            if chosen:
                marks[clip_id] = sorted(chosen)
            else:
                marks.pop(clip_id, None)
            self._set("clip_marks", marks)
        return {"clip_id": clip_id} | {item: item in chosen for item in MARKS}

    def save_training_details(self, project_id, name, spot):
        """Rename a training and set its spot; the catalog groups by them."""
        from freestyle_video_player.adapters.library import now
        name, spot = str(name).strip(), str(spot).strip()
        if len(name) > 200 or len(spot) > 200:
            raise ValueError(tr("Название и спот — не длиннее 200 символов"))
        row = self.connection.execute("SELECT config_json FROM multicam_projects WHERE id=?", (project_id,)).fetchone()
        if row is None:
            raise ValueError(tr("Сессия не найдена"))
        project = json.loads(row[0])
        project["spot"] = spot
        if name:
            project["name"] = name
        project = validate_project(project)
        with self.transaction():
            self.connection.execute("UPDATE multicam_projects SET name=?,config_json=?,updated_at=? WHERE id=?",
                                    (project["name"], pack(project), now(), project_id))
        return {"id": project_id, "name": project["name"], "spot": project["spot"], "catalog": self.library_catalog()}

    def open_single_camera(self, recording):
        """Open one recording as a one-camera session, reusing an existing one.

        Clips saved by earlier versions for the same unchanged file are adopted
        as fragments of that session; notes, audio and exports keep their clip.
        """
        assert_identity(recording["path"], recording["identity"])
        key = (os.path.normcase(str(Path(recording["path"]).absolute())), signature(recording["identity"]))
        project_id = None
        locations = self._setting("review_locations", {})
        for row in self.connection.execute(
                "SELECT id,config_json FROM multicam_projects ORDER BY (id=?) DESC, updated_at DESC, rowid DESC",
                (self._setting("last_multicam"),)):
            tracks = self._review_timeline(json.loads(row["config_json"]), locations)["tracks"]
            part = tracks[0]["parts"][0]
            if (os.path.normcase(str(Path(part["path"]).absolute())), signature(part["identity"])) == key:
                project_id = row["id"]
                break
        fresh = project_id is None
        if fresh:
            project_id = self.save_multicam_project({"tracks": [track_from_recordings([recording])]})["id"]
        self._adopt_single_clips(project_id, fresh)
        from freestyle_video_player.adapters.library import now
        with self.transaction():
            self._set("last_multicam", project_id)
            self.connection.execute("UPDATE multicam_projects SET updated_at=? WHERE id=?", (now(), project_id))
        return self.multicam_project(project_id)

    def _adopt_single_clips(self, project_id, fresh=False):
        from freestyle_video_player.adapters.library import now
        project = self.multicam_project(project_id)
        project.pop("cuts", None)
        part = project["tracks"][0]["parts"][0]
        duration = seconds(part["duration"])
        with self.transaction():
            source, session_id = self._camera_source(part)
            rows = self.connection.execute(
                "SELECT c.id,c.created_at,r.observed_json,r.bounds_json FROM clips c "
                "JOIN clip_revisions r ON r.clip_id=c.id AND r.revision=c.current_revision "
                "WHERE c.source_revision_id=? AND c.deleted_at IS NULL "
                "AND NOT EXISTS (SELECT 1 FROM multicam_cuts m WHERE m.clip_id=c.id) ORDER BY c.created_at",
                (source["id"],)).fetchall()
            for row in rows:
                observed = json.loads(row["observed_json"])
                saved = json.loads(row["bounds_json"]) if row["bounds_json"] else None
                if saved:
                    begin, end = saved_range(saved, part)
                else:
                    begin, end = observed_range(observed)
                    begin, end = max(Fraction(0), begin), min(duration, end)
                if end <= begin:
                    continue
                spans = [[{"part": deepcopy(part), "begin": rational(begin), "end": rational(end),
                           "timeline_start": [0, 1], "source": source}]]
                if saved:
                    spans[0][0]["bounds"] = saved
                self.connection.execute("INSERT INTO multicam_cuts VALUES(?,?,?,?,?,?,?,?)",
                    (uuid4().hex, project_id, row["id"], pack(project), pack(spans), pack(rational(begin)),
                     pack(rational(end)), row["created_at"]))
            session = self.connection.execute("SELECT position_json FROM sessions WHERE id=?", (session_id,)).fetchone()
            if fresh and session:
                project["position"] = rational(min(duration, max(Fraction(0), Fraction(*json.loads(session[0])))))
                self.connection.execute("UPDATE multicam_projects SET config_json=?,updated_at=? WHERE id=?",
                                        (pack(project), now(), project_id))

    @staticmethod
    def _location_key(part):
        return pack([os.path.normcase(part["path"]), signature(part["identity"])])

    def _review_timeline(self, timeline, locations):
        if locations:
            for track in timeline["tracks"]:
                for part in track["parts"]:
                    source = locations.get(self._location_key(part))
                    if source:
                        part.update(path=source["path"], identity=source["identity"], source_revision_id=source["id"])
        return timeline

    def legacy_review_clips(self, source_id):
        rows = self.connection.execute("SELECT id FROM clips WHERE source_revision_id=? AND deleted_at IS NULL "
            "AND NOT EXISTS (SELECT 1 FROM multicam_cuts WHERE clip_id=clips.id) ORDER BY created_at DESC", (source_id,))
        return [self._clip(row[0]) for row in rows]

    def review_sources(self, project_id):
        row = self.connection.execute("SELECT config_json FROM multicam_projects WHERE id=?", (project_id,)).fetchone()
        project = self._review_timeline(json.loads(row[0]), self._setting("review_locations", {}))
        sources = {}
        with self.transaction():
            for track in project["tracks"]:
                for part in track["parts"]:
                    source, _ = self._camera_source(part, historical=True)
                    sources[source["id"]] = source
        for source in sources.values():
            try:
                assert_identity(source["path"], source["identity"])
                source["available"] = True
            except (OSError, SourceChanged):
                source["available"] = False
        return list(sources.values())

    def record_review_hash(self, source, digest):
        assert_identity(source["path"], source["identity"])
        with self.transaction():
            stored = self._source(source["id"], source["path"])
            if signature(stored["identity"]) != signature(source["identity"]) or stored["sha256"] not in (None, digest):
                raise SourceChanged(tr("Хеш исходника изменился; прежняя разметка сохранена отдельно"))
            self.connection.execute("UPDATE source_revisions SET sha256=? WHERE id=?", (digest, source["id"]))

    def multicam_project(self, project_id):
        row = self.connection.execute("SELECT config_json FROM multicam_projects WHERE id=?", (project_id,)).fetchone()
        if row is None:
            raise ValueError(tr("Сессия не найдена"))
        locations = self._setting("review_locations", {})
        project = self._review_timeline(json.loads(row[0]), locations)
        project["cuts"] = [self.multicam_cut(item[0], locations) for item in self.connection.execute(
            "SELECT m.id FROM multicam_cuts m JOIN clips c ON c.id=m.clip_id "
            "WHERE m.project_id=? AND c.deleted_at IS NULL ORDER BY m.created_at DESC", (project_id,))]
        return project

    def save_multicam_project(self, value):
        from freestyle_video_player.adapters.library import now
        project = validate_project(value)
        project.pop("cuts", None)
        project["id"] = str(project.get("id") or uuid4().hex)
        if "spot" not in project:
            row = self.connection.execute("SELECT config_json FROM multicam_projects WHERE id=?", (project["id"],)).fetchone()
            if row and json.loads(row[0]).get("spot"):
                project["spot"] = json.loads(row[0])["spot"]
        project["position"] = rational(seconds(project.get("position", [0, 1])))
        if project.get("draft") is not None:
            project["draft"] = rational(seconds(project["draft"]))
        with self.transaction():
            self.connection.execute("INSERT INTO multicam_projects VALUES(?,?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET name=excluded.name,config_json=excluded.config_json,updated_at=excluded.updated_at",
                (project["id"], project["name"], pack(project), now(), now()))
            self._set("last_multicam", project["id"])
            self.fault("multicam_project_before_commit")
        return self.multicam_project(project["id"])

    def save_multicam_state(self, project_id, values):
        project = self.multicam_project(project_id)
        for key in ("position", "draft", "primary", "pip", "secondary_visible", "activity_mode"):
            if key in values:
                project[key] = values[key]
        return self.save_multicam_project(project)

    def multicam_activity(self, project_id, camera):
        track = self.multicam_project(project_id)['tracks'][camera]
        result = []
        for part in track['parts']:
            assert_identity(part['path'], part['identity'])
            with self.transaction():
                source, _ = self._camera_source(part)
            config = analysis_config(self._setting('analysis:' + source['id'], {}))
            run = None
            for row in self.connection.execute('SELECT * FROM activity_runs WHERE source_revision_id=? ORDER BY updated_at DESC, rowid DESC', (source['id'],)):
                expected = hashlib.sha256(pack({'source': source['signature'], 'config': config,
                    'model': row['model_sha256'], 'policy': ANALYSIS_POLICY, 'start': round(row['start'], 3)}).encode()).hexdigest()
                if row['cache_key'] == expected:
                    run = self.analysis_view(row['id'])
                    break
            result.append({'run': run, 'config': config})
        return result

    def start_multicam_analysis(self, project_id, camera, part_index, config, model_sha256, start=0.):
        part = self.multicam_project(project_id)['tracks'][camera]['parts'][part_index]
        assert_identity(part['path'], part['identity'])
        config = analysis_config(config)
        with self.transaction():
            source, _ = self._camera_source(part)
            self._set('analysis:' + source['id'], config)
        return self._start_source_analysis(source, config, model_sha256, start)

    def _camera_source(self, part, *, historical=False):
        """Register within the caller's transaction, preserving active tokens."""
        from freestyle_video_player.adapters.library import now
        identity, path = part["identity"], part["path"]
        rows = self.connection.execute(
            "SELECT l.*,r.source_id FROM source_locations l JOIN source_revisions r ON r.id=l.source_revision_id "
            "WHERE l.path=? ORDER BY r.revision_no DESC", (os.path.normcase(path),)).fetchall()
        if part.get("source_revision_id"):
            rows.sort(key=lambda row: row["source_revision_id"] != part["source_revision_id"])
        matching = next((row for row in rows if (historical or row["identity_status"] != "changed") and
                         signature(json.loads(row["identity_json"])) == signature(identity)), None)
        if matching:
            revision_id = matching["source_revision_id"]
        else:
            source_id, revision_id = (rows[0]["source_id"] if rows else uuid4().hex), uuid4().hex
            if not rows:
                self.connection.execute("INSERT INTO sources(id,display_name,original_path_hint,created_at) VALUES(?,?,?,?)",
                    (source_id, Path(path).name, path, now()))
            revision = self.connection.execute("SELECT coalesce(max(revision_no),0)+1 FROM source_revisions WHERE source_id=?", (source_id,)).fetchone()[0]
            self.connection.execute("INSERT INTO source_revisions VALUES(?,?,?,?,?,?,?)",
                (revision_id, source_id, revision, signature(identity), pack(identity), None, now()))
            self.connection.execute("INSERT INTO source_locations VALUES(?,?,?,?,?,?)",
                (uuid4().hex, revision_id, os.path.normcase(path), pack(identity), "provisional", now()))
        session = self.connection.execute("SELECT id FROM sessions WHERE source_revision_id=?", (revision_id,)).fetchone()
        session_id = session[0] if session else uuid4().hex
        if session is None:
            self.connection.execute("INSERT INTO sessions(id,source_revision_id,path,open_token,updated_at) VALUES(?,?,?,?,?)",
                (session_id, revision_id, path, uuid4().hex, now()))
        return self._source(revision_id, path), session_id

    def create_multicam_cut(self, project_id, timeline, begin, end):
        from freestyle_video_player.adapters.library import now
        self.multicam_project(project_id)
        timeline = validate_project(timeline)
        if timeline.get("id") != project_id:
            raise ValueError(tr("Сессия фрагмента изменилась. Выберите нужную сессию снова"))
        timeline.pop("cuts", None)
        spans = cut_spans(timeline, begin, end)
        # Check all participants before opening the atomic paired-cut transaction.
        for camera in spans:
            for span in camera:
                assert_identity(span["part"]["path"], span["part"]["identity"])
        clip_id, cut_id, command = uuid4().hex, uuid4().hex, uuid4().hex
        with self.transaction():
            session_id = None
            for camera in spans:
                for span in camera:
                    span["source"], session = self._camera_source(span["part"])
                    session_id = session_id or session
            anchor = anchor_span(spans)
            self.connection.execute("INSERT INTO clips VALUES(?,?,?,?,?,?,?)",
                (clip_id, session_id, anchor["source"]["id"], 1, "manual", None, now()))
            self.connection.execute("INSERT INTO clip_revisions VALUES(?,?,?,?,?,?,?)",
                (clip_id, 1, pack(observed_span(anchor)), None, "pending", command, now()))
            self._log(session_id, "create_clip", clip_id, {"draft": None}, {"multicam_cut": cut_id}, command)
            self.connection.execute("INSERT INTO multicam_cuts VALUES(?,?,?,?,?,?,?,?)",
                (cut_id, project_id, clip_id, pack(timeline), pack(spans), pack(rational(seconds(begin))), pack(rational(seconds(end))), now()))
            project = self.multicam_project(project_id)
            project.pop("cuts", None)
            project["draft"] = None
            self.connection.execute("UPDATE multicam_projects SET config_json=?,updated_at=? WHERE id=?", (pack(project), now(), project_id))
            self.fault("multicam_cut_before_commit")
        return self.multicam_cut(cut_id)

    def multicam_cut(self, cut_id, locations=None):
        row = self.connection.execute("SELECT * FROM multicam_cuts WHERE id=?", (cut_id,)).fetchone()
        if row is None:
            raise ValueError(tr("Фрагмент не найден"))
        clip = self._clip(row["clip_id"])
        if clip.get("note"):
            clip["note"] = self.note(clip["note"]["id"])
        spans = json.loads(row["spans_json"])
        if locations is None:
            locations = self._setting("review_locations", {})
        if locations:
            for camera in spans:
                for span in camera:
                    replacement = locations.get(self._location_key(span["part"]))
                    if replacement and replacement["id"] == span["source"]["id"]:
                        span["part"].update(path=replacement["path"], identity=replacement["identity"], source_revision_id=replacement["id"])
                        span["source"] = replacement
        begin, end = json.loads(row["begin_json"]), json.loads(row["end_json"])
        # Earlier 0.9 sessions adopted legacy clips without copying their indexed bounds.
        if clip["bounds"] and not clip["observed"].get("out_exclusive") and len(spans) == len(spans[0]) == 1:
            span = spans[0][0]
            if "bounds" not in span:
                begin, end = map(rational, saved_range(clip["bounds"], span["part"]))
                span.update(begin=begin, end=end, bounds=clip["bounds"])
        return {"id": row["id"], "project_id": row["project_id"], "clip": clip,
                "begin": begin, "end": end, "timeline": self._review_timeline(json.loads(row["timeline_json"]), locations), "spans": spans}

    def delete_multicam_cut(self, cut_id, deleted=True):
        from freestyle_video_player.adapters.library import now
        cut = self.multicam_cut(cut_id)
        with self.transaction():
            clip = cut["clip"]
            if bool(clip["deleted_at"]) != deleted:
                self._log(clip["session_id"], "cut_visibility", clip["id"], {"deleted_at": clip["deleted_at"]}, None)
                self.connection.execute("UPDATE clips SET deleted_at=? WHERE id=?", (now() if deleted else None, clip["id"]))
        return self.multicam_project(cut["project_id"])

    def _cut_range(self, cut_id, clip, spans, begin, end, revision, source_id):
        self.connection.execute("UPDATE multicam_cuts SET spans_json=?,begin_json=?,end_json=? WHERE id=?",
                                (pack(spans), pack(begin), pack(end), cut_id))
        self.connection.execute("UPDATE clips SET current_revision=?,source_revision_id=? WHERE id=?",
                                (revision, source_id, clip["id"]))

    def retime_multicam_cut(self, cut_id, begin, end):
        """Move a saved fragment's start/end; the note stays with it and Undo restores the old range."""
        from freestyle_video_player.adapters.library import now
        row = self.connection.execute("SELECT * FROM multicam_cuts WHERE id=?", (cut_id,)).fetchone()
        if row is None:
            raise ValueError(tr("Фрагмент не найден"))
        clip = self._clip(row["clip_id"])
        if clip["deleted_at"]:
            raise ValueError(tr("Фрагмент удалён"))
        begin, end = rational(seconds(begin)), rational(seconds(end))
        timeline = self._review_timeline(json.loads(row["timeline_json"]), self._setting("review_locations", {}))
        timeline.pop("cuts", None)
        spans = cut_spans(timeline, begin, end)
        for camera in spans:
            for span in camera:
                assert_identity(span["part"]["path"], span["part"]["identity"])
        command = uuid4().hex
        with self.transaction():
            for camera in spans:
                for span in camera:
                    span["source"], _ = self._camera_source(span["part"])
            anchor = anchor_span(spans)
            revision = self.connection.execute("SELECT max(revision)+1 FROM clip_revisions WHERE clip_id=?", (clip["id"],)).fetchone()[0]
            self.connection.execute("INSERT INTO clip_revisions VALUES(?,?,?,?,?,?,?)",
                (clip["id"], revision, pack(observed_span(anchor)), None, "pending", command, now()))
            before = {"spans": json.loads(row["spans_json"]), "begin": json.loads(row["begin_json"]), "end": json.loads(row["end_json"]),
                      "revision": clip["current_revision"], "source_revision_id": clip["source_revision_id"]}
            self._log(clip["session_id"], "retime_cut", clip["id"], before, {"begin": begin, "end": end, "revision": revision}, command)
            self._cut_range(cut_id, clip, spans, begin, end, revision, anchor["source"]["id"])
        return self.multicam_project(row["project_id"])

    def undo_multicam_action(self, project_id):
        from freestyle_video_player.adapters.library import now
        command = self.connection.execute(
            "SELECT l.* FROM command_log l JOIN multicam_cuts m ON m.clip_id=l.clip_id "
            "JOIN clips c ON c.id=l.clip_id WHERE m.project_id=? AND l.undone_by IS NULL "
            "AND (l.kind='cut_visibility' OR (l.kind IN ('create_clip','edit_note','retime_cut') AND c.deleted_at IS NULL)) "
            "ORDER BY l.rowid DESC LIMIT 1", (project_id,)).fetchone()
        if command and command["kind"] == "edit_note":
            self.undo_note({"id": command["session_id"]}, command)
        elif command and command["kind"] == "retime_cut":
            before = json.loads(command["before_json"])
            cut_id = self.connection.execute("SELECT id FROM multicam_cuts WHERE clip_id=?", (command["clip_id"],)).fetchone()[0]
            with self.transaction():
                self._cut_range(cut_id, {"id": command["clip_id"]}, before["spans"], before["begin"], before["end"],
                                before["revision"], before["source_revision_id"])
                undo = self._log(command["session_id"], "undo", command["clip_id"], None, {"undoes": command["id"]})
                self.connection.execute("UPDATE command_log SET undone_by=? WHERE id=?", (undo, command["id"]))
        elif command:
            with self.transaction():
                deleted = now() if command["kind"] == "create_clip" else json.loads(command["before_json"])["deleted_at"]
                self.connection.execute("UPDATE clips SET deleted_at=? WHERE id=?", (deleted, command["clip_id"]))
                undo = self._log(command["session_id"], "undo", command["clip_id"], None, {"undoes": command["id"]})
                self.connection.execute("UPDATE command_log SET undone_by=? WHERE id=?", (undo, command["id"]))
        return self.multicam_project(project_id)

    def _multicam_plans(self, cut_id, export_root):
        cut = self.multicam_cut(cut_id)
        if cut["clip"]["deleted_at"]:
            raise ValueError(tr("Фрагмент отменён"))
        settings = self.note_settings()
        note = self.note_for_clip(cut["clip"]["id"])
        fields = apply_note_defaults(note["fields"], settings)
        validate_required_fields(fields, settings)
        note = dict(note, fields=fields)
        plans, cameras = [], len(recorded_cameras(cut["spans"]))
        for camera, spans in enumerate(cut["spans"]):
            if not spans:
                continue
            for span in spans:
                assert_identity(span["source"]["path"], span["source"]["identity"])
            plans.append({"id": uuid4().hex, "schema_version": 2, "kind": "multicam",
                "profile": "h264-sdr-crf18-aac", "source": spans[0]["source"], "clip": cut["clip"],
                "note": note, "dictionary": self.dictionary(), "note_settings": settings,
                "unclassified_trick_folder": str(tr("Без трюка")), "export_root": str(Path(export_root).absolute()),
                "spans": spans, "pair": {"id": cut["id"], "camera": camera, "cameras": cameras, "begin": cut["begin"],
                                          "end": cut["end"], "timeline": cut["timeline"]}})
        return plans

    def prepare_multicam_export(self, cut_ids, export_root):
        if not 1 <= len(cut_ids) <= 50:
            raise ValueError(tr("Выберите от 1 до 50 фрагментов"))
        return self._prepare_camera_exports(cut_ids, export_root)

    def prepare_all_multicam_export(self, project_id, export_root):
        self.multicam_project(project_id)
        ids = [row[0] for row in self.connection.execute(
            'SELECT m.id FROM multicam_cuts m JOIN clips c ON c.id=m.clip_id '
            'WHERE m.project_id=? AND c.deleted_at IS NULL ORDER BY m.created_at', (project_id,))]
        if not ids:
            raise ValueError(tr('Нет фрагментов для экспорта'))
        return self._prepare_camera_exports(ids, export_root)

    def _prepare_camera_exports(self, cut_ids, export_root):
        from freestyle_video_player.adapters.library import now
        plans = [plan for cut_id in dict.fromkeys(cut_ids) for plan in self._multicam_plans(cut_id, export_root)]
        with self.transaction():
            for plan in plans:
                clip = plan["clip"]
                self.connection.execute("INSERT INTO export_jobs VALUES(?,?,?,?,?,?,?,?,?)",
                    (plan["id"], clip["id"], clip["current_revision"], pack(plan), "queued", None, None, now(), now()))
            self._set("processing", {**self.processing_settings(), "export_root": str(Path(export_root).absolute())})
        return plans
