"""Voice persistence mixed into the single-owner Library; audio survives source loss."""

from freestyle_video_player.application.i18n import tr

from datetime import datetime, timezone
import hashlib
from importlib.resources import files
import json
import os
from pathlib import Path
import shutil
from uuid import uuid4

from freestyle_video_player.adapters.audio import spool_to_wav
from freestyle_video_player.domain.notes import (PARSER_VERSION, apply_note_defaults, athlete_names, edit_athlete_names,
                                                note_settings, parse_note, popular_names, recognition_hints, trick_language, trick_name, validate_dictionary,
                                                validate_required_fields)


def now():
    return datetime.now(timezone.utc).isoformat()


def pack(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


class NoteRepository:
    def note_settings(self):
        return note_settings(self._setting("note_settings", {}))

    def save_note_settings(self, values):
        clean = note_settings(values)
        with self.transaction():
            self._set("note_settings", clean)
        return clean

    def voice_settings(self):
        return self._setting("voice", {"automatic": True, "device_id": "", "model_path": ""})

    def save_voice_settings(self, values):
        clean = {"automatic": bool(values["automatic"]), "device_id": str(values.get("device_id", "")),
                 "model_path": str(values.get("model_path", ""))}
        with self.transaction():
            self._set("voice", clean)
        return clean

    def save_playlist(self, items, index):
        if len(items) > 10000 or (items and not 0 <= index < len(items)):
            raise ValueError(tr("Некорректная очередь записей"))
        clean = []
        for item in items:
            if not isinstance(item.get("path"), str) or "://" in item["path"]:
                raise ValueError(tr("Нужны локальные файлы"))
            clean.append({"path": item["path"], "recorded_at": item.get("recorded_at"), "order_basis": item.get("order_basis", "selection")})
        value = {"items": clean, "index": index}
        with self.transaction():
            self._set("playlist", value)
        return value

    def dictionary(self):
        seed = json.loads(files("freestyle_video_player").joinpath("data/tricks.json").read_text(encoding="utf-8"))
        value = self._setting("trick_dictionary", seed)
        if value is not seed and value.get("dictionary_id") == seed["dictionary_id"]:
            # A dictionary the user saved keeps its entries; it only gains the names
            # in other languages added to the built-in one since (not stored).
            known = {entry["id"]: entry.get("names", {}) for entry in seed["entries"]}
            value = {**value, "entries": [{**entry, "names": {**known.get(entry["id"], {}), **entry.get("names", {})}}
                                          if known.get(entry["id"]) else entry for entry in value["entries"]]}
            try:
                return validate_dictionary(value)
            except ValueError:
                return validate_dictionary(self._setting("trick_dictionary", seed))  # a user alias clashes: as saved
        return validate_dictionary(value)

    def import_dictionary(self, path):
        path = Path(path)
        if path.stat().st_size > 2 * 1024 * 1024:
            raise ValueError(tr("Словарь слишком велик"))
        value = validate_dictionary(json.loads(path.read_text(encoding="utf-8")))
        return self.save_dictionary(value)

    def save_dictionary(self, value):
        validate_dictionary(value)
        value = dict(value, revision=max(int(value.get("revision", 1)), int(self.dictionary().get("revision", 1)) + 1))
        with self.transaction():
            self._set("trick_dictionary", value)
        return value

    def export_dictionary(self, path):
        path = Path(path).absolute()
        if path.suffix.casefold() != ".json":
            raise ValueError(tr("Выберите файл JSON"))
        for row in self.connection.execute("SELECT path FROM source_locations"):
            if path == Path(row[0]).absolute() or (path.exists() and Path(row[0]).exists() and os.path.samefile(path, row[0])):
                raise ValueError(tr("Нельзя перезаписать исходник словарём"))
        temporary = path.with_name(path.name + "." + uuid4().hex + ".tmp")
        try:
            with temporary.open("x", encoding="utf-8") as target:
                target.write(pack(self.dictionary()) + "\n")
                target.flush()
                os.fsync(target.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
        return str(path)

    def note(self, note_id):
        row = self.connection.execute("SELECT * FROM notes WHERE id=?", (note_id,)).fetchone()
        if row is None:
            raise ValueError(tr("Заметка не найдена"))
        value = dict(row)
        value["fields"] = json.loads(value.pop("fields_json"))
        value["audio_format"] = json.loads(value.pop("audio_format_json")) if value["audio_format_json"] else None
        value.pop("audio_format_json", None)
        value["candidate"] = json.loads(value.pop("candidate_json")) if value["candidate_json"] else None
        value.pop("candidate_json", None)
        value["audio_file"] = str(self.root / value["audio_path"]) if value["audio_path"] else None
        value["recording_directory"] = str(self._recording_dir(value))
        return value

    def _recording_dir(self, note):
        expected = self.root / "staging/recordings" / note["id"]
        if (self.root / note["recording_dir"]).resolve() != expected.resolve():
            raise ValueError(tr("Некорректный путь записи"))
        return expected

    def athlete_names(self):
        """The name list for its editor: the user's own changes, the library's
        athletes and the popular names of the notes' language."""
        return {**athlete_names(self._setting("athlete_names", {})), "library": self._frequent_athletes(),
                "popular": popular_names(trick_language(self.note_settings()))}

    def save_athlete_names(self, value):
        clean = athlete_names(value)
        with self.transaction():
            self._set("athlete_names", clean)
        return self.note_suggestions()

    def edit_athlete_names(self, add=(), remove=()):
        """Add or take out names (chips, the after-clip card); the new suggestions are returned."""
        return self.save_athlete_names(edit_athlete_names(self._setting("athlete_names", {}), add, remove))

    def _frequent_athletes(self):
        return self._frequent_fields()[0]

    def _frequent_fields(self):
        athletes, tricks = {}, {}
        default = self.note_settings()["default_athlete"].casefold()
        rows = self.connection.execute(
            "SELECT n.fields_json FROM notes n JOIN clips c ON c.id=n.clip_id WHERE c.deleted_at IS NULL "
            "ORDER BY n.updated_at DESC LIMIT 5000").fetchall()
        for (packed,) in rows:
            fields = json.loads(packed)
            for counts, value in ((athletes, fields.get("athlete", "")), (tricks, fields.get("trick", ""))):
                value = " ".join(str(value).split())
                if value and not (counts is athletes and value.casefold() == default):
                    counts[value] = counts.get(value, 0) + 1
        ranked = lambda counts: [name for name, _ in sorted(counts.items(), key=lambda item: -item[1])]
        return ranked(athletes), ranked(tricks)

    def note_suggestions(self, limit=12):
        """Names added by hand and frequent athletes, frequent tricks then dictionary tricks;
        ``names`` (for typing) adds the popular names. Names taken out of the list are left out."""
        frequent_athletes, frequent = self._frequent_fields()
        own = athlete_names(self._setting("athlete_names", {}))
        hidden = {name.casefold() for name in own["removed"]}
        language = trick_language(self.note_settings())
        athletes, seen = [], set(hidden)
        for name in [*own["added"], *[name for name in frequent_athletes if name.casefold() not in hidden][:limit]]:
            if name.casefold() not in seen:
                seen.add(name.casefold())
                athletes.append(name)
        typing = list(athletes)
        for name in popular_names(language):
            if name.casefold() not in seen:
                seen.add(name.casefold())
                typing.append(name)
        names = [trick_name(entry, language) for entry in self.dictionary()["entries"]]
        frequent += [name for name in names if name.casefold() not in {value.casefold() for value in frequent}]
        return {"athletes": athletes, "tricks": frequent[:limit], "dictionary": names, "names": typing,
                "removed": own["removed"]}

    def note_for_clip(self, clip_id):
        row = self.connection.execute("SELECT id FROM notes WHERE clip_id=? ORDER BY created_at DESC LIMIT 1", (clip_id,)).fetchone()
        return self.note(row[0]) if row else self.prepare_note(clip_id, recording=False)

    def prepare_note(self, clip_id, recording=True):
        clip = self._clip(clip_id)
        if clip["deleted_at"]:
            raise ValueError(tr("Клип отменён"))
        if recording and self.connection.execute("SELECT 1 FROM notes WHERE capture_state='recording' LIMIT 1").fetchone():
            raise ValueError(tr("Другая заметка ещё записывается"))
        previous = self.connection.execute("SELECT edited_text,fields_json,user_edited FROM notes WHERE clip_id=? ORDER BY created_at DESC LIMIT 1", (clip_id,)).fetchone()
        note_id = uuid4().hex
        directory = "staging/recordings/" + note_id
        with self.transaction():
            self.connection.execute("INSERT INTO notes(id,clip_id,capture_state,recording_dir,edited_text,fields_json,user_edited,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                                    (note_id, clip_id, "recording" if recording else "text", directory,
                                     previous["edited_text"] if previous else "", previous["fields_json"] if previous else pack(parse_note("", self.dictionary(), self.note_settings())),
                                     previous["user_edited"] if previous else 0, now(), now()))
        return self.note(note_id)

    def finish_note(self, note_id, reason="manual", partial=False):
        note = self.note(note_id)
        directory = self._recording_dir(note)
        if note["audio_path"]:
            return note
        final = Path("assets/audio") / note_id / "original.wav"
        staging = Path(note["recording_dir"]) / (uuid4().hex + ".wav")
        info = spool_to_wav(directory, self.root / staging)
        with self.transaction():
            self.connection.execute("INSERT OR REPLACE INTO note_audio_intents VALUES(?,?,?,?,?,?)",
                                    (note_id, "prepared", str(staging), str(final), info["sha256"], info["size_bytes"]))
            self.connection.execute("UPDATE notes SET audio_frames=?,audio_format_json=?,capture_reason=?,updated_at=? WHERE id=?",
                                    (info["frames"], pack(info["format"]), reason, now(), note_id))
        self.fault("audio_before_publish")
        self._publish_note_audio(note_id, partial or reason in ("cancel", "interrupted", "device_error", "overflow", "close", "file_changed"))
        return self.note(note_id)

    def _audio_path(self, value):
        path = (self.root / value).resolve()
        if not ((self.root / "assets/audio").resolve() in path.parents or (self.root / "staging/recordings").resolve() in path.parents) or path.suffix != ".wav":
            raise ValueError(tr("Некорректный путь аудио"))
        return path

    def _publish_note_audio(self, note_id, partial):
        row = self.connection.execute("SELECT * FROM note_audio_intents WHERE note_id=?", (note_id,)).fetchone()
        final, staging = self._audio_path(row["final_path"]), self._audio_path(row["staging_path"])
        candidate = final if final.exists() else staging
        if hashlib.sha256(candidate.read_bytes()).hexdigest() != row["sha256"]:
            raise ValueError(tr("Контрольная сумма аудио не совпала"))
        final.parent.mkdir(parents=True, exist_ok=True)
        if candidate == staging:
            os.rename(staging, final)
        self.fault("audio_after_publish")
        with self.transaction():
            self.connection.execute("UPDATE notes SET audio_path=?,audio_sha256=?,capture_state=?,updated_at=? WHERE id=?",
                                    (row["final_path"], row["sha256"], "partial" if partial else "ready", now(), note_id))
            self.connection.execute("UPDATE note_audio_intents SET state='ready' WHERE note_id=?", (note_id,))

    def fail_note(self, note_id, message):
        with self.transaction():
            self.connection.execute("UPDATE notes SET capture_state='error',capture_reason=?,updated_at=? WHERE id=? AND audio_path IS NULL",
                                    (message, now(), note_id))
        return self.note(note_id)

    def recover_notes(self):
        for row in self.connection.execute("SELECT note_id FROM note_audio_intents WHERE state='prepared'").fetchall():
            try:
                self._publish_note_audio(row[0], True)
            except (OSError, ValueError) as error:
                self.fail_note(row[0], str(error))
        for row in self.connection.execute("SELECT id,capture_state FROM notes WHERE capture_state='recording' OR (capture_state='error' AND audio_path IS NULL)").fetchall():
            if row["capture_state"] == "error":
                pcm = self._recording_dir(self.note(row["id"])) / "audio.pcm"
                if not pcm.is_file() or pcm.stat().st_size == 0:
                    continue
            try:
                self.finish_note(row[0], "interrupted", True)
            except (OSError, ValueError) as error:
                self.fail_note(row[0], str(error))
        self.interrupt_stt()

    def edit_note(self, note_id, expected_revision, text, fields, partial=False):
        """Save a manual edit. ``partial`` (the side panel's autosave) keeps an
        unfinished note: required fields are checked again at export."""
        note = self.note(note_id)
        if note["revision"] != expected_revision:
            raise ValueError(tr("Заметка изменилась. Текст в редакторе сохранён; обновите версию перед повтором"))
        if len(text) > 20000 or not isinstance(fields, dict):
            raise ValueError(tr("Слишком длинная заметка"))
        clean = {key: str(fields.get(key, ""))[:10000] for key in ("athlete", "trick", "direction", "description", "rating")}
        clean["athlete"], clean["trick"] = clean["athlete"].strip(), clean["trick"].strip()
        clean = apply_note_defaults(clean, self.note_settings())
        if not partial:
            validate_required_fields(clean, self.note_settings())
        if clean["direction"] not in ("", "left", "right") or clean["rating"] not in ("", "good", "bad"):
            raise ValueError(tr("Неизвестная метка"))
        clean["origin"] = "manual"
        clip = self._clip(note["clip_id"])
        if clip["deleted_at"]:
            raise ValueError(tr("Клип отменён; заметка сохранена в истории"))
        with self.transaction():
            self._log(clip["session_id"], "edit_note", clip["id"], {"note_id": note_id, "text": note["edited_text"], "fields": note["fields"]}, {"text": text, "fields": clean})
            self.connection.execute("UPDATE notes SET revision=revision+1,edited_text=?,fields_json=?,user_edited=1,updated_at=? WHERE id=?",
                                    (text, pack(clean), now(), note_id))
        return self.note(note_id)

    def undo_note(self, session, command):
        before = json.loads(command["before_json"])
        with self.transaction():
            undo_id = self._log(session["id"], "undo", command["clip_id"], None, {"undoes": command["id"]})
            self.connection.execute("UPDATE notes SET revision=revision+1,edited_text=?,fields_json=?,user_edited=1,updated_at=? WHERE id=?",
                                    (before["text"], pack(before["fields"]), now(), before["note_id"]))
            self.connection.execute("UPDATE command_log SET undone_by=? WHERE id=?", (undo_id, command["id"]))
        return self.view(session["id"])

    def queue_stt(self, note_id, model_path):
        note = self.note(note_id)
        clip = self._clip(note["clip_id"])
        if clip["deleted_at"] or not note["audio_path"]:
            raise ValueError(tr("Нет доступного аудио для распознавания"))
        job = uuid4().hex
        suggestions = self.note_suggestions()
        config = {"language": self.note_settings()["language"], "dictionary": self.dictionary(), "parser_version": PARSER_VERSION,
                  "note_settings": self.note_settings()}
        with self.transaction():
            self.connection.execute("INSERT INTO stt_jobs VALUES(?,?,?,?,?,?,?,?,?,?)",
                                    (job, note_id, note["revision"], "running", model_path, pack(config), None, None, now(), now()))
            self.connection.execute("UPDATE notes SET stt_state='running',active_job=? WHERE id=?", (job, note_id))
        return {"id": job, "note_id": note_id, "audio_file": note["audio_file"], "audio_sha256": note["audio_sha256"],
                "model_path": model_path, "language": config["language"],
                # In priority order; the speech worker keeps as many as fit Whisper's prompt.
                "hotwords": ", ".join(recognition_hints(config["dictionary"], suggestions["athletes"],
                                                        trick_language(config["note_settings"]),
                                                        suggestions["removed"]))[:6000]}

    def finish_stt(self, job_id, result=None, error=None):
        job = self.connection.execute("SELECT * FROM stt_jobs WHERE id=?", (job_id,)).fetchone()
        if job is None:
            raise ValueError(tr("Задание не найдено"))
        note = self.note(job["note_id"])
        clip = self._clip(note["clip_id"])
        state = "error" if error else "ready"
        with self.transaction():
            self.connection.execute("UPDATE stt_jobs SET state=?,error=?,result_json=?,updated_at=? WHERE id=?",
                                    (state, error, pack(result) if result else None, now(), job_id))
            if note["active_job"] == job_id and not clip["deleted_at"]:
                self.connection.execute("UPDATE notes SET stt_state=?,capture_reason=coalesce(?,capture_reason),updated_at=? WHERE id=?",
                                        (state, error, now(), note["id"]))
                if result:
                    text = result["text"][:20000]
                    config = json.loads(job["config_json"])
                    fields = parse_note(text, config["dictionary"], config.get("note_settings"), result.get("language"))
                    self.connection.execute("UPDATE notes SET transcript_raw=?,candidate_json=? WHERE id=?", (text, pack(result), note["id"]))
                    if note["revision"] == job["input_revision"] and not note["user_edited"]:
                        self.connection.execute("UPDATE notes SET revision=revision+1,edited_text=?,fields_json=? WHERE id=?",
                                                (text, pack(fields), note["id"]))
        return self.note(note["id"])

    def interrupt_stt(self):
        with self.transaction():
            self.connection.execute("UPDATE stt_jobs SET state='interrupted',updated_at=? WHERE state='running'", (now(),))
            self.connection.execute("UPDATE notes SET stt_state='interrupted' WHERE stt_state='running'")
        return True

    def backup_notes(self, folder):
        result = []
        for row in self.connection.execute("SELECT audio_path,audio_sha256 FROM notes WHERE audio_path IS NOT NULL"):
            source = self._audio_path(row[0])
            if hashlib.sha256(source.read_bytes()).hexdigest() != row[1]:
                raise ValueError(tr("Аудио изменилось; копия неполна"))
            target = folder / row[0]
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            result.append({"path": row[0], "sha256": row[1]})
        return result
