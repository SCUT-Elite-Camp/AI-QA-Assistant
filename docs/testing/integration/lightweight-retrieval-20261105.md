# Lightweight retrieval implementation and deployment — 2026-11-05

The user explicitly authorized workstation-built vectors, lightweight server
storage/query embedding, algorithmic fusion, and removal of MiniCheck/neural
reranking from this server profile. Model-provider access is a separate issue.
Implementation release: `f3f8499f7a199579ac38cd35aef478c9c9ec0a34` on `optimization`.
The default Milvus/MiniCheck profile remains compatible. No `dev` merge occurred.

## Data and implementation

The existing local catalog had 98 Confluence-derived projections. The new package
contains 95 documents and 782 original chunks. Three attachment projections with
no parsed text/chunks were explicitly excluded as `no_parsed_text`; their original
files and failed-build evidence remain. Original Milvus/BM25 data was not replaced.
Only complete version/hash-bearing parsed projections entered the new index.
The sources are the existing local snapshots, not a fresh full source-site export.

The workstation exported BGE-small-en-v1.5 as INT8 ONNX (69,733,134 bytes), keeping
the existing tokenizer, CLS pooling, 384 dimensions, L2 normalization, 512-token
limit and no query prefix. Both document and query vectors use that artifact;
the model/tokenizer/policy fingerprint is checked against the index. Six English
inputs compared against the original FP32 model yielded a minimum cosine of
0.993872; the sampled single-versus-batch cosine was 0.995327. This is a small
numerical check, not a general retrieval-quality benchmark.

SQLite/sqlite-vec computes exact cosine KNN over the already filtered scope;
FTS5 provides separately versioned English lexical ranking. RRF fuses candidates
and deduplicates the same chunk across channels. No ANN capacity is claimed.
Private-file ingestion/indices were not migrated to this enterprise backend.

On the server, `RERANK_ENABLED=false` and
`CLAIM_SEMANTIC_VERIFICATION_ENABLED=false` avoid the cross-encoder and MiniCheck.
Thinking still requires exact answer/source binding. Private records explicitly
identify `source_binding_only` and `not_evaluated`, not semantic support. The
default policy remains enabled; invalid boolean configuration is rejected.

## Automated validation

| Check | Result |
| --- | --- |
| Agent full regression | 694 passed, 14 skipped |
| Binding-only policy final targeted checks | 3 passed (overlaps the full suite; includes one later malformed-policy case) |
| Pipeline / Storage / Toolset full regression | 645 passed, 2 skipped, 17 subtests passed |
| Frontend | 304 passed, 1 skipped; 64 passing files |
| Frontend type check and production build | Passed |

The first concurrent full Agent run had three deadline failures because parameter
objects started their 60-second clocks at test collection. The tests now construct
request budgets at execution time; production deadlines were not extended. The
initial run and corrected full rerun are retained separately. New tests verify
scope-before-TopK for all three modes, empty-scope short circuiting, SQL/FTS literal
handling, embedding mismatch and source drift rejection, and no semantic-model call
under the explicit binding-only policy. Injected test models do not count as real
generated-answer acceptance.

## Actual server validation

The real server uses the transferred index and ONNX model, with no retrieval or
embedding mocks. File/model/index hashes were verified after transfer. The Web
identity database remains shared with Agent; production native access stays
enabled, and the Research development exception stays false.

The user explicitly approved reusing their already verified local Confluence
account for the deployment owner only. That binding and source credentials are
restricted server files, not committed. Other users do not inherit it. The live
native boundary allowed 95 documents in the observed run; an unbound identity was
denied. A marked disposable local ACL database exercised a real existing denied
document without changing production grants: the actual AccessGuard, ToolExecutor,
thread-pool propagation and SearchTool returned only the allowed document and
rechecked the resulting source dependencies. The fixture used real native access
and the production index/model, with no answer-model invocation.

| Actual measurement | Observed result |
| --- | --- |
| `/ready` after startup | `ready`, retrieval initialized successfully |
| Agent cgroup memory after warmup | about 303 MiB (317,206,528 bytes); not a capacity guarantee |
| Three vector-only queries, Top5 | 43–49 ms |
| Three lexical-only queries, Top5 | 14–42 ms |
| Three hybrid queries, Top5 | 34–59 ms |
| Native permission check for 95 documents | 2.77 seconds, separately measured |
| Guarded selected-source evidence | 2 items; denied source excluded; dependencies rechecked |
| Neural runtime modules in retrieval probe | Torch, Transformers and SentenceTransformers not loaded |
| Public HTTPS BFF/source probes | 9 passed; catalog, allowed source, stale version/hash 409, missing source 404 and existing navigation checked |

Times are from one small warm run, excluding answer-model generation and broad
multi-user/repeated-load acceptance. Full native ACL checks are not included in the
raw search timings. Current source reads remain native-authorized and version/hash
bound; this is not a completed saved-message Reader or answer-release acceptance.

## Evidence and limits

Local evidence: `pytest-work/lightweight-*-20261105.log` and the outside-checkout
directory `C:/Users/Hola/.codex/acceptance/lightweight-20261105/`, including
`embedding-parity.json`, `server-retrieval-result.json` and
`public-native-reader-smoke.json`. Data/model archives, source credentials, runtime
databases, private fixture IDs and source exports are excluded from Git.
Server runbook and rollback configuration are kept with the deployment records.

The previously observed model-provider HTTP 403 was intentionally left unresolved
at the user's request. Therefore real generated answers, answer quality, semantic
support, full conversation release, Deep Research, attachment parsing/ingestion,
multi-user capacity and repeat stability are not newly accepted. No external judge
API was called and no historical scores were rewritten.
