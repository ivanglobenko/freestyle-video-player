CREATE TABLE schema_migrations (
 version INTEGER PRIMARY KEY, name TEXT NOT NULL, checksum TEXT NOT NULL,
 app_version TEXT NOT NULL, applied_at TEXT NOT NULL
);
CREATE TABLE sources (
 id TEXT PRIMARY KEY, display_name TEXT NOT NULL, original_path_hint TEXT NOT NULL,
 availability TEXT NOT NULL DEFAULT 'present', created_at TEXT NOT NULL
);
CREATE TABLE source_revisions (
 id TEXT PRIMARY KEY, source_id TEXT NOT NULL REFERENCES sources(id), revision_no INTEGER NOT NULL,
 signature TEXT NOT NULL, identity_json TEXT NOT NULL, sha256 TEXT, created_at TEXT NOT NULL,
 UNIQUE(source_id, revision_no)
);
CREATE TABLE source_locations (
 id TEXT PRIMARY KEY, source_revision_id TEXT NOT NULL REFERENCES source_revisions(id),
 path TEXT NOT NULL, identity_json TEXT NOT NULL, identity_status TEXT NOT NULL DEFAULT 'provisional', last_seen_at TEXT NOT NULL,
 UNIQUE(source_revision_id, path)
);
CREATE TABLE frame_indexes (
 index_key TEXT PRIMARY KEY, source_revision_id TEXT NOT NULL REFERENCES source_revisions(id),
 stream_index INTEGER NOT NULL, metadata_json TEXT NOT NULL, state TEXT NOT NULL,
 updated_at TEXT NOT NULL
);
CREATE TABLE sessions (
 id TEXT PRIMARY KEY, source_revision_id TEXT NOT NULL UNIQUE REFERENCES source_revisions(id),
 path TEXT NOT NULL, open_token TEXT NOT NULL, position_json TEXT NOT NULL DEFAULT '[0,1]',
 speed REAL NOT NULL DEFAULT 1, retro_json TEXT NOT NULL DEFAULT '[20,1]', draft_json TEXT,
 dirty_shutdown INTEGER NOT NULL DEFAULT 1 CHECK(dirty_shutdown IN (0,1)), updated_at TEXT NOT NULL
);
CREATE TABLE clips (
 id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id),
 source_revision_id TEXT NOT NULL REFERENCES source_revisions(id),
 current_revision INTEGER NOT NULL CHECK(current_revision > 0), capture_kind TEXT NOT NULL,
 deleted_at TEXT, created_at TEXT NOT NULL
);
CREATE TABLE clip_revisions (
 clip_id TEXT NOT NULL REFERENCES clips(id), revision INTEGER NOT NULL CHECK(revision > 0),
 observed_json TEXT NOT NULL, bounds_json TEXT,
 precision TEXT NOT NULL CHECK(precision IN ('pending','indexed','provisional','source_changed')),
 created_by_command TEXT NOT NULL, created_at TEXT NOT NULL,
 PRIMARY KEY(clip_id, revision)
);
CREATE TABLE command_log (
 id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id), sequence INTEGER NOT NULL,
 kind TEXT NOT NULL, clip_id TEXT REFERENCES clips(id), before_json TEXT, after_json TEXT,
 undone_by TEXT REFERENCES command_log(id), created_at TEXT NOT NULL,
 UNIQUE(session_id, sequence)
);
CREATE TABLE artifacts (
 id TEXT PRIMARY KEY, kind TEXT NOT NULL, state TEXT NOT NULL,
 clip_id TEXT NOT NULL, clip_revision INTEGER NOT NULL,
 staging_path TEXT NOT NULL, final_path TEXT NOT NULL, sha256 TEXT, size_bytes INTEGER,
 created_at TEXT NOT NULL,
 FOREIGN KEY(clip_id, clip_revision) REFERENCES clip_revisions(clip_id,revision)
);
CREATE TABLE clip_thumbnails (
 clip_id TEXT NOT NULL, revision INTEGER NOT NULL, artifact_id TEXT NOT NULL REFERENCES artifacts(id),
 PRIMARY KEY(clip_id,revision), FOREIGN KEY(clip_id,revision) REFERENCES clip_revisions(clip_id,revision)
);
CREATE TABLE settings (key TEXT PRIMARY KEY, value_json TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE INDEX clips_source ON clips(source_revision_id, deleted_at);
CREATE INDEX clips_session ON clips(session_id, deleted_at);
CREATE INDEX commands_undo ON command_log(session_id, sequence);
CREATE INDEX frame_indexes_source ON frame_indexes(source_revision_id);
