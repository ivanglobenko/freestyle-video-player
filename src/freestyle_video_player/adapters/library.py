"""Single-owner SQLite library, immutable clip revisions, undo and recovery.

The first implementation uses DELETE/FULL on every SQLite version. WAL is an
explicit later runtime decision, not an unsafe default on older bundled SQLite.
"""

from freestyle_video_player.application.i18n import tr

from contextlib import contextmanager
from datetime import datetime, timezone
from fractions import Fraction
import hashlib
from importlib.resources import files
import json
import os
from pathlib import Path
import shutil
import sqlite3
from uuid import uuid4

from freestyle_video_player import __version__
from freestyle_video_player.adapters.files import assert_identity, identify, signature, SourceChanged
from freestyle_video_player.adapters.frame_index import BinaryIndex
from freestyle_video_player.domain.clips import rational, validate_bounds
from freestyle_video_player.adapters.note_repository import NoteRepository
from freestyle_video_player.adapters.processing_repository import ProcessingRepository
from freestyle_video_player.adapters.multicam_repository import MulticamRepository


APPLICATION_ID = 0x46565031
SCHEMA_VERSION = 4


def now():
    return datetime.now(timezone.utc).isoformat()


def pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


class LibraryBusy(RuntimeError):
    pass


class RevisionConflict(ValueError):
    pass


