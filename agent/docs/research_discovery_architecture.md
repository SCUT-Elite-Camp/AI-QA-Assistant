# Discovery-driven Deep Research

Current contract: 2026-10-21. New plans use execution_mode=discovery. The retired
coordinator checklist mode and legacy plans remain historical data; they cannot
be newly approved/resumed. New research needs a new human-approved plan.

## Direction, authorization and discovery

Planning receives the exact user objective and authorized catalogue, without
source bodies. It proposes thematic directions, initial file assignments and
tentative hypotheses. It does not generate mandatory answers or required
acceptance criteria. The approved objective remains the user goal; agent
hypotheses may change or remain unconfirmed. Historical acceptance_criteria
fields parse for saved data only; a discovery plan cannot contain them.

After a stage, the coordinator receives chapters, atomic propositions, leads,
shared attempts, examined source versions/hashes and runtime-owned accounts.
It can continue a branch, delegate a linked file, merge directions by assigning
a comparison task, or stop a low-value branch. Follow-up tasks must state their
relevance, expected gain and method. Their file assignments may change inside
the frozen authorized manifest; they never extend authorization. Initial file
assignments are not mistaken for the global source boundary.

The shared journal keeps search/read attempts (including failed locators),
original evidence identities, chapters, results and decisions. Exact repeated
question/file/method branches without new originals are skipped. A different
method is recorded rather than hidden as an identical retry. New evidence gain
uses unique document/locator/hash bindings, not repeated reads under new agent
IDs. Stagnation/round/task/tool/time/token limits stop exploration. Remaining
unknowns, a stage return, and an execution failure are distinct states.

## Authorship and assembly

Research/writing agents search/read in their current assignments and deliver
ChapterPackage objects. They contain title, section, Markdown, explicit atomic
claims, explored Evidence IDs, uncertainty and follow-up leads. Model-returned
actual tokens/cost fields are rejected. Resource usage is measured by runtime.

A synthesis subagent writes the summary/limitations and any useful cross-direction
analysis from the actual chapters and originals. The main coordinator does not
rewrite all findings into new factual prose. It assembles completed sections and
adds citations deterministically. Facts and conditions are not freely polished.
Cross-direction factual conclusions are authored with their own atomic claims.

A report with three named sections is an assembly format, not three predetermined
questions. No source is required to contain a guessed mechanism. An honest
unconfirmed result within examined scope is legitimate; it is not proof that the
mechanism does not exist. Unconfirmed claims make result_status=degraded.

## Atomic claim and chapter contract

Each explicit claim has a server-derived stable claim_id, exact report fragment,
Unicode code-point start/end, one independently reviewable statement, kind
(direct/inference/unconfirmed), conditions, reasoning basis, originating chapter
or repair identity, and original supports. Inference/unconfirmed claims require a
basis. A sentence may carry several claims; one claim may need several sources.
Identical spans support multiple independently judged propositions. Crossing
spans that citation insertion would corrupt are rejected.

Each support binds actual Evidence ID, document ID, version, content hash, locator
and exact quote. The server obtains identity fields from verified original reads,
not model assertions. Table rows, numbers, comparisons, synthesis and conclusions
use the same contract. Unique fragments can be located by the runtime; repeated
fragments require explicit positions. Assembly recalculates offsets after citation
insertion and verifies the exact final text. It never silently relocates an
invalid anchor after a factual edit.

Exact quote matching establishes identity, not semantic support. For example,
“supports retry, defaults to three attempts, guarantees success” requires three
propositions. A quote saying success is not guaranteed may be perfectly located
but contradict the third proposition; Reviewer must judge that relationship.

## Review, repair and exact publication

Audit v3 primarily reviews the delivered atomic claims with their actual bound
supports. It checks full entailment, actor/time/conditions/numeric/comparison
roles, counterevidence and overgeneralization. It cannot approve using different
quotes from those displayed in the claim packet; different needed support causes
a located rebind/repair issue. Alias Evidence IDs for the same frozen source are
preserved across new reads without duplicating entire source excerpts in prompts.

A separate whole-text review checks every paragraph/table row including headings,
introductions, transitions and conclusions for unmarked facts, compound
propositions, inconsistency, omission and repetition. It assesses the user's
objective and research scope, never a generated mandatory-answer checklist.
For long reports atomic targets are batched; a final lightweight whole-report
pass still sees the exact complete draft. Batches remain bound to the draft hash.

