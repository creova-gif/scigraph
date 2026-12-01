# SciGraph — Repository-Grounded Design Audit

**Phase:** 1 — Discovery
**Branch:** `design/brand-identity` (stacked on `feat/waves-3-to-7-full-product`)
**Purpose:** Accurate capability inventory and existing-interface audit. This document constrains every design decision to what the product actually does.

---

## 1. What SciGraph actually is

SciGraph is a **deterministic, verbatim-verified scientific claim engine** — not a literature chatbot. The pipeline:

```
Sources (PDF / JSON / CSV / TSV / PubMed XML / arXiv / EuropePMC)
  → Layout-aware ingestion (multi-column reading order, /FlateDecode)
  → Structured claim extraction → (Intervention × Condition × Outcome) tuples
  → Deterministic verbatim verifier (DOI, quote span, p-value, n — character-exact)
  → ClaimGraph (verified-claims-only boundary)
  → Edge construction: SUPPORTS / REPLICATES / CONTRADICTS / QUALIFIES
  → Symbolic solver: UNSAT-core contradiction isolation + regime deltas
  → FalsifiableExperiment proposals (powered n, alpha, falsification criterion)
  → Exports: MD / HTML / SARIF / JSON, Mermaid / DOT / GraphML, BibTeX / RIS
```

The defensible moat: **verification receipts, not confidence scores.** Every claim in the graph carries a character-offset-addressed verbatim span. Nothing unverified enters the graph (`verify_claim_verbatim`, `src/ingest/verifier.py:19`; boundary rejection in `src/graph/claim_graph.py`).

## 2. Domain model inventory (design vocabulary)

| Model | Design-relevant properties | Interface implications |
|---|---|---|
| `Paper` | paper_id, DOI (regex-validated), title, authors, year, venue, full_text, sections | Paper library cards; DOI as identity |
| `PaperSection` | kind (title/abstract/introduction/methods/results/discussion), heading, start_char/end_char | Section-aware evidence navigation |
| `LayoutBlock` | page_number, x0/y0/x1/y1 bbox, text | **Real PDF coordinates exist** — page-level source highlight is supported for PDF-ingested papers, not for JSON/CSV corpora |
| `EvidenceSpan` | section, start_char, end_char, verbatim_text (offset/length validated) | **The evidence receipt**: every claim shows `[RESULTS 2847:3012]`-style addressing + verbatim quote |
| `ClaimTuple` | intervention, condition, outcome, direction (increases/decreases/no_effect), comparator | The atomic unit. I × C × O is the brand-able structure |
| `StatisticalEvidence` | p_operator (<,<=,=), p_value, p_value_raw, sample_size, sample_size_raw, effect_size_raw | Raw strings preserved — render `p < 0.05`, `n = 48` verbatim, never normalized |
| `ScientificClaim` | claim_id, paper_id, doi, claim_tuple, statistics, evidence_span | Claim card component |
| `EvidenceEdge` | edge_id, source/target claim, relation, rationale, shared_intervention, shared_outcome | Edges carry a **rationale string** — inspectable, not decorative |
| `ClaimVerificationResult` | verified bool + failures tuple | Rejected-claims surface exists in data, currently underexposed in UI |
| `VerificationFailureReason` | 8 reasons: invalid_doi_format, doi_not_verbatim_in_source, span_out_of_bounds, span_text_mismatch, p_value_not_verbatim, p_value_numeric_mismatch, sample_size_not_verbatim, sample_size_numeric_mismatch | A real "verification failure" taxonomy for the semantic system |
| `ContradictionPair` | kind (3 types), unsat_constraints tuple, discriminating_factor | Contradiction cards with machine-readable reason codes |
| `ContradictionKind` | direct_direction_conflict, null_vs_significant_conflict, condition_dependent_divergence | Three contradiction semantics — must be visually distinguished, not just red/green |
| `FalsifiableExperiment` | hypothesis, intervention, stratified_conditions, primary_outcome, recommended_sample_size (≥10), alpha_threshold, falsification_criterion | Proposal cards — must always be labeled *proposed*, never "discovered" |
| `BenchmarkMetrics` | TP/FP/FN, P/R/F1, fabricated_dois_accepted, adversarial_decoys_rejected, elapsed_ms | Transparent benchmark surface |

## 3. Epistemic tiers the interface must distinguish

The data model supports a strict hierarchy. Design semantics must map these 1:1:

1. **Extracted text** (raw source, uninterpreted)
2. **Candidate claim** (pattern extraction — `extractor.py`)
3. **Verified claim** (passed verbatim gate — DOI + span + p + n all matched)
4. **Rejected claim** (failed gate, with typed failure reasons — `rejected_claim_ids`)
5. **Graph relationship** (edge inferred by shared normalized keys — *not* an independently validated scientific conclusion)
6. **Symbolic contradiction** (solver-determined UNSAT — deterministic, not probabilistic)
7. **Consensus tier** (HIGH/MODERATE/PRELIMINARY from `scoring.py` — heuristic aggregation, label as such)
8. **Proposed experiment** (requires expert review; `recommended_sample_size` is effect-size-calibrated, not a validated power calculation)
9. **Provenance receipt** (SHA-256/HMAC manifest — cryptographic, not editorial)

**Anti-patterns to police in every design:** a verified quote ≠ the research is correct; an edge ≠ an established relationship; p < 0.05 ≠ importance; `n` recommendation ≠ power analysis.

## 4. Interface & surface inventory (what exists today)

