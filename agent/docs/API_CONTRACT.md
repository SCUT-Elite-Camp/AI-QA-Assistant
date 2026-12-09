# API Contract

2026-12-01: ordinary Chat supports the explicit server-only `ANSWER_CLAIM_PROTOCOL_ENABLED=false` direct Markdown profile; generated claims and semantic verification are disabled, while source access/version/hash and citation checks remain. DTOs are unchanged and `answer_claims` is empty. See [direct-answer mode](direct-answer-mode.md).

2026-11-05: the explicit lightweight-server profile uses SQLite/sqlite-vec +
FTS5 and offline ONNX embeddings. `CLAIM_SEMANTIC_VERIFICATION_ENABLED=false`
keeps exact answer/source binding but omits MiniCheck; private verification records
use `method=source_binding_only`, with claim verdicts `not_evaluated`. It does not
assert semantic entailment. Default verification remains enabled. Public DTOs,
identity, native access, source version/hash and Reader/release guards are unchanged.
See [profile configuration](../../docs/access-evidence/lightweight-retrieval.md).

2026-10-22 shared runtime: `MULTI_INSTANCE_ENABLED=true` uses PostgreSQL and
independent Redis Streams workers. BFF Chat/selection POSTs return 202; clients
subscribe through authenticated same-origin SSE. Existing Agent request/answer
schemas and source checks remain in force. `X-Execution-ID`, `X-Execution-Fence`
and `X-Execution-Token` are trusted server-to-server metadata, validated against
the durable lease before model admission/writes; never browser-selected authority.
Each actual model call reserves shared capacity, including Research child calls.
See the [shared API and deployment contract](../../docs/scaling/redis-multi-instance-runbook.md).

2026-10-21 Research: new plans use execution_mode=discovery; coordinator/legacy
plans are historical and cannot resume. Initial tasks contain hypotheses and starting
files, never generated mandatory acceptance criteria. The frozen catalogue remains
the authorization boundary; runtime-coordinated branches may reassign inside it.
Report adds atomic_claims (explicit propositions, Unicode-code-point anchors,
conditions/basis and version/hash/quote-bound supports), offset_encoding and
exploration_stop_reason. Audit v3 requires atomic semantic checks plus whole-text
review, including unmarked facts and compound propositions. Snapshot/trace expose
chapters, exploration_decisions and program-owned agent_meters. Actual resource
usage is never accepted from a model package. The exact report and claim set must
match the passed review and final approval. Saved reports retain legacy rendering.
Plan revisions accept optional budget (a full ResearchBudget); omission retains
the current budget. Budget changes require a new approval version. ReportSpec
adds optional max_words, enforced by runtime in addition to semantic review.
See [Discovery architecture](research_discovery_architecture.md) and
[budgets](research_generation_budget.md).

Independent visual-model inference is removed (2026-10-15): no local VLM loader,
worker, `inspect_attachment` tool or private `/v1/attachments/{id}/inspect` route.
`LOCAL_VISION_*` / `ATTACHMENT_VISION_*` settings and the dedicated vision
requirements file are removed. OCR/text/table parsing remains available;
Fast's authorized original images still join the user's configured multimodal
answer request. Legacy `vision_status` database fields remain for compatibility,
without a model execution or status-transition service.

2026-10-15 implementation: [Fast / Thinking mode contract](chat_mode_contract.md).
Fast uses deterministic source/file tools and at most one generation call,
including visual understanding. When a clear follow-up refers to a unique
anchor in the latest eligible user message, Fast resolves that anchor for
retrieval and reranking. It preserves the original question for generation.
General expansion, model tool selection, generation repair and implicit
Thinking fallback remain disabled. `agent/chat/fast.py` and `agent/chat/thinking.py`
own independent pipelines, shared by their JSON and SSE entry points.
Thinking starts with the original question and permitted tools in one bounded
Agent loop. The Prompt owns clarification, query rewriting and strategy choice;
there is no separate intent classifier, router, planner or completeness model.
Every control/answer request and failed provider attempt consumes one shared
budget. A provider call has one HTTP attempt and no model fallback.
`auto` selects Fast or Thinking before retrieval using the [mode policy](chat_mode_contract.md). Both pipelines use structural internal `retrieval_sources`
preferences (enterprise_kb/personal_library/conversation_attachment); these
preferences never grant permissions. Selected files and explicit sources remain
mandatory; an optional empty default library does not block enterprise answers.

Image citations/dependencies add `content_kind: "file"` (default `"excerpt"`),
binding the original SHA-256 and evidence version. The Reader validates both
and fetches the original through a hash/version-bound attachment content URL.
Fast image generation requires a multimodal model and `FAST_MODEL_SUPPORTS_IMAGES=true`;
otherwise it returns `unsupported` before generation. `FAST_CONTEXT_MAX_CHARS`
defaults to 12000. Fast has no provider retry or model fallback. With persistent Memory enabled,
Web can request deterministic snapshot compaction after durable Fast answers.