Program checks handle source authorization/version/hash, positions, identifiers,
exact quotes, citation numbers, audit coverage/state consistency and explicit
report_spec.max_words. The narrow English request phrase “at most/no more than N
words” is also captured as an explicit word constraint at enqueue. Body word
count includes citation markers and excludes Markdown heading lines. Program
checks are not a semantic judge or independent quality acceptance.

Located issues include block/claim/evidence IDs and actionable suggestions. A new
repair subagent can investigate within the manifest, then edit only affected
existing blocks. Changed blocks require new explicit atomic claims; unchanged
blocks retain their identities with recalculated offsets. Position-based editing
handles repeated paragraph text without changing every occurrence. A replacement
can span several paragraphs with fresh claims, and later unchanged claims shift
by the exact length delta. The runtime supplies the current citation number map.
New headings/section restructuring are rejected rather than silently losing
anchors. Every new revision gets a fresh review.

Draft hash covers final Markdown, atomic claim set, supports and metadata. Raw
verdicts/batches are durable untrusted computation, not positive source grants:
recovery still reads current sources and validates all bindings. Once a revision
passes, the coordinator confirms that exact version without rewriting it.
Persistence requires the exact passed audit v3 and coordinator approval. Old
review status cannot authorize a new claim set or changed prose.

## Runtime accounting and provisional limits

The approved plan contains global completion/time/tool/concurrency limits plus
stage tokens/actions/decisions, coordination/stagnation rounds and review batch
size. These are configurable implementation starting points, not values agreed
in the discussion document: max_coordination_rounds=3, max_stagnant_rounds=2,
max_stage_tokens=16000 and max_review_batch_claims=24. Existing global defaults
remain; actual model/provider quality and costs still need calibration.

Human plan revisions may supply an optional complete budget object; omitted budgets
retain the previous version. The plan editor exposes these limits. Every change
creates a new immutable version requiring approval; runtime model output cannot
grant more capacity, and server-wide admission ceilings still apply.

The coordinator can propose a per-branch token_allowance no larger than the
approved stage ceiling. It uses program-generated accounts to decide where to
invest; it cannot raise shared caps. Explorers receive stage/shared balances and
closing hints, not authority to modify them. Stage completion submits findings
and leads; it does not imply the whole research topic was solved.

A meter is created at agent startup and binds research ID, agent ID, role, task
and allowance. Every model attempt reserves atomic shared/stage capacity before
transport and reconciles reported prompt/completion/reasoning usage. Reasoning
is included in completion, not added as another bill. Unknown usage retains its
reservation. Tool attempts record start, duration, success/failure and unknown
interrupted status; unreported monetary tool costs remain null, never invented.
Retries, continuations, repair and recovery retain their original accounts.

Own-job snapshots expose agent_meters and exploration_decisions. The aggregate
rolling input/completion/call window still spans all jobs in the same Research
DB. Recreating a job or process cannot reset it. Neither token allowance nor
conservative input estimation is a currency or provider-account-wide guarantee.
See research_generation_budget.md for transport admission details.

## UI and compatibility

Research reuses Thinking's parsed-text claim markup, keyboard/click control and
source Reader. Several claims on a shared span open together; each may contain
multiple original passages. The drawer distinguishes reviewed direct evidence,
reviewed inference and unconfirmed findings, and displays conditions/basis.
Opening a support jumps to its precise quote, not just a filename. Raw report
text is retained for offset validation; formatting citations does not rebase or
silently change stored positions. Existing Chat claim parsing remains unchanged.

Saved reports without atomic_claims retain legacy rendering. New report fields
are additive: atomic_claims, offset_encoding and exploration_stop_reason. Trace
adds chapters, exploration_decisions and runtime meters; source text/databases
remain outside the checkout. New SQLite metering columns/tables migrate
additively, without deleting old reports, volumes, indexes or historical scores.

Research remains enterprise Confluence only. Development full-catalogue access
is server-configured and loopback-only; ownership, signed session/CSRF, version/
hash and release checks remain. Production keeps native permission intersections.
No anonymous fallback, browser-selected grants or Wiki-lineage relaxation is added.
