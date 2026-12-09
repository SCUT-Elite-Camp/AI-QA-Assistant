"""Stage-one SQLite acceptance journal for versioned model deliveries."""
import json
import sqlite3
from .contracts_v3 import DeliveryError, digest, payload_schema, validate_delivery


class DeliveryJournal:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.execute("""CREATE TABLE IF NOT EXISTS targets(
            id TEXT PRIMARY KEY, input_digest TEXT, calls INTEGER DEFAULT 0,
            tokens INTEGER DEFAULT 0, status TEXT DEFAULT 'ready', payload TEXT, error TEXT)""")

    def close(self):
        self.db.close()

    def execute(self, target_id, kind, transport, *, inputs, reserve_tokens,
                token_limit, max_calls=2, **validation):
        identity = digest({"inputs": inputs, "schema": payload_schema(kind),
                           "validation": validation, "token_limit": token_limit, "max_calls": max_calls})
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO targets(id,input_digest) VALUES(?,?)", (target_id, identity))
        self.db.execute("BEGIN IMMEDIATE")
        row = self.db.execute("SELECT input_digest,calls,tokens,status,payload FROM targets WHERE id=?",
                              (target_id,)).fetchone()
        try:
            if row[0] != identity:
                raise ValueError("research_contract_target_conflict")
            if row[3] == "accepted":
                result = validate_delivery(kind, json.loads(row[4]), target_id=target_id, **validation)
                self.db.commit()
                return result
            if row[3] in {"failed", "uncertain"}:
                raise ValueError("research_contract_explicit_recovery_required")
            if row[3] == "running":
                raise ValueError("research_contract_call_in_flight")
            if reserve_tokens < 1 or row[1] >= max_calls or row[2] + reserve_tokens > token_limit:
                raise ValueError("research_contract_budget_exceeded")
            self.db.execute("UPDATE targets SET calls=calls+1,tokens=tokens+?,status='running' WHERE id=?",
                            (reserve_tokens, target_id))
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise
        try:
            raw = transport({"schema": payload_schema(kind), "inputs": inputs, "target_id": target_id, "completion_cap": reserve_tokens})
            result = validate_delivery(kind, raw, target_id=target_id, **validation)
        except Exception as exc:
            error = {"code": exc.code if isinstance(exc, DeliveryError) else "research_contract_transport_failure",
                     "path": exc.path if isinstance(exc, DeliveryError) else [], "target_id": target_id}
            status = ("uncertain" if getattr(exc, "uncertain", False)
                      else "failed" if getattr(exc, "retryable", True) is False else "retryable")
            with self.db:
                self.db.execute("UPDATE targets SET status=?,error=? WHERE id=?",
                                (status, json.dumps(error), target_id))
            raise
        with self.db:
            self.db.execute("UPDATE targets SET status='accepted',payload=? WHERE id=?",
                            (result.model_dump_json(), target_id))
        return result


    def recover_unknown(self, target_id, *, authorized, input_identity):
        """Caller must establish the prior worker ended; preserve charged reservation."""
        if not authorized:
            raise ValueError("research_contract_recovery_unauthorized")
        with self.db:
            changed = self.db.execute(
                "UPDATE targets SET status='retryable' WHERE id=? AND input_digest=? "
                "AND status IN ('running','uncertain')", (target_id, input_identity))
            if changed.rowcount != 1:
                raise ValueError("research_contract_recovery_conflict")