| Surface | Location | State |
|---|---|---|
| HTML Claim-Graph Explorer | `src/scigraph/explorer.py` (398 lines) | Single-page dark dashboard: KPI row, contradiction split-panes, edge table, client-side filters + search. WCAG 2.1 AA touches: skip link, `.sr-only`, `aria-live` filter status, focus-visible outlines. CSP `default-src 'none'` |
| HTTP server landing | `SciGraphApp` `GET /` serves explorer HTML | 12 API routes, OpenAPI 3.1.0, RBAC + rate limit |
| CLI | `cli.py` + `cli_handlers.py` | 20 subcommands; plain stdout, no branding |
| Report exports | `exporters.py` | Markdown / JSON / SARIF — unstyled plain output |
| Diagrams | `diagrams.py` | Mermaid + DOT + GraphML text export — no visual identity |
| Benchmark | `evals/benchmark.py` | CLI table/JSON — F1 1.0000, 60 TP / 0 FP / 0 FN, 150 decoys rejected, ~3 ms |

### Current explorer aesthetic audit (the problem to fix)

- Dark slate (`#0b1120`/`#111827`/`#1f2937`) + sky-blue accent (`#38bdf8`) + amber/red semantics — **generic developer-dashboard palette**, indistinguishable from any Tailwind starter.
- `system-ui` font stack — no typographic identity.
- Rounded 8px cards, standard badges — SaaS defaults.
- No brand: title is plain `<h1>` text; no mark, no voice.
- Evidence presentation is strong conceptually (verbatim quote block + `[section start:end]` offsets) but visually undifferentiated — **the product's moat looks like ordinary UI**.
- No graph visualization — edges are a table only.
- No paper library, no PDF reader, no workspace navigation, no verification-results surface, no rejected-evidence surface. Most of IA Section 18 is unbuilt.

## 5. Capability → design surface map

| Documented IA section | Supported by code? | Priority |
|---|---|---|
| Paper library / collections | Partial — workspace + store exist; no library UI | High |
| PDF reader w/ source highlighting | **Yes for PDFs** (`LayoutBlock` coords); **no for JSON/CSV corpora** (char offsets only) | High — must not fake page coordinates for non-PDF sources |
| Claim explorer / evidence inspector | Data complete; UI rudimentary | Highest |
| Claim graph visualization | Data complete; Mermaid/DOT export exists; no interactive graph | Highest |
| Contradiction investigation | Strong data (kind + UNSAT + discriminating factor); split-pane UI exists | Highest |
| Symbolic reasoning / regime analysis | `check_claim_set_satisfiability`, `extract_regime_parameters`, `compute_regime_delta` (temp/molarity/pressure/dosage normalization) | High — needs inspectable UI |
| Experiment proposals | `propose_falsifiable_experiments` + `prioritize_experiments` (cost tiers) + `generate_experiment_protocols` (4-phase protocols) | High |
| Benchmarks | `BenchmarkMetrics` + 30-paper corpus + adversarial decoys | Medium |
| Consensus / evidence tiers | `score_claim_evidence` (HIGH/MODERATE/PRELIMINARY), `compute_topic_consensus` | Medium |
| Provenance / audit | SHA-256 + HMAC manifests, append-only audit.jsonl | Medium — trust surface |
| Workspaces / RBAC | WorkspaceManager, AuthGate, roles | Medium — chrome, not brand |
| Watch alerts / consensus flip | Planned (EXP-B in CEO plan — **not yet implemented**) | Design as *roadmap*, never as shipped |
| LLM extraction | Planned (EXP-A — behind verbatim gate, optional `[llm]` extra) | Design the *rejected/needs-review* surface now |
| MCP surface | Planned (EXP-F) | Roadmap |
| Corpus-scale ingest | Planned (EXP-C — current path is O(corpus) memory) | Roadmap |

**Integrity rule for all mockups:** every datum shown must be representable by the models above or explicitly tagged illustrative. No fabricated findings, citations, or benchmark numbers. Benchmark figures may cite only the measured run: F1 1.0000, 60 TP / 0 FP / 0 FN, 150 decoys rejected, ~3 ms on the 30-paper corpus.

## 6. Engineering constraints on design

- **Zero-dependency core** (ADR-007): explorer is generated HTML — no JS framework, inline CSS/JS, CSP `default-src 'none'`. Any new UI must ship as self-contained HTML or an optional-extras layer. **No React/Next in core.** This rules the design implementation, not the ambition.
- Optional extras carve-out approved (D10): `scigraph[mcp]`, `scigraph[llm]`. A richer front-end could live behind an extra, but the default artifact must remain standalone HTML.
- Python 3.12+, `mypy --strict`, `ruff`, deterministic tests, atomic output writes.
- Server is `ThreadingHTTPServer` — the explorer is a report artifact and a served page; one design must work in both contexts.

## 7. Design opportunities ranked by leverage

1. **The evidence receipt** — `[RESULTS 2847:3012]` + verbatim span + verification state is the product's soul. Make it beautiful and unmistakable.
2. **The contradiction pair** — two claims, one discriminating factor, UNSAT constraints. A purpose-built comparison layout is a signature screen.
3. **The claim tuple** — `Intervention × Condition × Outcome` is a typographic/structural identity element waiting to happen.
4. **Verification failure taxonomy** — 8 typed failure reasons = an honest "rejected evidence" surface no competitor shows.
5. **The graph** — edges carry rationale + shared intervention/outcome. Inspectable edges are the differentiator vs. decorative node-clouds.

*Status: discovery complete. Feeds SCIGRAPH_CREATIVE_DIRECTIONS.md and the semantic system.*
