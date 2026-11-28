# SciGraph — Motion System

Motion in SciGraph is **computational, not organic**: state changes are instant or stepped — like a solver committing a result, not an organism easing into place. Anything that suggests "AI thinking" (shimmer, typing dots, breathing loaders) is banned: the verification is deterministic and must look it.

## Duration & easing

| Token | Value | Use |
|---|---|---|
| `instant` | 0ms | State flips (PASS/FAIL chips, verification marks) |
| `step` | 120ms, `steps(1)`/`linear` | Chip commits, lozenge state changes, checklist rows revealing |
| `commit` | 180ms, `cubic-bezier(.3,0,.9,1)` | Panels opening, drawers, inspector slides |
| `traverse` | 240ms, `cubic-bezier(.2,.6,.2,1)` | Graph focus moves, node neighborhood reveal |
| `field` | 400–800ms staggered, `steps(4)` per cell | Claim-glyph minting, accession stamp sequence |

**Easing rule:** nothing bounces or overshoots. Entries commit downward-in (panels slide from their anchor edge). Exit is always `instant` — verified objects don't fade away, they're removed or stamped rejected.

## Signature motions

1. **The Gate Reveal** — verification results appear as a checklist *stamping* row-by-row (`step`, top-to-bottom), ending with the verdict chip. The motion IS the product's determinism.
2. **The Mint** — a claim-glyph field materializes cell-by-cell (`field`, 9 steps) on claim selection. Never re-animates on revisit (a verified thing stays minted).
3. **The Traverse** — graph focus jumps between related claims along the relation edge (240ms), edge grammar visible during transit — SUPPORTS slides, CONTRADICTS snaps.
4. **The Stamp** — accession + state lozenge presses in with a 1px translate and `instant` opacity commit, like a cataloguing stamp. Used on verification completion and report headers.
5. **The Split** (C-register only) — contradiction panels shear apart along the fracture seam on scroll. Marketing only.

## What never moves

- Verified source quotations — they are fixed text, like the paper itself.
- UNSAT cores and solver output — presented as computed facts, appear `instant`.
- Provenance manifests/receipts — motion would imply mutability.

## Loading & waiting

- Deterministic processes (verify, solve): step-progress bar with real stage names (`ingest → extract → verify → graph → solve`), never spinners.
- Indeterminate waits (network): static `[WORKING]` tag, pulsing not allowed — honesty over theatre.
- Skeletons: none. Content arrives in `step` commits or the section shows its accession-empty state (`UNMAPPED`).

## Reduced motion

`prefers-reduced-motion` → all motion collapses to `instant`. Gate Reveal becomes a fully-rendered checklist (no staging). Information encoded by staged reveal is always also encoded statically — motion is never the only channel.
