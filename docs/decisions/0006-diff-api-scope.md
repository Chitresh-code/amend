# 0006: Diff API v1 scope

Status: Accepted
Date: 2026-08-23

## Context

PRD §29/§30 (Version Diff Engine / Version Comparison Pipeline) and §40 (`GET /v1/documents/{source_id}/diff/{target_id}`) specify a change taxonomy (added, removed, modified, moved, renumbered, threshold changed, deadline changed, applicability changed, effective date changed, potential semantic change) but give no algorithm and no response shape beyond an illustrative all-empty example (`{"added": [], "removed": [], "modified": [], "renumbered": [], "semantic_changes": []}`). Several things are genuinely unspecified:

* **Clause alignment.** Nothing in the PRD says how a clause in one document version is identified as "the same" clause in another. `clause_number` is the only stable, deterministic key available: `app/ingestion/references.py` already relies on it being unique within a document (`by_number = {clause.clause_number: clause.clause_id for clause in clauses}`), and DATA_MODEL.md §1.2 confirms `clause_id` itself is a sequence-based identifier with no cross-document meaning.
* **Renumber detection threshold.** Recognizing that a clause moved from number `4.2` to `4.3` between versions needs some similarity signal between the two texts. A fuzzy-match cutoff (e.g. a `difflib` ratio threshold) would be an invented parameter with no fixture signal to calibrate it, the same category of problem ADR 0005 gives for deferring contradiction detection.
* **"moved" vs "renumbered".** §29 lists both as distinct change classes; §40's response shape has only `renumbered`. Nothing distinguishes a clause that changed its number from one that changed its position under a different parent without changing its number - the schema's only positional signal is `parent_clause_id`, and nothing here establishes that comparing it across two independently-parsed documents is meaningful.
* **Entry shapes.** §31 defines a citation object's shape; §40 defines nothing equivalent for `added`/`removed`/`modified`/`renumbered`/`semantic_changes` entries.
* **Response ownership of the model call.** `semantic_changes` (why a clause changed, not just that it did) is the one part of this endpoint that needs an LLM call, the same category of stage as query understanding/answer generation in `POST /v1/query`.

## Decision

**Alignment**: deterministic, by `clause_number`. A clause_number present in both documents with byte-identical text (after whitespace normalization) is unchanged and omitted from the response entirely. Different text under the same number is `modified`. A clause_number present on only one side is paired into `renumbered` only on an exact normalized-text match against an otherwise-unmatched clause on the other side; anything left over is `removed` (source-only) or `added` (target-only). No fuzzy similarity threshold is used, for the reason given above: a near-miss is reported as remove+add rather than a guessed rename.

**"moved" is not implemented.** Clause identity in this version is entirely `clause_number`; there is no deterministic way to say a clause "moved" without changing number or text under that identity model. It is a documented gap, like `SUPERSEDES_CLAUSE` and `AMENDS_CLAUSE` (DATA_MODEL.md §2.2) - not folded into `renumbered`, not fabricated.

**Entry shapes** (not specified anywhere else, so fixed here):

```json
{
  "source_document_id": "...",
  "target_document_id": "...",
  "added": [{"clause_id": "...", "clause_number": "...", "heading": null, "text": "...", "page_number": null}],
  "removed": [/* same shape as added, from the source document */],
  "modified": [{"clause_number": "...", "source": {/* clause snapshot */}, "target": {/* clause snapshot */}}],
  "renumbered": [{"source": {/* clause snapshot */}, "target": {/* clause snapshot */}}],
  "semantic_changes": [
    {
      "clause_number": "...",
      "source_clause_id": "...",
      "target_clause_id": "...",
      "change_type": "threshold_changed | deadline_changed | applicability_changed | effective_date_changed | potential_semantic_change",
      "description": "..."
    }
  ]
}
```

Each diff entry carries both the source and target clause's own `clause_id` (PRD §29's "each diff must preserve references to the source and target clause"), satisfied directly rather than through a side lookup.

**`semantic_changes`**: one Strands structured-output call classifying every `modified` clause pair (batched, not one call per clause, for the same cost reason `POST /v1/query` makes a single answer-generation call over all evidence rather than one per citation) into `threshold_changed` / `deadline_changed` / `applicability_changed` / `effective_date_changed` / `potential_semantic_change`, with a short description. `semantic_changes` always has exactly one entry per `modified` clause: the deterministic pipeline stage that consumes the LLM's output only accepts a classification whose `clause_number` matches a clause it already confirmed as modified, and falls back to `potential_semantic_change` with a fixed description for a modified clause the model's response is missing or misattributes - the same evidence-before-generation discipline `app/pipeline/citations.py` applies to `POST /v1/query`'s citations: the model's output is trusted only where a deterministic check confirms it, never taken at face value. Reuses the model factory/BYOK credential plumbing built for `POST /v1/query` (`app/agents/models.py`, `app/agents/credentials.py`) rather than duplicating it.

**Model selection is required, via query parameters** (`model_provider`, `model_id`), not a JSON body: this is a `GET` endpoint, and a request body on `GET` is not idiomatic here. Missing either parameter produces the same `model_required` `400` shape `POST /v1/query` uses (PRD §70.1); an unsupported or uncredentialed provider produces the same `400`/`424` responses. `source_id`/`target_id` are validated to exist (`404`) before credential resolution or model construction, mirroring the ordering fix already made in `POST /v1/query` (constructing a provider SDK client must never mask a clean not-found response).

**Out of scope for this PR**: caching or persisting a computed diff (no fixture signal for how expensive a real diff is or how often the same pair would be requested); a diff summary/headline field; any UI-facing pagination for very large diffs.

## Consequences

- A clause that is relocated in the document tree without a number or text change is invisible to this endpoint - neither flagged as `moved` nor as anything else. Real `moved` detection needs a positional/structural signal this version does not define; follow-up work, not blocked on anything else here.
- A rename accompanied by even a minor wording change (not byte-identical after whitespace normalization) is reported as one `removed` and one `added` entry rather than one `renumbered` entry. This is a conservative default, not a bug: a fuzzy-match version can be added later once there is real corpus evidence to calibrate a threshold against.
- `semantic_changes`'s five-value taxonomy is the PRD's four specific categories plus a mandatory catch-all; claim-level nuance beyond that (e.g. distinguishing *why* a change is a "potential semantic change") is left to `description`'s free text, not a richer taxonomy.