Uploaded files (2026-10-15): the Agent hosts `/private-files/v1/**` in the same
process when attachments or Personal Library are enabled. These server-only
storage routes use `ATTACHMENT_INTERNAL_SECRET`; browsers continue to use the
session/CSRF-protected BFF. There is no separate attachment service. Toolset
delegates parsing to Pipeline and saves parsed context through Data Persistence;
durable Pipeline jobs index an independent owner-private Personal Library version.

Current cross-layer contract (2026-10-09): [integration](../../docs/access-evidence/access-evidence-integration.md), [architecture](../../docs/access-evidence/access-evidence-architecture.md). Responses add verifiable `evidence_provenance` without removing existing fields. Knowledge use requires current enabled identity, local/native ACL and original version/hash checks. July Q1 anonymous/Mock specifications do not govern this build.

Fast and Thinking evidence answers use the private V5 same-generation JSON
envelope with required `answer` and `claims[].{text,supports[]}`. The model writes
the complete answer independently and copies each claim text verbatim from it.
Final answer requests pass `response_format={"type":"json_object"}`; unsupported
formats fail without a Fast retry or plaintext downgrade. Each support supplies
`citation_id` and a verbatim `quote` (or normalized `image_region` for original
images). There are no self-assessment scores or acceptance-score configuration.

The server resolves exact claim occurrences into the original answer, rejects
overlapping spans and unbound citation markers, checks real excerpts/source identities,
and inserts missing citation markers at span ends. Body layout and order are
preserved independently of claim list order. A repeated exact claim binds all
occurrences. Existing supported inline markers are not duplicated. Nonfactual introductions, headings, labels and connective prose may remain outside
claims; V5 no longer claims full-character coverage proves assertion completeness. Abstention requires
`{"answer":"","claims":[]}`; missing answer or mismatched empty fields is invalid.
Malformed bindings and forged excerpts reject the entire candidate;
Fast returns `quality_validation_failed`, empty answer and no citations.
The internal report records character spans in the original model-generated answer
before citation insertion and original-excerpt offsets. Its `valid` means binding
integrity only, with `validation_kind=binding` and `semantic_validation=not_performed`.
This structural check does not determine semantic entailment. No private report is
sent in responses, SSE, diagnostics or persisted messages. The display-only
`answer_claims` projection below is now public at the user's request.

Thinking additionally runs local MiniCheck after binding. Unconfirmed claims return privately to the same Agent loop for more evidence or regeneration; no rejected draft is released. Fast retains one-call binding validation.

2026-10-19: a private [verification context constructor](verification_context.md)
consumes valid bindings plus the same Evidence. It preserves structural context,
source identities and offsets, and marks oversized/unusable inputs for review.
It has no HTTP/SSE fields, model calls or effect on answer release in this step.

Evidence streaming buffers answer and reasoning until binding, citation and
current-source validation succeed. Only the visible answer is released, with
unused references removed and markers renumbered; Fast adds no model repair or
independent judge call. See the [verification proposal](../../docs/testing/quality/claim-binding-verification-plan-20261015.md).

## Authentication (shared secret)

All `/api/*` business endpoints require an `Authorization: Bearer <AGENT_API_KEY>`
header. This prevents external clients from connecting directly to the Agent
port and forging a `user_id` to bypass Web-layer permission isolation.

- `AGENT_API_KEY` not configured -> `503 Service Unavailable`.
- Missing or invalid key -> `401 Unauthorized`.
- `GET /health` remains anonymous for health probes.
- Validation uses `secrets.compare_digest` (constant-time comparison).

The Agent trusts only the Web layer to forward a session-injected `user_id`;
direct callers without a valid shared key are rejected.

## POST /api/chat

Current stage: CP2 bounded Agent runtime with caller-supplied persistent Memory, QueryPlan input,
dynamic tool schemas, retrieval quality gates, and citation consistency checks.

Endpoint requires header: `Authorization: Bearer <AGENT_API_KEY>`.

The endpoint runs the CP2 orchestration flow:

```text
request validation / current identity -> explicit mode or Auto complexity selection
  fast -> FastPipeline -> original-query search_direct / fixed file tools
       -> one answer call -> deterministic citation/source checks
  thinking -> ThinkingPipeline -> original question + permitted tools
       -> budgeted AgentRunner -> tool observations / catalog / batch full reads
       -> tool-free grounded answer -> exact source binding
          -> bound: release after current source checks; rejected: bounded repair
  -> common response or SSE delivery, current source rechecks
```

Chat never creates a Research Job. Research remains the separate manual
`/api/research/jobs` entry with its approval flow.

The Agent does not cache or restore conversation history by `session_id`. The
Web/BFF must explicitly include a trusted `memory_context` on the internal
request when prior conversation context is needed. Public `/api/chat` requests
without that trusted context are stateless across requests.

`POST /api/chat` remains JSON even with `stream: true`. Dedicated `/api/chat/stream`
and trusted `/api/internal/chat/retrieval/stream` return SSE with
`done.evidence_provenance`. Checked provider deltas appear as transient previews;
the BFF verifies and saves the final answer before publishing its completed message.
Insufficient context is a non-durable status, not a saved
successful answer.


## Frozen internal persistent-Memory contract (Unit 04)

