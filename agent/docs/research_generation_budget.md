# Research generation and spending budgets

Updated 2026-10-21 for discovery execution. Research preserves configured reasoning at every role. A low
balance never silently switches thinking off. Human approval, source permission,
version/hash, cancellation and review/release checks remain mandatory.

## Role allocation and graceful closing

| Setting | Default | Meaning |
| --- | --- | --- |
| RESEARCH_MODEL_REASONING_TOKENS | 4096 | Flexible reasoning reserve for ordinary roles and planning |
| RESEARCH_REVIEW_REASONING_TOKENS | 8192 | Separate flexible Reviewer reserve |
| RESEARCH_MODEL_OUTPUT_TOKENS | 6144 | Ceiling on each role's visible-output target |
| RESEARCH_MODEL_TOTAL_TOKENS | 64000 | Preapproval planning ceiling and approved execution ceiling |
| RESEARCH_MODEL_TIMEOUT_SECONDS | 180 | HTTP timeout; runtime deadline still applies |
| RESEARCH_MODEL_MAX_RETRY_WAIT_SECONDS | 60 | Maximum bounded 429 retry wait |
| RESEARCH_REPORT_THINKING | true | Preserve configured reasoning in synthesis/sections |
| RESEARCH_CONTROL_THINKING | true | Preserve configured reasoning in Reviewer/coordinator |

Visible-output targets: explorer/repair 4096, synthesis 6144, Reviewer 6144,
coordinator/planner 3072; each is capped by OUTPUT_TOKENS. Reasoning reserve is added to
that target. The provider cap covers both; the split is advisory, not an
independent hard reasoning quota. DeepSeek uses native thinking.type; Qwen uses
its provider options. GPT-OSS may still reason without a true off switch.

Low budgets no longer force two findings, 300-character statements, tiny quotes
or a 300-word report. The exact user objective and report constraints govern content.
Discovery has no generated mandatory-answer criteria or sentence-split findings.
A small allowance cannot guarantee completion, but must not manufacture negative
conclusions to fill speculative hypotheses.

Explorers receive live remaining tokens/decisions and must_finish. The last
approved decision, tool exhaustion or low exploration headroom requires finishing
supported chapter/claim packages or edits and precise gaps; no additional search/read is allowed.
The soft threshold uses a bounded fraction of the total, avoiding the mistake of
requiring two large full calls before exploration can even begin.

Atomic headroom protects synthesis/review/coordinator from exploration, protects
review/coordinator from repair AND synthesis, and protects the coordinator from
review. These bounded allocations remain within the approved cap; they do not
guarantee enough capacity for every repair round. Finalizing requests can use the
actual unreserved balance rather than their usual maximum. Finalizing role requests
require at least 1024 completion tokens. A shrinking per-agent stage balance also
forces closing before another normal exploration call can consume its remainder.
Thinking stays enabled. Malformed/truncated/unreviewed text cannot be released.

## Aggregate spending across jobs and restarts

| Setting | Default | Meaning |
| --- | --- | --- |
| RESEARCH_WINDOW_COMPLETION_TOKENS | 128000 | Committed completion allowance across this Research DB |
| RESEARCH_WINDOW_INPUT_TOKENS | 512000 | Input allowance using estimates before calls and reported usage after |
| RESEARCH_WINDOW_MODEL_CALLS | 128 | Maximum admitted provider attempts |
| RESEARCH_COST_WINDOW_SECONDS | 86400 | Rolling window for reconciled requests |

The window covers planning AND execution, every job/user/role, retries, repair and
staged generation in the same DB. Planning has a separate durable per-job phase
cap; it does not consume the subsequent approved execution cap, but both consume
the aggregate allowance. New jobs/restarts cannot reset it. BEGIN IMMEDIATE
serializes admission across SQLite connections before balances are read.

Input admission estimates UTF-8 message bytes plus 1024 for framing. This is a
conservative estimate, not provider tokenization or a guaranteed billing ceiling.
Actual prompt usage replaces it when provided; reported usage is never clamped
to an estimate. This is a token/call admission limit, not a monetary or
provider-account-wide cap. Different databases/configuration have independent
accounting; do not reset a test DB between attempts to evade its allowance.

