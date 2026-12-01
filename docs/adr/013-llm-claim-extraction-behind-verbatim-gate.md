# ADR-013: LLM Claim Extraction Behind a Strengthened Verbatim Gate (EXP-A)

- **Status:** Accepted
- **Owner:** Justin Mafie
- **Implements:** CEO plan EXP-A (D3), cross-cutting D10/D12, admit-rate spike recommendation (`docs/spikes/2026-11-28-admit-rate-spike.md`)

## Context

The regex extractor admits ~0% of real-world abstracts (T0 spike: 0/63),
because `StatisticalEvidence` requires co-located raw `p`/`n` tokens that
abstract prose rarely emits in the expected shape. Recall requires an LLM
proposer — but the "zero-fabrication moat" claim was false: the pre-EXP-A
`verify_claim_verbatim` checked DOI/span/statistical tokens only, never the
`claim_tuple` entity fields, direction, or comparator. An LLM could propose
any tuple and pass the gate as long as the span contained *some* p/n tokens.

EXP-A must add LLM extraction **upstream of** the gate without weakening it,
keep the core stdlib-only (D10), and make the data-egress posture explicit
and fail-closed for regulated R&D (D12).

## Decision

1. **Strengthened lexical gate first.** `verify_claim_verbatim` now requires
   `intervention`, `condition`, `outcome`, and `comparator` to appear
   verbatim (whitespace-normalized, case-sensitive substring) inside the
   claimed `EvidenceSpan.verbatim_text`, and `direction` to be supported by
   the closed `DIRECTION_VERBS` cue lexicon. New failure reasons:
   `intervention_not_verbatim`, `condition_not_verbatim`,
   `outcome_not_verbatim`, `comparator_not_verbatim`,
   `direction_not_supported`. Entity canonicalization/alias normalization
   applies only *after* admission — matching is deliberately lexical so the
   moat holds for LLM proposers.

2. **Provider seam, not a pass-through.** `ingest.providers` defines the
   `ClaimExtractor` protocol (same injection pattern as connector
   `fetcher=`), `ClaimProposal` (unverified candidate: tuple + statistics +
   `verbatim_text`), deterministic span resolution
   (`claims_from_proposals`: `verbatim_text` must occur exactly once in
   `full_text`; zero → `span_not_found`, multiple/duplicate →
   `span_ambiguous`), and `ExtractionBudget` (`max_claims`,
   `timeout_seconds`) enforced in `collect_proposals`. Claim IDs reuse the
   EXP-C/T2 content-hash scheme (`claim_content_id`, ordinal ranked by span
   start) — stable across re-extraction, independent of provider ordering.
   `JsonChatExtractor` owns prompt construction, JSON parsing, and one
   repair-retry; `OpenAICompatExtractor` covers hosted APIs and local
   servers (Ollama/LM Studio) via `base_url`.

3. **D10 dependency policy.** Interface, fixtures, span resolution, and
   prompt/parse machinery are stdlib + pydantic only. The `openai` SDK is an
   optional `scigraph[llm]` extra, lazily imported via `require_llm_sdk()`
   which raises `LlmExtraMissingError` naming `pip install 'scigraph[llm]'`
   — mirroring the `scigraph[mcp]` pattern.

4. **D12 fail-closed egress opt-in.** Providers declare `egress_class`:
   `"local"` (loopback `base_url` or fixture replay) or `"external"`.
   `WorkspaceManager.ingest_papers` refuses external providers unless the
   workspace's `egress.json` records an explicit opt-in via
   `set_llm_egress_opt_in` (audited as `egress_opt_in`, revocable
   immediately; missing/corrupt state reads as not-opted-in).
   `run_pipeline` has no opt-in surface and refuses external providers
   outright. Non-loopback endpoints — including private/LAN IPs — classify
   as external and must pass `net_guard.validate_public_https_url`.

5. **Staging + telemetry.** Proposals that fail deterministic span
   resolution are written to `needs_review.jsonl` in the workspace and
   audited as `needs_review` — an additive surface deliberately NOT part of
   EXP-D's signature-keyed adjudication model. `IngestSummary`,
   `ConnectorIngestSummary`, and `PipelineSummary` gain
   `reject_reason_histogram` (gate reject-rate-by-reason, S8 moat metric).

## Alternatives Considered

- **Normalize-then-match tuple fields** (EntityCanonicalizer aliases inside
  the gate): rejected — normalized matching would let non-verbatim entity
  strings route through the alias table and reopen the moat hole.
- **LLM inside the verifier** (model-as-judge on gate failures): rejected —
  nondeterministic admission violates the deterministic-gate invariant and
  makes benchmark reruns irreproducible.
- **Positional claim IDs (`paper-c{index}`)**: rejected — they dangle
  signature-keyed adjudications/watches on re-extraction; content-hash IDs
  already landed with EXP-C/T2.
- **Bundling `openai` as a hard dependency**: rejected per D10 — core stays
  stdlib+pydantic; the extra is opt-in.

## Consequences & Failure Modes

- **Recall ceiling is the cue lexicon.** Direction must match
  `DIRECTION_VERBS` phrasing ("increased", "reduced", "did not
  significantly alter", ...); novel direction phrasing ("was associated
  with", "led to") cannot be admitted. This is deliberate fail-closed
  behavior — extending the lexicon is a reviewed change, not a provider
  concern.
- **Comparator must be verbatim.** A proposal whose comparator string does
  not literally appear in the span is rejected; providers must echo source
  text, not normalized forms.
- **`needs_review.jsonl` is append-only and unbounded**; no consumer exists
  yet (EXP-D may adopt it). High-volume external extraction could grow it
  without bound — acceptable at boutique scale, revisit with EXP-C
  retention policy.
- **Live transport is untested.** `OpenAICompatExtractor._complete` has no
  recorded-HTTP test (no network in CI); the seam is covered by scripted
  `JsonChatExtractor` subclasses and classification tests. First real-model
  run should record golden fixtures for the pinned-corpus eval.
- **Strict-mode parsing.** Provider JSON carries enums as strings, so
  `_parse_proposals_payload` validates with `strict=False`; pydantic
  strictness is not the trust boundary — the verbatim gate is.
- **Pipeline has no egress opt-in.** Batch `run_pipeline` cannot use
  external providers by design; workspace ingest is the only third-party
  path and requires the recorded opt-in.