The token-protected `/api/internal/*` routes are enabled for BFF-to-Agent
transport only. The public `/api/chat` route rejects browser-supplied
`memory_context`, and its response remains unchanged.

`InternalChatRequest` inherits the existing `ChatRequest` fields and adds a
required `memory_context`. It is deliberately a separate model so the public
route never consumes browser-provided Memory fields.

```json
{
  "query": "Continue the previous discussion.",
  "memory_context": {
    "actor": { "user_id": "user-a", "authenticated": true },
    "chat_id": "chat-a",
    "revision": 2,
    "current_message_id": "message-3",
    "current_sequence": 3,
    "snapshot": null,
    "tail": []
  }
}
```

- `actor.authenticated` is literal `true`; the browser never supplies this DTO.
- `role` is `user`, `assistant`, or `system`.
- `snapshot` is nullable and `tail` is an array. Fact fields are no longer accepted.
- Snapshot and Tail revisions must equal `memory_context.revision`; Tail is
  strictly sequence-ordered, follows `snapshot.covered_to_sequence` when a
  Snapshot exists, precedes the current message, and cannot repeat it.
- All internal DTOs reject unknown fields. `InternalChatResponse` wraps the
  unchanged `ChatResponse` as `response` and places `MemoryDecision` only in
  `memory_decision`; it must never be forwarded to the browser.
- Every `/api/internal/*` request requires `X-Agent-Internal-Token` and returns
  `403` for missing or incorrect tokens. `POST /api/internal/chat` and
  `POST /api/internal/memory/compaction-plan` return
  `409 {"code":"persistent_memory_disabled"}` when the Agent flag is off.
- `POST /api/internal/memory/compaction-plan` accepts only BFF-supplied,
  already-persisted messages, the current ACTIVE Snapshot (or `null`), and the
  fixed Tail/threshold/token limits. It returns either
  `{"should_compact": false}` or a pure optimistic plan:

  ```json
  {
    "should_compact": true,
    "expected_active_snapshot": { "id": "...", "version": 2, "revision": 1 },
    "new_snapshot": {
      "covered_from_sequence": 1,
      "covered_to_sequence": 24,
      "covered_from_message_id": "...",
      "covered_to_message_id": "...",
      "summary": "..."
    }
  }
  ```

  For an initial Snapshot, `expected_active_snapshot` is `null`. The Agent
  performs neither database I/O nor LLM calls for this plan; Web applies it
  atomically only after the assistant message is durable. The Agent exposes no
  session-history recovery or reset endpoint; persistent state remains owned by
  the Web/BFF.

## Request

```json
{
  "query": "项目 Q1 阶段需要完成哪些功能？",
  "session_id": "local-session-001",
  "top_k": 5,
  "filters": {},
  "stream": false,
  "retrieval_mode": "hybrid"
}
```

Fields:

- `query`: Required user question. After trimming whitespace, it must not be empty.
- `session_id`: Optional request/session identifier. Reusing it does not cause
  the Agent to recover or share conversation history.
- `top_k`: Optional retrieval count. Default is `5`, valid range is `1-20`.
- `filters`: Optional retrieval filters. Default is `null`.
- `stream`: Optional streaming flag. Default is `false`; current version returns JSON.
- `retrieval_mode`: Optional retrieval mode. Supported values are `vector`, `bm25`, and `hybrid`; default is `hybrid`.
- `weight_mode`: Optional execution preference; defaults to `fast` when omitted.
  `fast` uses the independent original-query, fixed-tool, single-generation pipeline.
  Unsupported requests end explicitly. `thinking` uses planning and the bounded
  tool-selection runner. `auto` applies a local complexity policy. Only `auto`, `fast`, and
  `thinking` are accepted. Effective mode and terminal code are in optional Agent diagnostics.
- `exploration_mode`: Optional cross-document Wiki exploration policy. Fast
  execution resolves exploration to `off`; Thinking accepts the legacy field but
  does not enable Wiki or a separate exploration controller.

## Success Response

```json
{
  "trace_id": "trace-xxxxxxxx",
  "status": "success",
  "answer": "根据当前检索上下文，Q1 阶段主要需要打通用户提问、检索、Prompt 组装、答案生成和引用展示的基础链路。[1]",
  "message": "",
  "citations": [
    {
      "citation_id": 1,
      "title": "Agent 层 Q1 范围",
      "source_url": "https://example.local/docs/agent-q1-plan",
      "doc_id": "agent-q1-plan",
      "chunk_id": "agent-q1-plan_chunk_0",
      "score": 0.96,
      "snippet": "Q1 只实现简化版单轮 RAG Agent，使用 Mock Retrieval 和 Mock LLM 打通最小闭环。"
    }
  ]
}
```

## Error Response

```json
{
  "trace_id": "trace-xxxxxxxx",
  "status": "invalid_query",
  "answer": "",
  "message": "请输入有效问题。",
  "citations": []
}
```

## Citations

