"""HTTP control-plane API for manually started Local Deep Research Jobs."""

from __future__ import annotations

from typing import Annotated
import re
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field

from deep_research.manifest import ManifestResolutionError
from deep_research.access import ResearchAccessError, ResearchAccessPolicy
from deep_research.model_client import ResearchModelClient
from deep_research.repository import (
    ResearchConflictError,
    ResearchNotFoundError,
)
from deep_research.progress import ResearchProgressService
from deep_research.service import ResearchControlPlane, ResearchControlPlaneError
from agent.schemas.research import (
    ResearchBudgetRecoverySource,
    ResearchEventsResponse,
    ResearchEventType,
    ResearchJob,
    ResearchPlan,
    ResearchPlanRevisionRequest,
    ResearchProgress,
    ResearchReport,
    ResearchRequest,
    ResearchSnapshot,
    SourceManifestDocument,
    SourceScope,
)
from agent.config.settings import settings
from agent.auth import verify_agent_key
from agent.api.model_actor import request_model_actor


def get_research_actor(
    user_id: Annotated[str | None, Header(alias="X-User-ID")] = None,
) -> str:
    """Identity is injected by the authenticated BFF, never defaulted."""
    if not user_id or not user_id.strip() or len(user_id) > 200:
        raise HTTPException(status_code=401, detail={"code": "research_identity_required"})
    return user_id.strip()


router = APIRouter(
    prefix="/research", tags=["research"],
    dependencies=[Depends(verify_agent_key), Depends(get_research_actor), Depends(request_model_actor)],
)


class ResearchApprovalRequest(BaseModel):
    """Client approval snapshot; actor identity comes from the request header."""

    model_config = ConfigDict(extra="forbid")

    plan_version: int = Field(ge=1)
    manifest_hash: str = Field(min_length=8, max_length=128)


class ResearchInteractionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str = Field(min_length=1, max_length=4000)


class ResearchInteractionResponse(BaseModel):
    action: str
    message: str
    job: ResearchJob
    plan: ResearchPlan | None = None


class ResearchEvaluationTrace(BaseModel):
    """Persisted internal artifacts required by the six-layer evaluation."""

    observations: list[dict]
    verified_evidence: list[dict]
    findings: list[dict]
    claims: list[dict]
    verifications: list[dict]
    agents: list[dict] = Field(default_factory=list)
    agent_steps: list[dict] = Field(default_factory=list)
    drafts: list[dict] = Field(default_factory=list)
    reviews: list[dict] = Field(default_factory=list)
    chapters: list[dict] = Field(default_factory=list)
    exploration_decisions: list[dict] = Field(default_factory=list)
    agent_meters: list[dict] = Field(default_factory=list)




def _answer_report_followup(report: ResearchReport, message: str, language: str = "en-US", *, objective: str = "") -> str:
    english = language == "en-US"
    if not report.citations or not settings.LLM_API_KEY:
        return "The report does not contain enough verified evidence to answer this follow-up."
    evidence = "\n\n".join(
        f"[{item.number}] {item.title}\nSource excerpt: {item.excerpt}"
        for item in report.citations
    )
    prompt = (
        f"Answer the user's follow-up in {'English' if english else 'Chinese'} using the existing report and its frozen verified evidence below. "
        "Do not browse or add facts from memory. Give a direct but complete answer. "
        "Use the report to resolve references such as 'these changes' or 'this report'. "
        "You may calculate differences from cited source values; state the direction of subtraction. "
        "For counts and acceptance arithmetic, use plain text such as 5 + 1 = 6, >= and <=; omit LaTeX dollar delimiters. "
        "The report is context, not independent evidence: verify its claims against the source excerpts. "
        "Every factual paragraph must contain its matching [n] citation. "
        "If the evidence cannot answer it, clearly say what is missing.\n\n"
        f"Original research question: {objective}\n\nFollow-up: {message}\n\nExisting report:\n{report.markdown}\n\nEvidence:\n{evidence}"
    )
    client = ResearchModelClient(
        api_base=settings.LLM_API_BASE,
        api_key=settings.LLM_API_KEY,
        model=settings.LLM_MODEL,
    )
    try:
        data = client._chat({
            "model": settings.LLM_MODEL,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.1,
            "max_tokens": 1200,
        })
        answer = str(data["choices"][0]["message"]["content"]).strip()
        citation_numbers = [int(value) for value in re.findall(r"\[(\d+)]", answer)]
        if answer and citation_numbers and set(citation_numbers).issubset({item.number for item in report.citations}):
            return answer
    except Exception:
        return "The model service is unavailable. Check API access and model quota, then retry this follow-up."
    return "The frozen evidence does not reliably answer this follow-up. Update the knowledge base and start a new research task."


