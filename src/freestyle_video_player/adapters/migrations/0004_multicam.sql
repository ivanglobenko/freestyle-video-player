CREATE TABLE multicam_projects (
 id TEXT PRIMARY KEY, name TEXT NOT NULL, config_json TEXT NOT NULL,
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE multicam_cuts (
 id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES multicam_projects(id),
 clip_id TEXT NOT NULL UNIQUE REFERENCES clips(id),
 timeline_json TEXT NOT NULL, spans_json TEXT NOT NULL,
 begin_json TEXT NOT NULL, end_json TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX multicam_project_cuts ON multicam_cuts(project_id,created_at);
