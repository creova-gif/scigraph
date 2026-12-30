# scigraph marketing site (AXIOM)

Static, zero-build marketing site for SciGraph. Plain HTML/CSS, no framework,
no build step, no external JS. Only external dependency: Google Fonts
(Space Grotesk, IBM Plex Mono; Archivo Black on marketing-register pages only).

## Layout

- `index.html` — marketing home (design mock S13)
- `docs.html` — developer/CLI docs index (S14); index into README, not a mirror
- `security.html` — from `SECURITY.md` (S21)
- `changelog.html` — hand-converted Unreleased + 0.1.0 from `CHANGELOG.md` (S19)
- `status.html` — honest status shell (S20); no hosted service exists, so no live metrics
- `contact.html` — form GETs to a prefilled GitHub issue (S23); no backend endpoint
- `legal.html` — clearly-marked DRAFT stub (S24); no counsel-reviewed text exists
- `404.html` — dark-register 404 (S25)
- `assets/` — `site.css` token layer (verbatim `--sg-*` tokens from
  `SCIGRAPH_DESIGN_TOKENS.json`) + brand SVGs copied from `docs/design/brand/`

## Rules enforced

- Tokens verbatim; phosphor only on verification-pass/brand moments.
- Honesty line "Verified source ≠ scientific truth" in every footer.
- Metrics carry corpus qualifiers ("on the 30-paper benchmark corpus").
- `prefers-reduced-motion` respected; WCAG AA basics (skip link, landmarks,
  focus-visible, semantic HTML).
- Wordmark stays lowercase `scigraph` per brand guidelines.

## Open items needing human input

- ~~**Hosting decision**~~ — RESOLVED: GitHub Pages via `.github/workflows/pages.yaml`
  (Actions-based deploy on `site/**` changes to main). Live at
  https://creova-gif.github.io/scigraph/ . `og:image` now points at the absolute
  `assets/og-card.png` (rasterized 1200×630; SVG kept as source).
- **Legal text** — `legal.html` is a draft placeholder; real terms/privacy/DPA
  need counsel before any commercial surface ships.
- **Contact endpoint** — no public email exists; contact form routes to GitHub
  issues. Publish a real address if desired.
- **Case study (S27)** — `case-study.html` is a `noindex` template with
  `{{SLOT}}` placeholders and a publish checklist; needs customer-approved
  figures, quote, and naming decision before it can go live.
