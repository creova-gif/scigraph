# ADR-017: Author and Citation Entity Resolution
- **Status:** Proposed
- **Owner:** Justin Mafie

## Context

The product vision calls for a research graph connecting publications,
claims, datasets, methods, citations, experiments, authors, and
contradictory findings. Today the graph covers claims, edges,
contradictions, and experiments — but two entity classes from that
list are still strings, not resolvable nodes:

- **Authors.** `Paper.authors` is `tuple[str, ...]` — raw source strings
  ("Smith J", "J. Smith", "John Smith" all distinct). There is no author
  node, no disambiguation, and no way to ask "what else has this person
  published in the corpus?"
- **Citations.** The only citation signal is `Paper.cited_by_count`
  (an int reported by the source index, or `None`). There are no
  paper→paper citation edges, so the graph cannot traverse "who cites
  the contradicting paper" or build an influence/lineage view.

The house invariant that constrains any design here: **determinism and
fail-closed provenance**. Entity resolution must be reproducible from
stored data, must never fabricate an edge or merge that the source
didn't support, and must degrade to abstention — not guessing — when
evidence is ambiguous.

## Decision (proposed)

1. **`Author` is a derived entity, not a new ingest field.** Keep
   `Paper.authors` as the raw source strings. Add an `Author` model
   whose `author_id` is a deterministic content hash of the normalized
   name (NFKD → strip diacritics → casefold → collapse whitespace →
   comma/initial normalization). Resolution happens at graph-build
   time, not at ingest — re-running resolution over the same corpus
   yields the same ids.

2. **Conservative merging only.** Two raw author strings map to the
   same `Author` only when their normalized forms are identical *or*
   differ solely by initial-expansion patterns we can prove
   ("Smith J" ↔ "Smith, J."). Anything fuzzier ("J. Smith" vs
   "John Smith" vs "Smith, Jonathan") produces **separate** authors
   flagged `ambiguous_candidate` rather than a silent merge. Ambiguity
   is surfaced, never resolved by guessing — consistent with the
   needs_review pattern already used for claims.

3. **ORCID is optional enrichment, not identity.** When a source
   provides an ORCID iD (some connectors can), it is stored on the
   `Author` as a provenance-tiered field (same pattern as
   `DoiProvenance`). Absence of ORCID never blocks resolution; a
   conflicting ORCID never merges two authors.

4. **Citation edges come only from structured source data.** Phase 1
   derives `CitationEdge(paper_a → paper_b)` exclusively where the
   connector supplies machine-readable citation links (e.g.
   EuropePMC's cited-by/reference data). Reference-list parsing from
   `full_text` is explicitly out of scope — it's the least reliable
   text in a paper and parsing it would violate the verbatim-binding
   invariant. When a source reports nothing, the edge set is empty and
   the UI says so.

5. **Storage is additive.** `authors.jsonl` and `citations.jsonl`
   (or graph-store tables) are derived artifacts rebuilt from papers —
   they carry the same append-only + audit treatment as
   `experiment_runs.jsonl`, but are regenerable, not authoritative.

## Alternatives Considered

- **ORCID-first resolution.** Rejected as primary: ORCID coverage is
  sparse outside biomedicine, many authors have none, and treating it
  as required would silently drop most of the graph. Kept as
  enrichment (decision 3).
- **ML / embedding-based entity resolution.** Rejected: non-determin-
  istic, unauditable merges, and a supply-chain dependency for a core
  correctness property. The benchmark corpus needs reproducible ids.
- **Parse reference lists from full text.** Rejected for phase 1:
  citation strings are the messiest text in scholarly PDFs (abbreviated
  venues, "et al.", ambiguous author order). A wrong edge is worse than
  no edge under the fail-closed invariant.
- **Resolve at ingest time and store on Paper.** Rejected: would bake
  resolution errors into the authoritative record and make
  re-resolution a migration. Derived-at-read keeps papers immutable.

## Consequences & Failure Modes

- **Homonyms survive.** "J. Smith" the oncologist and "J. Smith" the
  statistician stay separate authors forever unless ORCID or structured
  affiliation data disambiguates. This is intentional — recall of
  merges is traded for precision.
- **Initial-expansion false negatives.** "Smith J" and "John Smith"
  won't merge even when they're the same person. Cost: duplicate author
  nodes in UI; benefit: zero false merges. Both are visible and
  flagged, so a human can adjudicate later (same workflow as claim
  needs_review).
- **Citation coverage will be lopsided.** EuropePMC-sourced papers get
  edges; arXiv/local papers won't until connectors grow structured
  reference data. UI must render "citations unknown" distinctly from
  "zero citations" — same neutral-vs-zero distinction `cited_by_count`
  already uses.
- **Derived-store drift.** If resolution rules change, stored author
  ids change. Mitigation: version the normalization function; ids are
  content hashes so a rule change is a new id namespace, not silent
  corruption.
- **Scope.** This ADR covers authors + citations only. Datasets,
  methods, and venues remain strings pending their own resolution
  decisions — each has different evidence available and shouldn't be
  lumped into one resolver.