- `citation_id`: Citation number starting from `1`.
- `title`: Source chunk title.
- `source_url`: Optional source URL.
- `doc_id`: Source document ID.
- `chunk_id`: Stable source chunk ID in canonical
  `{doc_id}_chunk_{zero_based_index}` form. Legacy Tool Layer values such as
  `{doc_id}::chunk_{index}` are normalized at the Agent trust boundary.
- `score`: Retrieval score.
- `snippet`: Short excerpt from `chunk_text` for Web display.

## Supported Status

- `success`
- `clarification_required`
- `agent_limit_reached`
- `tool_error`
- `invalid_query`
- `no_relevant_context`
- `retrieval_error`
- `llm_error`
- `unsupported`

`clarification_required` keeps `answer` empty and puts the Agent's clarification
question in `message`, matching the existing Web error/status rendering path.

## Internal Persistent Memory contract (not a public endpoint)

The public `POST /api/chat` request and `ChatResponse` above remain unchanged.
They reject the internal-only `memory_context` field. The token-protected
`/api/internal/*` routes are introduced separately in Unit 04a; Unit 04 only
defines their Pydantic DTOs and configuration.

`InternalChatRequest` contains all existing `ChatRequest` fields plus a required
`memory_context`:

```text
InternalActor { user_id, authenticated: true }
MemoryMessage { id, sequence, revision, role, content }
MemorySnapshotInput { id, version, revision, covered_to_sequence, summary }
MemoryContextInput { actor, chat_id, revision, current_message_id,
                     current_sequence, snapshot: nullable, tail }
```

The future internal chat response is
`InternalChatResponse { response: ChatResponse, memory_decision }`. Its
`memory_decision` contains only the optional `context_artifact`. Fact proposals,
confirmation/revocation and deterministic recall were removed on 2026-10-20.
Internal requests reject the retired `facts` field.
The compaction and short-window reset DTOs are also internal-only. BFF remains
the only writer of ChatMessage and Snapshot records.

Persistent Memory is disabled by default with `PERSISTENT_MEMORY_ENABLED=false`.
`AGENT_INTERNAL_TOKEN` must be supplied only through environment configuration;
the example file intentionally leaves it empty.

## Unit 11 Memory flags and safe events

`PERSISTENT_MEMORY_ENABLED=false` is the safe default. When enabled,
`ContextArtifact` combines trusted Snapshot and Tail context. As of 2026-10-23,
`MEMORY_CACHE_ENABLED=true` supports optional BFF raw-record caching and requires
server-only `REDIS_CACHE_URL` and `CACHE_SIGNING_KEY`. The Agent still does not
restore history by session ID. Ownership/native permission/source checks remain
live. Optional enterprise recall, hot projection and versioned resources use the
[cache contract](../../docs/scaling/redis-content-cache.md).

The Agent reads `MEMORY_TAIL_MESSAGES=8`,
`MEMORY_COMPACTION_MIN_MESSAGES=12`, and
`MEMORY_COMPACTION_SOFT_TOKENS=1000` as positive configuration bounds. Its
only Memory observability events contain finite enums and numbers:
`memory_resolve {source, outcome, duration_ms}`,
`memory_compaction {outcome, tail_count, snapshot_version?}`, and
`memory_prompt {model_history_chars}`. The latter is emitted only after the
Runner executes with trusted persistent context, and records the non-negative
character count of its `model_history` only. These events never include user
text, Snapshot summaries, Tail messages, message/chat IDs,
prompts, or tokens.

## BFF-only internal Memory endpoints (Unit 04a)

`POST /api/internal/chat`, `POST /api/internal/memory/compaction-plan`, and
`POST /api/internal/memory/reset-short-window` require both JSON input and an
exact `X-Agent-Internal-Token`. The Agent compares this token in constant time;
missing, blank, or incorrect values all receive the same `403` response.

- `/chat` accepts only `InternalChatRequest`. With the Agent persistent flag
  disabled it returns `409 { "code": "persistent_memory_disabled" }`. When
  enabled, it delegates to the shared Agent, resolves the trusted Memory context
  and returns `InternalChatResponse` with an optional `context_artifact`.
- `/memory/compaction-plan` validates BFF-supplied current-revision messages
  and returns either `{ "should_compact": false }` or a pure optimistic
  Snapshot plan. It never reads or writes the Web database: the BFF applies a
  positive plan only after the assistant message is durable, using the returned
  expected active Snapshot ID/version for its transaction. Snapshot summaries
  are deterministically bounded by `MEMORY_SNAPSHOT_SUMMARY_MAX_CHARS`
  (default `1200`) and omit a whole message when the fixed sensitive-value
  policy matches it. During the BFF transition, the internal-only
  `tail_size`, `min_coverable_messages`, and `soft_token_budget` request fields
  may be omitted. Older BFF calls may still send them, but each supplied value
  must be a strict positive integer and is ignored by the Planner. Agent
  settings remain the sole authority for all three thresholds; unknown fields
  are rejected and no public API version or DTO changes.
- `/memory/reset-short-window` calls only the existing in-process
  `ConversationMemory.clear(chat_id)`. It never writes Snapshot data.

The former unauthenticated `DELETE /api/chat/memory/{session_id}` endpoint has
been removed. Public `/api/chat` and its response remain unchanged.

