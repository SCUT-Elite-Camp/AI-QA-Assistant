-- A Research state transition and its safe public event commit atomically.
CREATE OR REPLACE FUNCTION public.runtime_research_sync() RETURNS trigger
LANGUAGE plpgsql SET search_path=public AS $$
DECLARE job JSONB; target_state TEXT; stage TEXT; cmd TEXT; moment DOUBLE PRECISION;
BEGIN
  job := NEW.payload_json::jsonb;
  moment := extract(epoch from clock_timestamp());
  stage := coalesce(job->>'current_stage',NEW.status);
  IF stage !~ '^[a-z_]{1,80}$' THEN stage := 'running'; END IF;
  target_state := CASE WHEN NEW.status IN ('created','ready') THEN 'queued'
     WHEN NEW.status IN ('completed','failed','cancelled','awaiting_approval') THEN NEW.status ELSE 'running' END;
  IF TG_OP='INSERT' THEN
    INSERT INTO runtime_runs(id,kind,actor_id,request_key,request_hash,request_json,state,created_at,updated_at)
    VALUES(NEW.research_id,'research',job->>'user_id',NEW.research_id,md5(NEW.research_id),
      json_build_object('research_id',NEW.research_id)::text,target_state,moment,moment)
    ON CONFLICT(id) DO NOTHING;
  ELSE
    UPDATE runtime_runs SET state=CASE WHEN owner_token IS NOT NULL AND target_state IN ('failed','completed','awaiting_approval') THEN state ELSE target_state END,updated_at=moment,
      fence=fence + CASE WHEN target_state IN ('cancelled','queued') AND state<>target_state THEN 1 ELSE 0 END,
      owner_token=CASE WHEN target_state IN ('cancelled','queued') THEN NULL ELSE owner_token END,
      lease_until=CASE WHEN target_state IN ('cancelled','queued') THEN NULL ELSE lease_until END,
      next_attempt_at=CASE WHEN target_state='queued' THEN 0 ELSE next_attempt_at END
    WHERE id=NEW.research_id;
  END IF;
  PERFORM runtime_append_event(NEW.research_id,
    CASE WHEN target_state='cancelled' THEN 'run.cancelled' ELSE 'run.stage_changed' END,
    json_build_object('stage',stage,'status',target_state)::text);
  IF NEW.status IN ('created','ready') AND (TG_OP='INSERT' OR OLD.status<>NEW.status) THEN
    cmd := md5(NEW.research_id || moment::text || random()::text);
    INSERT INTO runtime_outbox(id,run_id,category,payload_json,created_at)
    VALUES(cmd,NEW.research_id,'command',json_build_object('schema_version',1,'command_id',cmd,'run_id',NEW.research_id,'kind','research')::text,moment);
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS runtime_sync ON research.research_jobs;
CREATE TRIGGER runtime_sync AFTER INSERT OR UPDATE ON research.research_jobs
FOR EACH ROW EXECUTE FUNCTION public.runtime_research_sync();