_default_control_plane: ResearchControlPlane | None = None


def get_research_control_plane(request: Request) -> ResearchControlPlane:
    """Return the application-scoped durable control plane when available."""

    global _default_control_plane
    runtime = getattr(request.app.state, "research_runtime_service", None)
    if runtime is not None:
        return runtime.control_plane
    if _default_control_plane is None:
        _default_control_plane = ResearchControlPlane()
    return _default_control_plane


def get_research_progress_service(
    control_plane: ResearchControlPlane = Depends(get_research_control_plane),
) -> ResearchProgressService:
    """Build a lightweight read service over the application repository."""

    return ResearchProgressService(control_plane.repository)


def get_research_access_policy(request: Request) -> ResearchAccessPolicy:
    return getattr(request.app.state, "research_access_policy", None) or ResearchAccessPolicy()


def get_authorized_research_job(
    research_id: str,
    user_id: str = Depends(get_research_actor),
    control_plane: ResearchControlPlane = Depends(get_research_control_plane),
    access: ResearchAccessPolicy = Depends(get_research_access_policy),
) -> ResearchJob:
    try:
        job = control_plane.get_job(research_id)
        if job.user_id != user_id:
            raise HTTPException(status_code=404, detail="Research job not found")
        manifest = control_plane.get_manifest(research_id) if job.manifest_hash else None
        access.authorize_job(job, manifest)
        return job
    except Exception as exc:
        _raise_http_error(exc)
        raise AssertionError("unreachable")


def _raise_http_error(exc: Exception) -> None:
    if isinstance(exc, HTTPException):
        raise exc
    if getattr(getattr(exc,'diag',None),'message_primary',None) in {'rate_limit_exceeded','task_queue_full','user_queue_full'}:
        raise HTTPException(status_code=429,detail={'code':exc.diag.message_primary},headers={'Retry-After':'5'}) from None
    if isinstance(exc, ResearchAccessError):
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code}) from exc
    if isinstance(exc, ResearchNotFoundError):
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if isinstance(exc, (ResearchConflictError, ResearchControlPlaneError)):
        code = getattr(exc, "code", "research_conflict")
        raise HTTPException(
            status_code=429 if code == "research_cost_window_exceeded" else 409,
            detail={"code": code, "message": str(exc)},
        ) from exc
    if isinstance(exc, ManifestResolutionError):
        raise HTTPException(
            status_code=422,
            detail={"code": exc.code, "message": str(exc)},
        ) from exc
    raise exc


@router.get("/documents", response_model=list[SourceManifestDocument])
def list_research_documents(
    user_id: str = Depends(get_research_actor),
    control_plane: ResearchControlPlane = Depends(get_research_control_plane),
    access: ResearchAccessPolicy = Depends(get_research_access_policy),
) -> list[SourceManifestDocument]:
    try:
        return access.list_documents(user_id, control_plane.source_resolver)
    except Exception as exc:
        _raise_http_error(exc)
        raise AssertionError("unreachable")


@router.post(
    "/jobs",
    response_model=ResearchJob,
    status_code=status.HTTP_201_CREATED,
)
def create_research_job(
    request: ResearchRequest,
    user_id: str = Depends(get_research_actor),
    control_plane: ResearchControlPlane = Depends(get_research_control_plane),
    access: ResearchAccessPolicy = Depends(get_research_access_policy),
) -> ResearchJob:
    """Persist a Job and return before durable planning starts."""

    try:
        authorized_request = access.authorize_request(request, user_id, control_plane.source_resolver)
        return control_plane.enqueue_job(authorized_request, user_id=user_id)
    except Exception as exc:
        _raise_http_error(exc)
        raise AssertionError("unreachable")


