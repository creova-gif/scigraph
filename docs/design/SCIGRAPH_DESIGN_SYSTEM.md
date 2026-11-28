# SciGraph — AXIOM Design System (v1.0, Gate B approved)

AXIOM is the SciGraph design system: **the product's grammar as the interface's grammar.** Two typefaces, one accent with one job, achromatic relation semantics, mechanical-stepped motion. Governance mirrors OpsGraph's OGDS discipline — tokens in `SCIGRAPH_DESIGN_TOKENS.json`, components registered in `SCIGRAPH_COMPONENT_REGISTRY.md`, protected-file changes need explicit approval.

## 1. Foundations

| Foundation | Decision |
|---|---|
| **Space** | 8px base, scale `0/4/8/12/16/24/32/48/64/96` |
| **Radius** | 0–2px only (square objects are the visual identity — no pills) |
| **Borders** | hairline 1px `ink-10` / default 1.5px `ink-25` / frame 2px `ink` |
| **Elevation** | none — hierarchy via borders + `well` surfaces, never shadows |
| **Grid** | 24-col product grid; 12-col marketing; 32px gutters; evidence rows snap to 8px |
| **Density** | research-dense: body 15px, tables 12.5px mono, tags 10px mono |
| **Motion** | `instant/step/commit/traverse/field` — computational steps, never organic |
| **Mode** | light (`paper`) primary; dark (`inkfield`) for product dark mode + C-register |

## 2. Core component catalogue (summary — full spec in COMPONENT_REGISTRY)

`record-header` · `accession-tag` · `state-lozenge` · `mono-tag` · `button (solid/ghost/text)` · `input` · `select` · `tab-strip` · `table (tabular)` · `panel` · `drawer` · `dialog` · `tooltip` · `toast` · `progress-stages` · `breadcrumbs` · `search-field` · `filter-rail`

## 3. Scientific components (the moat, made reusable)

| Component | Contract (maps to models.py) |
|---|---|
| `claim-card` | ScientificClaim — accession, tuple (I/C/O rows), direction, stat row (p/n/effect), state lozenge, span address, glyph |
| `evidence-quote` | EvidenceSpan — verbatim quote, `[SECTION start:end]` address, DOI, matched-token highlight |
| `gate-checklist` | verification checks — `[PASS]`/`[FAIL]` rows + verdict chip + reason code |
| `tuple-box` | ClaimTuple — intervention/condition/outcome/direction, mono, keyed fields |
| `edge-legend` | relation grammar — ∥ ╳ ┄ · glyphs + line samples, always printed |
| `graph-node` | claim square — fill encodes state (■ verified / □ candidate / ▨ contested / ▢ insufficient) |
| `claim-glyph` | sha256-seeded 3×3 primitive field (spec: GRAPHIC_LANGUAGE §2) |
| `unsat-chip` | UNSAT core — `UNSAT{...}` expression, constraint rows |
| `contradiction-specimen` | ContradictionPair — split panel, two claim-cards + discriminating-condition row |
| `condition-matrix` | condition comparison — dose/temp/etc. rows, differing cells framed |
| `experiment-card` | FalsifiableExperiment — EXP accession, hypothesis, discriminating condition, falsification criteria, `PROPOSED — review required` banner |
| `benchmark-row` | metric + value + corpus context + `on benchmark corpus` suffix |
| `paper-card` | Paper — PPR accession, title, DOI, layout profile, ingest status, span count |
| `verify-queue-row` | candidate — accession, checks summary, verdict, retained reason |
| `honesty-caption` | the required `verified source ≠ scientific truth` footnote — mandatory slot |
| `regime-band` | experimental regime — condition ranges + compatible claim sets |
| `report-header` | SG-#### record + workspace + revision + sha256 + honesty line |

## 4. Interaction states (all components)

`default · hover (well bg) · focus (2px ink outline + > marker) · active · selected · loading ([WORKING] tag) · empty (UNMAPPED) · error (! mono banner) · disabled` + scientific states: `unverified · verification-failed · insufficient · contested · conditional-divergence · source-unavailable · stale`

## 5. Composition rules

- **Record header on every screen:** `SG-<id> · <context> · <rev>` — product surfaces are artifacts.
- **Honesty caption is a mandatory slot** in claim detail, verify queue, and every export.
- **Proposed/simulated objects render in still, dashed treatment** — never animated, never near the accent.
- Evidence quote ↔ claim-card pairs are the canonical reading unit — claim left, source right (or stacked on <720px).
- Numbers in tables are mono tabular; p-values/units preserved verbatim.

## 6. Accessibility (WCAG 2.2 AA — full doc: SCIGRAPH_ACCESSIBILITY.md)

- Text contrast: ink/paper 15.8:1, signal-text/paper 5.1:1, signal-dark/inkfield 5.9:1.
- Every meaning has a non-color channel (lozenge shape, tag text, line style).
- Graph has a mandatory accessible table alternative (same data, same order).
- Focus visible everywhere: 2px ink outline, never suppressed.
- `prefers-reduced-motion` → all motion instant.

## 7. Where AXIOM lives

- Standalone HTML explorer (`explorer.py` serves static HTML — AXIOM CSS is a single stylesheet, no framework).
- Static report exports (same CSS subset).
- Marketing site (adds C-register).
- CLI (text-only register — accession/tag/grammar tokens as ASCII).
