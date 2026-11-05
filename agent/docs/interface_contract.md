# Web-Agent Interface Contract

2026-11-05 Thinking update: default Thinking/auto no longer depends on MiniCheck.
Current source access and exact quote binding still gate release; internal
verification records identify `source_binding_only` / `not_evaluated`. Chat,
citation, Reader and trusted Memory DTOs are unchanged. Lightweight retrieval uses
the existing registered search/catalog/read functions over the configured SQLite
index and matching projections.

2026-11-05: shared model settings are administrator-only at the BFF. Test/save
require an explicit key on provider-host changes; text connection tests reject
empty responses. Save updates both chat modes and optionally persists through
`LLM_CONFIG_PATH`. See [configuration](../../docs/access-evidence/model-api-configuration.md).

2026-11-05: the opt-in lightweight profile changes enterprise storage/query
inference to SQLite/sqlite-vec, FTS5 and offline ONNX. Public DTOs are unchanged.
The server-only `CLAIM_SEMANTIC_VERIFICATION_ENABLED=false` policy records
`source_binding_only` / `not_evaluated`; native permissions, current versions/hashes,
exact bindings and source Reader checks still apply. No semantic claim is made.
See [configuration and deployment](../../docs/access-evidence/lightweight-retrieval.md).

2026-10-23: optional caches store raw BFF Memory, enterprise candidates, hot
projections and versioned templates/dictionaries. Current identity, ownership,
permissions and source hashes remain checked; internal DTOs are unchanged.
See the [cache contract](../../docs/scaling/redis-content-cache.md).

2026-10-22: opt-in shared mode adds durable Chat/Research execution, Redis session
revocation, atomic admission and resumable BFF SSE. Internal execution headers
`X-Execution-ID/Fence/Token` propagate only on authenticated server requests;
current identity/source permissions and version/hash gates still run. Agent APIs
do not accept browser authorization contexts. Local mode keeps existing streaming
behavior. Exact paths, migration and failure handling are in the
[multi-instance contract](../../docs/scaling/redis-multi-instance-runbook.md).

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

2026-10-20：Fact 实现已移除，包括提议、确认、撤销、固定命令召回、API、界面、配置开关和模型上下文。当前会话记忆只包含 Snapshot 与 Tail；Topic 摘要独立保留。历史 Fact 设计与迁移仅供追溯，现存 `memory_facts` 表不再由应用读写，本次不清空运行数据库。Web 与 Agent 必须同步更新；旧 `facts` / `fact_proposals` / `recall` 字段不再属于内部契约。

2026-10-19: the internal [verification context constructor](verification_context.md)
prepares bound claim/source inputs for online Thinking MiniCheck. Its output
and verdicts remain private; only an accepted answer is released.

Independent visual-model inference is removed (2026-10-15): no local VLM loader,
worker, `inspect_attachment` tool or private `/v1/attachments/{id}/inspect` route.
`LOCAL_VISION_*` / `ATTACHMENT_VISION_*` settings and the dedicated vision
requirements file are removed. OCR/text/table parsing remains available;
Fast's authorized original images still join the user's configured multimodal
answer request. Legacy `vision_status` database fields remain for compatibility,
without a model execution or status-transition service.

2026-10-15 implementation: [Fast / Thinking mode contract](chat_mode_contract.md)
defines Fast as original-query retrieval plus deterministic file/source tools
and one answer-generation call. Images requiring visual understanding join
that same multimodal request; no separate vision-generation call is allowed.
JSON and SSE share that pipeline in `agent/chat/fast.py`.
Thinking starts with the original question and permitted native tools in one
budgeted Agent loop. Clarification, rewriting and strategy live in the Prompt;
no separate intent/preparation/route/completeness model runs. Every failed or
successful model/tool attempt shares request limits. `auto` aliases Thinking.
JSON and SSE use this same loop; no implicit switch to Fast occurs.