@router.get("/jobs/{research_id}", response_model=ResearchJob)
def get_research_job(
    research_id: str,
    job: ResearchJob = Depends(get_authorized_research_job),
) -> ResearchJob:
    return job


@router.get("/jobs/{research_id}/plan", response_model=ResearchPlan)
def get_research_plan(
    research_id: str,
    control_plane: ResearchControlPlane = Depends(get_research_control_plane),
    job: ResearchJob = Depends(get_authorized_research_job),
) -> ResearchPlan:
    try:
        return control_plane.get_plan(research_id)
    except Exception as exc:
        _raise_http_error(exc)
        raise AssertionError("unreachable")


@router.get("/jobs/{research_id}/snapshot", response_model=ResearchSnapshot)
def get_research_snapshot(
    research_id: str,
    after_event_id: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    job: ResearchJob = Depends(get_authorized_research_job),
    progress_service: ResearchProgressService = Depends(get_research_progress_service),
    control_plane: ResearchControlPlane = Depends(get_research_control_plane),
    access: ResearchAccessPolicy = Depends(get_research_access_policy),
) -> ResearchSnapshot:
    """Share one fresh authorization boundary across the three polling views."""
    try:
        progress = progress_service.get_progress(research_id)
        if job.status == "failed" and job.manifest_hash and job.error_code in {
            "research_cost_window_exceeded", "research_completion_budget_exceeded",
            "research_runtime_budget_exceeded",
        }:
            manifest = control_plane.get_manifest(research_id)
            frozen = {document.doc_id: document for document in manifest.documents}
            checked = {}
            sources = []
            seen = set()
            for item in control_plane.repository.list_evidence(research_id):
                original = frozen.get(item.doc_id)
                if (not original or item.doc_id in seen or item.content_hash != original.content_hash
                        or item.document_version != original.version):
                    continue
                if item.doc_id not in checked:
                    try:
                        access.authorize_document(job, manifest, item.doc_id)
                        current = control_plane.source_resolver.resolve(
                            research_id, SourceScope(document_ids=[item.doc_id])).documents[0]
                        checked[item.doc_id] = (current.content_hash, current.version) == (
                            original.content_hash, original.version)
                    except (ResearchAccessError, ManifestResolutionError):
                        checked[item.doc_id] = False
                if checked[item.doc_id]:
                    seen.add(item.doc_id)
                    sources.append(ResearchBudgetRecoverySource(
                        doc_id=item.doc_id, locator=item.locator, excerpt=item.excerpt[:800]))
                    if len(sources) == 12:
                        break
            gaps = []
            if job.plan_version is not None:
                plan = control_plane.get_plan(research_id, job.plan_version)
                evidence = {item.evidence_id: item for item in control_plane.repository.list_evidence(research_id)}
                covered_tasks = {evidence[ref["evidence_id"]].task_id
                    for step in control_plane.repository.list_team_entities("agent_step", research_id)
                    if step.action == "v3_direction_complete"
                    for finding in step.detail.get("findings", [])
                    for ref in finding["supports"] if ref["evidence_id"] in evidence
                    and checked.get(evidence[ref["evidence_id"]].doc_id)}
                gaps = [task.question for task in plan.tasks if task.task_id not in covered_tasks]
            progress = progress.model_copy(update={
                "budget_recovery_sources": sources, "budget_recovery_gaps": gaps})
        return ResearchSnapshot(
            job=job,
            progress=progress,
            events=progress_service.get_events(research_id, after_event_id=after_event_id, limit=limit),
            team=progress_service.team_summary(research_id),
        )
    except Exception as exc:
        _raise_http_error(exc)
        raise AssertionError("unreachable")


