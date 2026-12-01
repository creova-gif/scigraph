# ADR-009: Expansion Architecture Invariants — Signature-Keyed Records, Content-Hash Claim IDs, Canonical Topic Keys

- **Status:** Accepted
- **Owner:** Justin Mafie
- **Amends:** ADR-007 (dependency policy — see Decision 4)

## Context

The 2026-11-28 CEO/eng review cycle approved scope expansions EXP-A–F (LLM
extraction, consensus watches, corpus scale, adjudication, evidence weighting,
MCP surface) plus a set of PR-1 hardening fixes. Review found four pre-existing
keying/dependency hazards that any durable record-keeping (watches,
adjudications, needs-review staging) would inherit if left unfixed:

1. **Positional claim IDs** (`claim-{ordinal}` minted per extraction) retarget
   silently on re-extraction — a record keyed on `claim-0003` points at a
   different claim after the paper is re-ingested.
2. **Positional contradiction IDs** (`contra-NNNN`) have the same failure mode;
   `diff.py` already computed `_contradiction_signature` for diffing, but
   nothing persisted records against it.
3. **Three divergent topic-key schemes** — `build_edges` grouped by
   `_normalize_entity` (punctuation-collapsed), `compute_topic_consensus` keyed
   on raw `casefold()`, and `EntityCanonicalizer` maintained a fourth alias
   table. Consensus rows, edges, and contradictions for the same topic could
   disagree on the key.
4. **ADR-007's zero-external-dependency rule** blocked EXP-A (LLM SDK) and
   EXP-F (MCP SDK) outright even though both are optional surfaces.

## Decision

1. **Signature-keyed records.** Any persisted record that references claims or
   claim pairs — watch registrations, adjudications, needs-review entries —
   keys on a normalized-content signature (`claim_id_a|claim_id_b|kind` for
   pairs; canonical topic key for watches), never on positional IDs. Positional
   IDs (`contra-NNNN`, `edge-NNNN`) remain display-only and are re-minted on
   rebuild.

2. **Content-hash claim IDs.** `extract_claims_from_paper` mints
   `claim_id = claim-<sha256(paper_id + claim_tuple.normalized_key() + ordinal)[:16 hex]>` where
   the ordinal counts duplicates of identical tuples within one paper. The ID
   is stable across re-extraction of unchanged content and changes when the
   claim's normalized semantics change — exactly the property signature-keyed
   records require. (Hashing spans `paper_id + tuple + ordinal`, not the
   `EntityCanonicalizer` alias table: alias-rule edits must not re-key stored
   claims.)

3. **Single canonical topic key.** All topic-level grouping — `build_edges`,
   `compute_topic_consensus`, `detect_contradictions`, watch-diff touched
   topics — keys on
   `ClaimGraph.canonical_topic_key(text, category) = _normalize_entity(canonicalizer.canonicalize_text(text, category))`,
   injected via the graph's `canonicalizer` parameter. Alias merging under this
   key is deliberate: consensus and contradiction math apply to canonicalized
   entities; verbatim lexical strictness remains at admission time only.

4. **Optional-extras dependency policy (amends ADR-007).** The zero-dependency
   rule stands for the core package (`src/`, `scigraph` CLI/server). Optional
   surfaces may declare extras in `pyproject.toml` — `scigraph[mcp]` (MCP SDK)
   and `scigraph[llm]` (LLM client) — gated by `ImportError` messages naming
   the extra (`pip install scigraph[mcp]`). Core code and tests must pass with
   the extras absent.

5. **Adjudication read-model (forward rule for EXP-D).** Rejected/adjudicated
   contradiction signatures form a read model consumed by
   `compute_topic_consensus`, scoring's contradiction penalty, and explorer
   display; adjudication commits are themselves consensus-affecting mutations
   and fire the same watch-diff path as ingest/removal.

## Alternatives Considered

- **Positional IDs with a migration map:** rejected — re-extraction order is
  nondeterministic across corpus changes; every consumer would need the map
  forever. Content hashing removes the coordination point.
- **`EntityCanonicalizer` keys inside claim IDs:** rejected — alias-table edits
  would re-key stored claims and re-create the dangling-record bug.
- **One key per consumer (status quo):** rejected — consensus/edges already
  disagreed on `omega-3`-class punctuation; three schemes cannot produce one
  correct answer for watches.
- **Vendored stdlib-only MCP/LLM clients:** rejected — maintaining protocol
  reimplementations under the zero-dep rule costs more than an extras
  carve-out; optional extras preserve the core guarantee.

## Consequences & Failure Modes

- **Re-extraction determinism:** identical papers re-ingested produce identical
  claim IDs and signatures; watches/adjudications survive ingest cycles.
- **Alias-table changes shift topic keys:** deliberate — a canonicalizer update
  merges/splits topics, which legitimately changes consensus and may fire
  flips. Mitigation: canonicalizer changes are versioned edits reviewed as
  semantic changes (eng-review red-flag 2), not refactors.
- **Truncated-hash collision risk:** the claim ID uses sha256 truncated to 16
  hex chars (64 bits); collisions across unrelated tuples remain possible at
  very large corpus scale. The key includes the full normalized tuple
  signature material, and collisions surface as verification-gate failures
  rather than silent merges. Upgrade path to a longer digest is an additive
  migration if corpus scale demands it.
- **Extras drift:** `scigraph[mcp]`/`scigraph[llm]` surfaces can lag the core.
  Mitigation: extras tests assert the `ImportError` message; core gate never
  imports optional modules.
- **Old binaries vs new literals:** `WorkspaceAction`/`AuditEvent` additions
  are forward-evolving; rows carrying new literals are unreadable by older
  binaries — deploy code before emitters land.

## Re-baseline (recorded post-T9, measured on `feat/expansion-abc` @ c912762)

Canonical-topic-key unification (Decision 3) and the EXP-A strengthened
verbatim gate can shift benchmark/consensus numbers versus pre-re-key
baselines; alias-merging is deliberate (OV3). Measured via
`evals.benchmark.run_benchmark_audit()` + `compute_topic_consensus`:

- **Benchmark (30-paper pinned corpus):** precision 1.0, recall 1.0,
  F1 1.0 (60 TP / 0 FP / 0 FN); fabricated DOIs accepted: 0; fabricated
  p-values accepted: 0; adversarial decoys rejected: 150/150;
  contradictions detected: 11; experiments proposed: 11;
  elapsed ~182 ms (single dev-machine run — informational, not a gate).
- **Consensus read-model:** 47 canonical topics over 60 claims —
  directions: 21 decreases, 16 increases, 4 no_effect, 6 unresolved (None);
  contested topics: 6.

Numbers are expected to move again when EXP-A provider fixtures or the
canonicalizer alias table change; re-run `run_benchmark_audit()` and update
this section on any such semantic change.
