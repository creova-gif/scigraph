# ADR-008: SciGraph Brand Direction — Gate A Decision
- **Status:** Accepted
- **Owner:** Justin Mafie

## Context
Phase 2 of the design workstream produced four monochrome creative directions
(`docs/design/directions/`): A Research Modernism, B Computational Intelligence,
C Scientific Avant-Garde, D Evidence Atlas. The brief requires Gate A approval
before finalizing logo, color, typography, and the design system name.

## Decision
Direction **B — Computational Intelligence** approved as the primary identity,
with two bounded absorptions:

- **From C:** the contradiction-as-display-type register for marketing, GitHub,
  and social surfaces only (never in the research workspace, which stays calm).
- **From D:** the accession-label system (CLM/CONTRA/EXP/PPR + state lozenge) as
  the object-identity layer, and "unmapped whitespace = research gap" as the
  empty-state language.

Direction A's serif editorial apparatus is retired for this identity; reports
use the same grotesk+mono stack.

## Alternatives Considered
- D Evidence Atlas (recommended): strong spatial epistemology; rejected on
  audience skew — SciGraph's near-term users are engineers/researchers who read
  the grammar natively, and B's generative identity is more defensible.
- A / C standalone: A rejected (academic-press risk); C kept only as a
  marketing register due to long-session readability concerns.

## Consequences & Failure Modes
- A mint function (`claim-glyph`) must be specified deterministically — the
  generative identity fails if two generators disagree; spec lives in
  SCIGRAPH_GRAPHIC_LANGUAGE.md.
- C-register must be quarantined to marketing; mixing poster type into the
  studio would break readability for extended sessions.
- Color is now unlocked for Gate B: near-monochrome base + one reserved accent
  under evaluation (see SCIGRAPH_COLOR_EXPLORATION.md).
