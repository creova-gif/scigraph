# SciGraph — Typography Exploration → Final System

## Evaluated stacks (from the four direction boards)

| Stack | Where tested | Verdict |
|---|---|---|
| Newsreader + Inter + Plex Mono | Direction A board | Retired with A — excellent editorial voice, wrong direction |
| **Space Grotesk + IBM Plex Mono** | Direction B board | **SELECTED** — the grammar stack |
| Archivo Black + Archivo + Plex Mono | Direction C board | Absorbed: Archivo Black only, C-register (marketing) |
| Inter + Fraunces italic + Plex Mono | Direction D board | Retired — accession system kept, type not needed |

## Final type system — "the grammar stack"

Two faces carry 95% of the product; a third is quarantined to marketing.

### 1. Space Grotesk — voice & display
- Roles: wordmark (`scigraph`, lowercase 500), display headlines (500, −0.02em), UI body (400/500), data labels.
- Why: engineered grotesk with visible joints — reads computational without sterility; lowercase works as a product-expression voice.
- License: OFL (Google Fonts) — self-host woff2, `font-display: swap`. Fallback: `system-ui, -apple-system, "Segoe UI", sans-serif`.

### 2. IBM Plex Mono — grammar & data
- Roles: accession IDs (CLM-0077), span addresses `[RESULTS 2847:3012]`, DOIs, tuple notation `I×C×O`, tags `[PASS]`/`[FAIL]`, code, CLI, UNSAT expressions, tabular figures.
- Why: Plex Mono is built for aligned technical data; the grammar strips render identically in UI and terminal — the same voice the CLI speaks.
- License: OFL. Fallback: `ui-monospace, "SF Mono", Menlo, monospace`.

### 3. Archivo Black — C-register only (marketing/social)
- Roles: poster headlines, GitHub social preview, contradiction-comparison marketing figures. **Never in the research workspace, reports, or CLI.**
- License: OFL. Fallback: `"Arial Black", sans-serif`.

## Scale (8pt grid, rem base 16)

| Token | px | Face | Usage |
|---|---|---|---|
| `display-xl` | 88/0.92 | Grotesk 500, −0.03em | Hero statements |
| `display-lg` | 56/1.0 | Grotesk 500, −0.025em | Section heads, reports |
| `display-md` | 36/1.05 | Grotesk 500, −0.02em | Page titles |
| `poster` | ≥64/0.85 | Archivo Black, caps | C-register only |
| `h1` | 28/1.15 | Grotesk 600 | Screen titles |
| `h2` | 20/1.25 | Grotesk 600 | Panel titles |
| `body` | 15/1.6 | Grotesk 400 | Long-form |
| `small` | 13/1.5 | Grotesk 400 | Secondary |
| `mono-data` | 12–13/1.8 | Plex Mono 400 | Evidence, tables, code |
| `mono-tag` | 10/1.4, +0.14em | Plex Mono 500 | Tags, accessions, legends |
| `caption` | 11/1.4 | Grotesk 400 | Captions, footnotes |

## Rules
- **Scientific notation always in mono:** `I×C×O`, p-values, `n=`, spans, DOIs — never rendered in proportional faces.
- **Tuple grammar is canonical:** `×` (U+00D7) not `x`; `∧` `→` `≠` `∈` `∥` `╳` `┄` are the grammar's glyphs.
- Tabular numerals (`tnum`) required for all data tables.
- Evidence quotations: Grotesk regular, left border 2px ink — no italics needed (mono address carries the citation).
- Minimum body 13px product / 15px long-form. Mono tags floor 9px.