## Week 3 Quality Rules

- Empty or whitespace-only `query` returns `invalid_query` before retrieval or LLM calls.
- Fast returns `no_relevant_context` before generation when no usable evidence
  remains after `MIN_RETRIEVAL_SCORE`. Thinking may let the model obtain a catalog
  and full documents within budget; factual completion still requires valid evidence.
- Fast executes each predetermined source operation once and never adds a search
  after insufficient results. Thinking charges every model request, actual tool
  execution and claim verification to one request-local budget.
- The first Thinking request contains the original question, permitted native
  tools and verified history/scope. The controller chooses native tool calls or
  a registered native control action: prepare_answer, ask_clarification or
  report_insufficient. tool_choice=required; no control JSON or final prose.
- After prepare_answer, the same model receives one tool-free request that
  generates both the complete answer and private claim/support bindings.
  Exact source binding precedes local MiniCheck; argmax label 1 means supported.
  No self-score, confidence threshold, heuristic evidence-count acceptance,
  complexity classifier or external judge participates in online release.
- Unconfirmed claims go back privately to the Agent for retrieval or a new
  answer within the same budget. Too-long (>512 tokenizer tokens) or incomplete
  classifier inputs are unverified, never truncated to obtain a verdict.
- Exhaustion after a rejected draft returns quality_validation_failed with empty
  answer/citations. Other budget exhaustion returns agent_limit_reached.
  MiniCheck infrastructure failure returns tool_error, without unchecked output.
- Wiki tools remain quarantined. Catalog metadata is navigation only; batch
  get_document reads complete bodies. Model projections include each body once
  and exact reference locators/quote scopes; raw chunks/metadata are not repeated.
- Thinking buffers all candidate output. Only the verified final text is emitted
  through JSON/SSE. Private claims, MiniCheck verdicts and feedback are not public.
- `CitationChecker` validates that exposed citations are backed by accepted
  request-local Evidence.
- Retrieval exceptions return `retrieval_error` with an empty answer and empty citations.
- LLM exceptions or empty LLM output return `llm_error` with an empty answer and empty citations.
- Success responses normalize answer references so bracketed citation IDs only point to existing citations.

## Prompt Trust Rules

The prompt requires the LLM to:

- answer only from retrieved context;
- avoid using outside knowledge;
- avoid inventing facts, numbers, workflows, owners, or dates;
- attach citation IDs to key claims;
- state that current materials are insufficient when context cannot support an answer.

## Tool Layer Integration

Agent Runner obtains tool schemas and tool instances from Tool Layer's
`ToolRegistry`. It accepts both the current CP1 names (`get_tool`,
`get_tool_schemas`) and the agreed CP2 names (`get`, `to_openai_schemas`) so the
two branches can be merged independently.

Expected Tool Layer interface:

```python
SearchTool().search(
    query=query,
    top_k=top_k,
    mode=retrieval_mode,
    filters=filters,
    min_score=min_score,
    trace_id=trace_id,
)
```

Enterprise Chat navigation uses document discovery and batch full-text reads.
No chapter-navigation tool or automatic hierarchical retrieval mode is exposed.
Private `/v1/library/outline` and `/v1/library/search-scoped` routes, their request
schemas, section-only vector index and rollout settings are removed. Existing
structured source locators and persisted section data remain; no stored
collection is deleted by this migration.
Legacy QueryPlan structural fields do not enable a Toolset navigation route.

The Agent trust boundary converts Tool Layer `dict` results into
`RetrievalResult` with:

- `doc_id`
- `chunk_id`
- `chunk_index`
- `chunk_text`
- `title`
- `source_url`
- `score`

At this boundary, parseable legacy chunk IDs are normalized to
`{doc_id}_chunk_{index}`. Unknown non-empty locator formats are preserved
rather than guessed.
For document-level intents, Toolset also exposes:

- `find_documents(query?, filters?, offset=0, top_k=5)`: an authorized document
  catalog with optional keyword matching, `total_documents`, `has_more` and
  `next_offset`; entries are selection metadata, never citation Evidence.
- `get_document(doc_ids=[...])`: batch read of 1–20 IDs, returning
  `documents/errors/result_count`. Each document contains complete parsed
  `content` and source-bound `chunks`. IDs are deduplicated, missing documents
  are explicit per-item errors, and text is not silently truncated. The former
  single-ID and chunk-pagination arguments are removed.

Thinking QA, comparison and summarization can search TopK chunks, assess gaps,
list documents, select IDs and batch-read originals within the bounded tool
budget. Receiving a search hit no longer disables these tools. The evidence
gate verifies bound assertions after generation, before release. Metadata
listings do not constitute factual evidence. Fast retains its one-search/one-generation flow.
Every batch ID is checked against the hard source scope and live permissions
before reads; all catalog/read sources retain version/hash dependencies.
Research's internal range reader consumes the same batch tool while preserving
its frozen manifest, precise anchors and current-access checks.

