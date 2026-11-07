CREATE TABLE activity_runs (
 id TEXT PRIMARY KEY, source_revision_id TEXT NOT NULL REFERENCES source_revisions(id),
 cache_key TEXT NOT NULL, config_json TEXT NOT NULL, model_sha256 TEXT NOT NULL,
 source_signature TEXT NOT NULL, start REAL NOT NULL CHECK(start>=0),
 covered_until REAL NOT NULL CHECK(covered_until>=start),
 state TEXT NOT NULL CHECK(state IN ('running','complete','cancelled','error','interrupted')),
 error TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE activity_samples (
 run_id TEXT NOT NULL REFERENCES activity_runs(id), sample_no INTEGER NOT NULL CHECK(sample_no>=0),
 time REAL NOT NULL, score REAL CHECK(score IS NULL OR score BETWEEN 0 AND 1), PRIMARY KEY(run_id,sample_no)
);
CREATE INDEX activity_cache ON activity_runs(source_revision_id,cache_key,state);
CREATE TABLE export_jobs (
 id TEXT PRIMARY KEY, clip_id TEXT NOT NULL, clip_revision INTEGER NOT NULL,
 plan_json TEXT NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('queued','running','verifying','verified','error','cancelled','interrupted')),
 result_json TEXT, error TEXT,
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
 FOREIGN KEY(clip_id,clip_revision) REFERENCES clip_revisions(clip_id,revision)
);
CREATE INDEX exports_clip ON export_jobs(clip_id,state,updated_at);