class LibraryLock:
    def __init__(self, path):
        self.file = Path(path).open("a+b")
        try:
            if self.file.seek(0, 2) == 0:
                self.file.write(b"\0")
                self.file.flush()
            self.file.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            self.file.close()
            raise LibraryBusy(tr("Библиотека уже открыта другим экземпляром. Разметка доступна после его закрытия.")) from error

    def close(self):
        if self.file.closed:
            return
        self.file.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(self.file.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(self.file.fileno(), fcntl.LOCK_UN)
        self.file.close()


class Library(NoteRepository, ProcessingRepository, MulticamRepository):
    def __init__(self, root, fault=None):
        self.root = Path(root).absolute()
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = LibraryLock(self.root / ".writer.lock")
        self.connection = None
        self._pages = {}
        self._active_indexes = {}
        self.fault = fault or (lambda stage: None)
        try:
            self.connection = sqlite3.connect(self.root / "library.sqlite", isolation_level=None, timeout=3)
            self.connection.row_factory = sqlite3.Row
            self.connection.execute("PRAGMA foreign_keys=ON")
            app_id = self.connection.execute("PRAGMA application_id").fetchone()[0]
            version = self.connection.execute("PRAGMA user_version").fetchone()[0]
            existing = self.connection.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            if app_id not in (0, APPLICATION_ID) or (app_id == 0 and existing):
                raise ValueError(tr("Это не библиотека Freestyle Video Player"))
            if version > SCHEMA_VERSION:
                raise ValueError(tr("Библиотека создана более новой версией приложения; данные оставлены без изменений"))
            self.connection.execute("PRAGMA journal_mode=DELETE")
            self.connection.execute("PRAGMA synchronous=FULL")
            self.connection.execute("PRAGMA busy_timeout=3000")
            migrations = [(1, "0001_core"), (2, "0002_notes"), (3, "0003_processing"), (4, "0004_multicam")]
            for number, name in migrations:
                script = files("freestyle_video_player.adapters").joinpath(f"migrations/{name}.sql").read_text(encoding="utf-8")
                checksum = hashlib.sha256(script.encode()).hexdigest()
                if number <= version:
                    row = self.connection.execute("SELECT checksum FROM schema_migrations WHERE version=?", (number,)).fetchone()
                    if row is None or row[0] != checksum:
                        raise ValueError(tr("Контрольная сумма миграции не совпала; исходная БД сохранена"))
            if 0 < version < SCHEMA_VERSION:
                self.backup()
            for number, name in migrations:
                if number <= version:
                    continue
                script = files("freestyle_video_player.adapters").joinpath(f"migrations/{name}.sql").read_text(encoding="utf-8")
                checksum = hashlib.sha256(script.encode()).hexdigest()
                with self.transaction():
                    statement = ""
                    for line in script.splitlines(True):
                        statement += line
                        if sqlite3.complete_statement(statement):
                            self.connection.execute(statement)
                            statement = ""
                    if statement.strip():
                        raise ValueError("Incomplete SQL migration")
                    self.connection.execute("INSERT INTO schema_migrations VALUES(?,?,?,?,?)",
                                            (number, name, checksum, __version__, now()))
                    self.connection.execute(f"PRAGMA application_id={APPLICATION_ID}")
                    self.connection.execute(f"PRAGMA user_version={number}")
                    self.fault("migration_before_commit")
            if self.connection.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError(tr("Проверка библиотеки обнаружила повреждение. Нужна резервная копия"))
            self.recover_artifacts()
            self.recover_notes()
            self.recover_processing()
        except Exception:
            self.close()
            raise

    @contextmanager
    def transaction(self):
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.fault("before_commit")
            self.connection.commit()
        except BaseException:
            self.connection.rollback()
            raise

    def close(self):
        if self.connection is not None:
            self.connection.close()
            self.connection = None
        self.lock.close()

    def _setting(self, key, default=None):
        row = self.connection.execute("SELECT value_json FROM settings WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def _set(self, key, value):
        self.connection.execute("INSERT INTO settings VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,updated_at=excluded.updated_at",
                                (key, pack(value), now()))

    def startup(self):
        session_id = self._setting("last_session")
        snapshot = self.view(session_id) if session_id else None
        return {"snapshot": snapshot, "shortcuts": self._setting("shortcuts"),
                "voice_settings": self.voice_settings(), "playlist": self._setting("playlist"),
                "dictionary": self.dictionary(),
                "note_settings": self.note_settings(),
                "note_settings_customized": self._setting("note_settings") is not None,
                "onboarding_version": self._setting("onboarding_version", 0),
                "processing_settings": self.processing_settings(),
                "sqlite_version": sqlite3.sqlite_version, "journal_mode": "delete"}

    def save_onboarding(self, version):
        with self.transaction():
            self._set("onboarding_version", int(version))
        return int(version)

    def save_shortcuts(self, shortcuts):
        with self.transaction():
            self._set("shortcuts", shortcuts)
        return shortcuts

    def _session(self, token):
        row = self.connection.execute("SELECT * FROM sessions WHERE open_token=?", (token,)).fetchone()
        if row is None:
            raise RevisionConflict(tr("Сессия изменилась; повторите действие в текущем файле"))
        return row

    def _source(self, source_id, path=None):
        row = self.connection.execute("SELECT * FROM source_revisions WHERE id=?", (source_id,)).fetchone()
        if row is None:
            raise ValueError(tr("Неизвестная версия исходника"))
        location = self.connection.execute("SELECT * FROM source_locations WHERE source_revision_id=? AND path=?",
                                           (source_id, os.path.normcase(path) if path else "")).fetchone()
        identity = json.loads(location["identity_json"] if location else row["identity_json"])
        return {"id": source_id, "source_id": row["source_id"], "path": path or identity["path"],
                "identity": identity, "sha256": row["sha256"], "signature": signature(identity)}

    def bind_source(self, path, token):
        identity = identify(path)
        path_key = os.path.normcase(identity["path"])
        rows = self.connection.execute(
            "SELECT l.*,r.source_id FROM source_locations l JOIN source_revisions r ON r.id=l.source_revision_id WHERE l.path=? ORDER BY r.revision_no DESC",
            (path_key,)).fetchall()
        matching = next((row for row in rows if row["identity_status"] != "changed" and
                         signature(json.loads(row["identity_json"])) == signature(identity)), None)
        with self.transaction():
            previous_session = self._setting("last_session")
            if previous_session:
                self.connection.execute("UPDATE sessions SET dirty_shutdown=0 WHERE id=?", (previous_session,))
            if matching:
                source_id = matching["source_revision_id"]
            else:
                source = rows[0]["source_id"] if rows else uuid4().hex
                if not rows:
                    self.connection.execute("INSERT INTO sources(id,display_name,original_path_hint,created_at) VALUES(?,?,?,?)",
                                            (source, Path(path).name, identity["path"], now()))
                revision = self.connection.execute("SELECT coalesce(max(revision_no),0)+1 FROM source_revisions WHERE source_id=?", (source,)).fetchone()[0]
                source_id = uuid4().hex
                self.connection.execute("INSERT INTO source_revisions VALUES(?,?,?,?,?,?,?)",
                                        (source_id, source, revision, signature(identity), pack(identity), None, now()))
                self.connection.execute("INSERT INTO source_locations VALUES(?,?,?,?,?,?)",
                                        (uuid4().hex, source_id, path_key, pack(identity), "provisional", now()))
            session = self.connection.execute("SELECT * FROM sessions WHERE source_revision_id=?", (source_id,)).fetchone()
            if session is None:
                session_id = uuid4().hex
                self.connection.execute("INSERT INTO sessions(id,source_revision_id,path,open_token,updated_at) VALUES(?,?,?,?,?)",
                                        (session_id, source_id, identity["path"], token, now()))
            else:
                session_id = session["id"]
                self.connection.execute("UPDATE sessions SET path=?,open_token=?,dirty_shutdown=1,updated_at=? WHERE id=?",
                                        (identity["path"], token, now(), session_id))
            self._set("last_session", session_id)
        result = self.view(session_id)
        result["was_dirty"] = bool(session and session["dirty_shutdown"])
        result["source_changed"] = bool(rows and not matching)
        return result

    def _clip(self, clip_id):
        row = self.connection.execute(
            "SELECT c.*,r.observed_json,r.bounds_json,r.precision FROM clips c JOIN clip_revisions r ON r.clip_id=c.id AND r.revision=c.current_revision WHERE c.id=?",
            (clip_id,)).fetchone()
        if row is None:
            raise ValueError(tr("Клип не найден"))
        result = dict(row)
        result.update(observed=json.loads(row["observed_json"]), bounds=json.loads(row["bounds_json"]) if row["bounds_json"] else None)
        result.pop("observed_json")
        result.pop("bounds_json")
        thumbnail = self.connection.execute(
            "SELECT a.id,a.final_path FROM clip_thumbnails t JOIN artifacts a ON a.id=t.artifact_id WHERE t.clip_id=? AND t.revision=? AND a.state='ready'",
            (clip_id, row["current_revision"])).fetchone()
        result["thumbnail_path"] = str(self._asset_path(thumbnail["final_path"], "assets/thumbnails")) if thumbnail else None
        result["thumbnail_id"] = thumbnail["id"] if thumbnail else None
        note = self.connection.execute("SELECT id,revision,capture_state,stt_state,edited_text FROM notes WHERE clip_id=? ORDER BY created_at DESC LIMIT 1", (clip_id,)).fetchone()
        result["note"] = dict(note) if note else None
        return result

    def _latest_index(self, source_id):
        row = self.connection.execute("SELECT metadata_json FROM frame_indexes WHERE source_revision_id=? ORDER BY updated_at DESC LIMIT 1", (source_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def view(self, session_id):
        row = self.connection.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
        if row is None:
            return None
        session = dict(row)
        for key in ("position", "retro", "draft"):
            value = session.pop(key + "_json")
            session[key] = json.loads(value) if value else None
        total = self.connection.execute("SELECT count(*) FROM clips WHERE session_id=? AND deleted_at IS NULL", (session_id,)).fetchone()[0]
        page = min(self._pages.get(session_id, 0), max(0, (total - 1) // 50))
        self._pages[session_id] = page
        clip_ids = self.connection.execute("SELECT id FROM clips WHERE session_id=? AND deleted_at IS NULL ORDER BY created_at DESC LIMIT 50 OFFSET ?", (session_id, page * 50)).fetchall()
        return {"session": session, "source": self._source(row["source_revision_id"], row["path"]),
                "source_exists": Path(row["path"]).is_file(), "clips": [self._clip(item[0]) for item in clip_ids],
                "index": self._latest_index(row["source_revision_id"]),
                "can_undo": self._undo_candidate(session_id) is not None,
                "page": page, "pages": max(1, (total + 49) // 50), "total_clips": total}

    def set_page(self, token, delta):
        session = self._session(token)
        self._pages[session["id"]] = max(0, self._pages.get(session["id"], 0) + delta)
        return self.view(session["id"])

    def view_token(self, token):
        return self.view(self._session(token)["id"])

    def checkpoint(self, token, position, speed, retro, clean=False):
        session = self._session(token)
        with self.transaction():
            self.connection.execute("UPDATE sessions SET position_json=?,speed=?,retro_json=?,dirty_shutdown=?,updated_at=? WHERE id=?",
                                    (pack(position), speed, pack(retro), 0 if clean else 1, now(), session["id"]))
        return {"session_id": session["id"], "clean": clean}

    def mark_in(self, token, point):
        session = self._session(token)
        with self.transaction():
            self._log(session["id"], "set_in", None,
                      {"draft": json.loads(session["draft_json"]) if session["draft_json"] else None}, {"draft": point})
            self.connection.execute("UPDATE sessions SET draft_json=?,updated_at=? WHERE id=?", (pack(point), now(), session["id"]))
        return self.view(session["id"])

    def cancel_draft(self, token):
        session = self._session(token)
        with self.transaction():
            self._log(session["id"], "cancel_in", None,
                      {"draft": json.loads(session["draft_json"]) if session["draft_json"] else None}, {"draft": None})
            self.connection.execute("UPDATE sessions SET draft_json=NULL,updated_at=? WHERE id=?", (now(), session["id"]))
        return self.view(session["id"])

    def _log(self, session_id, kind, clip_id, before, after, command_id=None):
        command_id = command_id or uuid4().hex
        sequence = self.connection.execute("SELECT coalesce(max(sequence),0)+1 FROM command_log WHERE session_id=?", (session_id,)).fetchone()[0]
        self.connection.execute("INSERT INTO command_log(id,session_id,sequence,kind,clip_id,before_json,after_json,created_at) VALUES(?,?,?,?,?,?,?,?)",
                                (command_id, session_id, sequence, kind, clip_id, pack(before) if before else None, pack(after) if after else None, now()))
        return command_id

    def _resolved(self, source_id, observed, token):
        metadata = self._active_indexes.get(token)
        if metadata is None:
            return None, "pending"
        try:
            with BinaryIndex(metadata) as index:
                bounds = index.resolve(source_id, observed)
            return bounds, bounds["precision"]
        except (OSError, ValueError, IndexError):
            return None, "pending"

    def create_clip(self, token, point, duration=None):
        session = self._session(token)
        source = self._source(session["source_revision_id"], session["path"])
        assert_identity(session["path"], source["identity"])
        if duration is None:
            draft = json.loads(session["draft_json"]) if session["draft_json"] else None
            if not draft:
                raise ValueError(tr("Сначала задайте начало фрагмента"))
            if Fraction(*point["at"]) < Fraction(*draft["at"]):
                raise ValueError(tr("Конец раньше начала. Перейдите вперёд или отмените начало"))
            observed = {"kind": "manual", "in": draft["at"], "in_origin": draft.get("origin"),
                        "out": point["at"], "origin": point.get("origin")}
        else:
            value = Fraction(*duration)
            if not 0 < value <= 86400:
                raise ValueError(tr("Длительность должна быть от 0 до 86400 секунд"))
            observed = {"kind": "retro", "out": point["at"], "origin": point.get("origin"), "duration": duration}
        clip_id, command_id = uuid4().hex, uuid4().hex
        bounds, precision = self._resolved(session["source_revision_id"], observed, token)
        with self.transaction():
            self.connection.execute("INSERT INTO clips VALUES(?,?,?,?,?,?,?)",
                                    (clip_id, session["id"], session["source_revision_id"], 1, observed["kind"], None, now()))
            self.connection.execute("INSERT INTO clip_revisions VALUES(?,?,?,?,?,?,?)",
                                    (clip_id, 1, pack(observed), pack(bounds) if bounds else None, precision, command_id, now()))
            if duration is None:
                self.connection.execute("UPDATE sessions SET draft_json=NULL,updated_at=? WHERE id=?", (now(), session["id"]))
            self._log(session["id"], "create_clip", clip_id,
                      {"draft": json.loads(session["draft_json"]) if session["draft_json"] else None},
                      {"observed": observed}, command_id)
            self.fault("clip_before_commit")
        self._pages[session["id"]] = 0
        result = self.view(session["id"])
        result.update(committed_clip_id=clip_id, command_id=command_id)
        return result

    def _new_revision(self, clip, observed, bounds, precision, command):
        revision = clip["current_revision"] + 1
        self.connection.execute("INSERT INTO clip_revisions VALUES(?,?,?,?,?,?,?)",
                                (clip["id"], revision, pack(observed), pack(bounds) if bounds else None, precision, command, now()))
        self.connection.execute("UPDATE clips SET current_revision=? WHERE id=?", (revision, clip["id"]))
        return revision

    def accept_index(self, token, metadata):
        session = self._session(token)
        source = self._source(session["source_revision_id"], session["path"])
        if signature(metadata["identity"]) != signature(source["identity"]):
            raise SourceChanged(tr("Индекс относится к другой версии исходника"))
        if source["sha256"] and metadata.get("sha256") and source["sha256"] != metadata["sha256"]:
            raise SourceChanged(tr("Хеш исходника изменился; прежняя разметка сохранена отдельно"))
        if metadata["frame_count"] < 1:
            # Timestamp thumbnails do not require a decoded frame index, but
            # background content verification still becomes durable.
            if metadata.get("sha256"):
                with self.transaction():
                    self.connection.execute("UPDATE source_revisions SET sha256=? WHERE id=?", (metadata["sha256"], source["id"]))
                    self.connection.execute("UPDATE source_locations SET identity_status='verified',last_seen_at=? WHERE source_revision_id=? AND path=?",
                                            (now(), source["id"], os.path.normcase(session["path"])))
            return self.view(session["id"])
        index_path = Path(metadata["index_path"]).resolve()
        if (self.root / "cache/frame-index").resolve() not in index_path.parents:
            raise ValueError(tr("Индекс находится вне кэша библиотеки"))
        old = self.connection.execute("SELECT metadata_json,source_revision_id FROM frame_indexes WHERE index_key=?", (metadata["index_key"],)).fetchone()
        if old:
            if old["source_revision_id"] != source["id"]:
                raise SourceChanged(tr("Индекс принадлежит другой записи библиотеки"))
            old_meta = json.loads(old[0])
            if metadata["frame_count"] < old_meta["frame_count"] or (old_meta.get("sha256") and not metadata.get("sha256")):
                return self.view(session["id"])
        with self.transaction():
            self.connection.execute("INSERT INTO frame_indexes VALUES(?,?,?,?,?,?) ON CONFLICT(index_key) DO UPDATE SET metadata_json=excluded.metadata_json,state=excluded.state,updated_at=excluded.updated_at",
                                    (metadata["index_key"], source["id"], metadata["stream_index"], pack(metadata), "complete" if metadata["complete"] else "partial", now()))
            if metadata.get("sha256"):
                self.connection.execute("UPDATE source_revisions SET sha256=? WHERE id=?", (metadata["sha256"], source["id"]))
                self.connection.execute("UPDATE source_locations SET identity_status='verified',last_seen_at=? WHERE source_revision_id=? AND path=?",
                                        (now(), source["id"], os.path.normcase(session["path"])))
            pending = self.connection.execute("SELECT id FROM clips WHERE source_revision_id=? AND deleted_at IS NULL", (source["id"],)).fetchall()
            with BinaryIndex(metadata) as index:
                for row in pending:
                    clip = self._clip(row[0])
                    if clip["precision"] != "pending":
                        continue
                    try:
                        bounds = index.resolve(source["id"], clip["observed"])
                    except (ValueError, IndexError):
                        continue
                    command = self._log(session["id"], "resolve_clip", clip["id"], None, {"bounds": bounds})
                    self._new_revision(clip, clip["observed"], bounds, bounds["precision"], command)
        self._active_indexes[token] = metadata
        return self.view(session["id"])

    def flag_changed(self, token):
        session = self._session(token)
        self._active_indexes.pop(token, None)
        with self.transaction():
            self.connection.execute("UPDATE source_locations SET identity_status='changed' WHERE source_revision_id=? AND path=?",
                                    (session["source_revision_id"], os.path.normcase(session["path"])))
        return self.view(session["id"])

    def trim_clip(self, token, clip_id, expected_revision, bounds):
        if self.connection.execute("SELECT 1 FROM multicam_cuts WHERE clip_id=?", (clip_id,)).fetchone():
            raise ValueError(tr("Парный фрагмент сохранён для двух камер. Создайте новый диапазон в режиме двух камер"))
        session = self._session(token)
        clip = self._clip(clip_id)
        if clip["session_id"] != session["id"] or clip["current_revision"] != expected_revision or clip["deleted_at"]:
            raise RevisionConflict(tr("Клип уже изменён; откройте его границы заново"))
        start, last = validate_bounds(bounds)
        if start.source_revision_id != clip["source_revision_id"]:
            raise ValueError(tr("Границы относятся к другому исходнику"))
        row = self.connection.execute("SELECT metadata_json FROM frame_indexes WHERE index_key=? AND source_revision_id=?", (start.index_key, start.source_revision_id)).fetchone()
        if not row:
            raise ValueError(tr("Индекс границ недоступен"))
        metadata = json.loads(row[0])
        assert_identity(session["path"], metadata["identity"])
        with BinaryIndex(metadata) as index:
            if index.bounds(start.source_revision_id, start.display_ordinal, last.display_ordinal) != bounds:
                raise ValueError(tr("Кадровые границы не совпали с индексом"))
        origin = Fraction(*metadata["container_start"])
        observed = {"kind": "manual", "in": rational(start.time - origin), "out": rational(last.time - origin),
                    "origin": rational(origin), "in_origin": rational(origin)}
        with self.transaction():
            command = self._log(session["id"], "trim_clip", clip_id, clip, {"bounds": bounds})
            self._new_revision(clip, observed, bounds, bounds["precision"], command)
        return self.view(session["id"])

    def _undo_candidate(self, session_id):
        return self.connection.execute("SELECT * FROM command_log WHERE session_id=? AND kind IN ('set_in','cancel_in','create_clip','trim_clip','edit_note') AND undone_by IS NULL ORDER BY sequence DESC LIMIT 1", (session_id,)).fetchone()

    def undo(self, token):
        session = self._session(token)
        command = self._undo_candidate(session["id"])
        if command is None:
            raise ValueError(tr("Нечего отменять в этой записи"))
        if command["kind"] == "edit_note":
            return self.undo_note(session, command)
        clip = self._clip(command["clip_id"]) if command["clip_id"] else None
        if clip and clip["deleted_at"]:
            raise RevisionConflict(tr("Клип уже отменён"))
        with self.transaction():
            undo_id = self._log(session["id"], "undo", clip["id"] if clip else None, clip, None)
            if command["kind"] in ("set_in", "cancel_in"):
                previous = json.loads(command["before_json"])["draft"]
                self.connection.execute("UPDATE sessions SET draft_json=?,updated_at=? WHERE id=?",
                                        (pack(previous) if previous else None, now(), session["id"]))
            elif command["kind"] == "create_clip":
                self._new_revision(clip, clip["observed"], clip["bounds"], clip["precision"], undo_id)
                self.connection.execute("UPDATE clips SET deleted_at=? WHERE id=?", (now(), clip["id"]))
                previous = json.loads(command["before_json"])["draft"]
                self.connection.execute("UPDATE sessions SET draft_json=?,updated_at=? WHERE id=?",
                                        (pack(previous) if previous else None, now(), session["id"]))
            else:
                before = json.loads(command["before_json"])
                revision = self._new_revision(clip, before["observed"], before["bounds"], before["precision"], undo_id)
                if before.get("thumbnail_id"):
                    self.connection.execute("INSERT INTO clip_thumbnails VALUES(?,?,?)", (clip["id"], revision, before["thumbnail_id"]))
            self.connection.execute("UPDATE command_log SET undone_by=? WHERE id=?", (undo_id, command["id"]))
        return self.view(session["id"])

    def attach_thumbnail(self, clip_id, revision, preview_path):
        self.store_thumbnail(clip_id, revision, preview_path)
        return self.view(self._clip(clip_id)["session_id"])

    def store_thumbnail(self, clip_id, revision, preview_path):
        clip = self._clip(clip_id)
        if clip["current_revision"] != revision or clip["deleted_at"]:
            return None
        if clip["thumbnail_path"]:
            return clip["thumbnail_path"]
        preview_path = Path(preview_path).resolve()
        if (self.root / "cache/previews").resolve() not in preview_path.parents:
            raise ValueError(tr("Миниатюра вне кэша"))
        artifact = uuid4().hex
        staging = Path("staging/thumbnails") / (artifact + ".png")
        final = Path("assets/thumbnails") / (artifact + ".png")
        for folder in (staging.parent, final.parent):
            (self.root / folder).mkdir(parents=True, exist_ok=True)
        with self.transaction():
            self.connection.execute("INSERT INTO artifacts VALUES(?,?,?,?,?,?,?,?,?,?)",
                                    (artifact, "thumbnail", "writing", clip_id, revision, str(staging), str(final), None, None, now()))
        digest, size = hashlib.sha256(), 0
        with preview_path.open("rb") as source, (self.root / staging).open("xb") as output:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                output.write(chunk)
                digest.update(chunk)
                size += len(chunk)
            output.flush()
            os.fsync(output.fileno())
        with self.transaction():
            self.connection.execute("UPDATE artifacts SET state='prepared',sha256=?,size_bytes=? WHERE id=?", (digest.hexdigest(), size, artifact))
        self.fault("thumbnail_before_publish")
        if (self.root / final).exists():
            raise FileExistsError(final)
        os.rename(self.root / staging, self.root / final)
        self.fault("thumbnail_after_publish")
        self._finish_artifact(artifact)
        return str(self.root / final)

    def _finish_artifact(self, artifact):
        row = self.connection.execute("SELECT * FROM artifacts WHERE id=?", (artifact,)).fetchone()
        with self.transaction():
            self.connection.execute("UPDATE artifacts SET state='ready' WHERE id=?", (artifact,))
            self.connection.execute("INSERT OR IGNORE INTO clip_thumbnails VALUES(?,?,?)", (row["clip_id"], row["clip_revision"], artifact))

    def recover_artifacts(self):
        rows = self.connection.execute("SELECT * FROM artifacts WHERE state='prepared'").fetchall()
        for row in rows:
            final = self._asset_path(row["final_path"], "assets/thumbnails")
            staging = self._asset_path(row["staging_path"], "staging/thumbnails")
            candidate = final if final.exists() else staging
            if not candidate.is_file() or hashlib.sha256(candidate.read_bytes()).hexdigest() != row["sha256"]:
                continue
            if candidate == staging and not final.exists():
                os.rename(staging, final)
            self._finish_artifact(row["id"])

    def _asset_path(self, value, folder):
        path = (self.root / value).resolve()
        if (self.root / folder).resolve() != path.parent or path.suffix != ".png":
            raise ValueError(tr("Недопустимый путь артефакта библиотеки"))
        return path

    def backup(self):
        version = self.connection.execute("PRAGMA user_version").fetchone()[0]
        if version >= 2 and self.connection.execute("SELECT 1 FROM notes WHERE capture_state='recording' LIMIT 1").fetchone():
            raise ValueError(tr("Сначала завершите запись заметки"))
        folder = self.root / "backups" / uuid4().hex
        folder.mkdir(parents=True)
        target = sqlite3.connect(folder / "library.sqlite")
        try:
            self.connection.backup(target)
            if target.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError(tr("Не удалось проверить резервную копию"))
        finally:
            target.close()
        assets = self.connection.execute("SELECT final_path,sha256 FROM artifacts WHERE state='ready'").fetchall()
        for row in assets:
            source = self._asset_path(row[0], "assets/thumbnails")
            destination = folder / Path(row[0])
            if hashlib.sha256(source.read_bytes()).hexdigest() != row[1]:
                raise ValueError(tr("Миниатюра изменилась; резервная копия неполна"))
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination)
        audio = self.backup_notes(folder) if version >= 2 else []
        (folder / "manifest.json").write_text(pack({"schema_version": version, "assets": [dict(row) for row in assets], "audio": audio, "source_videos_included": False}) + "\n", encoding="utf-8")
        return str(folder)

    def prepare_relink(self, source_id, path):
        source = self._source(source_id)
        if not source["sha256"]:
            raise ValueError(tr("Для переноса нужен полный хеш исходника; дождитесь завершения анализа старого файла"))
        return {"id": source_id, "path": str(Path(path).absolute()), "identity": identify(path), "sha256": source["sha256"]}

    def _relink_location(self, source_id, path, identity, digest):
        path = str(Path(path).absolute())
        original = self._source(source_id)
        if not original["sha256"]:
            raise ValueError(tr("Для переноса нужен полный хеш исходника; дождитесь завершения анализа старого файла"))
        if digest != original["sha256"]:
            raise SourceChanged(tr("Выбранный файл отличается от исходника; старая разметка не переносится"))
        assert_identity(path, identity)
        replacement = dict(original, path=path, identity=identity, signature=signature(identity))
        locations = self._setting("review_locations", {})
        previous = self.connection.execute("SELECT identity_json FROM source_locations WHERE source_revision_id=?", (source_id,))
        for row in previous:
            old = json.loads(row[0])
            locations[self._location_key({"path": old["path"], "identity": old})] = replacement
        # Also update older aliases after a second relocation, including same-path replacements.
        for key, value in locations.items():
            if value["id"] == source_id:
                locations[key] = replacement
        self._set("review_locations", locations)
        self.connection.execute("INSERT INTO source_locations VALUES(?,?,?,?,?,?) ON CONFLICT(source_revision_id,path) "
            "DO UPDATE SET identity_json=excluded.identity_json,identity_status='verified',last_seen_at=excluded.last_seen_at",
            (uuid4().hex, source_id, os.path.normcase(path), pack(identity), "verified", now()))
        self.connection.execute("UPDATE sessions SET path=?,updated_at=? WHERE source_revision_id=?", (path, now(), source_id))
        return path

    def relink_review_source(self, source_id, path, identity, digest):
        with self.transaction():
            return self._relink_location(source_id, path, identity, digest)

    def commit_relink(self, source_id, path, identity, sha256, token):
        with self.transaction():
            self._relink_location(source_id, path, identity, sha256)
            self.connection.execute("UPDATE sessions SET open_token=?,dirty_shutdown=1 WHERE source_revision_id=?",
                                    (token, source_id))
            session = self.connection.execute("SELECT id FROM sessions WHERE source_revision_id=?", (source_id,)).fetchone()
            self._set("last_session", session[0])
        return self.view(session[0])
