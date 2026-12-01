# SciGraph — Creative Directions (Phase 2 · Gate A Package)

**Status:** Awaiting Gate A approval. All boards are **monochrome by design** — color is introduced only after a direction is selected, per the revised brief ("establish the creative direction in monochrome first").

**Specimen boards** (self-contained HTML, open in browser):
- `docs/design/directions/01-research-modernism.html`
- `docs/design/directions/02-computational-intelligence.html`
- `docs/design/directions/03-scientific-avant-garde.html`
- `docs/design/directions/04-evidence-atlas.html`

Each board includes: wordmark + responsive variants, mark system (primary / small / reversed / alt), graphic language, typography stack, marketing homepage concept, Research Studio contradiction specimen, graph visualization concept, and strengths/risks.

---

## The four directions

### A — Research Modernism · *the press that verifies*
Editorial serif (Newsreader) + Inter + Plex Mono. The graphic language is the scholarly apparatus: footnotes, marginalia, foliation, relation-typed edges as line grammar. Mark: the **Apparatus Asterisk** — four relation-strokes meeting at a verified node, reconstructible at 16px. Product = contradiction specimen pages with evidence quotes in italic serif and span addresses in the margin.

### B — Computational Intelligence · *the product, typeset*
Space Grotesk + Plex Mono only. The wordmark is a live expression — `scigraph[I×C×O]`; marks are **generative**: every claim's sha256 mints a deterministic 9-cell glyph field, so the identity is a system, not a logo. Grammar strips (`verify := doi ∧ span ∧ p ∧ n → admit|reject`) double as taglines. Product = verifier workbench with PASS/FAIL gate checklists and highlighted verbatim spans. Strongest for developer/CLI/GitHub surfaces.

### C — Scientific Avant-Garde · *the argument, on the wall*
Archivo Black caps + Archivo + Plex Mono. The contradiction is the display device: ruptured wordmark (`SCI—GRAPH.` split at the claim boundary), split panels, claims colliding at poster scale. Mark: **the Pair** — filled claim vs. outlined claim meeting at a fracture line. Product = the Evidence Collider (side-by-side specimens, UNSAT chips) with a required "quiet mode" for long sessions. Highest memorability; highest risk of feeling aggressive to conservative buyers.

### D — The Evidence Atlas · *literature, surveyed*
Inter + Fraunces italic + Plex Mono. A spatial epistemology: verified claims are **surveyed ground** (contour bands = evidence density), contradictions are **survey stations** (circle + triangle + point mark), research gaps are unmapped whitespace, experiments are proposed expedition sites. The **accession label** system (CLM-0077 · VERIFIED ◆) gives every object a museum-catalogue identity. Product = the Survey Sheet — station logs, claim specimens, triangulation maps.

---

## Evaluation matrix

| Criterion | A · Research Modernism | B · Computational | C · Avant-Garde | D · Evidence Atlas |
|---|---|---|---|---|
| Originality | ◐ serif-science is rare but precedented | ● generative claim-marks are novel | ● collision typography is novel | ◐ cartography is fresh for this category |
| Memorability | ◐ quiet | ◐ | ● highest | ◐ |
| Scientific credibility | ● highest — native grammar | ◐ reads "engineering tool" | ○ risk of feeling unserious | ◐ |
| Professionalism (pharma/R&D buyers) | ● | ◐ | ○ | ● |
| International relevance | ● Latin-script serif works broadly | ● notation is universal | ◐ caps-heavy, English-forward | ◐ metaphor translates |
| Visual differentiation vs competitors | ● no competitor is serif-editorial | ● | ● maximal | ● |
| Accessibility | ◐ serif small sizes need QA | ● high-contrast mono | ◐ massive caps + splits need care | ● calmest reading surface |
| Product scalability (long sessions) | ● | ● | ◐ needs quiet mode | ● best suited |
| Engineering feasibility | ● static SVG edges, no deps | ● generative needs a mint function | ● mostly typography | ◐ contour rendering is the costliest |
| OpsGraph family resemblance | ◐ shared discipline, different voice | ◐ shared data grammar | ○ most distant | ◐ closest metaphor — needs differentiation guardrails |
| Color flexibility at Gate B | ◐ | ● any single accent works | ● poster + one alarm accent | ● cartographic accents natural |

● strong · ◐ moderate · ○ weak

## Guardrails carried into every direction

- Relation edges never rely on color: SUPPORTS solid / REPLICATES parallel / CONTRADICTS crossing / QUALIFIES dashed.
- "Verified source ≠ scientific truth" — every board's product surface keeps the honesty clause, UNSAT states, and `PROPOSED — review required` labels.
- No gradients, glow, network-nebula imagery, atom/DNA/sparkle marks, pill CTAs, or generic dashboard chrome.
- Wordmark-first in all four; marks justified only where they encode product structure.
- OpsGraph: share governance discipline (tokens, registry, change policy, honesty semantics), never metaphors (dial/calibration/tolerance bands) or palette.

## Recommendation

**Primary: D — Evidence Atlas** with **A's editorial apparatus** retained in reports and long-form surfaces. D is the most defensible answer to "distinctive, contemporary, premium": a spatial verification metaphor no competitor owns, calm enough for research sessions, and it gives the empty-state problem (sparse early graphs) a native visual language — unmapped terrain is a feature, not a bug. The accession system doubles as the scientific semantic system at near-zero design-system cost.

**Fallback:** B if the audience skews developer-first; C if marketing impact outweighs product calm.

*Gate A decision required before Phase 3 (final logo, palette, typography lockup).*
