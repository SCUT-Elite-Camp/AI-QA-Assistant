# Fast / Thinking execution contract

Current implementation: 2026-10-19. Each mode owns its flow. Shared source
selection, Memory, tools, bindings and permissions do not select a mode.
Omission defaults to Fast. Explicit Fast and Thinking keep their pipeline. Auto
selects one pipeline before retrieval or generation using the request shape,
enabled source types, trusted plan signals and question complexity. Focused facts
and direct dialogue can use Fast. Multiple source types, comparisons, contextual
follow-ups and uncertain knowledge questions use Thinking. Auto adds no provider
request. Neither pipeline starts Research or retries in another mode.

The optional Agent response and SSE `done.diagnostics` record `requested_mode`,
`effective_mode`, `route_reason`, `stop_reason` and a bounded `error_code`.
Use `trace_id` to correlate the server-side budget and LLM metrics. Provider
usage is counted only when reported. Controlled benchmark instructions and
results are in the [mode comparison](../../docs/testing/quality/adaptive-chat-routing-20261208.md).

2026-11-23 local Docker regression: Thinking source projection now fits the actual
JSON-serialized model request, including nested escaping. Recent search excerpts
take priority over older full reads; a later explicit full read takes priority
again. Whole source text, reference identity and release checks are preserved.
BM25 now indexes decoded document titles as well as chunk text; existing indexes
need an explicit local rebuild, without changing authoritative source bodies.
Budget/context tests and BM25 tests passed. The July 13 presentation-duration
case remains NOT PASSED end to end: model quotes repair the legacy source's
`cu` + line break + `t` into `cut`, violating exact binding. The recorded raw
`.doc` under `data-persistence/data/raws/` is absent from this checkout. Obtain
the original export and reparse through the pipeline; do not disable validation
or mark a failed answer successful. Generic prompt-only experiments did not
resolve this and were not retained. Default Thinking also still requires the
separately installed MiniCheck weights. No broad answer-quality acceptance is claimed.

## Fast

Identity/source checks → trusted Memory → resolve explicit follow-up references
when possible → deterministic source/file tools → one answer request using the
original question → binding/citation/source checks → release.

- Follow-up resolution is deterministic. Unclear references retain the original
  retrieval query. No general expansion, planning, model tool selection,
  generation repair or title generation. One HTTP attempt, no model fallback.
- After a durable answer, Web can request rule-based snapshot compaction with
  persistent Memory enabled. Compaction uses no generative model call.
- Enterprise retrieval uses `search_direct`; Personal Library stays owner/KB
  scoped. Trusted `retrieval_sources` selects source kinds, never grants.
  Selected files and explicitly selected sources are mandatory. An empty
  optional default library does not substitute for or block enterprise evidence.
- Files use persisted parsing/OCR and tables. Original images join the same
  final multimodal call, excluding independent `vision_analysis`. No independent
  visual model runs. Unsupported configured image models return `unsupported`.
- `ANSWER_FAST_MODEL`, `ANSWER_FAST_MODEL_THINKING`,
  `FAST_MODEL_SUPPORTS_IMAGES=false`, `FAST_CONTEXT_MAX_CHARS=12000` configure
  the fixed Fast model and input capability. Deterministic retrieval/reranking
  computation is separate from generative model calls.
- Empty required evidence ends without generation. Malformed model output,
  tool calls from the answer model, invalid bindings or citations fail without
  another generation. Source authorization/version failures remain fail-closed.
- Evidence JSON is buffered and validated before a `token` is released.
  Pure dialogue without evidence can stream provider deltas.

## Thinking

Two successful, distinct, same-scope enterprise lookups with no usable evidence
or catalog/read progress produce a source-limited abstention. A bare arithmetic
request with only enterprise sources enabled can abstain before model calls.
Tool failures and permission failures do not count as empty lookups. A stalled
repeat with citable evidence or the last available generation call can use a
tool-free closing attempt. This attempt favors whole excerpts across distinct
documents, reports unsupported parts, and passes the same binding and release
gates. Rejected drafts are private, and the same budgets still apply.


```mermaid
flowchart TD
    Q[Original question + permitted tools + verified history] --> A[Agent decision]
    A -->|native tool calls| T[Guarded search / catalog / batch full read]
    T --> A
    A -->|clarify| C[Return clarification]
    A -->|insufficient| I[Return insufficient evidence]
    A -->|answer| G[Same model, tools closed, grounded generation]
    G --> B[Exact claim / quote / source binding]
    B -->|valid| M[Local MiniCheck]
    B -->|invalid| F[Private rejection feedback]
    M -->|unconfirmed| F
    F --> A
    M -->|supported| R[Current source + citation checks, release]
```

- The **first model request** contains the original question, actual permitted
  native tool schemas, verified conversation history and trusted scope. There
  is no preliminary classifier, rewrite, plan or compulsory retrieval call.
