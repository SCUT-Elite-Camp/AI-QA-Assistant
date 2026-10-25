-- Shared runtime v1. Apply after the Web PostgreSQL migrations.
CREATE TABLE IF NOT EXISTS runtime_schema_versions(version INTEGER PRIMARY KEY, installed_at TIMESTAMPTZ NOT NULL DEFAULT now());
ALTER TABLE users ADD COLUMN IF NOT EXISTS auth_epoch BIGINT NOT NULL DEFAULT 0;
CREATE TABLE IF NOT EXISTS auth_sessions (
  session_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
  auth_epoch BIGINT NOT NULL, expires_at BIGINT NOT NULL, revoked_at BIGINT
);
CREATE INDEX IF NOT EXISTS auth_sessions_user_idx ON auth_sessions(user_id, expires_at);
CREATE TABLE IF NOT EXISTS runtime_runs (
  id TEXT PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN ('chat','research')),
  actor_id TEXT NOT NULL, chat_id TEXT, request_key TEXT NOT NULL, request_hash TEXT NOT NULL,
  request_json TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'queued',
  fence BIGINT NOT NULL DEFAULT 0, owner_token TEXT, lease_until DOUBLE PRECISION,
  attempt INTEGER NOT NULL DEFAULT 0, next_attempt_at DOUBLE PRECISION NOT NULL DEFAULT 0,
  last_seq BIGINT NOT NULL DEFAULT 0, result_json TEXT, error_code TEXT,
  created_at DOUBLE PRECISION NOT NULL, updated_at DOUBLE PRECISION NOT NULL,
  UNIQUE(actor_id,kind,request_key)
);
CREATE UNIQUE INDEX IF NOT EXISTS runtime_one_chat_run ON runtime_runs(chat_id) WHERE kind='chat' AND state IN ('queued','running');
CREATE INDEX IF NOT EXISTS runtime_claim_idx ON runtime_runs(kind,state,next_attempt_at,lease_until);
ALTER TABLE runtime_runs ADD COLUMN IF NOT EXISTS last_dispatch_at DOUBLE PRECISION NOT NULL DEFAULT 0;
CREATE INDEX IF NOT EXISTS runtime_created_idx ON runtime_runs(created_at);
CREATE TABLE IF NOT EXISTS runtime_limits(name TEXT PRIMARY KEY, value BIGINT NOT NULL CHECK(value>0));
INSERT INTO runtime_limits(name,value) VALUES
 ('CHAT_MAX_CONCURRENT',4),('RESEARCH_MAX_CONCURRENT',1),('CHAT_USER_MAX_CONCURRENT',2),('RESEARCH_USER_MAX_CONCURRENT',1),
 ('CHAT_QUEUE_LIMIT',100),('RESEARCH_QUEUE_LIMIT',10),('USER_SUBMISSIONS_PER_MINUTE',12),('GLOBAL_SUBMISSIONS_PER_MINUTE',120),
 ('MODEL_MAX_CONCURRENT',8),('MODEL_REQUESTS_PER_MINUTE',60),('MODEL_TOKENS_PER_MINUTE',250000)
 ON CONFLICT DO NOTHING;
CREATE OR REPLACE FUNCTION runtime_run_admission() RETURNS trigger LANGUAGE plpgsql SET search_path=public AS $$
DECLARE moment DOUBLE PRECISION; ceiling BIGINT;
BEGIN
  PERFORM pg_advisory_xact_lock(hashtextextended('runtime-admission',0));
  moment:=extract(epoch from clock_timestamp());
  SELECT value INTO ceiling FROM runtime_limits WHERE name='GLOBAL_SUBMISSIONS_PER_MINUTE';
  IF (SELECT count(*) FROM runtime_runs WHERE created_at>moment-60)>=ceiling THEN RAISE EXCEPTION 'rate_limit_exceeded'; END IF;
  SELECT value INTO ceiling FROM runtime_limits WHERE name='USER_SUBMISSIONS_PER_MINUTE';
  IF (SELECT count(*) FROM runtime_runs WHERE actor_id=NEW.actor_id AND created_at>moment-60)>=ceiling THEN RAISE EXCEPTION 'rate_limit_exceeded'; END IF;
  SELECT value INTO ceiling FROM runtime_limits WHERE name=upper(NEW.kind)||'_QUEUE_LIMIT';
  IF (SELECT count(*) FROM runtime_runs WHERE kind=NEW.kind AND state='queued')>=ceiling THEN RAISE EXCEPTION 'task_queue_full'; END IF;
  IF (SELECT count(*) FROM runtime_runs WHERE actor_id=NEW.actor_id AND kind=NEW.kind AND state='queued')>=2 THEN RAISE EXCEPTION 'user_queue_full'; END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS runtime_admission ON runtime_runs;
CREATE TRIGGER runtime_admission BEFORE INSERT ON runtime_runs FOR EACH ROW EXECUTE FUNCTION runtime_run_admission();
CREATE TABLE IF NOT EXISTS runtime_events (
  run_id TEXT NOT NULL REFERENCES runtime_runs(id), seq BIGINT NOT NULL,
  event_id TEXT NOT NULL UNIQUE, event_type TEXT NOT NULL, payload_json TEXT NOT NULL,
  occurred_at DOUBLE PRECISION NOT NULL, PRIMARY KEY(run_id,seq)
);
CREATE TABLE IF NOT EXISTS runtime_outbox (
  id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runtime_runs(id),
  category TEXT NOT NULL, seq BIGINT, payload_json TEXT NOT NULL,
  published_at DOUBLE PRECISION, created_at DOUBLE PRECISION NOT NULL
);
CREATE INDEX IF NOT EXISTS runtime_outbox_pending ON runtime_outbox(published_at,created_at);
CREATE TABLE IF NOT EXISTS runtime_model_reservations (
  id TEXT PRIMARY KEY, actor_id TEXT NOT NULL, run_id TEXT, model_key TEXT NOT NULL,
  reserved_input BIGINT NOT NULL, reserved_output BIGINT NOT NULL,
  used_input BIGINT, used_output BIGINT, state TEXT NOT NULL,
  lease_until DOUBLE PRECISION NOT NULL, created_at DOUBLE PRECISION NOT NULL
);
CREATE INDEX IF NOT EXISTS runtime_model_window ON runtime_model_reservations(model_key,created_at,state);
ALTER TABLE runtime_model_reservations ADD COLUMN IF NOT EXISTS provider_request_id TEXT;
CREATE OR REPLACE FUNCTION runtime_append_event(target TEXT, kind TEXT, payload TEXT) RETURNS BIGINT
LANGUAGE plpgsql SET search_path=public AS $$
DECLARE next_seq BIGINT; ident TEXT; moment DOUBLE PRECISION;
BEGIN
  UPDATE runtime_runs SET last_seq=last_seq+1 WHERE id=target RETURNING last_seq INTO next_seq;
  IF next_seq IS NULL THEN RAISE EXCEPTION 'runtime_resource_missing'; END IF;
  moment := extract(epoch from clock_timestamp());
  ident := md5(target || next_seq::text || moment::text || random()::text);
  INSERT INTO runtime_events VALUES(target,next_seq,ident,kind,payload,moment);
  INSERT INTO runtime_outbox(id,run_id,category,seq,payload_json,created_at)
    VALUES(ident,target,'event',next_seq,json_build_object('schema_version',1,'event_id',ident,'run_id',target,'seq',next_seq,'type',kind,'payload',payload::json,'occurred_at',moment)::text,moment);
  RETURN next_seq;
END $$;
INSERT INTO runtime_schema_versions(version) VALUES (1) ON CONFLICT DO NOTHING;
