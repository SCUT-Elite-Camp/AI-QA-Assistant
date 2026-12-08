"""Resolve public execution preferences into a small internal strategy contract."""

from dataclasses import dataclass
from enum import StrEnum
import re

from agent.chat.sources import selected_sources
from agent.schemas.query_plan import QueryIntent


ARITHMETIC = re.compile(
    r"(?:what is\s+|calculate\s+|compute\s+|计算\s*)?"
    r"-?\d+(?:\.\d+)?\s*(?:(?:[+\-*/×÷]|plus|minus|times|divided by|加|减|乘|除以)"
    r"\s*-?\d+(?:\.\d+)?\s*)+[=?.？。]*"
    r"(?:\s*(?:reply|answer) with (?:the number|only the number)(?: only)?\.?|\s*只回答数字[。.]?)?",
    re.IGNORECASE,
)
_COMPLEX = re.compile(
    r"\b(?:compare|contrast|difference(?:s)?|versus|vs|across|synthesi[sz]e|summari[sz]e|"
    r"reconcile|trade[- ]?offs?|why|evaluate|explain|latest|changes?|recommend|design|step by step|pros and cons)\b"
    r"|比较|对比|区别|差异|跨文档|汇总|分析|为什么|解释|最新|变更|利弊|异同|分别|优缺点",
    re.IGNORECASE,
)
_FOLLOW_UP = re.compile(r"\b(?:it|they|this|that|those|these|same|former|latter|previous|above)\b|上面|前面|刚才|之前|该|这个|那个|上述", re.I)
_FACT = re.compile(
    r"^\s*(?:according to\b|in\b|who\b|when\b|where\b|how (?:many|much|long)\b|"
    r"what (?:is|are|was|were|does|did|date|number|version)\b|which\b)"
    r"|日期|多少|几次|何时|哪天|谁负责|上限|最大.*数",
    re.IGNORECASE,
)


class ExecutionMode(StrEnum):
    FAST = "fast"
    THINKING = "thinking"


@dataclass(frozen=True)
class ExecutionProfile:
    requested_mode: str
    mode: ExecutionMode
    exploration_mode: str
    reason: str


class ExecutionProfileResolver:
    """Select one pipeline before any model call or retrieval."""

    def resolve(
        self,
        requested_mode: str | None,
        *,
        exploration_mode: str,
        request=None,
        query_plan=None,
    ) -> ExecutionProfile:
        requested = (requested_mode or "fast").strip().lower()
        if requested not in {"fast", "thinking", "auto"}:
            requested = "thinking"

        if requested == "fast":
            return ExecutionProfile(requested, ExecutionMode.FAST, "off", "explicit_fast")
        if requested == "thinking":
            return ExecutionProfile(requested, ExecutionMode.THINKING, exploration_mode, "explicit_thinking")
        reason = self._auto_reason(request, query_plan, exploration_mode)
        mode = ExecutionMode.FAST if reason in {"auto_direct", "auto_focused_fact"} else ExecutionMode.THINKING
        return ExecutionProfile(requested, mode, "off" if mode == ExecutionMode.FAST else exploration_mode, reason)

    @staticmethod
    def _auto_reason(request, plan, exploration_mode):
        if request is None:
            return "auto_uncertain"
        query = request.query.strip()
        sources = selected_sources(request, plan)
        filters = {**(plan.filters if plan else {}), **(request.filters or {})}
        doc_ids = filters.get("doc_ids") or ()
        memory = getattr(request, "memory_context", None)
        if exploration_mode == "force":
            return "auto_forced_exploration"
        if plan and (plan.intent in {QueryIntent.COMPARISON, QueryIntent.SUMMARIZATION, QueryIntent.DOCUMENT_SEARCH}
                     or plan.scope == "multi_doc" or len(plan.sub_queries) > 1 or plan.needs_structure
                     or plan.needs_version_reasoning or plan.needs_clarification or plan.is_follow_up
                     or plan.is_clarification_reply):
            return "auto_complex_plan"
        if len(sources) > 1 or (not isinstance(doc_ids, str) and len(doc_ids) > 1):
            return "auto_multiple_sources"
        prior_turn = request.is_first_message is False or (memory is not None and memory.current_sequence > 1)
        if prior_turn and _FOLLOW_UP.search(query) and sources:
            return "auto_contextual_follow_up"
        if (len(query) > 320 or _COMPLEX.search(query) or query.count("?") + query.count("？") > 1
                or re.search(r"(?<!\w)(?:\(2\)|2[.)、])\s*\D", query)):
            return "auto_complex_question"
        if not sources:
            return "auto_direct"
        if ARITHMETIC.fullmatch(query):
            return "auto_evidence_required"
        if _FACT.search(query):
            return "auto_focused_fact"
        return "auto_uncertain"