- The Prompt owns ambiguity clarification, reference resolution, search query
  rewriting/splitting and strategy selection. Old intent classifiers, semantic
  source heuristics, policy routers, completeness/repair models and rule-based
  answer extractors are absent from this flow.
- Control responses always use native functions: source tools, `prepare_answer`,
  `ask_clarification(question=...)`, or `report_insufficient(reason=...)`.
  Control actions are registered schemas, must appear alone in a turn, and do
  not perform source IO or consume tool IO allowance. They consume model budget.
  The controller uses `tool_choice=required`; no JSON control content is mixed
  with native calls. Final claims JSON is generated in a separate tool-free call.
- The Agent may inspect `find_documents` (optional query, offset pagination)
  and batch `get_document(doc_ids=[...])` after insufficient TopK, or read known
  permitted IDs directly. The read tool still returns complete parsed bodies
  and exact source chunks; catalog metadata alone is never answer evidence.
- A request-local pool retains full original results and lineage server-side.
  Model views contain complete bodies once, with reference offsets or exact
  quote scopes when parsed chunks are noncontiguous. Complete excerpts are
  used when a body does not fit. Source prose is never silently truncated.
  Catalog/actions/omission counts also consume context space.
- Every actual tool execution is counted, including duplicates. Repeated
  equivalent calls are stopped at `MAX_REPEATED_TOOL_CALLS`. Native calls in
  one response execute in order under the same allowance.
- Request filters constrain every enterprise search/catalog/read. Models can
  narrow but cannot widen explicit document selections. Personal and attachment
  tools retain trusted request-local owner/KB/file contexts. Explicitly required
  source types must have actual current evidence before answer generation.
- Wiki tools remain unavailable even if registered. No old exploration branch,
  keyword complexity route or question-specific automatic reread remains.

## Private answer protocol

Both evidence answer models generate an independent `answer` plus private
`claims` in the same final call. Protocol V5 asks the model to first write a
natural answer, then extract its factual assertions. Multi-aspect questions use
separate Markdown bullets with clear line breaks; brief introductions, headings,
labels and connective prose remain ordinary answer text. Simple questions may
receive one concise sentence. The answer must not become an extraction checklist.

```json
{"answer":"Here are the details:\n\n- Status: Alpha is complete.","claims":[{"text":"Alpha is complete.","supports":[{"citation_id":1,"quote":"Alpha: complete"}]}]}
```

Each claim text is copied verbatim from a meaningful factual span, preserving
qualifiers, negation, units and dates. The server resolves exact occurrences into
original-body character spans, rejects missing/overlapping claims and unbound
citation markers, validates exact source quotes, and inserts missing citations.
Repeated identical text binds every occurrence. Claim list order does not control
answer layout/order. No score is generated. Abstention is `{"answer":"","claims":[]}`;
a nonempty answer without claims or the old claims-only envelope is invalid.

V5 removes V4's full-character coverage check, which forced presentation prose
into artificial assertions. Assertion selection/completeness is model-produced,
not deterministically established by binding: the private report explicitly records
`claim_completeness=model_selected_not_verified`. Omitted factual assertions cannot
be ruled out. Thinking MiniCheck checks the declared assertions, not all unmarked
prose. The Prompt requires every factual assertion to be declared; this requirement
is not a proven claim-extraction/completeness gate.

Binding records source/answer offsets, identities, versions and hashes. Its
`valid` means binding integrity; `semantic_validation=not_performed` remains
accurate for that separate report. Thinking stores MiniCheck results separately.
The full binding/verdict/feedback report remains server-private. Since 2026-10-20,
accepted display projections are exposed as `answer_claims` (see below); verdicts,
model feedback and verification inputs are not exposed.

## MiniCheck release and regeneration

- Thinking uses only local `lytang/MiniCheck-DeBERTa-v3-Large`, loaded with
  `local_files_only=True` and `trust_remote_code=False`. The optional installation
  `verified.json` manifest is required and checked before weight loading. Its
  repository identity, weight filename and SHA-256 must match; the loader pins
  the verified `pytorch_model.bin` or `model.safetensors` format even if both
  files exist. The offline runner uses the same identity check. Requests never
  download weights or invoke an external judge API.
- Only valid bound sources enter the [verification context builder](verification_context.md).
  It retains headings, table headers, relevant rows, qualifications and source
  boundaries. Input is `premise + eos_token + claim`; argmax label 1 is supported.
  No self-evaluation score or evidence-count acceptance rule remains.
- The complete encoded input must fit 512 tokens. Missing lineage, unavailable
  text/image context or overlong inputs are **unverified**, not false and not
  supported. No semantic input is truncated to force a result.
- Any unconfirmed claim sends private failure/quote feedback to the same Agent
  loop. The Agent may obtain evidence, correct or remove assertions, regenerate,
  clarify or abstain. Every replacement undergoes fresh binding and MiniCheck.
