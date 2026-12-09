# Retrieval observability

Each Chat turn emits `RETRIEVAL_AUDIT` JSON records in the existing Agent log.
Fast, Thinking and its Auto alias share a request-local trace. Tool worker threads
inherit that trace through the existing `copy_context` boundary. Each individual
enterprise search also receives a unique `search_id`.

## Configuration

- `RETRIEVAL_AUDIT_ENABLED=true` (default): emit metadata-only diagnostics.
- `RETRIEVAL_AUDIT_LABELS_PATH`: optional server-owned external JSON annotation file.
  No labels, source data or local fixture files are required for imports or normal use.
  Compose defaults to `/runtime/data/diagnostics/retrieval-labels.json`; its absence
  produces `labels_unavailable` and null metrics without affecting answers.
- `RETRIEVAL_AUDIT_MAX_ROWS=1000`: maximum rows logged per stage, bounded to 20–16384.
  Truncated records explicitly suppress metrics.

The Agent file log rotates at 10 MiB with five retained backups. This handler is
for the current single-process deployment; multi-process installations should use
per-process files or a centralized collector rather than share rotating handlers.
Console records remain available through the configured Docker log driver.

## Events and stages

`qa_start`, `qa_end`, `qa_error`, `answer_binding`, `model_context`,
`retrieval_stage`, `retrieval_error`, and `retrieval_end` are correlated by trace.
Search stages include `vector_candidates`, `bm25_candidates`, `candidate_cache`,
`fused_candidates`, `routed_candidates` (routed entry only),
`table_candidates` (bounded current-source row-group expansion when reranking),
`normalized_candidates`, `rerank_input`, `ranked_results`, `returned_results`,
and `expanded_context`.

Cache hits emit cached candidate IDs and rerank them as before. They do not invent
vector/BM25 branch events for work that did not execute. Injected/custom backends
also need not expose branch internals. These are not zero-recall events.

Rows contain rank, document/chunk/version IDs and available ranking scores.
For the optional ensemble, `ranking_score` is an RRF rank-aggregation value and
`ranking_policy` identifies the final selector; neither expresses answer confidence.
For built-in hybrid search, `fused_candidates` also logs numeric fusion metadata
(`rrf_k`, `lexical_weight`, and on uncached runs `bm25_matched_count`, the number of lexically matched BM25 candidates entering fusion)
with no query or source text added.
Question and search-query hashes distinguish original and rewritten queries.
No raw question, excerpt, answer draft, prompt, credential or actor ID is added.
Existing legacy request logging is unchanged and may still contain question text.
Access guards, source/version/hash validation and result contracts are unchanged; observability itself does not alter ranking (hybrid fusion ranking behavior is documented in `agent/docs/direct-answer-mode.md`).
Logging/annotation failures are best effort and cannot change retrieval results.

`answer_binding.errors` and `qa_end.binding_errors` contain deterministic validator
codes, such as `quote_not_in_source`, rather than rejected source text. Binding
validation is not semantic truth or answer completeness evaluation.

## Labels and metric meaning

An external registry has the shape:

```json
{"queries":[{"id":"case-id","query_hash":"sha256-of-whitespace-normalized-question",
"relevant":[{"doc_id":"document-id","chunk_id":"stable-chunk-id","version_id":"source-version"}]}]}
```

Only an exact original-question hash matches. A Thinking search rewrite retains
the original-question hash and logs a separate search-query hash. Aliases and
translations require explicit, reviewed annotation entries; they are not guessed.
Expected anchors must all belong to the current caller's explicit document scope,
exist in the active source projection, and match its version. Missing, malformed,
stale, unknown-scope or out-of-scope labels produce **null metrics**, never zero.
Labels never narrow the actual search scope and never enter model prompts.

For each stage, `anchor_recall` is the number of distinct matched annotated
document/chunk pairs divided by the distinct annotated pairs. `anchor_hit` and
`anchor_reciprocal_rank` describe those same known positives. `cutoff` is the
actual stage length: a ranked-results cutoff of five is the anchor Recall@5.
These annotations may be incomplete. A missed anchor does not prove every result
is irrelevant; equivalent evidence must be reviewed and added as an alternative.
Scores remain channel/fusion/reranker values, never correctness probabilities.
Enterprise Hybrid keeps the channel union until semantic ranking. The optional
rank ensemble can reorder results after neural ranking; `rerank_rank` and logits
describe the underlying neural order, not ensemble order. The earlier mixed-case
identifier preference has been removed. See
[Toolset's current ranking contract](../../toolset/README.md).

Compare stages to distinguish branch/fusion misses, source filtering, and loss
during reranking. Before source validation the metric is **ID matching only**;
it does not certify current permissions, hash lineage or source validity.
`model_context` is the actual selected evidence after context budgeting. It logs
IDs for offline comparison, not a fabricated relevance metric based on its size.
No retrieval or no annotated search must not be reported as perfect recall.

## Isolation and verification

Unit and integration tests live in `data-persistence/tests/test_retrieval_audit.py`
and `toolset/tests/test_retrieval_audit_integration.py`. Fake retrieval/model
backends and annotation fixtures stay there. Real diagnostic runners and source
annotations belong in ignored `testing/` or outside the checkout, never in core
modules. Run tests with separate data/log paths and no production volume writes.
Offline diagnostics are new reproductions, not reconstructed historical requests.

To inspect records without models or backend access:

```bash
python testing/summarize_retrieval_audit.py data-persistence/data/logs/agent.log
```

This support command prints per-turn outcomes, binding errors and per-search stage
metrics. Pass rotated log files as additional arguments when a trace crosses a
rotation boundary. Question annotations and acceptance responses are runtime data,
not application modules, and must not be committed to the repository.