Thinking evidence expansion (2026-10-15): after TopK results the model can select
`find_documents` for a document catalog, then `get_document(doc_ids=[...])` for
batch full-text reads. Empty/low-score results do not trigger a rule-based search
retry. MiniCheck runs after exact claim/source binding. Unconfirmed assertions return
privately to the Agent, which may obtain evidence or regenerate within budget. Catalog metadata is never body evidence;
current per-document access, version/hash checks and execution budgets still apply.
`auto` is a compatibility alias for Thinking; omission still defaults to Fast.
Fast has one provider attempt, no model fallback/repair/title generation, and
the BFF skips post-turn Memory compaction for Fast requests.

Fast's optional internal `retrieval_sources` selects source kinds, never identity
or grants. Explicit selections and selected files are mandatory; omitted source
preferences search available contexts without requiring an empty optional personal
library. Enterprise search uses `search_direct` once without scope heuristics or
adjacent-section expansion. Fixed file tools read persisted OCR/text and original
images, excluding independent `vision_analysis`. Images require a multimodal Fast
model plus `FAST_MODEL_SUPPORTS_IMAGES=true` (default false); otherwise `unsupported`.
`FAST_CONTEXT_MAX_CHARS` defaults to 12000.

Original image citations add `content_kind=file`, with file SHA-256 and evidence
version; default `excerpt` retains existing text checks. The BFF/Agent and saved
Reader recheck current scope, version and hash. Reader content URLs carry
`expected_hash` and `expected_version`, validated again by private storage.

Private files (2026-10-15) use `AGENT_BASE_URL/private-files` and the existing
server-side `ATTACHMENT_INTERNAL_SECRET`, replacing `ATTACHMENT_SERVICE_URL`.
Conversation uploads also allocate an owner-private library version, reuse the
persisted parse for ingestion, and activate asynchronously through Web's existing
version CAS. Browser identity, CSRF, current permissions and source hashes remain
mandatory. Temporary attachments no longer build a second vector index.

Current access/lineage contract (2026-10-09): [integration guide](../../docs/access-evidence/access-evidence-integration.md). Browsers use session-authenticated same-origin BFF routes, not a public Agent URL/token. Source permissions are rechecked for retrieval, model calls, release and stored history/Memory/Reader. `evidence.provenance.v1` is part of the response; unknown/stale lineage is not trusted.

## Live Chat

Pure-dialogue Fast streams actual answer-model deltas through the Agent and
authenticated BFF. Thinking/Auto buffer candidates and release only final accepted text. Each release boundary rechecks current source permissions,
versions and hashes; no positive authorization result is cached between batches.
`source` carries provenance, `answer-start` resets a draft, `token`/`reasoning`
carry model output, and optional `answer` replaces a draft after quality repair.
The Web displays checked drafts using transient `data-answer-preview` events.
Only the final verified answer is persisted. Failure clears the preview; history,
Memory and citation Reader continue to use the saved answer and its lineage.
Specialized quality gates may withhold text until their validation completes.
Fast and Thinking evidence answers buffer generated text and reasoning before
binding, citation and current-source validation. The same model call produces a
private JSON envelope (`response_format={"type":"json_object"}`;
required `answer`, `claims[].text`, `supports[].citation_id`, and verbatim `quote`
or original-image `image_region`). The V4 body is independent of claim order;
claim text must match body substrings exactly. The server resolves character spans,
rejects overlapping claims/unbound citation markers and inserts missing citation markers.
Repeated identical text binds every occurrence. It preserves body layout and order.
V5 permits nonfactual introductions, labels, headings and transitions outside claims.
The Prompt asks for natural multi-aspect answers in Markdown bullets. Claim
completeness is model-selected and not proven by binding; MiniCheck grades declared
assertions only.
Self-scores are absent. Missing/invalid bindings, forged excerpts
reject the candidate. Abstention is `{"answer":"","claims":[]}`; claims-only or
nonempty body with no claims is invalid. There is no extra model call.