`search_library` is opt-in (`PERSONAL_LIBRARY_ENABLED=true`). Source selection
comes from trusted structural source preferences, while owner ID, knowledge-base ID, and the signed scope
token are accepted only by the token-protected internal Chat contract. Public
Chat requests reject those trusted fields. Library results become request-local
Evidence with document/version/scope/locator metadata; missing or invalid
trusted context fails closed.

Full Tool Layer contract is in `docs/cp1/tool_layer_interface.md`.

Fast retrieval receives the original question; Thinking uses the model-selected
search query within trusted filters, valid retrieval mode and capped TopK. Both
retain the request trace and current-source checks. Tests replace the LLM and search method with deterministic fakes;
production code contains no test-mode switch.

## Local Deep Research API

On an approved Research job stopped by the runtime or spending budget, the
authorized snapshot can include `progress.budget_recovery_sources` and
`progress.budget_recovery_gaps`. It rechecks current document access and
version/hash before returning excerpts. These fields describe retained progress.
The report endpoint still requires a published report.

`POST /api/research/jobs/{research_id}/resume-review` is an owner-authorized mutation.
The Web proxy requires a signed-in session and CSRF validation. The owner can schedule
one recovery after a recognized transport error or cleared shared cost window in Discovery
synthesis, evidence review, or report repair within the original runtime and token budgets. The route retains its existing
name for compatibility. The dispatcher uses the existing checkpoint and any already
saved chapters or draft. Previously reserved tokens
remain charged and current source access is checked again. Ineligible jobs return
HTTP 409. The report is published only after review and the final release check.


The only executable Research harness uses `execution_mode=coordinator`; older saved
Plans default to `legacy` for reading, cannot be approved/resumed, and require a
new job with explicit approval. The coordinator receives the question and complete
authorized file catalogue, creates a human-editable Plan, then coordinates
parallel explorers after explicit approval. Independent Reviewer failure marks
the immutable draft `not_passed` and sends corrections to a fresh repair agent.
Each new revision requires another review and the coordinator's final approval.
See [team architecture](research_team_architecture.md) for the full state machine.

Reviewer JSON parsing/truncation and verdict-schema failures share one durable
protocol correction on the same draft (at most two attempts), without consuming a
report-repair round. Trace steps record `invalid_verdict` (null verdict for parse
failures) and `audit_verdict`; terminal exhaustion is
`research_review_protocol_invalid`. Raw issue block IDs must be integers, never
coerced booleans/strings; issue Evidence IDs must belong to that audit's freshly
read originals or their server-verified same-source/version/hash aliases.
Markdown tables require a citation on every data row, including Discovery reports.
Repair JSON failures count toward the existing decision cap; exhaustion is
`research_repair_protocol_invalid`. Restart restores saved search locators as
observations, not evidence, and revalidates/replays a saved finish decision
without another model call. Token/tool read-check-reserve transactions use
SQLite `BEGIN IMMEDIATE` across repository connections. This still assumes one
application dispatcher per Research database; distributed worker leases are not
provided. Approval, source access/version/hash and exact-revision release gates
continue to apply.

Additive Plan fields: `source_files: [{doc_id,title,version}]`, `execution_mode`,
and budget `max_parallel_agents` (default 3), `max_review_rounds` (2 repairs),
`max_agent_iterations` (8). Existing `/plan` revision requests edit tasks,
dependencies, source IDs and criteria and always require approval of the new
version. Production defaults also allow 64 shared tools and 900 seconds.
Coordinator `max_tokens` is a durable completion quota across every execution
role and recovery; preapproval planning is separate.

Snapshot adds `team` (null for legacy) with `agents`, draft metadata (`revision`,
`report_hash`, `review_status`), `reviews` with correction issues and
`completion_tokens_used`. Draft bodies are not final report responses. Protected
evaluation trace adds `agents`, `agent_steps`, `drafts` and `reviews`.
The progress timeline includes `parallel_exploration`, `coordinator_synthesis`,
`review_report`, optional `repair_report`, `coordinator_check`, `publish_report`;
events add `report_reviewed` and `report_revised`. Rendering must use the supplied
timeline rather than assuming every job uses the legacy fixed sequence.

Final coordinator reports require `review_status=passed`, `review_id`,
`coordinator_approved=true` and an exact persisted draft hash/revision binding.
They are readable only when the Job is completed. A completed report can still
have `result_status=degraded` for explicitly disclosed gaps. Cancelling during
exploration/synthesis stops release; it does not revoke an already sent provider
request. Released reviewed reports cannot be rewritten by conflict-choice chat
commands; a correction requires a new approved research job.

`RESEARCH_DEVELOPMENT_MODE=true` with a loopback `HOST` grants every Research
catalog file to enabled signed-in users without file/native ACL filtering.
This is server configuration, not a request field. Ownership, session/CSRF,
manifest scope, current version/hash and review/release binding still apply.
Production keeps it false and checks native permissions. Progress adds
`finding_count`; the retired claim/rule pipeline no longer runs. Saved historical
claim/verification fields remain readable, not newly generated by the harness.

Deep Research is local-source-only and must be started explicitly. Creating a
Job only persists `status=created`; the application-scoped durable dispatcher
then freezes the `SourceManifest` and creates the approval Plan. Clients poll
the Job endpoint instead of holding the create request open.

