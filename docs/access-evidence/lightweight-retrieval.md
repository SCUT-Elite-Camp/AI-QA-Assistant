# Lightweight enterprise retrieval

Added 2026-11-05 at the user's request for a small, CPU-only server. The default
Milvus and MiniCheck configuration remains available. This profile is explicitly
selected server-side; browsers cannot select a weaker authorization policy.

## Runtime

`VECTOR_STORE_BACKEND=sqlite_vec` makes the shared enterprise SearchTool use
`SQLITE_VECTOR_PATH`. SQLite stores float32 normalized vectors and exact original
chunk metadata; sqlite-vec computes cosine distance over the SQL-filtered scope.
FTS5 uses the explicit `porter unicode61` analyzer and BM25 ranking. This is a new
index format, not a reinterpretation of a historical BM25 pickle. Hybrid obtains
20 or more candidates per channel, fuses ranks with RRF (k=60) and deduplicates by
chunk identity. The small-catalog backend scans vectors; it is not an ANN or
high-concurrency capacity claim. Only enterprise retrieval is adapted here.

`EMBEDDING_PROVIDER=onnx`, `ONNX_EMBEDDING_MODEL_PATH` and
`ONNX_EMBEDDING_THREADS=1` load one offline CPU session. The exported profile is
BGE-small-en-v1.5, 384 dimensions, CLS pooling, L2 normalization, 512 tokens and
no query prefix (matching the previous pipeline). Tokenizer/model SHA-256 and the
entire policy define an embedding fingerprint. The index and runtime must match
exactly; changing models requires a newly built index. Document and query vectors
are generated with the same quantized artifact. Requests never download models.
Long chunks retain their full source text, while embedding input is bounded to
512 tokens, as in the preceding BGE implementation. This remains an English model.

`RERANK_ENABLED=false` leaves the algorithmic retrieval ordering and avoids loading
the cross-encoder. `CLAIM_SEMANTIC_VERIFICATION_ENABLED=false` explicitly omits
MiniCheck in Thinking. A valid exact answer/source binding is still required;
private verification records use `method=source_binding_only` and
`verdict=not_evaluated`. They do not assert semantic entailment or full factual
claim extraction. Fast already performs binding checks without MiniCheck.
The flag defaults to true and malformed boolean configuration fails validation.

## Workstation build

Install the regular workstation requirements plus `onnx>=1.17,<2` and
`onnxruntime>=1.20,<2`. Add the repository root, `agent`, `toolset`, `data-pipeline`
and `data-persistence` to PYTHONPATH. Export from existing local weights:

```sh
python -m pipeline.entrypoints.lightweight export-model \
  --model-dir /work/models/bge-small-en-v1.5 --output /work/releases/bge-int8-v1
python -m pipeline.entrypoints.lightweight build \
  --documents /work/current-documents --model-dir /work/releases/bge-int8-v1 \
  --output /work/releases/catalog-v1
```

Both commands require a new output directory and preserve original data.
Build produces `index.sqlite`, `manifest.json` and exact copied `documents/*.json`.
It rejects missing source lineage and accepts existing Confluence page/attachment
projections only. It does not invent missing versions, native identities or source
hashes. Empty/unparsed and inactive projections are excluded with explicit reasons
in the manifest. The manifest records file/body hashes, source versions and index hash.
Transfer the package and only `model.int8.onnx`, `tokenizer.json`, `embedding.json`
from the model directory. FP32 export intermediates stay on the workstation.
Models, database files, source projections and populated credentials stay out of Git.

## Server configuration and deployment

Install `requirements-lightweight.txt`, configure the shared Web identity database
and existing Agent/BFF secrets, then set:

```dotenv
VECTOR_STORE_BACKEND=sqlite_vec
SQLITE_VECTOR_PATH=/runtime/catalog-v1/index.sqlite
AI_QA_DATA_DIR=/runtime/catalog-v1
RESEARCH_DOCUMENTS_DIR=/runtime/catalog-v1/documents
EMBEDDING_PROVIDER=onnx
LOCAL_EMBEDDING_MODEL_DIM=384
ONNX_EMBEDDING_MODEL_PATH=/runtime/models/bge-int8-v1
ONNX_EMBEDDING_THREADS=1
RERANK_ENABLED=false
CLAIM_SEMANTIC_VERIFICATION_ENABLED=false
SOURCE_ACCESS_MODE=native
RESEARCH_DEVELOPMENT_MODE=false
```

Use immutable, versioned directories, verify hashes, back up runtime databases,
then restart the Agent with the matching code/configuration. Keep the original
index and release for rollback. Do not replace files while an Agent is using them.
The source copies and index must be from the same manifest. The backend rejects
matched sources whose version/body hash changed after indexing. Agent and BFF
continue native ACL, identity, selected scope, Reader and release checks. Register
files and explicit local grants and bind each server user to their verified native
account; possession of the index, its manifest, or an admin role grants no native
source permission. The separate Research development exception remains disabled.

`/ready` checks actual retrieval warmup. Separately verify allowed/denied sources,
original excerpts, stable locators and version changes using real identity/native
permission checks. Measure process memory and latency on the actual server.
Mocked models are valid for contract tests only. A failing answer-model API still
prevents real generated answers; source retrieval success does not make that pass.
# Thinking policy update — 2026-11-05

Thinking/auto now defaults to the independent `SourceBindingGate`; it does not
import or run MiniCheck even when the legacy semantic-verification flag is true.
Current native source checks, version/hash, exact answer/quote bindings and release
guards remain. The records do not claim semantic support. The existing
`search_documents` tool uses this profile's SQLite/sqlite-vec + FTS5 backend;
catalog and full reads use the same document projections. See
[Thinking tool-loop smoke](../../agent/docs/chat_mode_contract.md).