- A classifier rejection is not proof of falsity. The Prompt requires revision
  against source meaning, not simply wording chosen to please the classifier.
  MiniCheck is imperfect; it does not establish answer completeness, claim
  atomicity, source truth or freedom from false acceptances.
- Exhaustion after an invalid/rejected candidate returns
  `quality_validation_failed` with no answer or citations. Otherwise execution
  limits return `agent_limit_reached`. Missing/broken classifier infrastructure
  returns `tool_error`; there is no unchecked fallback.
- Fast retains its one-generation binding-only contract. It does not enter
  MiniCheck regeneration or Thinking's control loop.

## Shared Thinking budget

| Setting | Default | Counts / behavior |
| --- | ---: | --- |
| `THINKING_MAX_MODEL_CALLS` | 10 | Every control, answer and failed provider attempt |
| `THINKING_MAX_TOOL_CALLS` | 8 | Every actual tool execution |
| `THINKING_CONTEXT_MAX_CHARS` | 30000 | Serialized messages, tools, metadata and feedback |
| `THINKING_MAX_RESERVED_TOKENS` | 150000 | Conservative UTF-8 byte input allowance + full output allowance + framing per call; not exact provider token usage |
| `THINKING_MAX_VERIFICATIONS` | 48 | Every claim check, including unverified inputs |
| `THINKING_TIMEOUT_SECONDS` | 180 | Loop wall-clock allowance; model/tool waits bounded by remaining time |
| `MAX_REPEATED_TOOL_CALLS` | 2 | Equivalent argument executions before termination |
| `LLM_MAX_TOKENS` | 2000 | Per-call output allowance; actual environment may override |
| `MINICHECK_MODEL_PATH` | `data-persistence/models/minicheck` | Local approved model directory |
| `MINICHECK_CPU_THREADS` | 4 | Local inference threads |

All failed attempts consume allowance. Production Thinking uses one HTTP attempt
per call and no fallback models; retries must return to the counted loop. Titles
use deterministic question text, with no extra model. Budget counters and
verdicts are request-local; only immutable model weights/tokenizer are shared.
Inference and permission checks already in progress are not forcibly interrupted;
the deadline is checked before/after them and prevents subsequent work/release.

## Authorization and output

Current identity, native permissions, selected source scope and version/hash
checks run before tools, every model/classifier use, retries and final release.
Thread-pool work keeps ContextVars. No positive access result or last-request
source state is shared across requests.

JSON and SSE drive the same Thinking loop. Candidate prose, control text,
reasoning and rejection feedback are buffered privately; only final accepted
text is emitted. Reader and Memory reuse retain current-source rechecks.
Ordinary saved snapshot browsing follows the separate local ownership policy.

Tests use English controlled boundaries for the loop and the production guard.
Real classifier/model smoke and its limits are recorded separately; unit tests
are not live BFF/parser/native-source acceptance or an unseen quality benchmark.


## Clickable answer claims (2026-10-20)

Successful Fast/Thinking responses include `answer_claims`, default `[]`. Only
accepted binding data is projected onto the final normalized/citation-renumbered
answer. Items contain `claim_id`, `text`, `start`, `end`, and
`supports: [{citation_id, quote}]`. Offsets count Unicode code points, end-exclusive,
into the final answer; they are distinct from private original-model spans. The
same ID can have multiple occurrences with distinct positions. Titles come from
the matched public Citation. Image supports have `quote=null` and no invented text.

The Agent stream emits `answer-claims` only after a successful complete answer.
The BFF validates body slices, nonoverlap, quote containment and citation IDs,
performs existing source/ownership/release checks, persists `data-answer-claims`
in message parts, and releases it with the durable message. Selection Q&A supports
the same projection. No model call or database migration is added. Binding cannot
be projected onto changed text or mismatched source identities; no annotation is
invented. Older messages have no annotations and are not backfilled.

The UI preserves Markdown and underlines bound assertions with a keyboard/click
control, at normal font weight. Presentation text and inter-claim spacing are not
marked. A dialog shows each quote and source document title; opening the full
source uses the message-bound Reader with current source permissions/version/hash
checks. Stored quotes/titles are saved snapshots under the existing history
ownership/membership policy, not positive grants or fresh Reader evidence.


2026-11-25 follow-up: fresh native Confluence export and strict ingestion into a
separate collection replaced the active legacy projections. In the normal Web
Fast path, the same July 13 regression now passed and returned **30 minutes or
less** with a citation, matching current upstream page version 3. The legacy
9-minute expected answer is historical and must not be used for this revision.
64 project pages, 1,276 chunks and 1536-dimensional API embeddings were validated;
10 `[Eval KB]` pages were excluded. Native read checks passed for all 64 pages.
Earlier failures above remain the record for the old input/version. This single
repair-informed regression is not general quality or Thinking acceptance.
