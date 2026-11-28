# SciGraph — Brand Guidelines (Gate B candidate, v0.1)

**System name:** **AXIOM** — the design system's working name. An axiom is the fixed statement everything else is checked against; it names both the grammar-first identity and the verification moat. (Alternatives considered: PRAXIS, RECEIPT, TUPLE — all weaker on meaning or pronunciation.)

## 1. Brand in one line
`scigraph` — the verified-claim engine. Every claim admitted verbatim, or rejected with a recorded reason.

## 2. Voice
- **Cite, don't claim.** Numbers arrive with corpus and limits attached.
- **Verify, don't vouch.** `VERIFIED` means checks passed, not truth.
- **State, don't sell.** Monotone confidence; the data is the drama.
- Grammar expressions preferred over adjectives: `verify → admit|reject[r]`.
- Banned marketing words: revolutionary, cutting-edge, magic, intelligent ("computational" ok), AI-powered (use "neuro-symbolic" only when accurate — extraction is neural, reasoning is symbolic/deterministic).

## 3. Logo
- Wordmark `scigraph` lowercase Grotesk 500 — never capitalized mid-word, never "SciGraph" in brand-controlled surfaces (kept legal forms only where required: repo/org display).
- Extended wordmark `scigraph[I×C×O]` — heroes, README, CLI banner.
- Mark: Tuple Cell (`I×C`/`×O` in square); ×-Node essence ≤16px.
- Lockups, clear space, minimums, don'ts → SCIGRAPH_LOGO_EXPLORATION.md.

## 4. Color
- Monochrome-first: ink `#0E0E0D` on paper `#FAFAF7`; dark = inkfield `#111110`.
- ONE accent family — phosphor: `#00E053` decorative / `#0A7A3B` text / `#3DFF8A` on dark. Job: verification-pass + brand moments only. Never on relation edges, never decoration.
- Relations, contradictions, uncertainty: achromatic — encoded in line-style, lozenge, hatch, tag (SCIGRAPH_SCIENTIFIC_SEMANTICS.md).

## 5. Typography
- Space Grotesk (voice/display/body) + IBM Plex Mono (grammar/data/tags) + Archivo Black (C-register, marketing only). OFL, self-hosted.
- Scientific notation always mono. `×` not `x`. Full scale → SCIGRAPH_TYPOGRAPHY_EXPLORATION.md.

## 6. Graphic language
- Grammar strips, deterministic claim-glyphs (sha256-seeded 3×3), accession labels (CLM/PPR/CONTRA/EXP/SPAN/WS + state lozenge), relation-edge grammar, square nodes, UNMAPPED empty states, C-register split panels. Spec → SCIGRAPH_GRAPHIC_LANGUAGE.md.

## 7. Motion
- Computational steps, not organic easing: `instant`/`step`/`commit`/`traverse`/`field`. Signature: Gate Reveal, Mint, Traverse, Stamp, Split (marketing only). Reduced-motion = all instant → SCIGRAPH_MOTION_SYSTEM.md.

## 8. Honesty semantics (non-negotiable)
- `Verified source ≠ scientific truth` caption on every verification surface and export header.
- Rejected evidence stays visible with typed reasons. Proposals wear `PROPOSED — expert review required`.
- Benchmark numbers always carry corpus limits (`on the 30-paper benchmark corpus`).

## 9. Family resemblance (OpsGraph)
- Shared: token/manifest/change-policy governance, record headers, accession-style tags, mechanical motion, honesty semantics, banned list.
- Distinct: grotesk+mono voice (vs Cabinet Grotesk), square nodes + grammar glyphs (vs dial/instrument marks), phosphor accent (vs three-semantic-hue contract), generative claim-glyphs (vs calibration bands).
- Never borrow: warm paper, tolerance bands, readiness metrics, OGDS palette, serif editorial voice.

## 10. Surfaces
- **Product:** calm mono, accession tags, gate-check checklists, square-node graph.
- **Marketing:** may enter C-register (Archivo Black, split panels, phosphor strips).
- **CLI/developer:** mono-first; `SCIGRAPH` mono wordmark, grammar strip banner, accession output.
- **Reports/exports:** mono data + grotesk prose, honesty header, accession stamps.