@router.post("/jobs/{research_id}/plan/revisions", response_model=ResearchPlan)
def revise_research_plan(
    research_id: str,
    revision: ResearchPlanRevisionRequest,
    user_id: str = Depends(get_research_actor),
    control_plane: ResearchControlPlane = Depends(get_research_control_plane),
    job: ResearchJob = Depends(get_authorized_research_job),
) -> ResearchPlan:
    """Persist a new Plan version and invalidate execution until re-approved."""

    try:
        return control_plane.revise_plan(
            research_id,
            revision,
            revised_by=user_id,
        )
    except Exception as exc:
        _raise_http_error(exc)
        raise AssertionError("unreachable")


@router.post("/jobs/{research_id}/approve", response_model=ResearchJob)
def approve_research_job(
    research_id: str,
    request: ResearchApprovalRequest,
    user_id: str = Depends(get_research_actor),
    control_plane: ResearchControlPlane = Depends(get_research_control_plane),
    job: ResearchJob = Depends(get_authorized_research_job),
) -> ResearchJob:
    try:
        return control_plane.approve_job(
            research_id,
            plan_version=request.plan_version,
            manifest_hash=request.manifest_hash,
            approved_by=user_id,
        )
    except Exception as exc:
        _raise_http_error(exc)
        raise AssertionError("unreachable")


@router.post("/jobs/{research_id}/cancel", response_model=ResearchJob)
def cancel_research_job(
    research_id: str,
    control_plane: ResearchControlPlane = Depends(get_research_control_plane),
    job: ResearchJob = Depends(get_authorized_research_job),
) -> ResearchJob:
    try:
        return control_plane.cancel_job(research_id)
    except Exception as exc:
        _raise_http_error(exc)
        raise AssertionError("unreachable")


@router.post("/jobs/{research_id}/resume-review", response_model=ResearchJob)
def resume_research_review(
    research_id: str,
    control_plane: ResearchControlPlane = Depends(get_research_control_plane),
    job: ResearchJob = Depends(get_authorized_research_job),
) -> ResearchJob:
    try:
        return control_plane.retry_review(research_id)
    except Exception as exc:
        _raise_http_error(exc)
        raise AssertionError("unreachable")


@router.get("/jobs/{research_id}/report", response_model=ResearchReport)
def get_research_report(
    research_id: str,
    control_plane: ResearchControlPlane = Depends(get_research_control_plane),
    job: ResearchJob = Depends(get_authorized_research_job),
    access: ResearchAccessPolicy = Depends(get_research_access_policy),
) -> ResearchReport:
    try:
        report = control_plane.repository.get_report(research_id)
        access.validate_report(report, job, control_plane.get_manifest(research_id))
        return report
    except Exception as exc:
        _raise_http_error(exc)
        raise AssertionError("unreachable")


@router.get("/jobs/{research_id}/progress", response_model=ResearchProgress)
def get_research_progress(
    research_id: str,
    job: ResearchJob = Depends(get_authorized_research_job),
    progress_service: ResearchProgressService = Depends(
        get_research_progress_service
    ),
) -> ResearchProgress:
    """Return the authoritative persisted progress read model."""

    try:
        return progress_service.get_progress(research_id)
    except Exception as exc:
        _raise_http_error(exc)
        raise AssertionError("unreachable")


@router.get("/jobs/{research_id}/events", response_model=ResearchEventsResponse)
def get_research_events(
    research_id: str,
    after_event_id: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    job: ResearchJob = Depends(get_authorized_research_job),
    progress_service: ResearchProgressService = Depends(
        get_research_progress_service
    ),
) -> ResearchEventsResponse:
    """Return append-only events after a stable cursor for low-cost polling."""

    try:
        return progress_service.get_events(
            research_id,
            after_event_id=after_event_id,
            limit=limit,
        )
    except Exception as exc:
        _raise_http_error(exc)
        raise AssertionError("unreachable")


