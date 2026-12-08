# Direct answer mode

2026-12-01: ordinary Chat can explicitly disable its duplicated answer/claim
generation protocol using the server-only `ANSWER_CLAIM_PROTOCOL_ENABLED=false`.
The default remains `true`, retaining the existing protocol and verification.
Fast and Thinking then request user-facing Markdown with numbered citations,
without forced JSON, generated claims, exact supporting-quote fields or MiniCheck.
Local Deep Research keeps its existing independent review protocol.

Citation IDs, evidence identity, current source access/version/hash checks and
release guards still run. This profile does not verify that source excerpts
semantically support every assertion. Private diagnostics record `valid=null`,
`semantic_validation=not_evaluated` and verification `method=disabled`;
`answer_claims` is empty. These are not passed claim-verification results.
The public Chat/SSE schemas remain unchanged; ordinary citations still display.

Set `RERANK_ENABLED=false` to skip CrossEncoder inference. For enterprise
retrieval, `RETRIEVAL_CANDIDATE_K=20` keeps the fusion-output budget independently
of neural reranking, then takes the first requested TopK in retrieval order.
The candidate setting accepts integers 1 through 100 and never undercuts TopK.
If unset outside Compose, the earlier enabled/disabled budget behavior is retained.
Hybrid RRF fusion defaults (`RETRIEVAL_CONSTANTS`) use `rrf_k=30`, `default_bm25_weight=1.0`,
and `cjk_bm25_weight=0.7`, and filter out unmatched BM25 padding rows before fusion while
retaining real lexical matches (even when raw BM25 scores are non-positive).
Optional overrides `RETRIEVAL_RRF_K` (`1..200`), `RETRIEVAL_CJK_BM25_WEIGHT` (`0.1..10.0`),
and `RETRIEVAL_DEFAULT_BM25_WEIGHT` (`0.1..10.0`) take precedence over `retrieval.constants`;
`docker-compose.apps.yml` leaves them unset unless explicitly configured so published
`retrieval.constants` values remain active when `STATIC_RESOURCES_DB_ENABLED=true`.
When `STATIC_RESOURCES_DB_ENABLED=true` is used, publish updated constants explicitly via
`python -m cache_resources put --name retrieval.constants --kind constants ...`.

The per-channel recall budget is separate: existing enterprise retrieval uses
`max(5 * fusion_budget, 20)` when reranking is disabled. With the above setting,
each channel can return up to 100 candidates, fusion keeps 20, and the first
requested TopK are retained before neighbor expansion. Disabling reranking
therefore does not preserve the enabled profile's per-channel candidate pool.
Use frozen identical candidates for reranking comparisons; this mode makes no
claim that Top5 evidence coverage or answer correctness improves.

Compose forwards `RERANK_ENABLED`, `RETRIEVAL_CANDIDATE_K`, and
`ANSWER_CLAIM_PROTOCOL_ENABLED` from the deployment environment (leaving optional fusion
overrides unset unless explicitly defined). To restore
the original claim protocol and neural reranking, set both boolean flags to
`true` and recreate the Agent service. Rebuild the Agent image when code changes.
