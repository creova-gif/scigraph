# SciGraph — Engineering Handoff

## What engineering gets
- **Tokens**: `SCIGRAPH_DESIGN_TOKENS.json` v1.0 — import verbatim; the CSS custom-property names are already `--sg-*`.
- **Components**: `SCIGRAPH_COMPONENT_REGISTRY.md` — names + states; anything not in it ships `PROPOSED`.
- **Screens**: `docs/design/screens/*.html` — self-contained mock references; layout intent, not production CSS.
- **Governance**: `DESIGN_GOVERNANCE.md` + `DESIGN_MANIFEST.json` + `SCIGRAPH_EPISTEMIC_TRANSPARENCY.md` — the rules that make a UI "SciGraph" vs "generic data app".
- **Assets**: `docs/design/brand/*.svg` + `cli-banner.txt`.

## Token → CSS mapping (drop-in)
```css
:root{
  --sg-ink:#0E0E0D; --sg-paper:#FAFAF7; --sg-well:#F2F2EE; --sg-inkfield:#111110;
  --sg-ink-70:rgba(14,13,12,.7); --sg-ink-45:rgba(14,13,12,.45);
  --sg-ink-25:rgba(14,13,12,.25); --sg-ink-10:rgba(14,13,12,.10);
  --sg-signal:#00E053; --sg-signal-text:#0A7A3B; --sg-signal-dark:#3DFF8A;
  --sg-font-grotesk:"Space Grotesk",system-ui,sans-serif;
  --sg-font-mono:"IBM Plex Mono",ui-monospace,monospace;
  --sg-font-poster:"Archivo Black",sans-serif; /* marketing register only */
}
```

## Hard rules for implementers
1. Phosphor = verification-pass + brand moments only. Lint rule candidate: `--sg-signal*` banned outside `.sg-verified`, `.sg-brand`.
2. State is shape+glyph+label — never color alone (see accessibility doc).
3. Every datum renders on its epistemic rung; every metric carries its qualifier.
4. Honesty line `Verified source ≠ scientific truth` ships wherever a citation can be produced.
5. Motion = gate-check commit (140ms ease-out) + reduced-motion fallback. Nothing else animates.
6. Missing data renders as designed absence (`— not reported`, `SOURCE-MISSING`, `UNMAPPED`) — never blank, never interpolated.

## Suggested component names (registry-aligned)
`SgAccessionChip` `SgLozenge` `SgClaimCard` `SgTupleBox` `SgGateChecklist` `SgEvidenceQuote` `SgConditionMatrix` `SgUnsatChip` `SgClaimGlyph` `SgStageRail` `SgEdgeLegend` `SgUnmapped` `SgHonestyLine` `SgSpecimen`

## Fonts
Space Grotesk 400/500/600 + IBM Plex Mono 400/500/600 via Google Fonts; Archivo Black loaded only on marketing surfaces (route-split the font payload — don't ship it to the app).

## Known open items for eng
- Graph rendering: SVG/canvas choice is implementation's; the **grammar is fixed** (achromatic edges, glyph corners, printed legend).
- Glyph minter: sha256 → 3×3 symbol grid — deterministic function, spec in `SCIGRAPH_GRAPHIC_LANGUAGE.md`.
- `scigraph report` HTML template should share these tokens — the report is a product surface.
