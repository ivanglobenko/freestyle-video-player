"""Immutable export snapshots and persisted analysis coverage, one SQL owner."""

from freestyle_video_player.application.i18n import tr

import hashlib
import json
import math
from pathlib import Path
from uuid import uuid4

from freestyle_video_player.domain.notes import apply_note_defaults, validate_required_fields
from freestyle_video_player.domain.processing import ANALYSIS_POLICY, analysis_config, activity_intervals


def pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


class ProcessingRepository:
    def processing_settings(self):
        return self._setting("processing", {"export_root": "", "model_path": ""})

    def save_processing_settings(self, values):
        with self.transaction():
            self._set("processing", values)
        return values

    def source_analysis_config(self, token):
        source_id = self._session(token)["source_revision_id"]
        return analysis_config(self._setting("analysis:" + source_id, {}))

    def save_analysis_config(self, token, values):
        source_id = self._session(token)["source_revision_id"]
        config = analysis_config(values)
        with self.transaction():
            self._set("analysis:" + source_id, config)
        return config

    def recover_processing(self):
        with self.transaction():
            self.connection.execute("UPDATE activity_runs SET state='interrupted' WHERE state='running'")
            self.connection.execute("UPDATE export_jobs SET state='interrupted' WHERE state IN ('queued','running','verifying')")

    def prepare_export(self, token, clip_ids, export_root):
        if not clip_ids or len(clip_ids) > 50:
            raise ValueError(tr("Выберите от 1 до 50 фрагментов"))
        return self._prepare_exports(token, clip_ids, export_root)

    def prepare_all_export(self, token, export_root):
        session = self._session(token)
        ids = [row[0] for row in self.connection.execute(
            'SELECT id FROM clips WHERE session_id=? AND deleted_at IS NULL ORDER BY created_at', (session['id'],))]
        if not ids:
            raise ValueError(tr('Нет фрагментов для экспорта'))
        return self._prepare_exports(token, ids, export_root)

    def _prepare_exports(self, token, clip_ids, export_root):
        session = self._session(token)
        settings = self.note_settings()
        plans = []
        for clip_id in dict.fromkeys(clip_ids):
            clip = self._clip(clip_id)
            if clip["session_id"] != session["id"] or clip["deleted_at"]:
                raise ValueError(tr("Фрагмент отменён или относится к другой записи"))
            paired = self.connection.execute("SELECT id FROM multicam_cuts WHERE clip_id=?", (clip_id,)).fetchone()
            if paired:
                plans.extend(self._multicam_plans(paired[0], export_root))
                continue
            note = clip.get("note")
            note = self.note(note["id"]) if note else None
            fields = apply_note_defaults(note["fields"] if note else {}, settings)
            validate_required_fields(fields, settings)
            note = note or self.note_for_clip(clip_id)
            note = dict(note, fields=fields)
            source = self._source(clip["source_revision_id"], session["path"])
            from freestyle_video_player.adapters.files import assert_identity
            assert_identity(session["path"], source["identity"])
            plan = {"id": uuid4().hex, "schema_version": 1, "profile": "h264-sdr-crf18-aac",
                    "source": source, "clip": clip, "note": note,
                    "dictionary": self.dictionary(), "note_settings": settings,
                    "unclassified_trick_folder": str(tr("Без трюка")),
                    "export_root": str(Path(export_root).absolute())}
            plans.append(plan)
        from freestyle_video_player.adapters.library import now
        with self.transaction():
            for plan in plans:
                clip = plan["clip"]
                self.connection.execute("INSERT INTO export_jobs VALUES(?,?,?,?,?,?,?,?,?)",
                                        (plan["id"], clip["id"], clip["current_revision"], pack(plan), "queued", None, None, now(), now()))
            settings = self.processing_settings()
            self._set("processing", {**settings, "export_root": str(Path(export_root).absolute())})
        return plans

    def export_result(self, job_id, state, result=None, error=None):
        if state not in ("running", "verifying", "verified", "error", "cancelled"):
            raise ValueError(tr("Неизвестное состояние экспорта"))
        from freestyle_video_player.adapters.library import now
        with self.transaction():
            self.connection.execute("UPDATE export_jobs SET state=?,result_json=coalesce(?,result_json),error=?,updated_at=? WHERE id=?",
                                    (state, pack(result) if result else None, error, now(), job_id))
        return {"id": job_id, "state": state, "result": result, "error": error}

    def clip_exports(self, clip_id):
        rows = self.connection.execute("SELECT id,state,result_json,error FROM export_jobs WHERE clip_id=? ORDER BY updated_at DESC", (clip_id,)).fetchall()
        return [{**dict(row), "result": json.loads(row["result_json"]) if row["result_json"] else None} for row in rows]

    def exports_to_organize(self, root):
        root = Path(root).resolve()
        jobs = []
        for row in self.connection.execute("SELECT id,result_json FROM export_jobs WHERE state='verified' AND result_json IS NOT NULL"):
            result = json.loads(row['result_json'])
            video, metadata = Path(result['video_path']), Path(result['metadata_path'])
            if (video.is_relative_to(root) and metadata.is_relative_to(root)
                    and metadata.name.endswith('.fvp.json')):
                jobs.append({'id': row['id'], 'result': result})
        return {'root': str(root), 'jobs': jobs}

    def commit_export_paths(self, moved):
        from freestyle_video_player.adapters.library import now
        with self.transaction():
            for item in moved:
                row = self.connection.execute("SELECT result_json FROM export_jobs WHERE id=? AND state='verified'", (item['id'],)).fetchone()
                if not row or not row[0]:
                    continue
                previous = json.loads(row[0])
                result = item['result']
                if (previous['metadata_path'] == item['previous_metadata_path']
                        and previous['video_path'] == result['video_path']
                        and previous['video_sha256'] == result['video_sha256']):
                    self.connection.execute('UPDATE export_jobs SET result_json=?,updated_at=? WHERE id=?',
                                            (pack(result), now(), item['id']))
        return len(moved)

    def start_analysis(self, token, config, model_sha256, start=0.0):
        session = self._session(token)
        source = self._source(session["source_revision_id"], session["path"])
        return self._start_source_analysis(source, config, model_sha256, start)

    def _start_source_analysis(self, source, config, model_sha256, start=0.0):
        from freestyle_video_player.adapters.files import assert_identity
        assert_identity(source["path"], source["identity"])
        config = analysis_config(config)
        if not math.isfinite(start) or start < 0:
            raise ValueError(tr("Некорректное начало анализа"))
        key = hashlib.sha256(pack({"source": source["signature"], "config": config, "model": model_sha256,
                                   "policy": ANALYSIS_POLICY, "start": round(start, 3)}).encode()).hexdigest()
        cached = self.connection.execute("SELECT id FROM activity_runs WHERE source_revision_id=? AND cache_key=? AND state='complete' ORDER BY updated_at DESC LIMIT 1",
                                         (source["id"], key)).fetchone()
        if cached:
            return {**self.analysis_view(cached[0]), "cache_hit": True, "source": source}
        from freestyle_video_player.adapters.library import now
        run = uuid4().hex
        with self.transaction():
            self.connection.execute("INSERT INTO activity_runs VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                                    (run, source["id"], key, pack(config), model_sha256, source["signature"], start, start, "running", None, now(), now()))
        return {**self.analysis_view(run), "cache_hit": False, "source": source}

    def analysis_chunk(self, run_id, samples, covered_until, state="running", error=None):
        row = self.connection.execute("SELECT * FROM activity_runs WHERE id=?", (run_id,)).fetchone()
        if row is None or row["state"] != "running":
            raise ValueError(tr("Анализ уже завершён или отменён"))
        if state not in ("running", "complete", "cancelled", "error") or not math.isfinite(covered_until) or covered_until < row["covered_until"]:
            raise ValueError(tr("Некорректное покрытие анализа"))
        previous = row["covered_until"]
        clean = []
        for sample in samples:
            t, score = sample["time"], sample.get("score")
            if not isinstance(t, (int, float)) or not math.isfinite(t) or t < previous or t > covered_until:
                raise ValueError(tr("Некорректное время наблюдения"))
            if score is not None and (not isinstance(score, (int, float)) or not math.isfinite(score) or not 0 <= score <= 1):
                raise ValueError(tr("Некорректная уверенность детекции"))
            clean.append((t, score))
            previous = t
        from freestyle_video_player.adapters.library import now
        with self.transaction():
            count = self.connection.execute("SELECT count(*) FROM activity_samples WHERE run_id=?", (run_id,)).fetchone()[0]
            self.connection.executemany("INSERT INTO activity_samples VALUES(?,?,?,?)",
                                        [(run_id, count + i, t, score) for i, (t, score) in enumerate(clean)])
            self.connection.execute("UPDATE activity_runs SET covered_until=?,state=?,error=?,updated_at=? WHERE id=?",
                                    (covered_until, state, error, now(), run_id))
        return self.analysis_view(run_id)

    def end_analysis(self, run_id, state, error=None):
        row = self.connection.execute("SELECT covered_until,state FROM activity_runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            raise ValueError(tr("Анализ не найден"))
        if row["state"] != "running":
            return self.analysis_view(run_id)
        return self.analysis_chunk(run_id, [], row["covered_until"], state, error)

    def analysis_view(self, run_id):
        row = self.connection.execute("SELECT * FROM activity_runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            raise ValueError(tr("Анализ не найден"))
        config = json.loads(row["config_json"])
        samples = [dict(item) for item in self.connection.execute("SELECT time,score FROM activity_samples WHERE run_id=? ORDER BY sample_no", (run_id,))]
        uncertain = [{"time": sample["time"], "score": None if sample["score"] is None else 0.0} for sample in samples]
        positives = [sample for sample in samples if sample["score"] is not None and sample["score"] >= config["threshold"]]
        return {"id": row["id"], "source_revision_id": row["source_revision_id"], "config": config,
                "model_sha256": row["model_sha256"],
                "state": row["state"], "error": row["error"], "start": row["start"],
                "covered_until": row["covered_until"], "sample_count": len(samples),
                "positive_count": len(positives), "unknown_count": sum(sample["score"] is None for sample in samples),
                "first_positive": positives[0]["time"] if positives else None,
                "unknown_intervals": activity_intervals(uncertain, config, row["start"], row["covered_until"]),
                "intervals": activity_intervals(samples, config, row["start"], row["covered_until"], row["state"] == "complete")}
