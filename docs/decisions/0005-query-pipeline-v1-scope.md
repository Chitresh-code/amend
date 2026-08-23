# 0005: POST /v1/query v1 scope

Status: Accepted
Date: 2026-08-23

## Context

PRD §35 (`POST /v1/query`) sits on top of the full hybrid retrieval pipeline (§19-§25): query understanding, five deterministic retrieval/validation stages, contradiction detection, evidence-before-generation, and citation validation with a regenerate loop. Building the entire spec as one change is not reviewable, and several pieces of it are genuinely open-ended:

* **Contradiction detection (§27/§28).** Classifying two clauses as directly contradictory, temporally different, scope-different, conditionally different, or resolved-through-lineage is a real heuristic/NLP problem. It has no fixture signal to build against yet, the same gap that already deferred `AMENDS_CLAUSE`, `SUPERSEDES_CLAUSE`, and `POTENTIALLY_CONTRADICTS` elsewhere (DATA_MODEL.md §2.2).
* **The evidence-sufficiency retry loop (§19's "Insufficient evidence -> Targeted retrieval" branch).** Needs a sufficiency threshold the PRD does not specify.
* **The citation-validation regenerate loop (§32's "PASS -> No -> Retrieve additional evidence / regenerate").** Needs the same undefined threshold, plus retry-budget handling.
* **SSE progress streaming.** ADR 0001 already marks this as "additive, alongside the existing synchronous `POST /v1/query`" - a separate endpoint variant, not part of the core pipeline.
* **Redis rate limiting (§45.1).** A pre-existing gap across the entire API (no endpoint has it today), not specific to this one.
* **Hook-based telemetry (ADR 0001).** ADR 0001 commits to a Strands `HookProvider` populating `query_telemetry`'s provider/model identity, token usage, and latency. Provider/model identity and latency are populated directly instead (the route already has both without a hook), but `token_usage` needs `AgentResult.metrics` from an actual model invocation, which the query-understanding/answer-generation calls in this version don't surface up to the telemetry write. `api_key_id` is also always `NULL` for now: populating it needs `AuthenticatedCaller` to carry the resolved `api_keys.id`, which it does not yet expose.

## Decision

This first `POST /v1/query` PR ships: query understanding (Strands structured output), Stage 1-4 retrieval (reusing the vector/graph/supersession modules `POST /v1/search` already exercises), Stage 5 evidence reranking (the PRD's own illustrative weighted formula, applied literally), answer generation (Strands structured output), and citation validation (PRD §32 checks 2, 3, and 5/6 - resolves to real evidence, quotes match source, superseded clauses are only cited alongside their replacement). All of it runs once, straight through, with no retry branch:

* If Stage 1 retrieval or Stage 5 reranking leaves no evidence, the response is the §33 insufficient-evidence message with no citations - never a retry.
* If every citation the answer-generation agent proposed fails validation, the answer is replaced with the same §33 message rather than regenerating.
* Contradiction detection always returns an empty list. It is a documented gap, not a fabricated heuristic: nothing in `detect_contradictions`'s call site claims to have checked for contradictions.

Claim-level citation checks (§32.1 "each material claim has supporting evidence", §32.4 "citation was applicable during the requested period" as a per-claim check rather than the retrieval-time filter already applied) need claim extraction, which this version does not do either.

SSE streaming and rate limiting are out of scope for the same reasons given above; rate limiting is a cross-cutting gap that should be its own change covering every endpoint, not bolted onto this one.

## Consequences

- A caller cannot get a follow-up retrieval attempt when the first pass comes up short, or a regenerated answer when the first one's citations don't hold up; they get an honest insufficient-evidence response instead. This is judged acceptable under PRD §33's own preference ("prefer explicit uncertainty over unsupported synthesis") - a single honest pass is a valid interpretation of that principle even without the retry infrastructure.
- Contradiction handling (`contradictions` in the §35 response shape) stays an empty list until a follow-up change adds real detection with real fixture signal to validate against.
- The retry loop, contradiction detection, SSE streaming, rate limiting, and hook-based `token_usage` telemetry are each independent follow-up work, not blocked on each other.
