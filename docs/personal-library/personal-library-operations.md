# Personal Library failure semantics and operations

## Feature configuration

Personal Library is disabled by default. Enable it only when the independent
private library vector index is also enabled:

```env
PERSONAL_LIBRARY_ENABLED=true
ATTACHMENT_VECTOR_INDEX_ENABLED=true
ATTACHMENT_MILVUS_COLLECTION=attachment_evidence_cp2
```

`ATTACHMENT_MILVUS_COLLECTION` must not equal the enterprise
`MILVUS_COLLECTION`. Agent private file API validates both conditions at startup
and fails fast. `ATTACHMENT_INTERNAL_SECRET` and the attachment encryption key
must be supplied through the deployment secret manager; never commit their
real values.

Conversation uploads now save an independent personal version automatically and reuse the
persisted parse for Pipeline ingestion. Web synchronizes READY/activation in the background;
Python tools use in-process Pipeline/storage calls. `ATTACHMENT_SERVICE_URL` is retired.
Keep the same data directory, encryption key and private collections when moving to the
Agent-hosted API. Temporary chat files no longer maintain their own vector index.

## Deployment and migration

1. Back up the Web SQLite database and Agent private file API data directory.
2. Deploy Web and run `pnpm run db:migrate` before accepting traffic.
3. Confirm the full journal through `0015_evidence_lineage.sql` is applied (not just the original library migrations `0004`-`0007`). Back up existing data first.
4. Start Agent private file API with the final environment and confirm its startup
   configuration validation succeeds.
5. Start Web, Agent, and the cleanup worker; then check `/api/metrics`.
6. Run the smoke and security cases in
   `docs/personal-library/personal-library-manual-acceptance.md` before enabling users.

Migration `0006_library_orphan_repair.sql` soft-deletes historical visible
Personal Library documents that have no Version. It deliberately avoids hard
deletion. Migration `0007_library_cleanup_jobs.sql` adds the durable deletion
outbox and its claim/idempotency indexes.

## Upload and version activation

Web calls Agent private file API before opening a local transaction. A new logical
Document, its first Version, `latestVersionNumber`, and `desiredVersionId` are
then committed atomically. If the local transaction fails, Web rolls back every
local row and performs best-effort deletion of the remote version.

Subsequent version numbers are allocated under a per-Document process lock and
an SQLite `BEGIN IMMEDIATE` transaction. The database counter comparison and
unique indexes remain the cross-instance safety boundary. A READY version is
activated only while it is still desired; indexing failure leaves the previous
active version online.

## Authorization boundary

Every Personal Library Web route resolves the authenticated user's default
personal KnowledgeBase on the server and applies one shared predicate:

```text
ownerUserId = principal
AND knowledgeBaseId = resolved personal KB
AND sourceScope = personal
AND deletedAt IS NULL
```

Agent `SourceIntent` only selects candidate sources. The HMAC-signed
`personal_library_context`, Personal/Enterprise Milvus collection separation,
and server-side candidate filters remain the authorization boundary.

The 2026-10-09 integration also checks enabled identity, active READY Version,
file hash and matching remote owner/KB/Document/Version. Answers and derived
Memory retain those dependencies; history, copies and Reader recheck them.
Optional `null` wire normalization does not waive required private-source proof.
See [current architecture](../access-evidence/access-evidence-architecture.md).

## Delete and cleanup outbox

Logical deletion, clearing active/desired pointers, and inserting one durable
`library_cleanup_jobs` row per remote Version happen in one Web database
transaction. The document becomes immediately invisible after commit.

The request then attempts a fast-path remote DELETE. A Nitro worker claims
pending/retry jobs atomically with a time-limited lease, so an expired
`processing` job is recoverable after restart. DELETE 2xx and 404 complete the
job; 429, 5xx, timeouts, and network errors retry with exponential backoff and
jitter; permanent 4xx or exhausted retries become `dead`.

Operators can inspect `/api/metrics` under `libraryCleanup` for pending, retry,
dead, oldest-pending age, attempt total, and success total. Structured events
are `LIBRARY_CLEANUP_COMPLETE`, `LIBRARY_CLEANUP_RETRY`,
`LIBRARY_CLEANUP_DEAD`, and `LIBRARY_CLEANUP_WORKER_ERROR`; logs include IDs and
error codes but never document bodies, embeddings, HMAC tokens, or secrets.

### Retry and dead-job operation

- A growing `pending` count or oldest-pending age indicates a stopped worker or
  unreachable Agent private file API.
