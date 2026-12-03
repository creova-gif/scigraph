# AXIOM v1.0 Collateral — KIT-01 + KIT-02 + S15 + KIT-03

Print-ready SVGs generated from the Paper file
`01M8HV4DQXQQ1TGMG8V6N6WW4A` (artboards KIT-01 `6Z-0`, KIT-02 `83-0`,
S15 flyer/poster on p1, KIT-03 social kit `IW-0` on p4).
All text is outlined vector paths — files render identically in print,
`<img>`, and PDF pipelines without font dependencies.

## KIT-01 — Print & ID

| File | Size (px @96dpi) | Use |
|---|---|---|
| `business-card-front.svg` / `business-card-back.svg` | 336×192 (3.5×2in) | Business cards |
| `id-badge.svg` | 340×480 | Staff ID badge |
| `letterhead.svg` | 816×1056 (US Letter) | Letterhead |
| `mail-label.svg` | 600×400 | Specimen/shipping label |
| `decal.svg` | 480×480 | Sticker/decal (C-register) |

## KIT-02 — Backdrop Drops

600×600 seamless-ish pattern tiles. All drops are achromatic;
`#00E053` signal appears only on verified marks (drops D, F).

| File | Pattern |
|---|---|
| `backdrop-a-claim-glyph-field.svg` | □◆◇▢ glyph field — hero/matrix |
| `backdrop-b-contour-density.svg` | Contour chevrons — contradiction/gap surfaces |
| `backdrop-c-edge-grammar.svg` | ─∥╳┄ edge-grammar stripes — borders/dividers |
| `backdrop-d-phosphor-moment.svg` | One signal ■ in dim field — verified node |
| `backdrop-e-accession-register.svg` | CLM/PPR/CONTRA register lines — docs/footers |
| `backdrop-f-x-node-tile.svg` | ╲■╱ ×-node — avatars/social tiles |

## S15 — Flyer / Poster / Banner / Spec card (C-register)

| File | Size | Use |
|---|---|---|
| `poster-a3.svg` | 1122×1587 (A3 portrait) | Wall poster |
| `hand-bill.svg` | 480×672 (5×7in) | Hand-bill / flyer |
| `banner-2x1m.svg` | 2000×1000 | Conference banner |
| `spec-card.svg` | 480×768 (5×8in handout) | "What verification means here" leave-behind |

## KIT-03 — Social Kit

| File | Size | Use |
|---|---|---|
| `social-avatar.svg` | 400×400 | Profile avatar (×-node mark on ink) |
| `social-banner.svg` | 1500×500 | Profile/page header banner |
| `social-launch-card.svg` | 1080×1080 | Square launch post (bench numbers) |

The OG/social-preview card (1200×630) already ships as
`docs/design/brand/og-card.svg` + `site/assets/og-card.png`.

## Regenerating

```
uv run --with fonttools scripts/generate_collateral_assets.py <fonts_dir> docs/design/collateral
```

`<fonts_dir>` needs the same OFL fonts as `generate_brand_assets.py`
(Space Grotesk, IBM Plex Mono Regular/SemiBold, Archivo Black) — see that
script's docstring for sources. Glyph primitives are drawn as vector
shapes since the block/box-drawing codepoints are absent from the fonts.
