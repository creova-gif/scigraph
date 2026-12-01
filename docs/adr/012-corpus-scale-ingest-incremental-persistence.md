# ADR-012: Corpus-Scale Ingest — Incremental Persistence, DOI Dedup, Paginated Connectors

- **Status:** Accepted
- **Owner:** Justin Mafie
- **Implements:** CEO plan EXP-C (D7, D9), plan threat-model note (F9 row 10)

## Context

The original ingest path was workspace-scale only: every
`WorkspaceManager.ingest_papers` call hydrated the entire graph via
`GraphSQLiteStore.load_graph` (full `full_text` for every paper), ran the
quadratic `combinations` edge builder over all claims, and persisted via
`save_graph` (DELETE-all + re-INSERT). That is O(graph) work and O(graph
memory) per batch — unusable for corpus pulls of thousands of papers, and it
made per-source resume state impossible because a crash mid-write destroyed
the whole graph.

EXP-C requires: resumable per-workspace ingest state, paginated connector
cursors, per-source rate politeness, DOI-keyed dedup, and an ingest path that
never hydrates the full graph. Watch-diff invariants, the `IngestSummary`
shape, and the trusted `load_graph` path must be preserved.

## Decision

1. **Incremental, topic-scoped commits.** `ingest_papers` no longer calls
   `load_graph`/`build_edges`/`save_graph`. It computes the *touched topics*
   (canonical `(intervention, outcome)` keys of incoming verified claims plus
   topics of any superseded stored papers), snapshots pre-mutation consensus
   for exactly those topics via `ClaimGraph.trusted_projection` over
   projection-loaded rows (`claims_for_topics`, `edges_for_topics`,
   `papers_for_ids`), diffs edges with the same `topic_edges_for_claims`
   builder `build_edges` uses, and commits papers/claims/edges/cursors in a
   **single SQLite transaction** (`GraphBatch.batch_transaction`). No
   `full_text` is hydrated on the ingest path; `load_graph` remains the
   trusted read path for reports/watch.

2. **Deterministic edge IDs.** `build_edges` now derives
   `edge-{sha256[:16]}` from `(source_claim_id, target_claim_id,
   relationship)` instead of positional `edge-NNNN`, so incremental edge
   diffs are stable across batches and a full rebuild produces identical IDs.
   `ClaimGraph.from_dict` still re-verifies claims and recomputes edges.

3. **DOI-keyed dedup with supersede.** `paper_dedup_key` prefers the
   canonical DOI (`doi:{casefolded}`); the fabricated `10.0000/*` namespace
   dedups on `paper:{paper_id}` since those DOIs are workspace-local.
   Re-ingesting the same DOI under a different `paper_id` (e.g. arXiv →
   EuropePMC) supersedes the stored row instead of raising. The
   identical-normalized-`full_text` replay guard is kept, now backed by an
   indexed `papers.text_key` column — a replay under a *different* dedup key
   is still rejected.

4. **Schema v2, additive only.** `PRAGMA user_version` 1→2 adds derived
   columns (`papers.doi_key/text_key/publication_year/pub_types_json/
   cited_by_count`; `claims`/`edges.topic_i_key/topic_o_key`) and the
   `ingest_state` table (`source`, `cursor`, `seen_keys_json`,
   `updated_at`). Migration is `ALTER TABLE` + payload backfill inside
   `_migrate`, which runs **before** index creation so pre-v2 databases get
   columns before indexes reference them. Fresh and migrated databases
   converge to identical derived state.

5. **Paginated connectors + committed cursors.** `fetch_arxiv_page` /
   `fetch_europepmc_page` return `ConnectorPage(papers, next_cursor,
   total_results)`; `iter_source_pages` walks pages with a per-source
   `min_interval_seconds` sleep between fetches (never before the first).
   `WorkspaceManager.ingest_source` feeds each page through `ingest_papers`,
   passing `ingest_cursors`/`ingest_seen_keys` so resume state commits
   atomically with the batch; an empty-string cursor clears state on
   completion. Fetch/parse failures raise `ConnectorFetchError`.

6. **Watch-diff invariants preserved.** Consensus flips are still computed
   once per batch from pre/post topic-scoped snapshots and dispatched via
   `_dispatch_consensus_flips` *outside* `_workspace_lock`, after commit.
   `IngestSummary`, audit events, and reports return shapes are
   additive-only. `snapshot_topic_consensus`/`run_watch_diff` accept
   `as_of_year` so scoped snapshots can bound "current" without a full-graph
   read.

## Alternatives Considered

- **Keep full-graph rebuild, just batch inserts.** Rejected: still O(graph)
  memory/time per batch and cannot express per-source resume; violates the
  plan's explicit architecture fix.
- **Separate cursor table updated post-commit.** Rejected: a crash between
  graph commit and cursor write would replay pages; folding cursors into the
  same transaction makes resume state exactly as durable as the data.
- **Dedup on `paper_id` only.** Rejected: the same paper arrives under
  different IDs across connectors; DOI is the only stable cross-source key.
- **Reject all DOI collisions (status quo).** Rejected: cross-connector
  overlap is normal at corpus scale; supersede is the correct merge.

## Consequences & Failure Modes

- Ingest cost is O(batch + touched topics), not O(graph); memory stays flat
  regardless of corpus size. Verified by a test that makes `load_graph`
  raise on the ingest path.
- Edge IDs change format (`edge-NNNN` → `edge-{digest}`); stored edges are
  rewritten on next save, and `from_dict` rebuilds deterministically, so no
  migration of edge payloads is needed.
- DOI supersede means a *worse* later record can replace a *better* earlier
  one for the same DOI; ordering within a batch is last-wins per dedup key,
  and `verified_entries` ordering is preserved for determinism.
- Topic-scoped consensus snapshots assume topics are fully determined by
  `(intervention, outcome)` canonical keys; claims with unresolvable topic
  keys (`all(topic)` false) are excluded from `touched` and therefore never
  produce flips — same as the previous full-graph behavior, which also
  grouped only on complete tuples.
- `ingest_state` grows one row per source; cursors are opaque strings owned
  by each connector's fetcher contract.
