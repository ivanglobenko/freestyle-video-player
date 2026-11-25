"""Paired cuts and immutable camera snapshots, using the library's SQL owner."""

import json
import hashlib
import os
from pathlib import Path
from uuid import uuid4

from freestyle_video_player.application.i18n import tr
from freestyle_video_player.adapters.files import assert_identity, signature
from freestyle_video_player.domain.clips import rational
from freestyle_video_player.domain.multicam import validate_project, cut_spans, seconds
from freestyle_video_player.domain.notes import apply_note_defaults, validate_required_fields
from freestyle_video_player.domain.processing import ANALYSIS_POLICY, analysis_config


def pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def observed_span(span):
    return {"kind": "manual", "in": span["begin"], "out": span["end"],
            "origin": span["part"]["origin"], "in_origin": span["part"]["origin"], "out_exclusive": True}


class MulticamRepository:
    def multicam_projects(self):
        return {"items": [dict(row) for row in self.connection.execute(
            "SELECT id,name FROM multicam_projects ORDER BY updated_at DESC")],
                "last": self._setting("last_multicam")}

    def multicam_project(self, project_id):
        row = self.connection.execute("SELECT config_json FROM multicam_projects WHERE id=?", (project_id,)).fetchone()
        if row is None:
            raise ValueError(tr("Сессия двух камер не найдена"))
        project = json.loads(row[0])
        project["cuts"] = [self.multicam_cut(item[0]) for item in self.connection.execute(
            "SELECT m.id FROM multicam_cuts m JOIN clips c ON c.id=m.clip_id "
            "WHERE m.project_id=? AND c.deleted_at IS NULL ORDER BY m.created_at DESC", (project_id,))]
        return project

    def save_multicam_project(self, value):
        from freestyle_video_player.adapters.library import now
        project = validate_project(value)
        project.pop("cuts", None)
        project["id"] = str(project.get("id") or uuid4().hex)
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

    def _camera_source(self, part):
        """Register within the caller's transaction, preserving active tokens."""
        from freestyle_video_player.adapters.library import now
        identity, path = part["identity"], part["path"]
        rows = self.connection.execute(
            "SELECT l.*,r.source_id FROM source_locations l JOIN source_revisions r ON r.id=l.source_revision_id "
            "WHERE l.path=? ORDER BY r.revision_no DESC", (os.path.normcase(path),)).fetchall()
        matching = next((row for row in rows if row["identity_status"] != "changed" and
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
            for camera_index, camera in enumerate(spans):
                for index, span in enumerate(camera):
                    span["source"], session = self._camera_source(span["part"])
                    if camera_index == index == 0:
                        session_id = session
            anchor = spans[0][0]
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

    def multicam_cut(self, cut_id):
        row = self.connection.execute("SELECT * FROM multicam_cuts WHERE id=?", (cut_id,)).fetchone()
        if row is None:
            raise ValueError(tr("Парный фрагмент не найден"))
        clip = self._clip(row["clip_id"])
        if clip.get("note"):
            clip["note"] = self.note(clip["note"]["id"])
        return {"id": row["id"], "project_id": row["project_id"], "clip": clip,
                "begin": json.loads(row["begin_json"]), "end": json.loads(row["end_json"]),
                "timeline": json.loads(row["timeline_json"]), "spans": json.loads(row["spans_json"])}

    def delete_multicam_cut(self, cut_id, deleted=True):
        from freestyle_video_player.adapters.library import now
        cut = self.multicam_cut(cut_id)
        with self.transaction():
            self.connection.execute("UPDATE clips SET deleted_at=? WHERE id=?", (now() if deleted else None, cut["clip"]["id"]))
        return self.multicam_project(cut["project_id"])

    def _multicam_plans(self, cut_id, export_root):
        cut = self.multicam_cut(cut_id)
        if cut["clip"]["deleted_at"]:
            raise ValueError(tr("Фрагмент отменён"))
        settings = self.note_settings()
        note = self.note_for_clip(cut["clip"]["id"])
        fields = apply_note_defaults(note["fields"], settings)
        validate_required_fields(fields, settings)
        note = dict(note, fields=fields)
        plans = []
        for camera, spans in enumerate(cut["spans"]):
            for span in spans:
                assert_identity(span["source"]["path"], span["source"]["identity"])
            plans.append({"id": uuid4().hex, "schema_version": 2, "kind": "multicam",
                "profile": "h264-sdr-crf18-aac", "source": spans[0]["source"], "clip": cut["clip"],
                "note": note, "dictionary": self.dictionary(), "note_settings": settings,
                "unclassified_trick_folder": str(tr("Без трюка")), "export_root": str(Path(export_root).absolute()),
                "spans": spans, "pair": {"id": cut["id"], "camera": camera, "cameras": len(cut["spans"]), "begin": cut["begin"],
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