The request-local report records answer/source spans and source identity.
Its `valid` field indicates binding integrity, not factuality; it explicitly
reports `validation_kind=binding` and `semantic_validation=not_performed`.
No full private envelope/report is sent in HTTP, SSE, diagnostics or saved messages.
The accepted answer now also carries an explicit display-only `answer_claims`
projection: final-body Unicode code point spans and quote/citation bindings.
This user-requested extension powers bold clickable assertions, quote/document-title
dialogs and existing message-bound Reader links. See [mode contract](chat_mode_contract.md#clickable-answer-claims-2026-10-20). Thinking candidates must pass both
binding and MiniCheck. Rejection feeds the same bounded Agent loop; exhaustion
after rejection returns quality_validation_failed. Unavailable local weights
return tool_error, without an unverified fallback. Fast still makes at most one generation call.
Unused references are pruned and valid markers renumbered with source identities
preserved. Failures emit `done.status=quality_validation_failed` and empty text.
Fast does not fetch extra table/section context to repair answers.
When knowledge retrieval is disabled and no private attachment workflow is
requested, models use the checked Memory view. Thinking/Auto still use the
same bounded controller and tool-free final-answer phase. Fast uses its configured answer model; Thinking/Auto use the Thinking model.
The default application container preserves those configured model choices.

## Local Deep Research

Local Research development explicitly uses `RESEARCH_DEVELOPMENT_MODE=true` and
loopback `HOST`: all catalog files are authorized to enabled signed-in users.
Production leaves the flag false and retains native ACL checks. The browser
cannot choose this policy. Ownership, source version/hash and reviewer release
gates apply in both modes. `finding_count` replaces new claim-generation counts;
historical claim fields remain readable. The old sequential runtime and
frontend executable Mock are removed; all execution uses the harness below.

Production enterprise jobs now use `execution_mode=coordinator`: question plus
complete authorized file catalogue → plan → human edits/approval → parallel
explorers → coordinator draft → independent Reviewer → fresh repair agent on
rejection → fresh review → coordinator release check. The main agent cannot call
exploration tools. Existing saved plans without the field parse as `legacy` for
historical reads only; their runtime is removed. New execution requires a new
approved harness job, never a silent conversion of old approval.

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

Plans add `source_files` and budgets `max_parallel_agents`, `max_review_rounds`
and `max_agent_iterations`. Snapshot adds nullable `team` with role outcomes,
draft metadata/review status, review corrections and durable token consumption.
Final reports add `revision`, `review_status`, `review_id` and
`coordinator_approved`. Only a completed Job with a passed exact draft hash and
main approval exposes the final coordinator report. New progress stages and
review/revision events are detailed in the
[team architecture](research_team_architecture.md). Active coordinator jobs can
be cancelled; shared execution token/tool/time caps survive restarts.

Local Deep Research is separate from Chat and must be manually started.

The Web client sends `source_scope: {all_documents: true}` by default, without
requiring document selection. Omitted/empty scope has the same API meaning.
The authenticated server resolves all readable enterprise Confluence documents
to explicit IDs before planning; approval freezes the source versions/hashes.
Current permissions and source versions are still checked on every subsequent
use. UI labels, plan instructions and lifecycle messages are English.

```text
POST /api/research/jobs
GET  /api/research/jobs/{research_id}
GET  /api/research/jobs/{research_id}/plan
POST /api/research/jobs/{research_id}/approve
POST /api/research/jobs/{research_id}/cancel
GET  /api/research/jobs/{research_id}/report
GET  /api/research/jobs/{research_id}/progress
GET  /api/research/jobs/{research_id}/events?after_event_id={event_id}&limit={limit}
```

`POST /api/research/jobs` durably creates a Job and immediately returns it with
`status=created`. The Web client polls the Job endpoint until
`awaiting_approval`, displays the current Plan, and approves using both
`plan_version` and `manifest_hash`. A stale version or changed source snapshot
returns HTTP 409. The final execution status is `completed`, `failed`, or
`cancelled`; a completed report separately declares `complete` or `degraded`.

This API does not accept Web URLs. The Worker can only search and read document
IDs frozen into the approved `SourceManifest`.

Current Research scope is enterprise Confluence only. A manifest freezes content, not permission: native mapping and local/native ACL must still allow it. Creation requires trusted `X-User-ID`; resources belong to that creator. Other users get 404; revoked sources, unavailable permission checks or version drift block report/progress/events/trace/source access. Worker search/read uses the shared enterprise Toolset and requested retrieval mode.

The Research detail page polls `GET /jobs/{id}/snapshot?after_event_id=...`
for Job, progress and incremental events together. Each response rechecks current
identity, local/native permissions and frozen source versions once for the entire
response; no authorization result is cached between polls. Scheduled polls wait
five seconds after the previous response (longer in background tabs). Responses
from a superseded polling generation are discarded. Native checks
use at most 16 parallel reads within each boundary. Plan/report/Reader requests
retain their own current authorization checks.

Individual read endpoints remain available:

- `GET /jobs/{id}` for lifecycle controls;
- `GET /jobs/{id}/progress` for the authoritative percentage, stage timeline,
  task states, counts, and safe terminal error;
- `GET /jobs/{id}/events` with `after_event_id` for recent incremental activity.

The frontend must render `progress_percent`, `stages`, and `tasks` as returned;
it must not infer a second state machine from Job status or array position.
Polling stops when `status` is `completed`, `failed`, or `cancelled`.

### Research conversation commands

`POST /api/research/jobs/{id}/messages` accepts `{ "message": "采用来源 2" }`
for an existing report returns `action=clarify` and explains that a report
correction requires a new approved research job. The old direct conflict-choice
rewrite path is removed; saved historical reports retain their original content.

Coordinator-reviewed reports reject direct conflict-choice rewrites; request a
new approved job so the changed artifact receives independent review.

Conflict-choice immutability and preservation of saved quality limitations are
covered by `test_research_control_plane_api.py`.

## POST `/api/chat`

Request:

```json
{
  "query": "What features are required for project Q1?",
  "session_id": "optional-session-id",
  "top_k": 5,
  "filters": null,
  "stream": false,
  "retrieval_mode": "hybrid"
}
```

Fields:

- `query`: required user query.
- `session_id`: optional conversation identifier.
- `top_k`: number of retrieval results; defaults to `5`.
- `filters`: optional retrieval constraints.
- `stream`: whether streaming output is requested.
- `retrieval_mode`: `vector`, `bm25`, or `hybrid`; defaults to `hybrid`.

Thinking may supplement TopK results by calling `find_documents` for an
authorized document catalog and `get_document(doc_ids=[...])` for batch full-text
reads. The catalog supports optional query/filter and offset pagination; batch
reads return complete parsed content and citation chunks for up to 20 documents.
Catalog metadata is not citable evidence. Chapter-navigation tools and private
outline/search-scoped service routes are removed;
legacy QueryPlan structural fields do not enable a Toolset navigation route.
Fast remains original-query retrieval plus one generation. Current ACL, native
permissions, source versions and hashes remain mandatory for every document.

## ChatResponse

```json
{
  "trace_id": "trace-xxxxxxxx",
  "status": "success",
  "answer": "Answer content [1]",
  "message": "",
  "citations": [],
  "chat_title": null
}
```

The public response schema has six fields: `trace_id`, `status`, `answer`,
`message`, `citations`, and optional `chat_title`. Execution details,
exploration coverage, and tool traces remain internal and do not enter JSON or
SSE payloads.

Wiki navigation remains quarantined. No runtime intent classifier/router exists.
The legacy QueryPlan DTO remains accepted, but intent, rewrite and strategy
hints do not dispatch execution. Server source constraints still bind all tools.
See [mode contract](chat_mode_contract.md) for budgets and release conditions.

## Citation Fields

- `citation_id`: citation number starting from `1`.
- `title`: document title.
- `source_url`: optional source link.
- `doc_id`: document identifier.
- `chunk_id`: stable chunk identifier in
  `{doc_id}_chunk_{zero_based_index}` form. Agent normalizes the legacy
  `{doc_id}::chunk_{index}` Tool Layer form before returning it to Web.
- `score`: retrieval score.
- `snippet`: document excerpt, defaulting to the first 120 characters of
  `chunk_text`.

## Status Values

- `success`：成功。
- `clarification_required`：问题存在歧义，`message` 中返回 Agent 的澄清问题。
- `agent_limit_reached`：达到最大迭代数或重复工具调用阈值后安全停止。
- `tool_error`：非检索工具不存在、参数无效或执行失败。
- `invalid_query`：问题为空或无效。
- `no_relevant_context`：知识库没有足够上下文。
- `retrieval_error`：检索服务异常。
- `llm_error`：模型服务异常。

- `success`: request completed successfully.
- `clarification_required`: the query is ambiguous; `message` contains the
  Agent's clarification question.
- `agent_limit_reached`: execution stopped safely after reaching an iteration
  or repeated-call limit.
- `tool_error`: a non-retrieval tool is missing, receives invalid arguments, or
  fails during execution.
- `unsupported`: the request is outside the current capability boundary.
- `invalid_query`: the query is empty or invalid.
- `no_relevant_context`: the knowledge base contains insufficient context.
- `retrieval_error`: the retrieval service failed.
- `llm_error`: the model service failed.

## Error Response

```json
{
  "trace_id": "trace-xxxxxxxx",
  "status": "invalid_query",
  "answer": "",
  "message": "Please enter a valid question.",
  "citations": []
}
```

## Web Handling

- For `status == success`, display `answer` and `citations`.
- For `status == clarification_required`, display `message` and allow the user
  to reply under the same `session_id`.
- For other non-success statuses, display `message` and do not display the empty
  `answer`.
- Include `trace_id` in logs and issue reports.
- Match citation markers such as `[1]` and `[2]` by `citation_id`.

Models may emit duplicate parallel calls in one response. Agent deduplicates
semantically identical calls within that response; the repeated-call limit is
reserved for an identical call repeated across model turns.

## CP2 Conversation Rules

- `session_id` identifies a request conversation but does not make the Agent
  retain or retrieve history.
- Public `/api/chat` requests are stateless across requests. For multi-turn
  context, the authenticated Web/BFF sends the trusted `memory_context` with
  every internal chat request.
- Persistent Memory storage, history loading, and compaction remain Web/BFF
  responsibilities; the Agent creates a bounded request-local view only.
- Agent public response fields remain unchanged. Iteration counts and tool
  traces stay in internal Agent run summaries and logs.

### Browser integration regression (2026-10-05)

The dated regression notes below describe historical implementations. Their Fast
planning, model routing, retry and repair behavior is superseded by the
2026-10-15 mode contract above; historical test results are not new acceptance.

The Fast streaming route calls the current `SearchTool.search(query, top_k,
mode, filters, trace_id)` contract. It forwards the intersection of requested
sources and the user's authorized document IDs, preserves an explicitly empty
allowlist, and skips retrieval when knowledge base retrieval is disabled.
English questions request English answers and titles. Both streaming modes
clarify an unspecified latest architecture before calling the model.

Research conversation commands accept English `approve` and `cancel` as well
as the existing Chinese commands. Follow-up generation uses the job's report
language; a model service failure is reported separately from insufficient
frozen evidence. Frontend research conversations and response actions allocate
message sequence numbers atomically, so the question, report, favorites and
history can be restored after reload.

The 2026-10-06 browser pilot additionally checks that English fallback titles
use the query directly, without a second model request delaying the SSE done
event. Frontend report citations preserve the prose after inline markers;
chat edit/regenerate uses the message ID in the route and chatId in the body.

### Answer-quality regression (2026-10-06)

Fast streaming now uses bounded retrieval planning for complex questions,
discovers candidate documents through `find_documents` within the hard source
filters, and prefers module/period title matches for each comparison target.
Evidence from targets is interleaved and deduplicated (at most 20 chunks), so
one target cannot consume the whole context. Explicit empty scopes and user
authorization remain authoritative. English titles are generated separately
from the streamed answer to avoid exposing TITLE metadata.

Research follow-ups receive the existing report plus its frozen excerpts;
report references and arithmetic can be resolved without adding new sources.
Citation numbers must belong to the actual report citation set, including
non-contiguous numbering. An unspecified latest architecture returns only a
scope clarification with degraded quality status, without raw candidate history.
English synthesis rejects Chinese narrative and marks failed synthesis degraded
instead of granting complete quality to a raw fallback. The evaluation rubric
also checks exact module/period numbers and unsupported causal/readiness claims;
workflow completion and model scores do not replace factual acceptance.
Historical limitations are labeled by date; later status remains unverified
unless newer evidence confirms it. The frontend persists the streamed RAG tool
output with the assistant text, and renders citations as inline components,
preserving source access after reload.
Short discovered documents are read completely through `get_document` when
they fit within eight chunks, retaining limitations below the top search hits.
Report synthesis uses the same proxy-aware requests transport as regular QA,
retries transient connection failures once, and does not retry deterministic
HTTP rejection. Dated source snapshots without a shared explicit fact scope
are not treated as simultaneous numeric conflicts; same-date conflicts remain
detectable. Follow-up context also includes the original research question.
Before publishing a model-written report, a separate model call audits each
cited claim against the frozen excerpts and checks coverage of the requested
facts. It distinguishes proposed work from completed work and historical
limitations from current ones. A failing audit permits one bounded local repair and
re-audit; persistent defects, malformed verdicts or unavailable validation
produce a degraded English retry notice instead of publishing the unchecked
draft. This adds one general audit call; completion/pending/persistent-status
claims receive a focused status audit when the general audit passes. A local
repair is followed by the same checks, so validation can add up to five calls;
the same configured provider and model are used without expanding source scope.
Grounding repair uses validated JSON edits targeting numbered factual paragraphs
or unique legacy substrings, preserving the rest of the draft; it cannot rewrite
the full report or headings. At most two local repairs are attempted, and each
patched draft must pass structural and grounding checks again.
The audit permits faithful paraphrase, ordinary typo normalization, arithmetic
and comparisons scoped by period/component; it flags material factual defects
rather than requiring every deduction to occur verbatim in a source. Literal
technical IDs and file paths remain exact constraints.
Structural validation also rejects answers to explicit change-calculation
requests that omit numerical differences. Compact retry prompts retain the
same scope and planned-versus-completed constraints as the initial prompt.
English reports use three concise sections (summary, evidence/analysis,
limitations/uncertainty), avoiding compulsory conflict sections that encourage
unrequested expansion. Chinese reports retain their existing five sections.
Qwen report/audit/follow-up requests use the provider-compatible
`enable_thinking` boolean, normally defaulting to false for evidence synthesis.
An explicit enabled thinking mode or payload override is preserved; unrelated
model requests receive no extra provider parameter.
Qwen3 quality audits use bounded reasoning (`thinking_budget=1024`) unless
thinking is explicitly disabled. Qwen Flash synthesis/repair uses a 2048-token
reasoning budget and quality audits use 4096; the response limit reserves room
for the final content as well as reasoning. Explicit disabled mode is respected.

English comparisons explicitly asking to compare dates select short, exact
earlier/later source statements instead of freely inferring current capability
gaps. Selection validates citation identity, snapshot ordering and literal source
content, allowing whitespace-only differences. Event dates in document titles
are distinguished from snapshot dates; later repair actions stay planned work.
An unverifiable selection returns a degraded report, not an unchecked draft.
For English Fast comparisons asking for remaining limitations/constraints,
citations and reasoning can stream while answer tokens are buffered until
quality validation completes. Long-document hits retain snapshot dates even
when their full content exceeds the bounded read window. `Citation.version`
remains an integer version; the snapshot date is internal retrieval metadata.
If validation fails, `done.status` is `quality_validation_failed` and the visible
English response explains that the comparison needs review. No failed draft is
stored as the conversation answer.
Conversation events retain their existing 500-character progress summary in
`message` and additionally persist the full user/assistant body in
`payload.content`. The interaction response also returns the complete answer.
Conversation rendering/copying uses `payload.content`, falling back to `message`
for older events. Long answers and questions no longer fail event validation.
Legacy oversized conversation rows committed before validation are read with
the same summary/body split, so an earlier failed request cannot prevent job
history from loading and its saved answer remains accessible.

### English evidence validation (2026-10-07)

Fast answers to recorded-goal-status and Python-file questions are also buffered
until evidence validation completes. A blank Current Status cell is reported as
`not recorded`; repeated goal IDs are bound to the goal name in the same row.
Table headers in another frozen chunk may supply the column schema, including
headers immediately following `Source excerpt:`. Python-file lists exclude
non-Python paths. Failed validation uses the existing
`quality_validation_failed` status and publishes only the review message.

For multi-document narrative research, the first verified read per selected
document preserves its ranked discussion/action-item locator. Canonical opening
chunks take priority for lifetime/sprint-aggregate questions; a missing selected
document can receive an explicit bounded `source_scope_read` observation.
Search results remain observations until an original read verifies the evidence.
The manifest allowlist, candidate limit and task action budget still apply.

Same-release, same-effective-time enabled/disabled records remain a conflict
even when their export dates differ. Reports quote both records, remain
`degraded`, and request authoritative evidence rather than selecting a winner.
Bounded JSON calls on Qwen/DeepSeek use `enable_thinking=false` by default;
an explicit enabled setting is preserved. Translation-only Qwen-MT models do
not support this project's system-message research contract.

Fast streaming retries transport failures only before any answer content has
been emitted. An empty completed stream is treated as a transport failure.
After two empty streams, the same model may supply a non-streaming answer;
the existing evidence validation still applies. A partial answer is never
concatenated with a retry. HTTP quota failures are not rescued by this path.

2026-10-08: A malformed binary grounding confirmation receives one bounded
retry against the same candidate and actual source; only a JSON boolean is
accepted. Goal-status summaries are also checked against their own explicit
table when they state a Finished count out of the table's total. These checks
do not replace source grounding or infer blank goal statuses.

The shared runtime client also defaults compatible Qwen3, Qwen Flash/Turbo
and DeepSeek calls to non-thinking mode when no thinking preference is set.
This covers Fast answers that reuse the main client because the model IDs
match. Explicit client and global enabled preferences remain honored.

English scope comparisons may include the logical distinction between the
complete system and its narrower component, without adding delivery facts.
The full system cannot inherit a component goal's recorded status. Missing
audit quotations are checked against the real cited source, not accepted as
proof by themselves. Citation checks strip heading lines without discarding
adjacent factual paragraphs. Uncertain dated comparisons retain verified
pending repair actions and do not present them as completed.

Unambiguous literal goal-status claims may be verified directly against the
actual cited goal row. Duplicate IDs require a matching goal name, and blank
statuses remain not recorded. Candidate report tables are never source proof.
After two local grounding repairs fail, synthesis may make one fresh report
attempt using the same frozen evidence. Both structural and grounding checks
must pass before this replacement is published; otherwise the report degrades.

Combined feature-plus-fix minima cannot be rewritten as feature-only minima.
Goal-status paragraphs must cite an excerpt containing the supporting status
row. Unqualified repeated goal IDs remain separate named rows. Goal ledgers
are derived from the supplied frozen table, without inferring empty statuses.
Literal lifecycle aggregate claims can be verified without a semantic model
when the module key matches, the complete sprint summary sums to the stated
lifetime total, and any activity count or busiest-sprint maximum agrees.
Malformed audit citation numbers are recovered only from a unique exact
quotation in an actual source; invented or ambiguous quotations are rejected.

If two anchored audit responses are malformed, one independent full-source
verification may return a strict JSON boolean. False remains a quality defect;
string booleans, malformed output and truncation fail closed. Deterministic
domain checks still apply before this verification.
Invalid local edits preserve the candidate for bounded fresh recovery instead
of being treated as successful corrections. Sprint comparison tables may gain
multiple citations only when every column matches its module's complete source
summary and every row value matches. Conflicting summaries and wrong cells
remain unsupported.

English status-only questions use the actual named goal rows, preserving
duplicate identifiers and empty status cells. The model translates names only;
it cannot provide the recorded status. Lifecycle comparisons can join metadata
and complete sprint tables across chunks of the same document, with citations
to both parts. Conflicting summaries, cross-document joins and wrong arithmetic
remain unsupported. Fast lifecycle answers pass this validation before tokens
are published. Research summary retrieval considers the original objective even
when the planner rephrases its task questions.

Compound Deep Research capability reviews keep literal meeting observations,
recorded goal states and pending action items in separate sections. A finished
goal is not evidence that its implementation was demonstrated. English source
passages with truncated leading words are omitted from these sections. Original
reads include two adjacent chunks on each side, with overlap removed, to retain
whole observations and tables at chunk boundaries.

Complete Skills System exclusions and narrower registry/skill goal rows have
separate source citations. A requested target week is copied from the goal row
and labelled as planning, never completion. Planners preserve a combined
feature-plus-fix minimum; plans that convert it into a feature-only minimum are
rejected. Arithmetic in reports and follow-up answers uses plain readable text.

The Web report export route is `GET /api/research/download?researchId=...`.
It requires a session and ownership of the registered research conversation,
then forwards the same user identity and a server-held Agent token to the
persisted report endpoint. It returns a private, non-cacheable Markdown
attachment with a sanitized filename. The browser receives no Agent token.

Sprint comparisons cite each period's own recorded module counts and both
sources for arithmetic differences. Master module statuses are copied from the
overview table; summed module attribution is separate from unique project
commits. Requested commit identities use the matching module and sprint, without
substituting a Master project total. Missing operational SLA measurements mean
unknown, never failed SLA or zero incidents. Recorded Confluence URLs identify
original sources but do not establish live external accessibility. Fast and
research answers retain that limitation. Fallback plan acceptance targets remain
within the schema limit even when source titles are long, and persisted plans
must validate when read back.

The 2026-10-08 repeat evaluation additionally requires canonical header reads
for total-commit comparisons, rather than counting chronology entries. Fast
answer validation preserves each citation's original URL and read locator.
The locator denotes the verified read anchor and may include adjacent context;
it does not assert the first occurrence of a commit. A latest-delivery question
restricted to one weekly report explicitly states that later sprints cannot
be confirmed. Provider quota failures during buffered validation are surfaced
as provider errors rather than answer-quality rejection.

Evaluation continuation follows explicit case/group/repetition coordinates.
Changing a model does not restart completed tests. The benchmark's optional
`--completed-coordinates` JSON list skips completed coordinates, preserves their
original provenance, and writes only newly executed run envelopes. Reports
identify the actual model per run; a cross-model continuation is not labelled
as a same-model repeat benchmark. Only failed or repair-affected coordinates
require targeted reruns. Missing quality judgments can be completed against
saved real answers without repeating product calls.

Research model budgets and staged report generation: see
[Research generation budgets](research_generation_budget.md). Partial sections still
require complete report structure, citation and source-grounding validation before release.
