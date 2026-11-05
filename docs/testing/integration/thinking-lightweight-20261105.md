# Thinking lightweight loop verification — 2026-11-05

The user explicitly requested removing MiniCheck from Thinking, keeping exact
quote binding and current source checks, and validating multiple tool calls using
the new lightweight retrieval backend. Thinking/auto and the standalone runner
now default to an independent `SourceBindingGate`, regardless of the legacy
semantic flag. Legacy/offline verifier utilities remain separate and lazily
imported. Default Thinking does not import the semantic gate or model libraries.

## Automated regression

Agent: **705 passed, 14 skipped**. New tests cover both legacy semantic-flag
values, zero classifier calls, invalid-quote repair, current-access revocation and
invalid-binding rejection. Existing mode, native source, Memory, thread-pool and
release regressions passed. Public DTOs and the frontend were unchanged in this
change; no new browser or frontend acceptance is claimed here.

## Actual server retrieval and controlled model decisions

The isolated `eval.thinking_lightweight_smoke` ran on the deployment server with
the actual SQLite/sqlite-vec + FTS5 index, ONNX embedding model, Toolset registry,
ToolExecutor, document catalog/full-text reader and owner native permissions.
The test process explicitly set the legacy semantic flag to **true** to prove
that Thinking does not depend on disabling it. Production model configuration,
ACLs and source documents were not changed; no chats were persisted.

| Check | Observed result |
| --- | --- |
| First conversational turn | Success; 6 model-protocol calls, 4 source tool calls |
| Follow-up with trusted previous answer/dependencies | Success; 6 model-protocol calls, 4 source tool calls; history reached the model |
| Tool sequence in each turn | hybrid search → BM25 search → find_documents → get_document → prepare_answer → grounded answer |
| Result metadata | source_binding_only; not_evaluated; zero semantic-verification calls |
| Invalid exact quote | Bounded repair ends quality_validation_failed; no answer released |
| Loaded semantic modules | None of torch, transformers or agent.evidence.gate |

Model decisions and generated answer JSON were deterministic test responses.
They exercised the real control protocol and exact source binding, not a real
answer model's planning or answer quality. No external model/judge API was called.
This is not full browser/BFF persistence acceptance or a general retrieval-quality
benchmark. The existing external model availability issue is separate.

Outside-checkout evidence: server
`/var/lib/aiqa/verification/thinking-lightweight-20261105.json` and local
`C:/Users/Hola/.codex/acceptance/lightweight-20261105/thinking-lightweight-20261105.json`.
Do not commit source text, runtime indices, model weights or credentials.