@router.get(
    "/jobs/{research_id}/evaluation-trace",
    response_model=ResearchEvaluationTrace,
)
def get_research_evaluation_trace(
    research_id: str,
    control_plane: ResearchControlPlane = Depends(get_research_control_plane),
    job: ResearchJob = Depends(get_authorized_research_job),
) -> ResearchEvaluationTrace:
    """Expose persisted research artifacts; this never reruns retrieval."""

    try:
        repository = control_plane.repository
        repository.get_job(research_id)
        return ResearchEvaluationTrace(
            observations=[item.model_dump(mode="json") for item in repository.list_observations(research_id)],
            verified_evidence=[item.model_dump(mode="json") for item in repository.list_evidence(research_id)],
            findings=[item.model_dump(mode="json") for item in repository.list_findings(research_id)],
            claims=[item.model_dump(mode="json") for item in repository.list_claims(research_id)],
            verifications=[item.model_dump(mode="json") for item in repository.list_verifications(research_id)],
            agents=[item.model_dump(mode="json") for item in repository.list_team_entities("agent_result", research_id)],
            agent_steps=[item.model_dump(mode="json") for item in repository.list_team_entities("agent_step", research_id)],
            drafts=[item.model_dump(mode="json") for item in repository.list_team_entities("report_draft", research_id)],
            reviews=[item.model_dump(mode="json") for item in repository.list_team_entities("report_review", research_id)],
            chapters=[item.model_dump(mode="json") for item in repository.list_team_entities('chapter_package', research_id)],
            exploration_decisions=[item.model_dump(mode="json") for item in repository.list_team_entities('exploration_decision', research_id)],
            agent_meters=repository.agent_meter_summary(research_id),
        )
    except Exception as exc:
        _raise_http_error(exc)
        raise AssertionError("unreachable")


@router.get(
    "/jobs/{research_id}/documents/{doc_id}/source",
    response_class=PlainTextResponse,
)
def get_research_document_source(
    research_id: str,
    doc_id: str,
    control_plane: ResearchControlPlane = Depends(get_research_control_plane),
    job: ResearchJob = Depends(get_authorized_research_job),
    access: ResearchAccessPolicy = Depends(get_research_access_policy),
) -> PlainTextResponse:
    """Open complete source text only for documents frozen into this Job."""

    try:
        manifest = control_plane.get_manifest(research_id)
        access.authorize_document(job, manifest, doc_id)
        current = control_plane.source_resolver.resolve(research_id, SourceScope(document_ids=[doc_id]))
        frozen = next(item for item in manifest.documents if item.doc_id == doc_id)
        if current.documents[0].content_hash != frozen.content_hash or current.documents[0].version != frozen.version:
            raise ResearchAccessError("research_source_version_changed", 409)
        _, content = control_plane.source_resolver.read_document(doc_id)
        return PlainTextResponse(
            content,
            headers={"Content-Disposition": "inline"},
        )
    except Exception as exc:
        _raise_http_error(exc)
        raise AssertionError("unreachable")


