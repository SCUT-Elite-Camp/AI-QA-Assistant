"""Contextual retrieval and deterministic file tools, then one generation."""

import json
import logging
import re
from data_persistence.retrieval_audit import observe_turn, context as audit_context, binding as audit_binding
from dataclasses import dataclass
from time import perf_counter
from typing import Any

from agent.config.settings import settings
from agent.chat.followup import resolve_followup
from agent.chat.sources import selected_sources
from agent.evidence.citation import CitationChecker, normalize_citation_markers
from agent.evidence.answer_grounding import GROUNDING_INSTRUCTION, parse_grounded_answer, validate_grounded_answer
from agent.llm.base import BaseLLM
from agent.memory.coordinator import MemoryCoordinator, MemoryView
from agent.runtime.state import AgentRunResult, StopReason, ToolCallRecord
from agent.schemas.chat import ChatRequest, ChatResponse, Citation
from agent.schemas.common import StatusCode
from agent.schemas.query_plan import QueryPlan, SourceIntent, SourceKind
from agent.service.access_guard import CURRENT_ACCESS_GUARD, check_model_access
from agent.service.permission_service import PermissionResolutionError
from agent.streaming.live import CURRENT_STREAM_SINK, emit_model_event
from agent.tools.executor import ToolExecutor
from data_persistence.static_resources import resource
from agent.prompt.language import localized_text, response_language_directive, system_language_instruction
from agent.prompt.templates import FAST_SYSTEM_ROLE,FAST_REFERENCE_RULES,FAST_GENERAL_RULES,DIRECT_ANSWER_INSTRUCTION

_FAST_MESSAGES: dict[str, tuple[str, str]] = {
    "conflicting_query_constraints": (
        "查询计划与当前请求不一致。",
        "The query plan conflicts with the current request.",
    ),
    "source_tool_failed": (
        "所需的数据源工具执行失败，请稍后重试。",
        "A required source tool failed.",
    ),
    "missing_evidence": (
        "未从所需数据源检索到可用证据：{sources}",
        "No usable evidence from required sources: {sources}",
    ),
    "image_unsupported": (
        "当前配置的 Fast 模型不支持图像输入。",
        "The configured Fast model does not support image inputs.",
    ),
    "selected_file_budget": (
        "所选文件证据超出上下文长度预算。",
        "Selected file evidence exceeds the context budget.",
    ),
    "image_provenance_budget": (
        "原始图像溯源信息超出上下文长度预算。",
        "Original image provenance exceeds the context budget.",
    ),
    "required_source_budget": (
        "所需数据源证据超出上下文长度预算。",
        "Required source evidence exceeds the context budget.",
    ),
    "llm_error": (
        "模型服务请求失败，请稍后重试。",
        "The Fast model request failed.",
    ),
    "claim_binding_failed": (
        "生成的回答未通过证据声明绑定校验。",
        "The answer did not pass claim binding validation.",
    ),
    "model_abstained": (
        "当前可用片段不足以支持回答该问题。",
        "The available excerpts do not support an answer.",
    ),
    "invalid_citations": (
        "生成的回答未通过引用校验。",
        "The answer did not pass citation validation.",
    ),
}


def _fast_msg(query: str, key: str, **fmt: str) -> str:
    zh_tpl, en_tpl = _FAST_MESSAGES[key]
    text = localized_text(query, zh=zh_tpl, en=en_tpl)
    return text.format(**fmt) if fmt else text


_LOGGER = logging.getLogger("agent-layer.fast")


@dataclass
class FastTurn:
    response: ChatResponse
    plan: QueryPlan
    result: AgentRunResult
    memory: MemoryView


