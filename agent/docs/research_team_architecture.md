# Deep Research harness

Current 2026-10-21 workflow: [Discovery architecture](research_discovery_architecture.md).

New execution uses discovery directions, multi-stage coordination, researcher-authored
chapters, atomic claim packages, runtime meters and audit v3. Mandatory generated
criteria and coordinator factual rewriting have been removed. Existing coordinator
and legacy plans require a new human-approved discovery plan; saved outputs remain.

## Historical validation records (not current discovery acceptance)

## Validation boundaries

`tests/integration/test_research_team.py` injects a deterministic model while
using real local tools, SQLite and LangGraph. It verifies actual overlapping
explorer execution, approval version binding, review/repair/review release,
rejections, evidence identity, review block coverage, ContextVar propagation,
durable token reservations, cancellation and interrupted recovery. Frontend tests
cover editable independent tasks and failed/passed revision display.

These tests establish orchestration behavior, not real Groq quality, native
Confluence/Milvus acceptance or repeat stability. The earlier 2026-10-19 real
model traces precede this architecture and must not be relabeled as its acceptance.
Run the isolated real-model workflow from the shared runbook before making those
claims; retain every draft, review, failure and retry for per-case human review.

Before removal of the old pipeline, 2026-10-19 local validation: Agent `python -m pytest` passed 1,069 tests
(including 14 team integration cases); frontend `pnpm test` passed 318 tests in
61 files, `vue-tsc --noEmit` passed, and `pnpm build` passed using a fresh external
SQLite database and `AI_QA_BUILD_DIR`. Agent JUnit evidence is at
`D:/AI-QA-Assistant/research-team-delivery-tests-20261019.xml`; build output is
`D:/AI-QA-Assistant/research-team-delivery-build-20261019`. The suite uses injected
models/transports and does not change the real-acceptance boundary above.

After legacy removal and the local development policy change, the Research-only
suite passed 117 tests (including 18 harness orchestration cases and eight
development-access cases). Evidence:
`D:/AI-QA-Assistant/research-harness-clean-delivery-20261019.xml`.
Frontend passed 318 tests and type checking; the isolated production build passed
at `D:/AI-QA-Assistant/research-harness-delivery-build-20261019`.
The full Agent suite was attempted, but ordinary Chat was being independently
refactored in the same workspace and collection failed on its retired interfaces.
That work was preserved; this Research result does not claim a combined full-suite
pass. Tests of removed workers, heuristic verifiers, fallback renderers and the
obsolete executable demo were retired with that code; current harness, permission,
budget, review and read-boundary coverage remains.

Once the parallel Chat work completed, the combined 2026-10-19 suite passed
639 Agent tests. The consolidation review additionally verifies transitive
dependency failure blocking, complete Markdown input to Reviewer, and completed
repair status during second review. See the
[optimization review](../../docs/testing/integration/optimization-consolidation-20261019.md)
for the final combined checks and unchanged live-acceptance limits.
