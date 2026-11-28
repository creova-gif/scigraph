# Marketing Website UX + Copy Rules (S13)

The one surface where the **C-register** (Archivo Black poster typography) is allowed — quarantined to marketing only. Every claim on the site must still pass the product's own honesty bar.

## Page architecture (single scroll, print-adjacent)

```
1. POSTER HERO        — Archivo Black headline + scigraph[I×C×O] + one phosphor moment
2. THE CLAIM          — what the product is, in one sentence, then the receipt
3. THE GATE           — verify animation: candidate → gate-check → ■ or REJECTED[reason]
4. THE SPECIMEN       — contradiction specimen as the hero visual (it sells itself)
5. THE NUMBERS        — benchmark metrics, corpus-qualified
6. THE HONESTY BLOCK  — "Verified source ≠ scientific truth" as a feature
7. CLI FOOTER         — install + the banner; developer surface
```

## Hero copy (candidate)

> **EVERY CLAIM CARRIES ITS RECEIPT.**
> SciGraph extracts claims from scientific literature, verifies each one verbatim against its source, and shows you exactly what didn't survive the gate — rejections included.

Sub: `scigraph benchmark → 150/150 decoys rejected · on benchmark corpus`

## Copy rules (binding)
- **Never** "AI that reads papers for you", "finds the truth", "99% accurate", "automated peer review".
- Every metric carries `on benchmark corpus` — the qualifier is part of the number.
- Rejected evidence is featured, not footnoted — the reject drawer is a selling point.
- Motion: gate-check only (commit, 140ms) — no floating orbs, no parallax theatre.
- Phosphor: hero moment + verified marks only. Marketing doesn't get a second color.
- Social/OG: `sg-social-preview.svg` — accession-stamp frame, never a fake UI screenshot.

## Developer surface (S14)
- CLI banner (`brand/cli-banner.txt`) at every `scigraph` invocation; commands are the nav: `ingest · extract · verify · graph · solve · benchmark · report`.
- Docs: same AXIOM at mono scale — command blocks with accession stamps, honesty line in the footer.
- Reports (S11): the export is the product's own poster — SG-# header, manifest sha, claim cards, specimen renders, honesty footer. If a report doesn't look like SciGraph, it's broken.
