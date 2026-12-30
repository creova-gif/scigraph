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
| `sg-unsat` | UNSAT chip | solver `unsat_core` | collapsed, expanded (constraint rows) — shipped class `sg-unsat-core` |
| `sg-contradiction` | Contradiction specimen | `ContradictionPair` (kind, claim_a, claim_b, discriminating_condition) | dir-conflict, null-conflict, cond-divergence |
| `sg-condition-matrix` | Condition matrix | condition dicts per claim | matching-cell, differing-cell (framed), missing (—) |
| `sg-regime` | Regime band | regime analysis output | compatible-set, incompatible-set |
| `sg-experiment` | Experiment card | `FalsifiableExperiment` | proposed (dashed + banner), reviewed, rejected, imported |
| `sg-benchmark` | Benchmark row | eval metrics | measured, illustrative (labeled), corpus-context |
| `sg-honesty` | Honesty caption | static | mandatory slot — cannot be omitted |
| `sg-report-head` | Report header | workspace + revision + sha256 | verified-artifact, draft |
| `sg-unmapped` | Empty/gap state | none | `UNMAPPED — <reason>` + sparse grid field |

## Shipped additions — implementation audit (PROPOSED, pending dedicated QA pass)

Components present in `src/scigraph/ui/` (sg.css + screens.js) that shipped before registry coverage. Per governance "unregistered = PROPOSED"; each entry records the shipped contract. Promotion to STABLE requires the 6-gate QA pass per `DESIGN_GOVERNANCE.md`.

**QA audit 2026-12-29 (agent pass, gate 1 mechanical + targeted review):** literal-color sweep of `screens.js`/`sg.js`/`sg.css` found and fixed two violations — graph-edge strokes hardcoded `#0E0E0D` (now `stroke: var(--sg-ink)` on `.sg-edge-g line`, achromatic grammar preserved) and S26 auth messages referencing undefined `--sg-fail`/`--sg-pass` vars whose hex fallbacks (`#b3261e`/`#1a7f37`) rendered off-system red/non-phosphor green (now `var(--sg-signal-text)` for pass, ink + `!` prefix for fail — the system's monochrome error convention). Remaining literal-color sweep is clean. Gates 2–5 verified per-entry below where noted; STABLE promotion still requires human sign-off.

| ID | Component | Shipped contract | States | QA notes |
|---|---|---|---|---|
| `ax-app-shell` | App chrome | `sg-shell`/`sg-topbar`/`sg-nav`/`sg-main`/`sg-footbar`/`sg-skip`/`sg-live` | default | skip-link + `aria-live="polite"` announcer ship in index.html; topbar carries `ax-record-header` content |
| `sg-kpi` | KPI stat tile | `sg-kpi-row`/`sg-kpi` (`.v` value, `.l` label, `.v.pass` signal-text) | default, pass | S01 studio + S09 benchmark surfaces; values are real counts, `— not reported` via `SG.absence` when null |
| `sg-banner` | Epistemic banner | `sg-banner` + `.proposed`/`.error` | proposed, error | carries `PROPOSED`/`REVIEW` mono-tags on experiment + needs-review surfaces; never asserts verification |
| `sg-auth-suite` | Account surfaces | `sg-auth-card`, login form, token pane, sessions table, `sg-onboard-steps`, `sg-revoke`, `sg-signout` | default, error, busy | S12 Settings + S26 sign-in; session ids rendered as one-way digests only |
| `sg-skeleton-tag` | Loading placeholder | dashed hairline mono tag | loading | used while workspace data resolves; replaced by content, never spinner |
| `sg-report-frame` | Report artifact frame | rendered by `explorer.py:render_claim_graph_html` (served at `/api/v1/report?format=html` and `scigraph report`), standalone AXIOM-token document — not an AXIOM-UI class | default | S11 report surface; hosts `sg-report-head` + honesty line |
| `sg-specimen` | Contradiction claim-pair seam | `sg-specimen` grid: `.light-side` claim A / `.seam.dark-side` claim B / `.seam::before` 3px signal edge | light-side, seam-dark-side | **QA flag RESOLVED (agent audit):** seam uses `--sg-signal` matching approved mock s06 — sanctioned verification-moment use, not decoration: both flanking claims carry `■ VERIFIED` marks (the accent marks the verification boundary that makes the conflict matter — SCIGRAPH_ADVANCED_UX §specimen, consistent across SCREEN_INVENTORY/USER_JOURNEYS/CLAIM_GRAPH_UX). Non-color redundancy present: seam is a structural column split + both sides carry text VERIFIED tags; it is a layout seam, not a graph relation edge (those stay achromatic per edge grammar). Human sign-off still required for STABLE promotion |
| `sg-graph-inspector` | In-canvas inspector overlay | `sg-graph-inspector` absolute panel inside `sg-graph-wrap`; `.sg-in` commit transform 240ms | hidden, sg-in (open) | S05 node-selection inspector; pairs with `sg-graph-hud` (corner readout), `sg-graph-band` (dashed regime bands), `sg-edge-g.traverse` neighborhood emphasis — all achromatic per edge grammar |
| `sg-matrix` | Condition matrix (shipped class for `sg-condition-matrix`) | `sg-matrix` table: `td.differs` framed / `td.missing` `—` | differs, missing | shipped class name is `sg-matrix`; registry ID remains `sg-condition-matrix` — alias recorded here, rename deferred (protected CSS) |
| `sg-absence` | Absence marker | `SG.absence("not reported")` → `sg-absence` mono ink-62 | not-reported | implements the data-contract rule "missing stats show `— not reported`, never invented" |
| `sg-empty` | Inline empty state | dashed hairline mono note | empty | distinct from `sg-unmapped` (which carries `UNMAPPED — <reason>` + sparse field); use `sg-empty` for compact in-panel empties |

**Dead-CSS cleanup (done):** `sg-chip`/`sg-chips`, `sg-tabs`, `sg-textarea`, `sg-unsat` (parent — only `sg-unsat-core` ships), `sg-verified-text`, `sg-mono-kicker`, `sg-mono-pre`, `sg-body`, `sg-claim-card-body` had no references in shipped JS and were removed from `sg.css`. Remaining dead candidates: none known.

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
