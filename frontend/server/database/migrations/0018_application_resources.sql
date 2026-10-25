CREATE TABLE IF NOT EXISTS application_resources (
  name TEXT PRIMARY KEY NOT NULL,
  kind TEXT NOT NULL,
  version INTEGER NOT NULL CHECK(version>0),
  content_hash TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  updated_at INTEGER NOT NULL
);
