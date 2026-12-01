# ADR-010: Contradiction Adjudication — Signature-Keyed Records, Supersession, Orphan Reconciliation

- **Status:** Accepted
- **Owner:** Justin Mafie
- **Implements:** CEO plan EXP-D (D6), ADR-009 decisions 1 and 5

## Context

`detect_contradictions` emits `ContradictionPair`s with positional
`contra-NNNN` IDs that silently retarget on re-ingest. The 2026-11-28 plan
approved a human adjudication workflow (accept/reject/split + audit trail)
but required that every persisted record key on the semantic contradiction
signature — `norm(intervention)|norm(condition)|norm(outcome)|directions|kind`
— never on positional IDs, and that adjudication commits fire the same
watch/consensus-diff path as other consensus-affecting mutations.

## Decision

1. **Semantic signature.** `_contradiction_signature` (`scigraph/diff.py`)
   is re-keyed onto `scigraph/signatures.py`
   (`contradiction_signature_for_claims`): canonical topic keys for
   intervention/outcome, sorted canonical condition keys, sorted direction
   values, and the contradiction kind — all order-insensitive, stable across
   re-extraction and claim-ID re-keying. `ClaimGraph.canonical_topic_key`
   (ADR-009 decision 3) supplies the normalization, bottoming out in
   `_normalize_entity`.

2. **Append-only record log.** `scigraph/adjudication.py` defines
   `AdjudicationRecord` (verdicts `uphold`/`dismiss`/`split`), persisted to
   `adjudications.jsonl` in the workspace directory under `_workspace_lock`
   with fsync — the same convention as `audit.jsonl`. A `split` verdict
   writes one parent record plus per-condition child records keyed
   `signature + canonical condition`, each pointing at its parent
   `record_id`. Actor = the API token label, also stamped on the
   `adjudicate` `AuditEvent`.

3. **Supersession at read time.** A later adjudication on the same signature
   supersedes earlier ones; ALL records are retained. `build_read_model`
   derives current/effective flags: the latest parent record is current,
   split children are current only under the current split parent (latest
   per condition). Duplicate submissions of the current effective decision
   are idempotent no-ops; unknown signatures are rejected (404/`KeyError`).

4. **Orphan reconciliation.** An adjudication whose signature no longer
   appears in the graph (`live_contradiction_signatures`) is flagged
   `orphaned`, excluded from the effective read model, and surfaced in the
   explorer audit table — never silently dead.

5. **Read model consumers.** Dismissed contradictions are excluded from
   `visible_contradiction_pairs` (contradiction listings, experiment
   proposals, explorer cards, `/api/v1/contradictions`), from the
   `contradiction_count` evidence penalty in `score_claim_evidence`
   (edges map back to signatures via `contradiction_signature_for_edge_claims`;
   split children exclude only their own condition), and flow through
   `compute_topic_consensus`/`snapshot_topic_consensus`/`run_watch_diff` so
   ingest, removal, and adjudication all price consensus identically.

6. **RBAC.** New `adjudicator` ApiRole between `ingestor` and `admin`
   (`_ROLE_RANK`: reader=1, ingestor=2, adjudicator=3, admin=4); admin
   inherits. `POST /api/v1/adjudications` requires adjudicator+;
   `GET /api/v1/adjudications` stays reader+. REST surface:
   `GET`/`POST /api/v1/adjudications` with OpenAPI entries; CLI surface:
   `scigraph workspace adjudicate|adjudications`.

7. **Uniform watch invariant.** `WorkspaceManager.adjudicate_contradiction`
   snapshots touched-topic consensus inside `_workspace_lock`, writes the
   record + audit event, runs `run_watch_diff` against the post-write read
   model, and dispatches flips post-lock via the same
   `on_consensus_flips` seam as ingest/removal.

## Alternatives Considered

- **SQLite table for adjudications:** rejected — `adjudications.jsonl`
  matches the `audit.jsonl` append-only convention, needs no schema
  migration, and the workspace lock already serializes writers.
- **Mutating earlier records on supersession:** rejected — the audit trail
  must retain every decision; supersession is derived, not destructive.
- **Filtering inside `detect_contradictions`:** rejected — the detector is a
  pure function used by benchmarks/evals; adjudication is a workspace
  read-model concern applied by callers.
- **Pair-level-only split semantics:** rejected — the plan requires
  per-condition sub-records (`signature + condition`) so a split can uphold
  the contradiction under one regime and dismiss it under another.

## Consequences & Failure Modes

- **Signature stability:** identical contradictions re-detected after
  re-ingest map to the same signature; adjudications survive ingest cycles
  and claim-ID re-keying.
- **Content-hash collisions:** two distinct claim pairs with identical
  normalized tuples share a signature and are adjudicated together —
  deliberate (they are semantically the same contradiction).
- **Orphaned records accumulate:** flagged `orphaned` in views/explorer but
  never deleted; cleanup is an operator decision, not automatic.
- **Old binaries vs new literals:** `adjudicator` ApiRole and `adjudicate`
  WorkspaceAction are forward-evolving; rows carrying them are unreadable by
  older binaries — deploy code before emitters land (same rule as ADR-009).
- **Score-only flips:** adjudication changes evidence weights but not
  direction/contested transitions, so watch diffs run but typically produce
  no `ConsensusFlip`; the invariant is that the diff executes, which is
  covered by test.