Timeout/SSL/missing-usage failures retain reservations and are NOT automatically
replayed: the provider may already have billed them. Only a bounded 429 retry is
permitted; rejected 429/413 token reservations are released, but the HTTP attempt
still counts. Access is rechecked at transport boundaries. Unknown completion or
input reservations do not age out until reconciled from actual provider records.
Known calls age out normally. They must never be reported as definitely invoiced.

research_model_usage migrates additively and preserves old charges. Historical
unrecorded input is not invented. Own-job snapshot team.model_usage separates
planning/execution, reported completion, unknown completion reservations,
reported input and estimated input reservations. Legacy completion_tokens_used
remains committed execution completion tokens, including unknown reservations.
The private repository aggregate summary is for operator diagnostics, not a feed
of other users' activity.

## Staged generation and recovery

New execution is staged by authored thematic chapters, followed by a synthesis
subagent, deterministic assembly and review/repair. It does not invoke the retired
whole-report writer or ask the coordinator to rewrite the evidence. Invalid or
truncated explorer packages receive charged, bounded feedback within the same
task allowance. Incomplete/unreviewed prose cannot be used as a fallback report.

A Reviewer length response with draft reasoning permits one continuation keeping
the exact report, originals and draft audit notes as untrusted context. Its
visible-output target is no longer cut to 1600. Both calls are charged and keep
reasoning. Every explicit atomic proposition must have a complete structured audit;
checking counts alone cannot release a new report. Long reports batch atomic
claims (provisional default 24), then perform a complete whole-text review with
claim spans/atomic statements retained to detect unmarked content. Source identity
aliases are preserved, but original excerpts and supplied chapters are not
duplicated under each alias or repeated as a second copy in the same journal.
Reviewer headroom protects the coordinator even when the normal Reviewer
maximum no longer fits the remaining balance.

The raw structured Reviewer verdict is persisted before validation, bound to the
draft hash. Recovery freshly reads current sources before revalidating it, never
reusing an old source grant. Only the observed null supporting_quotes_note
decoration is normalized; arbitrary/non-null new fields remain invalid. A format
decoration cannot bypass any original-quote, citation or atomic audit requirement.

Known JSON envelopes normalize before strict validation. Invalid/truncated
explorer results get charged, bounded feedback within approved decisions.
Persisted explorer/repair finish decisions, synthesis outputs and hash-bound atomic
batches replay without another paid call. Dispatch records resume admitted stages
before new-branch duplicate filtering. Partial chapter persistence does not drop
remaining synthesis sections. Agent outcomes are
immutable, with latest outcomes shown in progress. Locator/range errors consume
a tool action and return structured feedback; permission/source drift/cancel/time
and hard spending failures remain terminal. An interrupted tool without a returned
result remains unknown, not a fabricated success. SQLite writer transactions
serialize model and tool admission across connections.

Runtime-owned per-agent accounts bind research, task, role and startup allowance.
Reported prompt/completion, unknown reservations, reasoning (a completion subset)
and tool calls/duration/failures are distinct. New provisional plan controls are
max_stage_tokens=16000, max_coordination_rounds=3, max_stagnant_rounds=2 and
max_review_batch_claims=24. They are editable before approval; every budget revision
creates a new version. No exact percentage reserve or monetary guarantee is claimed.
See [discovery contract](research_discovery_architecture.md) for stage/claim schemas.

The exact reviewed draft hash, fresh original versions/hashes and coordinator
approval still bind release. Logs omit credentials/source text; protected traces
retain evidence and audit receipts. Budget exhaustion cannot turn an unfinished
or rejected draft into a passed report.

Tests from agent/: python -m pytest tests/unit/test_research_model_budget.py
tests/unit/test_research_cost_window.py tests/unit/test_research_quality_audit.py
tests/unit/test_research_agent_metering.py tests/integration/test_research_discovery.py

When Discovery synthesis or short-report generation truncates its structured
output, its existing second delivery attempt requests a compact, complete JSON
response. The request adapter reduces reasoning where the configured provider
supports that control. Other compatible endpoints receive the compact prompt
with their normal request fields. This recovery uses the original approved
execution limits and still requires normal evidence binding and audit.

Role responses may contain a single object inside an array on compatible
providers. Research unwraps only that shape before the same role and access
checks. Empty arrays, multiple actions, nested arrays and scalars are rejected.
Shape feedback reports only the root type and, for arrays, the item count.