class FastPipeline:
    """No planner, extra search, model tool selection or generation repair."""

    def __init__(self, *, llm: BaseLLM, executor: ToolExecutor,
                 memory: MemoryCoordinator, citations: CitationChecker) -> None:
        self.llm, self.executor, self.memory, self.citations = llm, executor, memory, citations

    @observe_turn
    def run(self, request: ChatRequest, *, trace_id: str,
            query_plan: QueryPlan | None = None) -> FastTurn:
        sources = selected_sources(request, query_plan)
        explicit = getattr(request, "retrieval_sources", None)
        required = set(sources) if explicit is not None or (query_plan is not None and query_plan.source_intent.sources) else set()
        attachment_context = getattr(request, "attachment_context", None)
        if attachment_context is not None and attachment_context.selected_attachment_ids:
            required.add(SourceKind.CONVERSATION_ATTACHMENT)
        plan = QueryPlan(original_query=request.query, standalone_query=request.query,
                         filters=dict(request.filters or {}), source_intent=SourceIntent(sources=sources))
        memory = self.memory.prepare(request)
        result = AgentRunResult(stop_reason=StopReason.FINAL_ANSWER)

        def finish(status, *, answer="", message="", citations=None, code=""):
            result.answer, result.message, result.error_code = answer, message, code
            if status != StatusCode.SUCCESS:
                result.stop_reason = {
                    StatusCode.NO_RELEVANT_CONTEXT: StopReason.NO_RELEVANT_CONTEXT,
                    StatusCode.TOOL_ERROR: StopReason.TOOL_ERROR,
                    StatusCode.RETRIEVAL_ERROR: StopReason.TOOL_ERROR,
                    StatusCode.LLM_ERROR: StopReason.LLM_ERROR,
                    StatusCode.UNSUPPORTED: StopReason.UNSUPPORTED,
                    StatusCode.QUALITY_VALIDATION_FAILED: StopReason.QUALITY_VALIDATION_FAILED,
                }.get(status, StopReason.POLICY_LIMIT)
            return FastTurn(ChatResponse(
                trace_id=trace_id, status=status, answer=answer, message=message,
                citations=citations or [],
                chat_title=" ".join(request.query.split())[:80] if (
                    request.is_first_message if request.is_first_message is not None else not memory.has_prior_messages
                ) else None,
            ), plan, result, memory)

        if query_plan is not None:
            if query_plan.original_query != request.query or any(
                key in query_plan.filters and query_plan.filters[key] != value
                for key, value in (request.filters or {}).items()
            ):
                return finish(
                    StatusCode.INVALID_QUERY,
                    message=_fast_msg(request.query, "conflicting_query_constraints"),
                    code="conflicting_query_constraints",
                )
            plan.filters = {**query_plan.filters, **plan.filters}

        enterprise_filters = dict(plan.filters)
        if sources:
            started = perf_counter()
            plan.standalone_query, document_title = resolve_followup(request.query, memory)
            guard = CURRENT_ACCESS_GUARD.get()
            if document_title and SourceKind.ENTERPRISE_KB in sources and guard is not None:
                doc_id = guard.resolve_followup_document(document_title, enterprise_filters)
                if doc_id is not None:
                    enterprise_filters.pop("doc_id", None)
                    enterprise_filters["doc_ids"] = [doc_id]
            outcome = "resolved" if plan.standalone_query != request.query else (
                "original" if memory.has_prior_messages else "no_history"
            )
            _LOGGER.debug("fast_followup outcome=%s duration_ms=%.2f",
                          outcome, (perf_counter() - started) * 1000)
        retrieval_query = plan.standalone_query

        evidence, images = [], []
        from retrieval.reranker import enabled as rerank_enabled, candidate_count
        mixed_search = SourceKind.ENTERPRISE_KB in sources and SourceKind.PERSONAL_LIBRARY in sources
        retrieval_k = candidate_count(request.top_k) if mixed_search and rerank_enabled() else request.top_k
        operations = {
            SourceKind.ENTERPRISE_KB: ("search_documents", {
                "query": retrieval_query, "top_k": retrieval_k,
                "mode": request.retrieval_mode, "filters": enterprise_filters,
            }),
            SourceKind.PERSONAL_LIBRARY: ("search_library", {
                "query": retrieval_query, "top_k": retrieval_k, "mode": request.retrieval_mode,
            }),
            SourceKind.CONVERSATION_ATTACHMENT: ("read_attachment_context", {
                "query": retrieval_query, "top_k": request.top_k,
            }),
        }
        missing = []
        for source in sources:
            name, arguments = operations[source]
            call_id = f"fast-{trace_id}-{name}"
            tool_result = self.executor.execute(tool_call_id=call_id, tool_name=name,
                arguments=arguments, trace_id=trace_id, retrieval_attempt=1, direct_retrieval=True)
            result.tool_calls.append(ToolCallRecord(iteration=0, tool_call_id=call_id,
                tool_name=name, arguments=arguments, success=tool_result.success,
                error_code=tool_result.error_code))
            result.retrieval_attempts = 1
            if not tool_result.success:
                status = StatusCode.RETRIEVAL_ERROR if source == SourceKind.ENTERPRISE_KB and tool_result.error_code == "retrieval_error" else StatusCode.TOOL_ERROR
                return finish(status, message=_fast_msg(request.query, "source_tool_failed"), code=tool_result.error_code)
            eligible = [item for item in tool_result.evidence if item.score >= settings.MIN_RETRIEVAL_SCORE]
            if not eligible and source in required:
                missing.append(source.value)
            evidence.extend(eligible)
            images.extend((tool_result.data or {}).get("images", []))
        if missing or (sources and not evidence):
            sources_text = ", ".join(missing or [source.value for source in sources])
            return finish(
                StatusCode.NO_RELEVANT_CONTEXT,
                message=_fast_msg(request.query, "missing_evidence", sources=sources_text),
                code="requested_source_evidence_missing",
            )
        if images and not settings.FAST_MODEL_SUPPORTS_IMAGES:
            return finish(
                StatusCode.UNSUPPORTED,
                message=_fast_msg(request.query, "image_unsupported"),
                code="fast_image_model_unsupported",
            )

        if mixed_search and rerank_enabled():
            from retrieval.evidence_ranking import rank_evidence
            check_model_access()
            retrieved = [item for item in evidence if item.source_type in {'knowledge', 'personal'}]
            files = [item for item in evidence if item.source_type not in {'knowledge', 'personal'}]
            evidence = rank_evidence(retrieval_query, retrieved, request.top_k) + files
        evidence = self._bound_evidence(evidence)
        selected_files = set(attachment_context.selected_attachment_ids) if attachment_context else set()
        retained_files = {item.attachment_id or item.doc_id for item in evidence if item.source_type == "attachment"}
        if selected_files - retained_files:
            return finish(
                StatusCode.NO_RELEVANT_CONTEXT,
                message=_fast_msg(request.query, "selected_file_budget"),
                code="fast_context_budget_exceeded",
            )
        image_refs = {item.doc_id for item in evidence if item.content_kind == "file"}
        if any(image.get("attachment_id") not in image_refs for image in images):
            return finish(
                StatusCode.NO_RELEVANT_CONTEXT,
                message=_fast_msg(request.query, "image_provenance_budget"),
                code="fast_context_budget_exceeded",
            )
        result.evidence = [item.model_dump() for item in evidence]
        present = {item.source_type for item in evidence}
        expected = {SourceKind.ENTERPRISE_KB: "knowledge", SourceKind.PERSONAL_LIBRARY: "personal",
                    SourceKind.CONVERSATION_ATTACHMENT: "attachment"}
        if any(expected[source] not in present for source in required) or (sources and not evidence):
            return finish(
                StatusCode.NO_RELEVANT_CONTEXT,
                message=_fast_msg(request.query, "required_source_budget"),
                code="fast_context_budget_exceeded",
            )
        citations = self._citations(evidence)
        audit_context(evidence)
        messages = self._messages(request, memory, evidence, images)
        result.messages = messages
        claim_protocol = settings.ANSWER_CLAIM_PROTOCOL_ENABLED
        output_options = {"response_format": {"type": "json_object"}} if evidence and claim_protocol else {}
        try:
            check_model_access()
            if CURRENT_STREAM_SINK.get() is None:
                response = self.llm.chat(messages, tools=None, **output_options)
                if not isinstance(response, dict) or response.get("tool_calls"):
                    raise ValueError("fast_model_returned_tool_calls_or_invalid_response")
                answer = response.get("content")
            else:
                emit_model_event("answer-start", {})
                chunks = []
                for delta in self.llm.stream_chat(messages, tools=None, **output_options):
                    if delta.get("tool_calls"):
                        raise ValueError("fast_model_returned_tool_calls")
                    content = delta.get("content")
                    if content:
                        chunks.append(content)
                        # Evidence-based answers wait for deterministic citation checks.
                        if not evidence:
                            emit_model_event("token", {"content": content})
                answer = "".join(chunks)
            if not isinstance(answer, str) or not answer.strip():
                raise ValueError("fast_model_returned_empty_answer")
            if re.search(r"</?(?:longcat_tool_call|tool_call|function_call)\b", answer, re.I):
                raise ValueError("fast_model_returned_tool_markup")
            answer = answer.strip()
            if not evidence:
                answer = normalize_citation_markers(answer)
                answer = re.sub(r"^\[TITLE:[^\n]*\]\s*", "", answer).strip()
        except PermissionResolutionError:
            raise
        except Exception as exc:
            return finish(StatusCode.LLM_ERROR, message=_fast_msg(request.query, "llm_error"), code=type(exc).__name__)

        if evidence and claim_protocol:
            try:
                draft = parse_grounded_answer(answer)
            except ValueError:
                result.answer_grounding = {"valid": False, "errors": ["invalid_grounding_format"]}
                return finish(
                    StatusCode.QUALITY_VALIDATION_FAILED,
                    message=_fast_msg(request.query, "claim_binding_failed"),
                    code="invalid_grounding_format",
                )
            if not draft.claims:
                return finish(
                    StatusCode.NO_RELEVANT_CONTEXT,
                    message=_fast_msg(request.query, "model_abstained"),
                    code="model_abstained",
                )
            result.answer_grounding = validate_grounded_answer(draft, evidence)
            audit_binding(result.answer_grounding)
            if not result.answer_grounding["valid"]:
                return finish(
                    StatusCode.QUALITY_VALIDATION_FAILED,
                    message=_fast_msg(request.query, "claim_binding_failed"),
                    code="claim_binding_validation_failed",
                )
            answer = normalize_citation_markers(result.answer_grounding["answer"].strip())
        elif evidence:
            result.answer_grounding = {"valid": None, "validation_kind": "disabled",
                "claims": [], "errors": [], "semantic_validation": "not_evaluated"}
            result.verification = {"accepted": None, "method": "disabled", "claims": []}
            audit_binding(result.answer_grounding)
            answer = normalize_citation_markers(answer)
        answer, citations, valid = self._check_citations(answer, citations, evidence)
        check_model_access()
        if not valid:
            return finish(
                StatusCode.QUALITY_VALIDATION_FAILED,
                message=_fast_msg(request.query, "invalid_citations"),
                code="invalid_citations",
            )
        if evidence and CURRENT_STREAM_SINK.get() is not None:
            emit_model_event("citations", [item.model_dump() for item in citations])
            emit_model_event("token", {"content": answer})
        return finish(StatusCode.SUCCESS, answer=answer, citations=citations)

    @staticmethod
    def _bound_evidence(evidence):
        # Round-robin across sources before filling remaining slots. Never invent text.
        groups = {}
        seen = set()
        for item in evidence:
            key = (item.source_type, item.doc_id, item.chunk_id, item.version_id)
            if key not in seen:
                seen.add(key)
                groups.setdefault(item.source_type, []).append(item)
        selected, chars = [], 0
        for index in range(max((len(group) for group in groups.values()), default=0)):
            for group in groups.values():
                if index >= len(group):
                    continue
                item = group[index]
                if len(selected) >= 30:
                    return selected
                if chars + len(item.content) <= settings.FAST_CONTEXT_MAX_CHARS:
                    selected.append(item)
                    chars += len(item.content)
        return selected

    @staticmethod
    def _citations(evidence):
        fields = set(Citation.model_fields) - {"citation_id", "snippet"}
        return [Citation(citation_id=index, snippet=item.content,
                         **{key: value for key, value in item.model_dump().items() if key in fields})
                for index, item in enumerate(evidence, 1)]

    @staticmethod
    def _messages(request, memory, evidence, images):
        system = FAST_SYSTEM_ROLE
        if evidence:
            system += FAST_REFERENCE_RULES
            system += "\n\n" + (GROUNDING_INSTRUCTION if settings.ANSWER_CLAIM_PROTOCOL_ENABLED else DIRECT_ANSWER_INSTRUCTION)
        else:
            system += FAST_GENERAL_RULES
        prompt_key = ('prompt.fast.grounded' if settings.ANSWER_CLAIM_PROTOCOL_ENABLED else 'prompt.fast.direct') if evidence else 'prompt.fast.general'
        system = resource(prompt_key,system) + "\n\n" + system_language_instruction(request.query)
        references = [{"citation_id": i, "title": item.title, "content": item.content}
                      for i, item in enumerate(evidence, 1)]
        text = ("Authorized reference context (each content belongs only to its citation_id):\n"
                + json.dumps(references, ensure_ascii=False, indent=2)
                + "\n\nOriginal question:\n" + request.query)
        if request.soul_content:
            text += "\nVerified Topic context:\n" + request.soul_content[:1200]
        text += "\n\n" + response_language_directive(request.query)
        content: Any = text
        if images:
            content = [{"type": "text", "text": text}]
            for image in images:
                index = next(i for i, item in enumerate(evidence, 1)
                             if item.doc_id == image["attachment_id"] and item.content_kind == "file")
                content.extend([{"type": "text", "text": f"Original image for reference [{index}]:"},
                                {"type": "image_url", "image_url": {"url": image["image_url"]}}])
        return [{"role": "system", "content": system}, *memory.history_for_model(),
                {"role": "user", "content": content}]

    def _check_citations(self, answer, citations, evidence):
        ids = sorted({int(value) for value in re.findall(r"\[(\d+)\]", answer)})
        if not evidence:
            return answer, [], not ids
        if not ids or any(value < 1 or value > len(citations) for value in ids):
            return "", [], False
        mapping = {value: index for index, value in enumerate(ids, 1)}
        selected = [citations[value - 1].model_copy(update={"citation_id": mapping[value]}) for value in ids]
        answer = re.sub(r"\[(\d+)\]", lambda match: f"[{mapping[int(match[1])]}]", answer)
        checked = self.citations.validate(answer, selected, evidence)
        return answer, selected, checked.valid
