# SciGraph — Scientific Graphic Language (Direction B + C/D absorptions)

The graphic system is derived from the product's data structures. Every device encodes real state — nothing decorative.

## 1. The grammar strip

Canonical notation rendered as display text — homepage, README, reports, CLI splash:

```
claim         := ( intervention × condition × outcome ) → direction
verify        := doi∈source ∧ span[s:e]=verbatim ∧ p∈source ∧ n∈source
edges         := SUPPORTS — | REPLICATES ∥ | CONTRADICTS ╳ | QUALIFIES ┄
contradiction := UNSAT{ dir(a) ≠ dir(b) | conditions equal }
experiment    := propose( Δcondition → falsify(h) | review required )
receipt       := [section start:end] · doi · sha256
```

Rules: Plex Mono only, grammar glyphs are load-bearing (`×` `∧` `→` `≠` `∈`). A short form — `VERIFY → GRAPH → SOLVE → PROPOSE` — is the pipeline tagline.

## 2. Claim-glyph — the generative identity layer

Every claim mints a deterministic 3×3 glyph. **This is not the logo** — it's the identity-as-data layer (like DNA sequencing gels as brand imagery, but computed from real objects).

**Mint specification (deterministic — generators must not diverge):**
```
seed  = sha256(paper_id + "|" + normalized_tuple + "|" + span_start)
cells = 9 nibbles from seed[0:36 bits], each mapped to one of 9 primitives:
  0 ▢ outline · 1 ▨ hatch · 2 ▩ dashed-outline · 3 ╳ cross · 4 ╱ diagonal
  5 ○ ring · 6 ● filled-disc · 7 ─ bar-h · 8 ┼ plus
render order: row-major, primitives at 80% cell, 2px stroke
```
- Verified claims → glyph rendered in ink; candidate → outline strokes; contested → hatched cells.
- Displayed beside the claim's accession ID in the claim explorer, on the card in the studio, and as fields in marketing graphics.
- The wordmark never becomes a glyph field — the field is data, not decoration.

## 3. Accession system (absorbed from Direction D)

Every object carries a museum-catalogue label — prefix + serial + state lozenge:

| Prefix | Object | Example |
|---|---|---|
| `CLM` | ScientificClaim | `CLM-0077` |
| `PPR` | Paper | `PPR-014` |
| `CONTRA` | ContradictionPair | `CONTRA-0027` |
| `EXP` | FalsifiableExperiment | `EXP-0008` |
| `SPAN` | EvidenceSpan | `SPAN-0312` |
| `WS` | Workspace | `SG-WS-CARDIO-02` |

**State lozenges** (rotated square, 9px): ■ filled = verified · □ outline = candidate/unverified · ▨ hatched = contested · ▨ dashed = proposed/insufficient. Lozenges travel with the ID everywhere — tables, graph nodes, CLI output (`clm-0077 [VERIFIED]`).

## 4. Relation-edge grammar (achromatic, mandatory)

| Relation | Encoding | Why |
|---|---|---|
| SUPPORTS | solid 1.5px line | agreement, quiet |
| REPLICATES | parallel double line | independent confirmation — two tracks |
| CONTRADICTS | solid line + perpendicular cross-cut (╳) | the rift; the only heavy edge |
| QUALIFIES | dashed line | conditional, partial |
| Unclassified | dotted light line | pending computation |

Never color-coded. CONTRADICTS may take the signal accent ONLY in the C-register marketing layer — in product it stays ink.

## 5. Node language

Claims are squares (never circles — circles read as generic network art):
- ■ filled = verified admitted
- □ outline = candidate (in the verify queue)
- ▨ hatch-fill = contested (member of a contradiction pair)
- ▢ dashed outline = insufficient evidence / rejected-but-retained

Direction of effect is never encoded in node geometry (misleading); it lives in the tuple text + stat row.

## 6. The C-register (marketing only — absorbed from Direction C)

For homepage heroes, GitHub social previews, posters:
- Contradiction pairs rendered as split panels — claim A light, claim B ink — meeting at a fracture seam.
- Archivo Black caps, ruptured `SCI—GRAPH.` treatment permitted here only.
- The phosphor accent permitted as terminal/bar strips.
- **Boundary:** none of this enters Research Studio, reports, or exports.

## 7. Fields & whitespace (absorbed from Direction D)

- Sparse graph states render as deliberate empty grid fields with a single accession tag: `UNMAPPED — no verified claims in this region` — empty state is content, not error.
- Marketing may use large claim-glyph fields (seeded from real benchmark claims) as hero texture.

## 8. Iconography

No pictographic icon library. The system uses: grammar glyphs (× ∧ → ≠ ╳ ┄), state lozenges, accession prefixes, and the claim-glyph primitives. Where UI chrome needs affordances, use text tags (`[EXPORT]` `[OPEN]` `[REVIEW]`) — consistent with the grammar voice.

## 9. Banned list (shared with OpsGraph discipline, product-specific)

No gradients, glow, glassmorphism, nebula/network clip-art, atom/DNA/brain/sparkle/magnifier marks, rounded pills, drop-shadow cards on cards, kickers in colored pills, "AI"-anything, or color-coded relation edges.
