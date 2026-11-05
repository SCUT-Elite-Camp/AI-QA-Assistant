# Optimization integration verification — 2026-11-05

The starting checkout was clean at `0c770fd` on `optimization`. The remote had
advanced independently to `6e04ef6`. Integration retains local Discovery, shared
runtime and cache work and ports the remote Research fixes into Discovery rather
than restoring the retired coordinator/checklist execution path. No `dev` merge
is authorized or performed.

## Repairs

- CI now runs on `optimization`, uses the current Pipeline/Storage/Toolset paths
  instead of the removed `attachment-service/tests`, and runs the full Agent
  suite. Frontend lint and type checking are required checks.
- Six unused-variable lint errors were removed without changing UI behavior.
- Asset builds no longer open/migrate SQLite/Turso. Production deployment must
  explicitly migrate the backed-up target database, as already required for PG.
  A build configured with a nonexistent SQLite path succeeded without creating it.
- Actual production-server startup exposed `SQLITE_BUSY`: Nitro invokes plugins
  without awaiting returned promises, so library cleanup could query before schema
  initialization finished. Requests and cleanup now await one initialization
  promise. The rebuilt server started cleanly; a regression test checks the worker
  waits before claiming jobs.
- Remote reviewer parsing/schema correction now applies to Discovery audit v3:
  at most two durable attempts for the same draft, strict raw integer issue block
  IDs and verified read-evidence identities/aliases. Invalid JSON consumes budget;
  invalid verdicts and raw outputs remain in the trace. Corrections also propagate
  to batched audit requests without replaying an invalid cached batch.
- Repair JSON failures consume existing decision slots and recover inside the
  approved iteration cap. Saved search results remain observations; saved finish
  decisions replay without a new model call and still require a fresh review.
- Cross-connection token/tool reservation regressions retain the existing
  `BEGIN IMMEDIATE` implementation and expanded metering. Table-row citation
  checks apply to both report-content validation and the Discovery release gate.

## Verification

Checks use English fixtures and injected models/transports where the automated
suite requires them. They do not establish actual answer quality.

| Check | Result |
| --- | --- |
| Agent full suite after remote integration | 691 passed, 14 skipped |
| Final Research / Discovery / table-row focused rerun | 49 passed |
| Pipeline / Storage / Toolset | 633 passed, 2 skipped, 17 subtests passed |
| Frontend final suite | 304 passed, 1 skipped, 64 passing files |
| Frontend lint | 0 errors; 1,439 existing style warnings remain |
| `vue-tsc -p tsconfig.app.json --noEmit` | Passed |
| Production build | Passed; no build-time database creation |
| Built BFF, dev login disabled | 13/13 HTTP probes passed |
| Built BFF, explicit loopback dev login enabled | 13/13 HTTP probes passed |

The Agent full run predates one additional table-row regression; the final
49-test Research-focused rerun covers that gate and the complete merged Discovery
and repair suite. These overlapping results are not added together.

HTTP checks used a migrated disposable database outside the checkout. They cover
home/session/config, login/logout, saved-chat/favorite/Topic/library lists,
attachment feature discovery, anonymous denial, disabled-library 404, disabled dev
login 403, protected Reader/Research routes, internal-token denial, and CSRF-less
write rejection. They do not call a model or upload/ingest a real file.

The first smoke script expected 401 for a disabled library and 503 for the inactive
internal-runtime endpoint. Actual 404/401 matched the implementation contracts;
the corrected script is a distinct run. The original failed assertions are retained.

Local evidence (not committed): `pytest-work/optimization-*-20261105.log` and
`C:/Users/Hola/.codex/acceptance/optimization-20261105/`, including `web-smoke.json`,
`web-smoke-run02.json` and `web-authenticated-smoke.json`. Runtime databases,
credentials, source documents and weights are excluded from Git.

## Remaining acceptance limits

Docker Desktop's Linux engine was unavailable and no Agent/Milvus acceptance
service was listening. Actual-model, embedding/Milvus, parser ingestion,
Confluence native-permission/Reader and full Research product acceptance were not
run. Infrastructure-dependent skips remain skips. PostgreSQL/Redis multi-instance
capacity and repeat stability remain unaccepted. No external grading API was
called, and historical scores were not changed. Browser layout/click-through
review and production OAuth/SSO were not performed. Passing these regressions and
HTTP probes is not a claim that every system feature is defect-free.