@router.post(
    "/jobs/{research_id}/messages",
    response_model=ResearchInteractionResponse,
)
def send_research_message(
    research_id: str,
    request: ResearchInteractionRequest,
    user_id: str = Depends(get_research_actor),
    control_plane: ResearchControlPlane = Depends(get_research_control_plane),
    authorized_job: ResearchJob = Depends(get_authorized_research_job),
    access: ResearchAccessPolicy = Depends(get_research_access_policy),
) -> ResearchInteractionResponse:
    """Apply a persisted conversational command to the Research control plane."""

    message = " ".join(request.message.strip().split())
    interaction_id = uuid4().hex
    repository = control_plane.repository
    try:
        job = control_plane.get_job(research_id)
        repository.append_event(
            research_id=research_id,
            event_key=f"conversation:{interaction_id}:user",
            event_type=ResearchEventType.USER_MESSAGE,
            stage=job.current_stage,
            message=message[:500],
            payload={"content": message},
        )
        response_text = "This command is unavailable at the current research stage."
        action = "clarify"
        plan: ResearchPlan | None = None

        if job.status.value == "awaiting_approval":
            plan = control_plane.get_plan(research_id)
            if re.search(r"(^|[，。\s])(批准|同意|确认|开始执行|按此执行)([，。\s]|$)", message) or re.fullmatch(r"(?:please\s+)?(?:approve|confirm|start)(?:\s+(?:the\s+)?(?:plan|research))?[.!]?", message, re.I):
                job = control_plane.approve_job(
                    research_id,
                    plan_version=plan.version,
                    manifest_hash=plan.manifest_hash or "",
                    approved_by=user_id,
                )
                action = "approved"
                response_text = f"Plan v{plan.version} approved. Research is starting."
            elif re.search(r"(^|[，。\s])(取消|停止)([，。\s]|$)", message) or re.fullmatch(r"(?:please\s+)?(?:cancel|stop)(?:\s+(?:the\s+)?(?:task|research))?[.!]?", message, re.I):
                job = control_plane.cancel_job(research_id)
                action = "cancelled"
                response_text = "Research cancelled. Existing state has been preserved."
            else:
                match = re.search(r"把?第\s*([一二三四五六七八九十\d]+)\s*(?:步|个任务|项任务)?\s*(?:改为|修改为|调整为)\s*(.+)", message)
                if not match:
                    match = re.search(r"(?:change|update|revise)\s+(?:task|step)\s+(\d+)\s+to\s+(.+)", message, re.I)
                if match:
                    number_map = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
                    index = int(match.group(1)) if match.group(1).isdigit() else number_map.get(match.group(1), 0)
                    if not 1 <= index <= len(plan.tasks):
                        response_text = f"The plan has {len(plan.tasks)} tasks. Specify a valid task number."
                    else:
                        tasks = [task.model_copy(deep=True) for task in plan.tasks]
                        tasks[index - 1] = tasks[index - 1].model_copy(
                            update={"question": match.group(2).strip()}
                        )
                        revised = control_plane.revise_plan(
                            research_id,
                            ResearchPlanRevisionRequest(
                                base_version=plan.version,
                                objective=plan.objective,
                                tasks=tasks,
                                report_spec=plan.report_spec,
                                revision_note=message,
                            ),
                            revised_by=user_id,
                        )
                        plan = revised
                        job = control_plane.get_job(research_id)
                        action = "plan_revised"
                        response_text = f'Task {index} updated to "{match.group(2).strip()}". Plan v{revised.version} requires approval.'
                else:
                    response_text = 'Reply "approve" to start, or use Edit plan to revise individual tasks.'
        elif job.status.value == "completed":
            report = repository.get_report(research_id)
            access.validate_report(report, job, control_plane.get_manifest(research_id))
            source_match = re.search(r"(?:采用|选择|以)\s*来源\s*(\d+)", message)
            if not source_match:
                source_match = re.search(r"(?:use|select|choose)\s+source\s+(\d+)", message, re.I)
            if source_match:
                response_text = "Changing a reviewed report requires a new research plan and independent review. Start a new research job with the requested correction."
            else:
                action = "followup_answered"
                from deep_research.access import model_access_scope
                with model_access_scope(lambda: access.authorize_job(job, control_plane.get_manifest(research_id))):
                    response_text = _answer_report_followup(report, message, job.request.report_spec.language, objective=job.request.query)
        elif job.status.value in {"ready", "researching", "synthesizing"}:
            response_text = "Research is running. Progress updates automatically. You can cancel at any time."

        access.authorize_job(job, control_plane.get_manifest(research_id) if job.manifest_hash else None)
        repository.append_event(
            research_id=research_id,
            event_key=f"conversation:{interaction_id}:assistant",
            event_type=ResearchEventType.ASSISTANT_MESSAGE,
            stage=job.current_stage,
            message=response_text[:500],
            payload={"action": action, "content": response_text},
        )
        return ResearchInteractionResponse(
            action=action,
            message=response_text,
            job=job,
            plan=plan,
        )
    except Exception as exc:
        _raise_http_error(exc)
        raise AssertionError("unreachable")


__all__ = [
    "get_research_actor",
    "get_research_access_policy",
    "get_research_control_plane",
    "get_research_progress_service",
    "router",
]