```text
POST /api/research/jobs
GET  /api/research/jobs/{research_id}
GET  /api/research/jobs/{research_id}/plan
POST /api/research/jobs/{research_id}/approve
POST /api/research/jobs/{research_id}/cancel
GET  /api/research/jobs/{research_id}/report
GET  /api/research/jobs/{research_id}/progress
GET  /api/research/jobs/{research_id}/events?after_event_id={event_id}&limit={limit}
GET  /api/research/jobs/{research_id}/snapshot?after_event_id={event_id}&limit={limit}
```

Create request:

```json
{
  "query": "Compare Alpha and Beta deployment status",
  "source_scope": {
    "all_documents": true
  },
  "report_spec": {
    "format": "markdown",
    "include_citations": true
  }
}
```

The default source scope includes all enterprise Confluence documents currently
readable by the authenticated user. An omitted or empty `source_scope` is
equivalent to `{"all_documents": true}`. Creation resolves current local and
native permissions and stores explicit document IDs before planning. Explicit
document/KB/topic selectors remain available to API clients; combining them
with `all_documents=true` is rejected. The browser requires no document picker.
The manifest and task source lists support catalogs larger than 100 documents;
the existing action, time and token budgets still bound execution.
Research interface labels, plan instructions, status events and command
responses are English. Report content follows the requested report language.
The browser polls `snapshot` for `{job, progress, events, team}` in one authorized,
non-cached response, with a five-second delay after each completed request.

Approval is an immutable snapshot of exactly the Plan and sources the user
reviewed:

```json
{
  "plan_version": 1,
  "manifest_hash": "<hash returned by the Job and Plan views>"
}
```

The dispatcher only executes approved `ready` Jobs. Execution and result state
are independent: a workflow may finish with `status=completed` and
`result_status=degraded` when required evidence is missing or conflicting.
Reports are Markdown and preserve Evidence IDs plus original document locators.
For documents that contain structured `chunks`, local search and original read
use the exact canonical chunk locator and return that chunk's source text.
The `line:start-end` locator remains a compatibility fallback only for
documents without structured chunks.

`GET /progress` is the authoritative UI read model. It returns
`research.progress.v1`, including the fixed stage timeline, backend-computed
percentage, task status, Evidence/Claim counts, timestamps, and a user-safe
error. The Web client must not reconstruct these values from `ResearchJob`.

`GET /events` returns append-only `research.events.v1` activity. Clients pass
the last `next_after_event_id` as `after_event_id`; `limit` must be between 1
and 100. Stable `event_key` values make stage and task replay idempotent after
a process restart.

```json
{
  "schema_version": "research.progress.v1",
  "research_id": "research-example",
  "status": "researching",
  "result_status": null,
  "current_stage": "execute_tasks",
  "progress_percent": 34,
  "task_total": 2,
  "task_completed": 1,
  "evidence_count": 2,
  "claim_count": 0,
  "started_at": "2026-09-01T10:00:00Z",
  "updated_at": "2026-09-01T10:00:08Z",
  "stages": [],
  "tasks": [],
  "error": null
}
```

Runtime configuration:

- `RESEARCH_DATABASE_PATH`: authoritative SQLite business store.
- `RESEARCH_CHECKPOINT_PATH`: LangGraph cursor/checkpoint store.
- `RESEARCH_DOCUMENTS_DIR`: local processed JSON document catalog.
- `RESEARCH_DISPATCH_INTERVAL_SECONDS`: bounded polling interval; default `2.0`.

Web sources, parallel workers, Replan, and SSE replay are outside
this Core Vertical Slice.
## Permission Filtering

Agent 层通过 `PermissionService` 根据 Web 层数据库计算当前 `user_id` 可访问的
`doc_id` 白名单，并注入检索过滤器（Milvus / BM25），实现文档级权限隔离。

- 当前授权为本地 ACL 与 Confluence 原生 read 权限的交集，需要显式站点/account 绑定；管理员不能绕过原生来源权限。
- 权限查询不可用时拒绝释放来源内容；不使用匿名或 fail-open 回退。

## Not Implemented In Current Version

- Full production load and streaming stability acceptance.
- Cross-process or restart-persistent conversation memory.
- Production-level retrieval quality tuning.
- Production secret management.

## Live Chat SSE Endpoint

`POST /api/chat/stream` is available for the Web demo UI. It returns
`text/event-stream`. Fast evidence answers and all Thinking/Auto candidates are
buffered; only accepted visible text is released. Pure-dialogue Fast can stream
actual provider deltas. Thinking retains one shared budgeted tool/answer loop.
A bounded worker queue preserves request ContextVars and applies backpressure.
No artificial typing delay or completed-answer splitting is used for live models.
Event names are:

- `token`
- `source` (complete provenance checked at each release boundary)
- `answer-start` (a new answer generation replaces a previous draft)
- `answer` (the final answer, including any evidence-quality repairs)
- `reasoning`
- `citations`
- `done`
- `error`

