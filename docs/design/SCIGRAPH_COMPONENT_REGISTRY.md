# SciGraph — AXIOM Component Registry (v1.0)

Governance: components ship only in registered states. New states ship marked `PROPOSED` until approved (mirrors OGDS policy). Mappings reference `src/scigraph/models.py` fields.

## Core components

| ID | Component | States | Notes |
|---|---|---|---|
| `ax-record-header` | Record header | default, stale | `SG-<id> · <ctx> · REV <n>` + optional sha; top of every artifact surface |
| `ax-accession` | Accession tag | verified, candidate, contested, proposed, insufficient | `<PREFIX>-<serial>` + lozenge; prefixes CLM/PPR/CONTRA/EXP/SPAN/WS |
| `ax-lozenge` | State lozenge | filled, outline, hatched, dashed | 9px rotated square; never alone — pairs with text tag |
| `ax-tag` | Mono tag | default, signal (PASS only), dashed (proposed) | `[TAG]` / `TEXT` forms, 10px, +0.14em |
| `ax-button` | Button | solid-ink, ghost, text; ×danger uses !-tag | square corners, mono-label |
| `ax-input` | Text input | default, focus, error, disabled | 1.5px border, mono for IDs/search |
| `ax-select` | Select | default, open, disabled | square, mono options |
| `ax-tabs` | Tab strip | default, active (2px ink underline), disabled | uppercase mono-tag labels |
| `ax-table` | Data table | default, sorted, selected-row, stale | 12.5px mono, hairline rows, tabular nums |
| `ax-panel` | Panel/section | default, dark | 2px frame or 1px hairline header |
| `ax-drawer` | Right drawer | open, closed | commit-motion from right edge; evidence inspector host |
| `ax-dialog` | Modal | open | inkfield scrim 60%, square, focus-trapped |
| `ax-tooltip` | Tooltip | visible | inkfield bg, paper text, mono 10px |
| `ax-toast` | Toast | info, pass (signal border), fail (! prefix) | mono, `instant` appear |
| `ax-stages` | Stage progress | per-stage: pending/working/done/failed | real stage names, no spinners |
| `ax-breadcrumbs` | Breadcrumbs | default | `WS / EVIDENCE / CLM-0077` mono |
| `ax-search` | Search field | default, active, results | mono input, `[N RESULTS]` suffix |
| `ax-filter` | Filter rail | default, active-facet | mono facets + counts |

## Scientific components

| ID | Component | Model contract | Key states |
|---|---|---|---|
| `sg-claim-card` | Claim card | `ScientificClaim` (id, tuple, direction, evidence_span, statistical_evidence, verification_state) | verified, candidate, contested, insufficient, rejected |
| `sg-evidence-quote` | Evidence quotation | `EvidenceSpan` (text, section, char_start, char_end, doi) | matched, highlight-token, unavailable |
| `sg-gate-checklist` | Gate checklist | verification checks (doi, span, p, n, direction-consistency) | pass-row, fail-row, verdict admit/reject |
| `sg-tuple` | Tuple display | `ClaimTuple` (intervention, condition, outcome, direction) | default, mismatched-field mark |
| `sg-paper-card` | Paper card | `Paper` (id, title, doi, layout_profile, sections) | ingested, processing, failed, missing-source |
| `sg-verify-row` | Verify queue row | candidate + check summary | pass, fail-reason, retained |
| `sg-edge` | Graph edge | `EvidenceEdge.relation` | — ∥ ╳ ┄ · (achromatic, labeled) |
| `sg-node` | Graph node | `ScientificClaim` | ■ □ ▨ ▢ + direction-neutral (no arrows) |
| `sg-edge-legend` | Edge legend | relation enum | always-on in graph views |
| `sg-claim-glyph` | Claim glyph | `sha256(paper_id|tuple|span_start)` | ink, outline, hatched |
| `sg-unsat` | UNSAT chip | solver `unsat_core` | collapsed, expanded (constraint rows) |
| `sg-contradiction` | Contradiction specimen | `ContradictionPair` (kind, claim_a, claim_b, discriminating_condition) | dir-conflict, null-conflict, cond-divergence |
| `sg-condition-matrix` | Condition matrix | condition dicts per claim | matching-cell, differing-cell (framed), missing (—) |
| `sg-regime` | Regime band | regime analysis output | compatible-set, incompatible-set |
| `sg-experiment` | Experiment card | `FalsifiableExperiment` | proposed (dashed + banner), reviewed, rejected, imported |
| `sg-benchmark` | Benchmark row | eval metrics | measured, illustrative (labeled), corpus-context |
| `sg-honesty` | Honesty caption | static | mandatory slot — cannot be omitted |
| `sg-report-head` | Report header | workspace + revision + sha256 | verified-artifact, draft |
| `sg-unmapped` | Empty/gap state | none | `UNMAPPED — <reason>` + sparse grid field |

## Data-contract rules
- Every component renders only fields present in the model — missing stats show `— not reported`, never invented.
- Span addresses render `[SECTION start:end]` from `EvidenceSpan`; never fabricated page numbers.
- `direction` displays verbatim (`decreases`/`increases`/`no effect`), never normalized to arrows in tuples.
- Rejected objects keep `REJECTED[reason]` and remain inspectable.

## Component → screen mapping
| Screen | Primary components |
|---|---|
| Research Studio | record-header, accession, claim-card, edge-legend, glyph |
| Verify queue | gate-checklist, verify-row, evidence-quote, tuple-box |
| Evidence inspector | evidence-quote, claim-card, accession, honesty |
| Claim graph | node, edge, edge-legend, unsat, unmapped, drawer(inspector) |
| Contradictions | contradiction-specimen, condition-matrix, unsat, experiment-card |
| Experiments | experiment-card, regime, accession |
| Benchmarks | benchmark-row, table, honesty |
| Reports | report-head, claim-card, evidence-quote, edge-legend |
