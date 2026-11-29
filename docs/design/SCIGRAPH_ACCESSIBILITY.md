# SciGraph — Accessibility Standard (WCAG 2.2 AA)

Accessibility outranks pixel fidelity on any conflict. AXIOM's monochrome base is an advantage: nearly all failures would come from the one phosphor accent — it is tightly bounded.

## Contrast (measured on token pairs)
| Pair | Ratio | Use |
|------|-------|-----|
| ink #0E0E0D on paper #FAFAF7 | ~18.7:1 | all body/data |
| ink-70 on paper | ~7.3:1 | secondary + tertiary text — the floor for small text |
| ink-45 on paper | ~3.0:1 | large text (18px+/24px+ bold), borders, decoration, and disabled states (exempt); never body/meta/small text |
| signal-text #0A7A3B on paper | ~5.4:1 | verified/pass on light |
| signal-dark #3DFF8A on inkfield #111110 | ~12.1:1 | verified/pass on dark |
| signal #00E053 on paper | ~1.9:1 | **non-text only** — seams, lozenge fills. Never text, never the sole carrier |

## Non-color encoding (the moat is accessible by design)
- State is **shape + glyph + label**, never color: ■□▨▢ lozenges, hatched rejected, dashed proposed, `╳` contradicts — a monochrome photocopy loses nothing.
- Edge legend is printed text (`SUPPORTS —`), not a color key — there is no color key to fail.
- Phosphor is always redundant: verified = ■ + `VERIFIED` label + green. Removing the green loses no information.

## Interaction
- Focus: 2px ink outline, offset 2px — visible on paper and inkfield; never removed.
- Target size: accession chips, tabs, nodes ≥ 24px hit area (visual can be smaller, hit area can't).
- Keyboard: studio map `/` filter, `←→` select, `v` graph/evidence, `e` source — plus full tab order; no pointer-only paths to evidence.
- Motion: gate-check commit (140ms, ease-out, snaps) is the only functional motion; `prefers-reduced-motion` → instant state change, same information.

## Semantics
- Claims are `<article>` with accession as accessible name; gate checklist = `<ul>` of `<li>` with `[PASS]/[FAIL]` text (not icon-only).
- Tables are real `<table>` with `<th scope>`; the condition matrix's "differing" cells get `aria-label="differs"` in addition to the ink frame.
- `UNSAT{...}` chips get a plain-language `aria-label` ("conflict: direction −1 vs 0, conditions equal except dose").
- Live regions: verify-queue transitions announce `CLM-0077: VERIFIED` / `REJECTED stat_mismatch` — polite, once.

## Text
- Mono at ≥10.5px for data; 9px labels permitted only where a larger equivalent exists nearby (accession + state also spelled in the row). Letter-spacing tokens preserved.
- Direction arrows `↓↑·` always paired with the word (`decreases`) — symbols never alone in live text.
