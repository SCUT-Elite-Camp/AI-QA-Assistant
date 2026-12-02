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
This setting does not change BM25/vector fusion weights.

The per-channel recall budget is separate: existing enterprise retrieval uses
`max(5 * fusion_budget, 20)` when reranking is disabled. With the above setting,
each channel can return up to 100 candidates, fusion keeps 20, and the first
requested TopK are retained before neighbor expansion. Disabling reranking
therefore does not preserve the enabled profile's per-channel candidate pool.
Use frozen identical candidates for reranking comparisons; this mode makes no
claim that Top5 evidence coverage or answer correctness improves.

Compose forwards all three settings from the deployment environment. To restore
the original claim protocol and neural reranking, set both boolean flags to
`true` and recreate the Agent service. Rebuild the Agent image when code changes.
