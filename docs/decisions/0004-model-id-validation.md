# 0004: No server-maintained model ID catalog

Status: Accepted
Date: 2026-08-23

## Context

PRD §70.2 originally specified that `POST /v1/credentials`'s `model_id` "must be one of the provider's known model IDs (`GET /v1/models`)", and that `GET /v1/models` would return each enabled provider's known model IDs for the UI to populate a selection control. Implementing `GET /v1/models` surfaced that no such catalog exists anywhere in the codebase, and building one means hardcoding real provider model ID strings (Anthropic, OpenAI, Gemini, Ollama) that:

* change on a schedule Amend does not control and has no signal for (new model releases, deprecations, renames),
* would need to be kept current by hand across four provider SDKs with no single source of truth to diff against, and
* Ollama specifically is host-local: what's "known" depends entirely on what the operator's own Ollama instance has pulled, which Amend cannot enumerate without calling that instance.

`POST /v1/credentials`'s existing implementation had already never validated `model_id` against anything (only `provider` is checked against `ENABLED_MODEL_PROVIDERS`), so the PRD's original spec was aspirational, not implemented.

## Decision

Amend does not maintain or validate against a catalog of provider model IDs. `model_id` is caller-supplied free text at credential-creation time (`POST /v1/credentials`). An unknown or unavailable `model_id` is discovered the same way BYOK discovers any provider-side problem: the provider's own API returns an error the first time that credential is actually used (`POST /v1/query`), which Amend surfaces to the caller rather than pre-validating.

`GET /v1/models` (PRD §70.2/§70.4) instead reports, per enabled provider, whether the authenticated caller has a credential configured (`configured: true/false`) and that credential's stored `model_id`/`key_suffix`/`base_url`/`is_default` when it exists, plus the deployment's `ready` embedding indexes (§70.4, unaffected by this decision — those are indexes the deployment itself built, not a third-party catalog).

## Consequences

- `POST /v1/credentials` behavior is unchanged (it already didn't validate `model_id`); this ADR documents that as intentional rather than an oversight.
- A caller can store a typo'd or since-deprecated `model_id` and will not find out until their next `POST /v1/query` fails with a provider error. This is judged acceptable: the alternative (a stale or incomplete allowlist) fails the same way but less honestly, since it would suggest Amend has verified something it hasn't.
- If a future need arises for real-time model discovery (for example, calling a provider's own `/models` list endpoint per credential), that is a new, separate capability, not a retroactive justification for a static catalog.