`citations` carries the citation array, `token` carries a `{ "content": ... }`
chunk, and `done` carries the trace ID, status, citation count, and optional
chat title. Non-success responses emit `citations` followed by `error` with a
message. `answer`, when present, replaces concatenated draft `token` chunks.
Final citations and complete provenance must cover the same current sources.

The token-protected `/api/internal/chat/retrieval/stream` uses the same event
protocol over its trusted request context. The private and public endpoints keep
their separate authentication and request schemas.

Web displays checked deltas via transient `data-answer-preview` events, clears
them on failure and publishes only a verified, durable final message. Specialized
dated-claim quality gates may hold answer text until validation finishes.
The stable JSON integration contract remains `POST /api/chat`.

## GET /api/tools

Returns metadata from the Toolset-owned ToolRegistry through the Agent's
read-only adapter:

```json
[
  {
    "name": "search_documents",
    "description": "Search the document database...",
    "parameters": {
      "type": "object",
      "properties": {},
      "required": ["query"]
    },
    "enabled": true
  }
]
```

The OpenAI function-calling representation is available internally through
`registry.to_openai_schemas()` and is intentionally separate from this public
metadata response. See `docs/cp2/tool_registry.md` for the complete contract.

## GET /ready

Reports application-scoped resource initialization and retrieval warmup state.
It does not create a Chat turn or a Research Job:
## Service Health And Readiness

`GET /health` remains the lightweight liveness endpoint and returns:

```json
{"status": "ok"}
```

`GET /ready` reports whether the Tool Layer completed retrieval cold-start
loading. Startup invokes `SearchTool.search()` directly, so this internal
preload does not enter intent classification, clarification, query planning, or
answer generation and does not consume a conversation turn.

Ready response:

```json
{
  "status": "ready",
  "initialized": true,
  "initialization_count": 1,
  "initialization_ms": 18,
  "retrieval_ready": true,
  "detail": ""
}
```

`status="degraded"` means the service remains alive for diagnostics but the
shared retrieval tool did not complete warmup. `/api/chat` continues to use the
existing public response contract.
If local embedding, BM25, or Milvus initialization fails, the service remains
available for diagnostics and returns `status="degraded"`,
`retrieval_ready=false`, and a non-secret error summary in `detail`.

Research model completion caps, durable coordinator budgets, rate-limit retry and staged report
generation are documented in [Research generation budgets](research_generation_budget.md).
New Plans use the configured `RESEARCH_MODEL_TOTAL_TOKENS` for `budget.max_tokens`;
existing approved Plans retain their saved mode/cap. Coordinator API additions
are specified in the Local Deep Research section above.


## Answer claim display extension (2026-10-20)

`ChatResponse.answer_claims` is a default-empty list for successful bound evidence
answers. It is not the private model envelope or MiniCheck report:

```json
{"answer":"Alpha is complete.[1]","answer_claims":[{"claim_id":"claim_1","text":"Alpha is complete.","start":0,"end":18,"supports":[{"citation_id":1,"quote":"Alpha: complete"}]}]}
```

`start`/`end` are Unicode code point offsets in the final answer, end-exclusive.
Citation IDs are remapped by exact source identity after citation pruning and
renumbering. Each quote is the validated original fragment. Original-image supports
use `quote=null`. Citation titles supply document names. The SSE `answer-claims`
event carries the list after successful answer validation. Failures do not release
annotations. Web saves and streams the separate `data-answer-claims` message part
after its existing current-source and durable-write checks; browser-supplied
annotations are never used for generation. Plain answers, older saved messages and
Research outputs without these bindings retain their existing rendering. No model
request or migration is added; full verification inputs/verdicts remain private.


2026-10-20 V5 presentation correction: answer generation explicitly favors natural
prose and separate Markdown bullets for multiple requested aspects. Declared
assertions alone are underlined; presentation text stays ordinary. Full-character
coverage has been removed. The private binding report records
`claim_completeness=model_selected_not_verified`: source binding and MiniCheck of
declared claims do not prove that every factual assertion was extracted. The
public display schema and all native access/version/hash checks remain unchanged.

## Discovery v3 contract preparation

The opt-in internal protocol research.discovery.v3 is defined in contracts_v3,
contract_artifacts_v3, contract_adapter_v3 and contract_journal_v3. It has no new
public route or default runtime selection in stage one. Existing API schema
versions remain readable. Callers supply server-owned target, identity, source
version and authorization context. Stage-one SQLite journals support isolated
replay. Production integration must provide worker fencing, source-native checks,
shared job budgets and transactional publishing before enabling new tasks.

## Discovery v3 rollout

Set RESEARCH_DISCOVERY_V3_ENABLED=true in the Agent API and Research worker
process environment to select v3 for newly created enterprise Research jobs.
The job stores protocol_version, and dispatch and recovery select the stored
version. Legacy rows default to research.discovery.legacy. Disabling the
setting changes selection for new jobs; existing v3 jobs keep their protocol.
The progress response exposes protocol_version, accepted_targets and
failed_target_id as additive fields. Existing signed-session, CSRF, source
Reader and report routes remain the public entry points.
