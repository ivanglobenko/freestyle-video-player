CREATE TABLE notes (
 id TEXT PRIMARY KEY, clip_id TEXT NOT NULL REFERENCES clips(id), revision INTEGER NOT NULL DEFAULT 1,
 capture_state TEXT NOT NULL, recording_dir TEXT NOT NULL, audio_path TEXT, audio_sha256 TEXT,
 audio_frames INTEGER, audio_format_json TEXT, capture_reason TEXT,
 transcript_raw TEXT NOT NULL DEFAULT '', edited_text TEXT NOT NULL DEFAULT '',
 fields_json TEXT NOT NULL DEFAULT '{}', user_edited INTEGER NOT NULL DEFAULT 0 CHECK(user_edited IN (0,1)),
 stt_state TEXT NOT NULL DEFAULT 'pending', active_job TEXT, candidate_json TEXT,
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE note_audio_intents (
 note_id TEXT PRIMARY KEY REFERENCES notes(id), state TEXT NOT NULL,
 staging_path TEXT NOT NULL, final_path TEXT NOT NULL, sha256 TEXT, size_bytes INTEGER
);
CREATE TABLE stt_jobs (
 id TEXT PRIMARY KEY, note_id TEXT NOT NULL REFERENCES notes(id), input_revision INTEGER NOT NULL,
 state TEXT NOT NULL, model_path TEXT NOT NULL, config_json TEXT NOT NULL, error TEXT, result_json TEXT,
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX notes_clip ON notes(clip_id,created_at);
CREATE INDEX stt_jobs_state ON stt_jobs(state,created_at);