- `retry` jobs are claimed automatically after `nextAttemptAt`; do not edit
  attempt counters by hand.
- A `dead` job requires an operator to verify the remote object identifier and
  the permanent error, restore the dependency or configuration, and then use a
  reviewed database operation to return that job to `pending`.
- Remote DELETE is idempotent: both 2xx and 404 complete a job. Duplicate jobs
  therefore do not restore visibility or produce an authorization gap.

There is currently no supported dead-job administration UI. Direct database
changes require a backup, peer review, and an audit record.

## Reindex and failure recovery

Reindex builds a new projection before switching it active. Do not delete or
disable the current active Version before the replacement reports READY.
Parser, embedding, vector insertion, or index failures leave the old active
Version searchable. Retry the failed Version only after the underlying
dependency is healthy; verify `desiredVersionId` still refers to it before
expecting automatic activation.

If Web cannot synchronize a READY status, leave the current active Version in
place and retry status synchronization. Do not repair active/desired pointers
by timestamp alone: `versionNumber` and the desired-version compare-and-switch
are the ordering contract.

## User-visible ingestion status

`My Library` reports the phase of the latest uploaded Version instead of only a
status word, so an uploader can tell "still running", "searchable", and "failed
and why" without reading logs.

- Phases are `UPLOADED`, `PARSING`, `CHUNKING`, `EMBEDDING`, `INDEXING`, then
  `READY`; `REINDEXING` restarts a rebuild. `FAILED` is terminal until a retry.
  The progress bar is phase-based (5/25/45/70/92/100), not byte- or chunk-based,
  and the interface never presents it as exact remaining work.
- Completion counts come from the attachment service
  (`GET /v1/attachments/{id}` returns `evidence_count`, `section_count`) and are
  persisted on `document_versions.evidence_count` / `section_count` when Web
  synchronizes a status. `evidence_count` equals the number of indexed chunks;
  `section_count` is the number of document sections.
- `searchable` is returned by `GET /api/library/files` and
  `GET /api/library/files/{document_id}/status` only when the Version is `READY`
  and is the document's active Version. A Version processing in the background
  therefore shows as in progress while the previous Version stays searchable.
- Failed Versions show the attachment service `error_code` mapped through the
  Web client's attachment error messages; raw internal messages are never
  rendered. A `status_error` indicator means the status endpoint is temporarily
  unreachable and the page keeps retrying.
- Upload limits shown in the interface are the runtime limits: 50 MB per
  document, 20 MB per image, 200 PDF pages. Accepted extensions mirror
  `pipeline/files/validation.py`; the browser rejects other formats before an
  upload starts.

## Observability and privacy

Monitor cleanup counts, oldest pending age, attempts and successes together
with Agent private file API ingestion state transitions. Correlate events using
document, version, job, and safe principal-hash identifiers. Logs must not
contain document bodies, snippets beyond approved citation output, embeddings,
access tokens, HMAC contexts, encryption keys, or internal secrets.

## Rollback

Application rollback is safe only when the target build understands the
already-applied schema. Do not reverse migrations `0004`-`0007` in place.
Instead, stop writes, restore the pre-deployment SQLite backup if a schema
rollback is truly required, and restore the matching Agent private file API data
snapshot. After an application-only rollback, keep the cleanup worker running
if the old build supports the outbox; otherwise pause deletion operations until
a compatible worker is restored.

## Troubleshooting

| Symptom | Check | Safe action |
| --- | --- | --- |
| Startup says Personal Library requires vector indexing | The two feature flags | Enable both, or disable Personal Library |
| Startup reports collection collision | Personal and enterprise collection names | Assign a distinct attachment collection |
| Upload remains processing | Attachment status, worker logs, parser/model health | Restore dependency and retry; keep old active Version |
| New Version is READY but not active | `desiredVersionId`, version number, status sync | Retry sync; do not force an older undesired Version active |
| Deleted file remains in storage | Cleanup job state and remote DELETE result | Restore worker/network; allow idempotent retry |
| Cleanup job is dead | Permanent 4xx, attempts, remote ID | Correct configuration/data, then reviewed requeue |
| Personal search returns no result | feature flags, trusted context, active Version, owner/KB scope | Fix configuration or ingestion; never weaken filters |

## Source selection

The Agent uses `plan.source_intent` when the structured query plan provides it.
Otherwise, `heuristic_source_intent()` deterministically selects the source
scope. There is no shadow or canary rollout mode in the current runtime.
