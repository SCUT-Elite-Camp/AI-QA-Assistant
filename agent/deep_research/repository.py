"""SQLite authoritative repository for the Deep Research control plane."""

from __future__ import annotations

from datetime import datetime, timezone, timedelta
import json
from pathlib import Path
import sqlite3
import os
from threading import RLock
from typing import Iterable
from uuid import uuid4
from data_persistence.sql_database import connect_database, postgres_url

from .team_contracts import AgentResult, AgentStep, ReportDraft, ReportReview, CoordinatorApproval, ChapterPackage, ExplorationDecision

from agent.schemas.research import (
    ResearchApproval,
    ResearchJob,
    ResearchJobStatus,
    ResearchPlan,
    ResearchPlanStatus,
    ResearchTask,
    SourceManifest,
    Observation,
    VerifiedEvidence,
    Finding,
    CoverageResult,
    ClaimDraft,
    VerificationResult,
    ResearchReport,
    ResearchEvent,
    ResearchEventType,
    WorkflowCheckpoint,
)


class ResearchRepositoryError(RuntimeError):
    """Base error for durable Research state operations."""


class ResearchNotFoundError(ResearchRepositoryError):
    """A requested Research entity does not exist."""


class ResearchConflictError(ResearchRepositoryError):
    """A write conflicts with an immutable or versioned Research entity."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


class SQLiteResearchRepository:
    """Persist Research business entities in one SQLite database.

    The repository is deliberately the source of truth.  A future graph
    checkpoint should only contain cursors and entity IDs, never a second copy
    of this business state.
    """

    def __init__(self, database_path: str | Path = ":memory:") -> None:
        self.database_path = str(database_path)
        if self.database_path != ":memory:" and not postgres_url(self.database_path):
            Path(self.database_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = RLock()
        self._connection = connect_database(self.database_path, namespace="research")
        self._connection.row_factory = sqlite3.Row
        if postgres_url(self.database_path) and os.getenv('AI_QA_SCHEMA_MIGRATION')!='true':
            self._connection.execute('SELECT request_id,reasoning_tokens FROM research_model_usage LIMIT 0')
            return
        self._connection.execute("PRAGMA foreign_keys = ON")
        if self.database_path != ":memory:":
            self._connection.execute("PRAGMA journal_mode = WAL")
        self._create_tables()
        with self._lock, self._connection:
            self._connection.execute("""CREATE TABLE IF NOT EXISTS research_model_usage (
                request_id TEXT PRIMARY KEY, research_id TEXT NOT NULL,
                reserved_tokens INTEGER NOT NULL, charged_tokens INTEGER NOT NULL,
                FOREIGN KEY(research_id) REFERENCES research_jobs(research_id))""")
            columns = {r[1] for r in self._connection.execute("PRAGMA table_info(research_model_usage)")}
            for name, declaration in {"input_tokens": "INTEGER NOT NULL DEFAULT 0",
                                      "input_usage_known": "INTEGER NOT NULL DEFAULT 0",
                                      "usage_known": "INTEGER NOT NULL DEFAULT 0",
                                      "phase": "TEXT NOT NULL DEFAULT 'execution'",
                                      "agent_id": "TEXT", "task_id": "TEXT", "role": "TEXT",
                                      "reasoning_tokens": "INTEGER",
                                      "created_at": "TEXT"}.items():
                if name not in columns:
                    self._connection.execute(f"ALTER TABLE research_model_usage ADD COLUMN {name} {declaration}")
            # Existing uncertain reservations remain charged. Historical input
            # was not recorded and is not invented during migration.
            self._connection.execute("UPDATE research_model_usage SET created_at=? WHERE created_at IS NULL", (_now().isoformat(),))
            self._connection.execute('''CREATE TABLE IF NOT EXISTS research_agent_meter (
                research_id TEXT,agent_id TEXT,role TEXT,task_id TEXT,allowance INTEGER,started_at TEXT,
                PRIMARY KEY(research_id,agent_id))''')
            self._connection.execute('''CREATE TABLE IF NOT EXISTS research_tool_usage (
                step_id TEXT PRIMARY KEY,research_id TEXT,agent_id TEXT,task_id TEXT,tool TEXT,
                started_at TEXT,duration_ms REAL,status TEXT,error_code TEXT,
                charged_cost REAL,currency TEXT)''')
        if postgres_url(self.database_path):
            from data_persistence.runtime import enabled
            if enabled():
                self._connection.raw.execute(Path(__file__).with_name('runtime_triggers.sql').read_text('utf-8'), prepare=False)

    def _create_tables(self) -> None:
        with self._lock, self._connection:
            self._connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS research_jobs (
                    research_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    plan_version INTEGER,
                    manifest_hash TEXT,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_research_jobs_status
                    ON research_jobs(status, updated_at);

                CREATE TABLE IF NOT EXISTS research_manifests (
                    research_id TEXT PRIMARY KEY,
                    manifest_hash TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(research_id) REFERENCES research_jobs(research_id)
                );

                CREATE TABLE IF NOT EXISTS research_plans (
                    research_id TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(research_id, version),
                    FOREIGN KEY(research_id) REFERENCES research_jobs(research_id)
                );

                CREATE TABLE IF NOT EXISTS research_tasks (
                    research_id TEXT NOT NULL,
                    plan_version INTEGER NOT NULL,
                    task_id TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    PRIMARY KEY(research_id, plan_version, task_id),
                    FOREIGN KEY(research_id, plan_version)
                        REFERENCES research_plans(research_id, version)
                );

                CREATE TABLE IF NOT EXISTS research_approvals (
                    approval_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    research_id TEXT NOT NULL,
                    plan_version INTEGER NOT NULL,
                    manifest_hash TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    approved_at TEXT NOT NULL,
                    FOREIGN KEY(research_id) REFERENCES research_jobs(research_id)
                );

                CREATE INDEX IF NOT EXISTS idx_research_approvals_lookup
                    ON research_approvals(research_id, plan_version, approved_at);

                CREATE TABLE IF NOT EXISTS research_entities (
                    kind TEXT NOT NULL,
                    entity_id TEXT NOT NULL,
                    research_id TEXT NOT NULL,
                    task_id TEXT,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY(kind, entity_id),
                    FOREIGN KEY(research_id) REFERENCES research_jobs(research_id)
                );
                CREATE INDEX IF NOT EXISTS idx_research_entities_job
                    ON research_entities(research_id, kind, task_id);

                CREATE TABLE IF NOT EXISTS research_checkpoints (
                    research_id TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(research_id) REFERENCES research_jobs(research_id)
                );

                CREATE TABLE IF NOT EXISTS research_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    research_id TEXT NOT NULL,
                    event_key TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    stage TEXT,
                    task_id TEXT,
                    message TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(research_id, event_key),
                    FOREIGN KEY(research_id) REFERENCES research_jobs(research_id)
                );
                CREATE INDEX IF NOT EXISTS idx_research_events_job_cursor
                    ON research_events(research_id, event_id);
                CREATE INDEX IF NOT EXISTS idx_research_events_job_stage
                    ON research_events(research_id, stage, event_type);
                """
            )

    def create_job(self, job: ResearchJob) -> ResearchJob:
        """Insert a new durable Job before any asynchronous work is started."""

        with self._lock, self._connection:
            try:
                self._connection.execute(
                    """
                    INSERT INTO research_jobs(
                        research_id, status, plan_version, manifest_hash,
                        payload_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    self._job_row(job),
                )
            except sqlite3.IntegrityError as exc:
                raise ResearchConflictError(
                    f"research job '{job.research_id}' already exists"
                ) from exc
        return job

    def get_job(self, research_id: str) -> ResearchJob:
        with self._lock:
            row = self._connection.execute(
                "SELECT payload_json FROM research_jobs WHERE research_id = ?",
                (research_id,),
            ).fetchone()
        if row is None:
            raise ResearchNotFoundError(f"research job '{research_id}' not found")
        return ResearchJob.model_validate_json(row["payload_json"])

    def list_jobs(
        self,
        statuses: Iterable[ResearchJobStatus] | None = None,
    ) -> list[ResearchJob]:
        with self._lock:
            if statuses:
                values = [status.value for status in statuses]
                placeholders = ",".join("?" for _ in values)
                rows = self._connection.execute(
                    f"SELECT payload_json FROM research_jobs "
                    f"WHERE status IN ({placeholders}) ORDER BY created_at",
                    values,
                ).fetchall()
            else:
                rows = self._connection.execute(
                    "SELECT payload_json FROM research_jobs ORDER BY created_at"
                ).fetchall()
        return [ResearchJob.model_validate_json(row["payload_json"]) for row in rows]

    def update_job(self, job: ResearchJob) -> ResearchJob:
        updated = job.model_copy(update={"updated_at": _now()})
        with self._lock, self._connection:
            cursor = self._connection.execute(
                """
                UPDATE research_jobs
                SET status = ?, plan_version = ?, manifest_hash = ?,
                    payload_json = ?, updated_at = ?
                WHERE research_id = ?
                """,
                self._job_row(updated, include_id_last=True),
            )
            if cursor.rowcount != 1:
                raise ResearchNotFoundError(
                    f"research job '{updated.research_id}' not found"
                )
        return updated

    def transition_job(
        self,
        research_id: str,
        *,
        expected_statuses: Iterable[ResearchJobStatus],
        status: ResearchJobStatus,
        current_stage: str | None = None,
        **updates,
    ) -> ResearchJob | None:
        """Atomically claim a Job if it is still in an expected state."""

        expected = tuple(item.value for item in expected_statuses)
        if not expected:
            raise ValueError("expected_statuses must not be empty")
        with self._lock, self._connection:
            placeholders = ",".join("?" for _ in expected)
            row = self._connection.execute(
                "SELECT payload_json, status FROM research_jobs WHERE research_id = ?",
                (research_id,),
            ).fetchone()
            if row is None:
                raise ResearchNotFoundError(f"research job '{research_id}' not found")
            if row["status"] not in expected:
                return None

            job = ResearchJob.model_validate_json(row["payload_json"])
            payload = job.model_dump()
            payload.update(updates)
            payload["status"] = status
            payload["current_stage"] = current_stage or status.value
            payload["updated_at"] = _now()
            updated = ResearchJob.model_validate(payload)
            cursor = self._connection.execute(
                f"""
                UPDATE research_jobs
                SET status = ?, plan_version = ?, manifest_hash = ?,
                    payload_json = ?, updated_at = ?
                WHERE research_id = ? AND status IN ({placeholders})
                """,
                (
                    updated.status.value,
                    updated.plan_version,
                    updated.manifest_hash,
                    updated.model_dump_json(),
                    updated.updated_at.isoformat(),
                    research_id,
                    *expected,
                ),
            )
            if cursor.rowcount != 1:
                return None
        return updated

    def save_manifest(self, manifest: SourceManifest) -> SourceManifest:
        payload = manifest.model_dump_json()
        with self._lock, self._connection:
            existing = self._connection.execute(
                "SELECT manifest_hash, payload_json FROM research_manifests WHERE research_id = ?",
                (manifest.research_id,),
            ).fetchone()
            if existing is not None:
                if existing["manifest_hash"] != manifest.manifest_hash:
                    raise ResearchConflictError(
                        f"SourceManifest for '{manifest.research_id}' is immutable"
                    )
                return SourceManifest.model_validate_json(existing["payload_json"])

            try:
                self._connection.execute(
                    """
                    INSERT INTO research_manifests(
                        research_id, manifest_hash, payload_json, created_at
                    ) VALUES (?, ?, ?, ?)
                    """,
                    (
                        manifest.research_id,
                        manifest.manifest_hash,
                        payload,
                        manifest.created_at.isoformat(),
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise ResearchNotFoundError(
                    f"research job '{manifest.research_id}' must exist before its manifest"
                ) from exc
        return manifest

    def get_manifest(self, research_id: str) -> SourceManifest:
        with self._lock:
            row = self._connection.execute(
                "SELECT payload_json FROM research_manifests WHERE research_id = ?",
                (research_id,),
            ).fetchone()
        if row is None:
            raise ResearchNotFoundError(
                f"SourceManifest for '{research_id}' not found"
            )
        return SourceManifest.model_validate_json(row["payload_json"])

    def save_plan(self, plan: ResearchPlan) -> ResearchPlan:
        payload = plan.model_dump_json()
        now = _now().isoformat()
        with self._lock, self._connection:
            existing = self._connection.execute(
                "SELECT payload_json FROM research_plans WHERE research_id = ? AND version = ?",
                (plan.research_id, plan.version),
            ).fetchone()
            if existing is not None:
                existing_plan = ResearchPlan.model_validate_json(existing["payload_json"])
                if existing_plan.model_dump() != plan.model_dump():
                    raise ResearchConflictError(
                        f"ResearchPlan v{plan.version} for '{plan.research_id}' is immutable"
                    )
                return existing_plan

            self._connection.execute(
                """
                INSERT INTO research_plans(
                    research_id, version, status, payload_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    plan.research_id,
                    plan.version,
                    plan.status.value,
                    payload,
                    now,
                    now,
                ),
            )
            self._connection.executemany(
                """
                INSERT INTO research_tasks(
                    research_id, plan_version, task_id, payload_json
                ) VALUES (?, ?, ?, ?)
                """,
                [
                    (
                        plan.research_id,
                        plan.version,
                        task.task_id,
                        task.model_dump_json(),
                    )
                    for task in plan.tasks
                ],
            )
        return plan

    def get_plan(self, research_id: str, version: int | None = None) -> ResearchPlan:
        with self._lock:
            if version is None:
                row = self._connection.execute(
                    """
                    SELECT payload_json FROM research_plans
                    WHERE research_id = ? ORDER BY version DESC LIMIT 1
                    """,
                    (research_id,),
                ).fetchone()
            else:
                row = self._connection.execute(
                    """
                    SELECT payload_json FROM research_plans
                    WHERE research_id = ? AND version = ?
                    """,
                    (research_id, version),
                ).fetchone()
        if row is None:
            suffix = "" if version is None else f" v{version}"
            raise ResearchNotFoundError(
                f"ResearchPlan{suffix} for '{research_id}' not found"
            )
        return ResearchPlan.model_validate_json(row["payload_json"])

    def update_plan_status(self, plan: ResearchPlan) -> ResearchPlan:
        """Update only the lifecycle status of an existing immutable Plan."""

        with self._lock, self._connection:
            row = self._connection.execute(
                """
                SELECT payload_json FROM research_plans
                WHERE research_id = ? AND version = ?
                """,
                (plan.research_id, plan.version),
            ).fetchone()
            if row is None:
                raise ResearchNotFoundError(
                    f"ResearchPlan v{plan.version} for '{plan.research_id}' not found"
                )
            existing = ResearchPlan.model_validate_json(row["payload_json"])
            if existing.model_dump(exclude={"status"}) != plan.model_dump(exclude={"status"}):
                raise ResearchConflictError(
                    f"ResearchPlan v{plan.version} content is immutable"
                )
            now = _now().isoformat()
            self._connection.execute(
                """
                UPDATE research_plans
                SET status = ?, payload_json = ?, updated_at = ?
                WHERE research_id = ? AND version = ?
                """,
                (
                    plan.status.value,
                    plan.model_dump_json(),
                    now,
                    plan.research_id,
                    plan.version,
                ),
            )
        return plan

    def commit_plan_revision(
        self,
        previous_plan: ResearchPlan,
        revised_plan: ResearchPlan,
        revised_job: ResearchJob,
    ) -> ResearchPlan:
        """Atomically supersede one Plan and bind its Job to the next version."""

        if previous_plan.status != ResearchPlanStatus.SUPERSEDED:
            raise ValueError("previous Plan must be superseded")
        if revised_plan.status != ResearchPlanStatus.AWAITING_APPROVAL:
            raise ValueError("revised Plan must await approval")
        if revised_plan.version != previous_plan.version + 1:
            raise ValueError("revised Plan version must increment by one")
        if revised_job.status != ResearchJobStatus.AWAITING_APPROVAL:
            raise ValueError("revised Job must await approval")

        with self._lock, self._connection:
            job_row = self._connection.execute(
                "SELECT payload_json, status, plan_version FROM research_jobs WHERE research_id = ?",
                (revised_job.research_id,),
            ).fetchone()
            if job_row is None:
                raise ResearchNotFoundError(
                    f"research job '{revised_job.research_id}' not found"
                )
            if job_row["status"] not in {
                ResearchJobStatus.AWAITING_APPROVAL.value,
                ResearchJobStatus.READY.value,
            }:
                raise ResearchConflictError(
                    "Research Job can no longer revise its Plan"
                )
            if job_row["plan_version"] != previous_plan.version:
                raise ResearchConflictError("Research Job Plan version changed")

            plan_row = self._connection.execute(
                """
                SELECT payload_json FROM research_plans
                WHERE research_id = ? AND version = ?
                """,
                (previous_plan.research_id, previous_plan.version),
            ).fetchone()
            if plan_row is None:
                raise ResearchNotFoundError(
                    f"ResearchPlan v{previous_plan.version} for "
                    f"'{previous_plan.research_id}' not found"
                )
            existing = ResearchPlan.model_validate_json(plan_row["payload_json"])
            if existing.model_dump(exclude={"status"}) != previous_plan.model_dump(
                exclude={"status"}
            ):
                raise ResearchConflictError("ResearchPlan content is immutable")

            duplicate = self._connection.execute(
                """
                SELECT 1 FROM research_plans
                WHERE research_id = ? AND version = ?
                """,
                (revised_plan.research_id, revised_plan.version),
            ).fetchone()
            if duplicate is not None:
                raise ResearchConflictError("revised ResearchPlan version already exists")

            now = _now().isoformat()
            self._connection.execute(
                """
                UPDATE research_plans
                SET status = ?, payload_json = ?, updated_at = ?
                WHERE research_id = ? AND version = ?
                """,
                (
                    previous_plan.status.value,
                    previous_plan.model_dump_json(),
                    now,
                    previous_plan.research_id,
                    previous_plan.version,
                ),
            )
            self._connection.execute(
                """
                INSERT INTO research_plans(
                    research_id, version, status, payload_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    revised_plan.research_id,
                    revised_plan.version,
                    revised_plan.status.value,
                    revised_plan.model_dump_json(),
                    now,
                    now,
                ),
            )
            self._connection.executemany(
                """
                INSERT INTO research_tasks(
                    research_id, plan_version, task_id, payload_json
                ) VALUES (?, ?, ?, ?)
                """,
                [
                    (
                        revised_plan.research_id,
                        revised_plan.version,
                        task.task_id,
                        task.model_dump_json(),
                    )
                    for task in revised_plan.tasks
                ],
            )
            committed_job = ResearchJob.model_validate(
                {**revised_job.model_dump(), "updated_at": _now()}
            )
            cursor = self._connection.execute(
                """
                UPDATE research_jobs
                SET status = ?, plan_version = ?, manifest_hash = ?,
                    payload_json = ?, updated_at = ?
                WHERE research_id = ? AND plan_version = ?
                  AND status IN (?, ?)
                """,
                (
                    committed_job.status.value,
                    committed_job.plan_version,
                    committed_job.manifest_hash,
                    committed_job.model_dump_json(),
                    committed_job.updated_at.isoformat(),
                    committed_job.research_id,
                    previous_plan.version,
                    ResearchJobStatus.AWAITING_APPROVAL.value,
                    ResearchJobStatus.READY.value,
                ),
            )
            if cursor.rowcount != 1:
                raise ResearchConflictError(
                    "Research Job changed while Plan revision was committed"
                )
        return revised_plan

    def commit_approval(
        self,
        approval: ResearchApproval,
        plan: ResearchPlan,
        ready_job: ResearchJob,
    ) -> ResearchJob:
        """Atomically persist Approval, Plan status, and Job=ready.

        Keeping these three writes in one SQLite transaction prevents a crash
        from leaving an auditable approval without a runnable Job (or the
        reverse).
        """

        if plan.status != ResearchPlanStatus.APPROVED:
            raise ValueError("plan must be approved before commit")
        if ready_job.status != ResearchJobStatus.READY:
            raise ValueError("job must be ready before approval commit")

        with self._lock, self._connection:
            job_row = self._connection.execute(
                "SELECT payload_json, status FROM research_jobs WHERE research_id = ?",
                (ready_job.research_id,),
            ).fetchone()
            if job_row is None:
                raise ResearchNotFoundError(
                    f"research job '{ready_job.research_id}' not found"
                )
            if job_row["status"] != ResearchJobStatus.AWAITING_APPROVAL.value:
                raise ResearchConflictError(
                    "Research Job is no longer awaiting approval"
                )

            plan_row = self._connection.execute(
                """
                SELECT payload_json FROM research_plans
                WHERE research_id = ? AND version = ?
                """,
                (plan.research_id, plan.version),
            ).fetchone()
            if plan_row is None:
                raise ResearchNotFoundError(
                    f"ResearchPlan v{plan.version} for '{plan.research_id}' not found"
                )
            existing_plan = ResearchPlan.model_validate_json(plan_row["payload_json"])
            if existing_plan.model_dump(exclude={"status"}) != plan.model_dump(
                exclude={"status"}
            ):
                raise ResearchConflictError("ResearchPlan content is immutable")

            existing_approval = self._connection.execute(
                """
                SELECT payload_json FROM research_approvals
                WHERE research_id = ? AND plan_version = ?
                ORDER BY approved_at DESC LIMIT 1
                """,
                (approval.research_id, approval.plan_version),
            ).fetchone()
            if existing_approval is not None:
                previous = ResearchApproval.model_validate_json(
                    existing_approval["payload_json"]
                )
                if previous.model_dump() != approval.model_dump():
                    raise ResearchConflictError(
                        "an approval already exists for this plan version"
                    )
            else:
                self._connection.execute(
                    """
                    INSERT INTO research_approvals(
                        research_id, plan_version, manifest_hash, payload_json, approved_at
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        approval.research_id,
                        approval.plan_version,
                        approval.manifest_hash,
                        approval.model_dump_json(),
                        approval.approved_at.isoformat(),
                    ),
                )

            now = _now().isoformat()
            self._connection.execute(
                """
                UPDATE research_plans
                SET status = ?, payload_json = ?, updated_at = ?
                WHERE research_id = ? AND version = ?
                """,
                (
                    plan.status.value,
                    plan.model_dump_json(),
                    now,
                    plan.research_id,
                    plan.version,
                ),
            )
            committed_job = ResearchJob.model_validate(
                {**ready_job.model_dump(), "updated_at": _now()}
            )
            cursor = self._connection.execute(
                """
                UPDATE research_jobs
                SET status = ?, plan_version = ?, manifest_hash = ?,
                    payload_json = ?, updated_at = ?
                WHERE research_id = ? AND status = ?
                """,
                (
                    committed_job.status.value,
                    committed_job.plan_version,
                    committed_job.manifest_hash,
                    committed_job.model_dump_json(),
                    committed_job.updated_at.isoformat(),
                    committed_job.research_id,
                    ResearchJobStatus.AWAITING_APPROVAL.value,
                ),
            )
            if cursor.rowcount != 1:
                raise ResearchConflictError(
                    "Research Job changed while approval was being committed"
                )
        return committed_job

    def get_tasks(
        self,
        research_id: str,
        plan_version: int | None = None,
    ) -> list[ResearchTask]:
        plan = self.get_plan(research_id, plan_version)
        with self._lock:
            rows = self._connection.execute(
                """
                SELECT payload_json FROM research_tasks
                WHERE research_id = ? AND plan_version = ?
                ORDER BY rowid
                """,
                (research_id, plan.version),
            ).fetchall()
        if rows:
            return [ResearchTask.model_validate_json(row["payload_json"]) for row in rows]
        return list(plan.tasks)

    def save_approval(self, approval: ResearchApproval) -> ResearchApproval:
        with self._lock, self._connection:
            existing = self._connection.execute(
                """
                SELECT payload_json FROM research_approvals
                WHERE research_id = ? AND plan_version = ?
                ORDER BY approved_at DESC LIMIT 1
                """,
                (approval.research_id, approval.plan_version),
            ).fetchone()
            if existing is not None:
                existing_approval = ResearchApproval.model_validate_json(existing["payload_json"])
                if (
                    existing_approval.manifest_hash != approval.manifest_hash
                    or existing_approval.approved_by != approval.approved_by
                ):
                    raise ResearchConflictError(
                        "an approval already exists for this plan version"
                    )
                return existing_approval
            self._connection.execute(
                """
                INSERT INTO research_approvals(
                    research_id, plan_version, manifest_hash, payload_json, approved_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    approval.research_id,
                    approval.plan_version,
                    approval.manifest_hash,
                    approval.model_dump_json(),
                    approval.approved_at.isoformat(),
                ),
            )
        return approval

    def get_approval(
        self,
        research_id: str,
        plan_version: int | None = None,
    ) -> ResearchApproval:
        with self._lock:
            if plan_version is None:
                row = self._connection.execute(
                    """
                    SELECT payload_json FROM research_approvals
                    WHERE research_id = ? ORDER BY approved_at DESC LIMIT 1
                    """,
                    (research_id,),
                ).fetchone()
            else:
                row = self._connection.execute(
                    """
                    SELECT payload_json FROM research_approvals
                    WHERE research_id = ? AND plan_version = ?
                    ORDER BY approved_at DESC LIMIT 1
                    """,
                    (research_id, plan_version),
                ).fetchone()
        if row is None:
            raise ResearchNotFoundError(f"approval for '{research_id}' not found")
        return ResearchApproval.model_validate_json(row["payload_json"])

    _ENTITY_MODELS = {
        "observation": Observation,
        "evidence": VerifiedEvidence,
        "finding": Finding,
        "coverage": CoverageResult,
        "claim": ClaimDraft,
        "verification": VerificationResult,
        "report": ResearchReport,
        "agent_result": AgentResult,
        "agent_step": AgentStep,
        "report_draft": ReportDraft,
        "report_review": ReportReview,
        "coordinator_approval": CoordinatorApproval,
        "chapter_package": ChapterPackage,
        "exploration_decision": ExplorationDecision,
    }

    def _save_entity(self, kind: str, entity_id: str, research_id: str, payload_json: str, task_id: str | None = None):
        if kind not in self._ENTITY_MODELS:
            raise ValueError(f"unsupported research entity kind: {kind}")
        with self._lock, self._connection:
            existing = self._connection.execute(
                "SELECT payload_json FROM research_entities WHERE kind=? AND entity_id=?",
                (kind, entity_id),
            ).fetchone()
            if existing is not None:
                model = self._ENTITY_MODELS[kind]
                previous = model.model_validate_json(existing["payload_json"])
                incoming = model.model_validate_json(payload_json)
                exclude = {"created_at"} if kind in {"observation", "evidence"} else set()
                if previous.model_dump(exclude=exclude) != incoming.model_dump(exclude=exclude):
                    raise ResearchConflictError(f"{kind} '{entity_id}' is immutable")
                return previous
            self._connection.execute(
                "INSERT INTO research_entities VALUES (?, ?, ?, ?, ?, ?)",
                (kind, entity_id, research_id, task_id, payload_json, _now().isoformat()),
            )
        return self._ENTITY_MODELS[kind].model_validate_json(payload_json)

    def _list_entities(self, kind: str, research_id: str, task_id: str | None = None):
        model = self._ENTITY_MODELS[kind]
        query = "SELECT payload_json FROM research_entities WHERE kind=? AND research_id=?"
        params: tuple = (kind, research_id)
        if task_id is not None:
            query += " AND task_id=?"
            params = (kind, research_id, task_id)
        query += " ORDER BY created_at, entity_id"
        with self._lock:
            rows = self._connection.execute(query, params).fetchall()
        return [model.model_validate_json(row["payload_json"]) for row in rows]

    def count_entities(
        self,
        kind: str,
        research_id: str,
        task_id: str | None = None,
    ) -> int:
        """Count entities without loading Evidence excerpts or Report bodies."""

        if kind not in self._ENTITY_MODELS:
            raise ValueError(f"unsupported research entity kind: {kind}")
        query = "SELECT COUNT(*) AS count FROM research_entities WHERE kind=? AND research_id=?"
        params: tuple = (kind, research_id)
        if task_id is not None:
            query += " AND task_id=?"
            params = (kind, research_id, task_id)
        with self._lock:
            row = self._connection.execute(query, params).fetchone()
        return int(row["count"])

    def save_observation(self, item: Observation) -> Observation:
        return self._save_entity("observation", item.observation_id, item.research_id, item.model_dump_json(), item.task_id)

    def list_observations(self, research_id: str, task_id: str | None = None) -> list[Observation]:
        return self._list_entities("observation", research_id, task_id)

    def save_evidence(self, item: VerifiedEvidence) -> VerifiedEvidence:
        with self._lock:
            saved = self._save_entity("evidence", item.evidence_id, item.research_id, item.model_dump_json(), item.task_id)
            job = self.get_job(item.research_id)
            evidence_count = len(self.list_evidence(item.research_id))
            if job.evidence_count != evidence_count:
                self.update_job(ResearchJob.model_validate({**job.model_dump(), "evidence_count": evidence_count}))
            return saved

    def save_team_entity(self, kind: str, entity_id: str, item):
        if kind not in {"agent_result", "agent_step", "report_draft", "report_review", "coordinator_approval", "chapter_package", "exploration_decision"}:
            raise ValueError("invalid_team_entity")
        return self._save_entity(kind, entity_id, item.research_id, item.model_dump_json(), getattr(item, "task_id", None))

    def list_team_entities(self, kind: str, research_id: str):
        return self._list_entities(kind, research_id)

    def reserve_model_tokens(self, research_id: str, tokens: int, limit: int, *, input_tokens: int = 0,
                            phase: str = "execution") -> str:
        from .model_budget import ResearchTokenBudgetExceeded, ResearchWindowCompletionExceeded, shared_window_headroom
        from agent.config.settings import settings
        if tokens < 1 or input_tokens < 0 or phase not in {"planning", "execution"}:
            raise ValueError("invalid_model_reservation")
        with self._lock:
            # A deferred SELECT transaction is insufficient with two repository
            # connections. Acquire the SQLite writer before reading balances.
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                spent = self._connection.execute("SELECT COALESCE(SUM(charged_tokens),0) FROM research_model_usage WHERE research_id=? AND phase=?", (research_id, phase)).fetchone()[0]
                if spent + tokens > limit:
                    raise ResearchTokenBudgetExceeded("research_completion_budget_exceeded")
                window = self.model_window_usage()
                if (window["input_tokens_committed"] + input_tokens > settings.RESEARCH_WINDOW_INPUT_TOKENS
                        or window["model_calls"] >= settings.RESEARCH_WINDOW_MODEL_CALLS):
                    raise ResearchTokenBudgetExceeded("research_cost_window_exceeded")
                window_remaining = (settings.RESEARCH_WINDOW_COMPLETION_TOKENS
                                    - window["completion_tokens_committed"] - shared_window_headroom())
                if tokens > window_remaining:
                    raise ResearchWindowCompletionExceeded(max(0, window_remaining))
                request_id = uuid4().hex
                from .metering import current_meter
                actor = current_meter()
                if actor:
                    remaining = self.agent_stage_remaining(research_id, actor['agent_id'])
                    if remaining is not None and tokens > remaining:
                        raise ResearchTokenBudgetExceeded('research_stage_token_budget_exceeded')
                self._connection.execute("""INSERT INTO research_model_usage
                    (request_id,research_id,reserved_tokens,charged_tokens,input_tokens,phase,created_at,agent_id,task_id,role)
                    VALUES (?,?,?,?,?,?,?,?,?,?)""", (request_id, research_id, tokens, tokens, input_tokens, phase,
                    _now().isoformat(), actor.get('agent_id'), actor.get('task_id'), actor.get('role')))
                self._connection.commit()
                return request_id
            except Exception:
                self._connection.rollback()
                raise

    def settle_model_tokens(self, request_id: str, tokens: int, input_tokens: int | None = None) -> None:
        if tokens < 0:
            raise ValueError("invalid_model_usage")
        if input_tokens is not None and (type(input_tokens) is not int or input_tokens < 0):
            raise ValueError("invalid_model_input_usage")
        with self._lock, self._connection:
            self._connection.execute("""UPDATE research_model_usage SET charged_tokens=?,
                input_tokens=COALESCE(?,input_tokens),input_usage_known=?,usage_known=1
                WHERE request_id=? AND usage_known=0""",
                (tokens, input_tokens, int(input_tokens is not None), request_id))

    def model_tokens_used(self, research_id: str, phase: str = "execution") -> int:
        with self._lock:
            return int(self._connection.execute("SELECT COALESCE(SUM(charged_tokens),0) FROM research_model_usage WHERE research_id=? AND phase=?", (research_id, phase)).fetchone()[0])

    def model_window_usage(self) -> dict:
        from agent.config.settings import settings
        since = (_now() - timedelta(seconds=settings.RESEARCH_COST_WINDOW_SECONDS)).isoformat()
        with self._lock:
            row = self._connection.execute("""SELECT COUNT(*) AS calls,
                COALESCE(SUM(charged_tokens),0) AS completion,COALESCE(SUM(input_tokens),0) AS input,
                COALESCE(SUM(CASE WHEN usage_known=0 THEN charged_tokens ELSE 0 END),0) AS unknown
                FROM research_model_usage WHERE created_at>=? OR usage_known=0 OR input_usage_known=0""", (since,)).fetchone()
        return {"model_calls": row["calls"], "completion_tokens_committed": row["completion"],
                "input_tokens_committed": row["input"], "unknown_completion_reservations": row["unknown"],
                "window_seconds": settings.RESEARCH_COST_WINDOW_SECONDS}

    def model_usage_summary(self, research_id: str) -> dict:
        with self._lock:
            rows = self._connection.execute("""SELECT phase,COUNT(*) AS calls,
                COALESCE(SUM(CASE WHEN usage_known=1 THEN charged_tokens ELSE 0 END),0) AS reported,
                COALESCE(SUM(CASE WHEN usage_known=0 THEN charged_tokens ELSE 0 END),0) AS reserved,
                COALESCE(SUM(CASE WHEN input_usage_known=1 THEN input_tokens ELSE 0 END),0) AS input_reported,
                COALESCE(SUM(CASE WHEN input_usage_known=0 THEN input_tokens ELSE 0 END),0) AS input_reserved
                FROM research_model_usage WHERE research_id=? GROUP BY phase""", (research_id,)).fetchall()
        return {r["phase"]: {"model_calls": r["calls"], "reported_completion_tokens": r["reported"],
                "unknown_completion_reservations": r["reserved"], "reported_input_tokens": r["input_reported"],
                "estimated_input_reservations": r["input_reserved"]} for r in rows}

    def reserve_team_action(self, step: AgentStep, total_limit: int, agent_limit: int) -> None:
        with self._lock:
            self._connection.execute('BEGIN IMMEDIATE')
            try:
                steps = self.list_team_entities("agent_step", step.research_id)
                actions = [s for s in steps if s.action in {"search", "read"}]
                if len(actions) >= total_limit or sum(s.agent_id == step.agent_id for s in actions) >= agent_limit:
                    raise RuntimeError("research_tool_budget_exceeded")
                self.save_team_entity("agent_step", step.step_id, step)
            except Exception:
                self._connection.rollback()
                raise

    def start_agent_meter(self, research_id, agent_id, role, task_id=None, allowance=None):
        with self._lock, self._connection:
            self._connection.execute('INSERT OR IGNORE INTO research_agent_meter VALUES (?,?,?,?,?,?)',
                (research_id, agent_id, role, task_id, allowance, _now().isoformat()))

    def agent_stage_remaining(self, research_id, agent_id):
        with self._lock:
            allowance = self._connection.execute('SELECT allowance FROM research_agent_meter WHERE research_id=? AND agent_id=?',
                                                (research_id, agent_id)).fetchone()
            if allowance is None or allowance[0] is None:
                return None
            used = self._connection.execute('SELECT COALESCE(SUM(charged_tokens),0) FROM research_model_usage WHERE research_id=? AND agent_id=?',
                                            (research_id, agent_id)).fetchone()[0]
            return max(0, allowance[0] - used)

    def record_reasoning_usage(self, request_id, reasoning_tokens):
        if type(reasoning_tokens) is int and reasoning_tokens >= 0:
            with self._lock, self._connection:
                self._connection.execute('UPDATE research_model_usage SET reasoning_tokens=? WHERE request_id=? AND usage_known=1',
                    (reasoning_tokens, request_id))

    def start_tool_meter(self, step):
        self.start_agent_meter(step.research_id, step.agent_id, step.role, step.task_id)
        with self._lock, self._connection:
            self._connection.execute('INSERT OR IGNORE INTO research_tool_usage VALUES (?,?,?,?,?,?,NULL,?,NULL,NULL,NULL)',
                (step.step_id, step.research_id, step.agent_id, step.task_id, step.action, _now().isoformat(), 'unknown'))

    def finish_tool_meter(self, step_id, duration_ms, error_code=None):
        with self._lock, self._connection:
            self._connection.execute('UPDATE research_tool_usage SET duration_ms=?,status=?,error_code=? WHERE step_id=?',
                (duration_ms, 'failed' if error_code else 'succeeded', error_code, step_id))

    def agent_meter_summary(self, research_id):
        with self._lock:
            agents = self._connection.execute('SELECT * FROM research_agent_meter WHERE research_id=?', (research_id,)).fetchall()
            output = []
            for agent in agents:
                usage = self._connection.execute('''SELECT COUNT(*) calls,COALESCE(SUM(CASE WHEN usage_known=1 THEN charged_tokens ELSE 0 END),0) actual,
                    COALESCE(SUM(CASE WHEN usage_known=0 THEN charged_tokens ELSE 0 END),0) reserved,
                    COALESCE(SUM(input_tokens),0) input,COALESCE(SUM(reasoning_tokens),0) reasoning,
                    COALESCE(SUM(CASE WHEN input_usage_known=1 THEN input_tokens ELSE 0 END),0) input_actual,
                    COALESCE(SUM(CASE WHEN input_usage_known=0 THEN input_tokens ELSE 0 END),0) input_reserved,
                    COUNT(reasoning_tokens) reasoning_known
                    FROM research_model_usage WHERE research_id=? AND agent_id=?''', (research_id, agent['agent_id'])).fetchone()
                tools = self._connection.execute('''SELECT COUNT(*) calls,COALESCE(SUM(duration_ms),0) elapsed,
                    COALESCE(SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END),0) failed,
                    COALESCE(SUM(CASE WHEN status='unknown' THEN 1 ELSE 0 END),0) unknown
                    FROM research_tool_usage WHERE research_id=? AND agent_id=?''', (research_id, agent['agent_id'])).fetchone()
                output.append({**dict(agent), 'model_calls': usage['calls'], 'reported_completion_tokens': usage['actual'],
                    'unknown_completion_reservations': usage['reserved'], 'input_tokens_committed': usage['input'],
                    'reported_input_tokens': usage['input_actual'], 'estimated_input_reservations': usage['input_reserved'],
                    'reasoning_known_calls': usage['reasoning_known'],
                    'reasoning_tokens_included_in_completion': usage['reasoning'], 'tool_calls': tools['calls'],
                    'tool_duration_ms': tools['elapsed'], 'tool_failures': tools['failed'], 'tool_unknown': tools['unknown'],
                    'charged_tool_cost': None})
            return output

    def list_evidence(self, research_id: str, task_id: str | None = None) -> list[VerifiedEvidence]:
        return self._list_entities("evidence", research_id, task_id)

    def get_evidence(self, evidence_id: str) -> VerifiedEvidence:
        with self._lock:
            row = self._connection.execute(
                "SELECT payload_json FROM research_entities WHERE kind='evidence' AND entity_id=?",
                (evidence_id,),
            ).fetchone()
        if row is None:
            raise ResearchNotFoundError(f"evidence '{evidence_id}' not found")
        return VerifiedEvidence.model_validate_json(row["payload_json"])

    def save_finding(self, item: Finding) -> Finding:
        return self._save_entity("finding", item.finding_id, item.research_id, item.model_dump_json(), item.task_id)

    def list_findings(self, research_id: str) -> list[Finding]:
        return self._list_entities("finding", research_id)




    def list_claims(self, research_id: str) -> list[ClaimDraft]:
        return self._list_entities("claim", research_id)



    def list_verifications(self, research_id: str) -> list[VerificationResult]:
        return self._list_entities("verification", research_id)

    def _require_report_approval(self, item: ResearchReport) -> None:
        job = self.get_job(item.research_id)
        if job.plan_version and self.get_plan(item.research_id, job.plan_version).execution_mode in {"coordinator", "discovery"}:
            from .team_contracts import report_digest
            digest = report_digest(item)
            drafts = self.list_team_entities("report_draft", item.research_id)
            reviews = self.list_team_entities("report_review", item.research_id)
            approvals = self.list_team_entities("coordinator_approval", item.research_id)
            review = next((r for r in reviews if r.review_id == item.review_id), None)
            if (item.review_status != "passed" or not item.coordinator_approved or review is None
                    or review.status != "passed" or review.audit_version != 3 or review.report_hash != digest
                    or not any(d.draft_id == review.draft_id and d.report_hash == digest for d in drafts)
                    or not any(a.approved and not a.issues and a.review_id == review.review_id
                               and a.draft_id == review.draft_id and a.report_hash == digest for a in approvals)):
                raise ResearchConflictError("research_report_requires_bound_review_and_release")
    def save_report(self, item: ResearchReport) -> ResearchReport:
        self._require_report_approval(item)
        return self._save_entity("report", item.report_id, item.research_id, item.model_dump_json())

    def publish_completed_report(self, item: ResearchReport) -> bool:
        """Commit report, terminal job status and publication events together."""
        rid = item.research_id
        with self._lock, self._connection:
            self._connection.execute("BEGIN IMMEDIATE")
            job = self.get_job(rid)
            if job.status != ResearchJobStatus.SYNTHESIZING or job.current_stage != "publish_report":
                return False
            self._require_report_approval(item)
            now = _now()
            completed = job.model_copy(update={"status": ResearchJobStatus.COMPLETED,
                "current_stage": "completed", "result_status": item.result_status, "updated_at": now})
            existing = self._connection.execute(
                "SELECT payload_json FROM research_entities WHERE kind='report' AND entity_id=?",
                (item.report_id,)).fetchone()
            if existing is None:
                self._connection.execute("INSERT INTO research_entities VALUES (?, ?, ?, ?, ?, ?)",
                    ("report", item.report_id, rid, None, item.model_dump_json(), now.isoformat()))
            elif ResearchReport.model_validate_json(existing["payload_json"]) != item:
                raise ResearchConflictError("research_report_publish_conflict")
            self._connection.execute(
                "UPDATE research_jobs SET status=?, payload_json=?, updated_at=? WHERE research_id=?",
                (completed.status.value, completed.model_dump_json(), now.isoformat(), rid))
            self._connection.executemany(
                "INSERT INTO research_events(research_id,event_key,event_type,stage,task_id,message,payload_json,created_at) "
                "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(research_id,event_key) DO NOTHING", [
                    (rid, f"report:{item.report_id}:ready", ResearchEventType.REPORT_READY.value,
                     "render_report", None, "Research report ready", json.dumps({"report_id": item.report_id}), now.isoformat()),
                    (rid, "stage:publish_report:completed", ResearchEventType.STAGE_COMPLETED.value,
                     "publish_report", None, "Releasing approved report: completed", "{}", now.isoformat()),
                    (rid, "stage:completed:started", ResearchEventType.STAGE_STARTED.value,
                     "completed", None, "Research complete", "{}", now.isoformat()),
                    (rid, "stage:completed:completed", ResearchEventType.STAGE_COMPLETED.value,
                     "completed", None, "Research complete: completed", "{}", now.isoformat()),
                    (rid, "job:completed", ResearchEventType.JOB_COMPLETED.value,
                     "completed", None, "Research complete", json.dumps({"result_status": item.result_status.value}), now.isoformat()),
                ])
            return True

    def get_report(self, research_id: str) -> ResearchReport:
        items = self._list_entities("report", research_id)
        if not items:
            raise ResearchNotFoundError(f"report for '{research_id}' not found")
        return items[-1]

    def save_checkpoint(self, checkpoint: WorkflowCheckpoint) -> WorkflowCheckpoint:
        with self._lock, self._connection:
            self._connection.execute(
                """INSERT INTO research_checkpoints VALUES (?, ?, ?)
                   ON CONFLICT(research_id) DO UPDATE SET payload_json=excluded.payload_json,
                   updated_at=excluded.updated_at""",
                (checkpoint.research_id, checkpoint.model_dump_json(), checkpoint.updated_at.isoformat()),
            )
        return checkpoint

    def get_checkpoint(self, research_id: str) -> WorkflowCheckpoint:
        with self._lock:
            row = self._connection.execute(
                "SELECT payload_json FROM research_checkpoints WHERE research_id=?", (research_id,)
            ).fetchone()
        if row is None:
            raise ResearchNotFoundError(f"checkpoint for '{research_id}' not found")
        return WorkflowCheckpoint.model_validate_json(row["payload_json"])

    def append_event(
        self,
        *,
        research_id: str,
        event_key: str,
        event_type: ResearchEventType,
        message: str,
        stage: str | None = None,
        task_id: str | None = None,
        payload: dict[str, str | int | float | bool | None] | None = None,
        created_at: datetime | None = None,
    ) -> ResearchEvent:
        """Append one idempotent event and return the persisted row."""

        occurred_at = created_at or _now()
        event_payload = payload or {}
        with self._lock, self._connection:
            self._connection.execute(
                """
                INSERT INTO research_events(
                    research_id, event_key, event_type, stage, task_id,
                    message, payload_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(research_id, event_key) DO NOTHING
                """,
                (
                    research_id,
                    event_key,
                    event_type.value,
                    stage,
                    task_id,
                    message,
                    json.dumps(event_payload, ensure_ascii=False, sort_keys=True),
                    occurred_at.isoformat(),
                ),
            )
            row = self._connection.execute(
                """
                SELECT * FROM research_events
                WHERE research_id = ? AND event_key = ?
                """,
                (research_id, event_key),
            ).fetchone()
        if row is None:
            raise ResearchRepositoryError("research event insert was not persisted")
        return self._event_from_row(row)

    def list_events(
        self,
        research_id: str,
        *,
        after_event_id: int = 0,
        limit: int = 50,
    ) -> list[ResearchEvent]:
        if after_event_id < 0:
            raise ValueError("after_event_id must be non-negative")
        if not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        with self._lock:
            rows = self._connection.execute(
                """
                SELECT * FROM research_events
                WHERE research_id = ? AND event_id > ?
                ORDER BY event_id ASC
                LIMIT ?
                """,
                (research_id, after_event_id, limit),
            ).fetchall()
        return [self._event_from_row(row) for row in rows]

    @staticmethod
    def _event_from_row(row: sqlite3.Row) -> ResearchEvent:
        message = row["message"]
        payload = json.loads(row["payload_json"])
        # Older writers committed long conversation bodies before validating
        # the event summary. Recover those persisted answers without data loss.
        if row["event_type"] in {"user_message", "assistant_message"} and len(message) > 500:
            payload.setdefault("content", message)
            message = message[:500]
        return ResearchEvent(
            event_id=row["event_id"],
            research_id=row["research_id"],
            event_key=row["event_key"],
            event_type=row["event_type"],
            stage=row["stage"],
            task_id=row["task_id"],
            message=message,
            payload=payload,
            created_at=row["created_at"],
        )

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    def __enter__(self) -> "SQLiteResearchRepository":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()

    @staticmethod
    def _job_row(job: ResearchJob, *, include_id_last: bool = False) -> tuple:
        values = (
            job.research_id,
            job.status.value,
            job.plan_version,
            job.manifest_hash,
            job.model_dump_json(),
            job.created_at.isoformat(),
            job.updated_at.isoformat(),
        )
        if include_id_last:
            return (
                job.status.value,
                job.plan_version,
                job.manifest_hash,
                job.model_dump_json(),
                job.updated_at.isoformat(),
                job.research_id,
            )
        return values


__all__ = [
    "ResearchConflictError",
    "ResearchNotFoundError",
    "ResearchRepositoryError",
    "SQLiteResearchRepository",
]
