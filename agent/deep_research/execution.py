"""Application composition of the single Deep Research coordinator harness."""
from __future__ import annotations

import sqlite3
import os
from pathlib import Path
from langgraph.checkpoint.sqlite import SqliteSaver

from agent.config.settings import settings
from .access import ResearchAccessPolicy
from .dispatcher import DurableDispatcher
from .manifest import LocalDocumentResolver
from .planner import ModelResearchPlanner
from .repository import SQLiteResearchRepository
from .service import ResearchControlPlane
from .team import ResearchRoleModel
from .discovery import DiscoveryCoordinator
from .team_runtime import ResearchTeamRuntime
from .tools import EnterpriseResearchToolAdapter, LocalJsonSearchBackend, LocalResearchToolAdapter
from data_persistence.sql_database import shared_database_url


class ResearchRuntimeService:
    def __init__(self, control_plane, tool_adapter, checkpointer, *, team_model,
                 stage_hook=None, checkpoint_connection=None, owns_repository=False, draft_protocol_v3=False, publish_protocol_v3=False):
        self.control_plane = control_plane
        self.tool_adapter = tool_adapter
        self.checkpoint_connection = checkpoint_connection
        self.owns_repository = owns_repository
        if publish_protocol_v3 and not draft_protocol_v3:
            raise ValueError("research_v3_publish_requires_draft_protocol")
        from .discovery_v3 import DiscoveryDraftCoordinator

        legacy = DiscoveryCoordinator(control_plane, tool_adapter, team_model)
        v3 = DiscoveryDraftCoordinator(control_plane, tool_adapter, team_model)
        self._runtimes = {
            "research.discovery.legacy": ResearchTeamRuntime(control_plane, legacy, checkpointer, stage_hook=stage_hook),
            "research.discovery.v3": ResearchTeamRuntime(control_plane, v3, checkpointer, stage_hook=stage_hook,
                draft_only=draft_protocol_v3 and not publish_protocol_v3),
        }
        if draft_protocol_v3:
            control_plane.new_job_protocol = "research.discovery.v3"
        self.team_runtime = self._runtimes[control_plane.new_job_protocol]
        self.team = self.team_runtime.coordinator
        self.dispatcher = DurableDispatcher(control_plane, executor=self._execute,
                                            recovery_executor=self._resume)

    @classmethod
    def from_enterprise_catalog(cls, *, search_tool, read_tool, access_policy, **kwargs):
        if search_tool is None or read_tool is None or access_policy is None:
            raise ValueError("research_shared_tools_required")
        if os.getenv("RESEARCH_DISCOVERY_V3_ENABLED", "").lower() in {"true", "1"}:
            kwargs.setdefault("draft_protocol_v3", True)
            kwargs.setdefault("publish_protocol_v3", True)
        return cls.from_local_catalog(documents_dir=search_tool.documents_dir,
            search_tool=search_tool, read_tool=read_tool, access_policy=access_policy, **kwargs)

    @classmethod
    def from_local_catalog(cls, *, database_path, documents_dir, checkpoint_path=None,
                           id_factory=None, planner=None, team_model=None, stage_hook=None,
                           report_api_base=None, report_api_key=None, report_model=None,
                           search_tool=None, read_tool=None, access_policy: ResearchAccessPolicy | None = None,
                           draft_protocol_v3=False, publish_protocol_v3=False):
        """Local adapter is for isolated tests; production supplies shared tools."""
        api_base = settings.LLM_API_BASE if report_api_base is None else report_api_base
        api_key = settings.LLM_API_KEY if report_api_key is None else report_api_key
        model = settings.LLM_MODEL if report_model is None else report_model
        shared_url = shared_database_url()
        repository = SQLiteResearchRepository(shared_url or database_path)
        if shared_url:
            import psycopg
            from psycopg.rows import dict_row
            from .shared_checkpointer import FencedPostgresSaver
            connection = psycopg.connect(shared_url, autocommit=True, prepare_threshold=0, row_factory=dict_row)
            checkpointer = FencedPostgresSaver(connection)
            if os.getenv('AI_QA_SCHEMA_MIGRATION')=='true':
                checkpointer.setup()
        else:
            checkpoint_path = Path(checkpoint_path or Path(database_path).with_suffix('.graph.db'))
            checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(str(checkpoint_path), check_same_thread=False)
            checkpointer = SqliteSaver(connection)
        control = ResearchControlPlane(repository, source_resolver=LocalDocumentResolver(documents_dir),
            planner=planner or ModelResearchPlanner(api_base=api_base, api_key=api_key, model=model),
            id_factory=id_factory, access_policy=access_policy)
        adapter = (EnterpriseResearchToolAdapter(search_tool, read_tool, access_policy)
                   if search_tool is not None and access_policy is not None else
                   LocalResearchToolAdapter(LocalJsonSearchBackend(documents_dir), documents_dir))
        return cls(control, adapter, checkpointer, team_model=team_model or
            ResearchRoleModel(api_base=api_base, api_key=api_key, model=model), stage_hook=stage_hook,
            checkpoint_connection=connection, owns_repository=True, draft_protocol_v3=draft_protocol_v3,
            publish_protocol_v3=publish_protocol_v3)

    def _execute(self, context):
        return self._runtimes[context.job.protocol_version].run(context.job.research_id)

    def _resume(self, research_id):
        job = self.control_plane.get_job(research_id)
        return self._runtimes[job.protocol_version].resume(research_id)

    def scan_once(self):
        return self.dispatcher.scan_once()

    def close(self):
        self.tool_adapter.close()
        if self.checkpoint_connection is not None:
            self.checkpoint_connection.close()
        if self.owns_repository:
            self.control_plane.repository.close()
