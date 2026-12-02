#!/usr/bin/env python3
"""Generate AXIOM v1.0 brand SVGs with outlined glyph paths.

Brand logos must render identically in every context — including ``<img>``
where webfonts cannot load — so all wordmarks/lockups/cards are emitted as
vector paths traced from the real typefaces rather than ``<text>`` elements.

Usage:
    uv run --with fonttools scripts/generate_brand_assets.py <fonts_dir> <out_dir>

<fonts_dir> must contain (all SIL OFL, from github.com/google/fonts):
    spacegrotesk.ttf          SpaceGrotesk[wght].ttf   (variable; wght=700 used)
    plexmono-regular.ttf      IBMPlexMono-Regular.ttf
    plexmono-semibold.ttf     IBMPlexMono-SemiBold.ttf
    archivo-black.ttf         ArchivoBlack-Regular.ttf

Then sync <out_dir> into the three brand locations:
    docs/design/brand/   — canonical source (all files)
    site/assets/         — marketing site (all files; og-card.svg -> og-card.png
                           via headless Chrome at 1200x630)
    src/scigraph/ui/brand/ — app shell (wordmark.svg, lockup-horizontal.svg)
"""
import os
import sys
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.pens.boundsPen import BoundsPen
from fontTools.misc.transform import Transform

INK = "#0E0E0D"
PAPER = "#FAFAF7"
DIM = "#6B6B65"
SIGNAL = "#00E053"
INKFIELD = "#111110"

FONT_DIR = ""


def load_grotesk(weight=700):
    f = TTFont(os.path.join(FONT_DIR, "spacegrotesk.ttf"))
    if "fvar" in f:
        instantiateVariableFont(f, {"wght": weight})
    return f


def load_plex(style="Regular"):
    return TTFont(os.path.join(FONT_DIR, f"plexmono-{style.lower()}.ttf"))


def load_archivo():
    return TTFont(os.path.join(FONT_DIR, "archivo-black.ttf"))


def _glyph_bounds(gs, gname):
    bp = BoundsPen(gs)
    gs[gname].draw(bp)
    return bp.bounds


def measure(font, text, size, ls=0.0):
    """Advance width and y-extent (relative to baseline=0, y down-positive-up negated)."""
    upem = font["head"].unitsPerEm
    scale = size / upem
    cmap = font.getBestCmap()
    hmtx = font["hmtx"]
    gs = font.getGlyphSet()
    cx = 0.0
    top, bot = 0.0, 0.0
    for ch in text:
        gname = cmap.get(ord(ch))
        if gname is None:
            print(f"MISSING GLYPH U+{ord(ch):04X} {ch!r} in {font['name'].getDebugName(4)}", file=sys.stderr)
            cx += size * 0.6 + ls
            continue
        adv = hmtx[gname][0] * scale
        b = _glyph_bounds(gs, gname)
        if b:
            x0, y0, x1, y1 = b
            top = min(top, -y1 * scale)
            bot = max(bot, -y0 * scale)
        cx += adv + ls
    return cx, top, bot


def text_paths(font, text, size, x, baseline, fill, ls=0.0, opacity=None, missing_ok=False):
    """SVG <path> run; returns (svg, end_x)."""
    upem = font["head"].unitsPerEm
    scale = size / upem
    cmap = font.getBestCmap()
    hmtx = font["hmtx"]
    gs = font.getGlyphSet()
    parts = []
    cx = x
    fillattr = f' fill="{fill}"'
    if opacity is not None:
        fillattr += f' fill-opacity="{opacity}"'
    for ch in text:
        gname = cmap.get(ord(ch))
        if gname is None:
            if ch == "■":
                # brand verified-mark square: cap-height filled square + advance
                s = size * 0.52
                ytop = baseline - size * 0.72
                parts.append(
                    f'<path d="M{cx:.2f} {ytop:.2f} h{s:.2f} v{s:.2f} h{-s:.2f} Z"{fillattr}/>'
                )
                cx += size * 0.62 + ls
                continue
            if not missing_ok:
                print(f"MISSING GLYPH U+{ord(ch):04X} {ch!r}", file=sys.stderr)
            cx += size * 0.6 + ls
            continue
        glyph = gs[gname]
        pen = SVGPathPen(gs)
        t = Transform(scale, 0, 0, -scale, cx, baseline)
        glyph.draw(TransformPen(pen, t))
        d = pen.getCommands()
        if d:
            parts.append(f'<path d="{d}"{fillattr}/>')
        cx += hmtx[gname][0] * scale + ls
    return "".join(parts), cx


def svg_wrap(body, viewbox, label):
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{viewbox}" '
        f'role="img" aria-label="{label}">\n{body}\n</svg>\n'
    )


def _fit_vb(width, top, bot, pad=8.0):
    return f"0 {top - pad:.1f} {width + 2 * pad:.1f} {bot - top + 2 * pad:.1f}"


def build_wordmark():
    f = load_grotesk(700)
    w, top, bot = measure(f, "scigraph", 64.0, ls=-2.0)
    vb = _fit_vb(w, top, bot)
    shift = -top + 8.0
    body, _ = text_paths(f, "scigraph", 64.0, 8.0, shift, INK, ls=-2.0)
    return svg_wrap(body, vb, "scigraph wordmark"), vb


def build_wordmark_extended():
    fg, fm = load_grotesk(700), load_plex("Regular")
    gw, gtop, gbot = measure(fg, "scigraph", 64.0, ls=-2.0)
    mw, mtop, mbot = measure(fm, "[I×C×O]", 40.0)
    gap = 28.0
    mx = gw + gap
    top, bot = min(gtop, mtop), max(gbot, mbot)
    total = mx + mw
    vb = _fit_vb(total, top, bot)
    shift = -bot + 8.0  # align bottoms
    body, _ = text_paths(fg, "scigraph", 64.0, 8.0, shift + bot, INK, ls=-2.0)
    # baseline for both: bottom-aligned => baseline = shift + bot
    body += text_paths(fm, "[I×C×O]", 40.0, 8.0 + mx, shift + bot, DIM)[0]
    return svg_wrap(body, vb, "scigraph extended wordmark with claim tuple"), vb


def build_wordmark_on_ink():
    f = load_grotesk(700)
    w, top, bot = measure(f, "scigraph", 64.0, ls=-2.0)
    vb = _fit_vb(w, top, bot)
    shift = -top + 8.0
    body, _ = text_paths(f, "scigraph", 64.0, 8.0, shift, PAPER, ls=-2.0)
    return svg_wrap(body, vb, "scigraph wordmark on inkfield"), vb


def build_lockup_horizontal():
    fm, fg = load_plex("SemiBold"), load_grotesk(700)
    body = '<rect x="12" y="12" width="72" height="72" fill="none" stroke="#0E0E0D" stroke-width="4"/>'
    for line, ybase in (("I×C", 46.0), ("×O", 72.0)):
        w, _, _ = measure(fm, line, 20.0)
        body += text_paths(fm, line, 20.0, 48 - w / 2, ybase, INK)[0]
    body += text_paths(fg, "scigraph", 56.0, 112, 68, INK, ls=-1.5)[0]
    return svg_wrap(body, "0 0 460 96", "SciGraph horizontal lockup"), "0 0 460 96"


def build_lockup_stacked():
    fm, fg, fmr = load_plex("SemiBold"), load_grotesk(700), load_plex("Regular")
    body = '<rect x="64" y="16" width="72" height="72" fill="none" stroke="#0E0E0D" stroke-width="4"/>'
    for line, ybase in (("I×C", 48.0), ("×O", 74.0)):
        w, _, _ = measure(fm, line, 20.0)
        body += text_paths(fm, line, 20.0, 100 - w / 2, ybase, INK)[0]
    w, _, _ = measure(fg, "scigraph", 40.0, ls=-1.0)
    body += text_paths(fg, "scigraph", 40.0, 100 - w / 2, 140, INK, ls=-1.0)[0]
    tag = "VERIFY → GRAPH → SOLVE → PROPOSE"
    tw, _, _ = measure(fmr, tag, 9.0, ls=2.5)
    body += text_paths(fmr, tag, 9.0, 100 - tw / 2, 166, DIM, ls=2.5, missing_ok=True)[0]
    return svg_wrap(body, "0 0 200 200", "SciGraph stacked lockup"), "0 0 200 200"


def build_mark_tuple_cell():
    fm = load_plex("SemiBold")
    body = '<rect x="12" y="12" width="72" height="72" fill="none" stroke="#0E0E0D" stroke-width="4"/>'
    for line, ybase in (("I×C", 44.0), ("×O", 70.0)):
        w, _, _ = measure(fm, line, 20.0)
        body += text_paths(fm, line, 20.0, 48 - w / 2, ybase, INK)[0]
    return svg_wrap(body, "0 0 96 96", "SciGraph tuple cell mark"), "0 0 96 96"


def build_mark_claim_glyph():
    body = ""
    for r in range(3):
        for c in range(3):
            cx, cy = 24 + c * 24, 24 + r * 24
            filled = (r + c) % 2 == 0
            if filled:
                body += f'<path d="M{cx} {cy-9} L{cx+9} {cy} L{cx} {cy+9} L{cx-9} {cy} Z" fill="{INK}"/>'
            else:
                body += f'<path d="M{cx} {cy-9} L{cx+9} {cy} L{cx} {cy+9} L{cx-9} {cy} Z" fill="none" stroke="{INK}" stroke-width="3"/>'
    return svg_wrap(body, "0 0 96 96", "SciGraph claim-glyph mark"), "0 0 96 96"


def build_mark_verified():
    body = (
        f'<rect x="14" y="14" width="68" height="68" fill="{INKFIELD}"/>'
        f'<rect x="34" y="34" width="28" height="28" fill="{SIGNAL}"/>'
    )
    return svg_wrap(body, "0 0 96 96", "SciGraph verified mark"), "0 0 96 96"


def build_og_card():
    fm, fa, fg = load_plex("Regular"), load_archivo(), load_grotesk(700)
    body = f'<rect width="1200" height="630" fill="{INK}"/>'
    body += text_paths(fm, "SCIGRAPH · EVIDENCE ENGINE", 15, 72, 92, SIGNAL, ls=3)[0]
    body += text_paths(fa, "EVIDENCE,", 104, 68, 240, PAPER, ls=-2)[0]
    body += text_paths(fa, "WITH RECEIPTS.", 104, 68, 352, PAPER, ls=-2)[0]
    # wordmark + suffix on one baseline
    gw, _, _ = measure(fg, "scigraph", 34, ls=0)
    body += text_paths(fg, "scigraph", 34, 72, 470, PAPER)[0]
    body += text_paths(fm, "[I×C×O]", 20, 72 + gw + 10, 470, "#8A8A82")[0]
    body += f'<rect x="72" y="540" width="1056" height="2" fill="#3D3D39"/>'
    body += text_paths(fm, "■ VERIFIED SOURCE ≠ SCIENTIFIC TRUTH", 14, 72, 584, "#8A8A82", ls=2)[0]
    body += text_paths(fm, "SCIGRAPH.DEV", 14, 940, 584, "#8A8A82", ls=2)[0]
    return svg_wrap(body, "0 0 1200 630", "SciGraph social card"), "0 0 1200 630"


def build_social_preview():
    fm, fa, fg = load_plex("Regular"), load_archivo(), load_grotesk(700)
    body = f'<rect width="1200" height="630" fill="{INK}"/>'
    body += f'<rect x="60" y="60" width="520" height="510" fill="none" stroke="{PAPER}" stroke-width="3"/>'
    body += f'<rect x="620" y="60" width="520" height="510" fill="{PAPER}"/>'
    body += text_paths(fm, "CLAIM-A · PPR-014 · VERIFIED", 16, 100, 150, PAPER, ls=3)[0]
    body += text_paths(fa, "DECREASES", 72, 100, 290, PAPER)[0]
    body += text_paths(fa, "−22%", 72, 100, 360, PAPER)[0]
    body += text_paths(fm, "CLAIM-B · PPR-021 · VERIFIED", 16, 660, 150, INK, ls=3)[0]
    body += text_paths(fa, "NO", 72, 660, 290, INK)[0]
    body += text_paths(fa, "EFFECT", 72, 660, 360, INK)[0]
    body += f'<line x1="600" y1="60" x2="600" y2="570" stroke="{SIGNAL}" stroke-width="4"/>'
    body += text_paths(fg, "scigraph", 34, 60, 610, PAPER, ls=-0.5)[0]
    tw, _, _ = measure(fm, "CONTRA-0027 · UNSAT-CORED", 14, ls=2)
    body += text_paths(fm, "CONTRA-0027 · UNSAT-CORED", 14, 1140 - tw, 610, "#3DFF8A", ls=2)[0]
    return svg_wrap(body, "0 0 1200 630", "SciGraph social preview"), "0 0 1200 630"


def build_github_avatar():
    fm, fg = load_plex("SemiBold"), load_grotesk(700)
    body = f'<rect width="500" height="500" fill="{INK}"/>'
    body += f'<rect x="150" y="150" width="200" height="200" fill="none" stroke="{PAPER}" stroke-width="10"/>'
    for line, ybase in (("I×C", 238), ("×O", 310)):
        w, _, _ = measure(fm, line, 56)
        body += text_paths(fm, line, 56, 250 - w / 2, ybase, PAPER)[0]
    w, _, _ = measure(fg, "scigraph", 54, ls=-1)
    body += text_paths(fg, "scigraph", 54, 250 - w / 2, 420, PAPER, ls=-1)[0]
    return svg_wrap(body, "0 0 500 500", "SciGraph GitHub avatar"), "0 0 500 500"


BUILDERS = {
    "wordmark.svg": build_wordmark,
    "wordmark-extended.svg": build_wordmark_extended,
    "wordmark-on-ink.svg": build_wordmark_on_ink,
    "lockup-horizontal.svg": build_lockup_horizontal,
    "lockup-stacked.svg": build_lockup_stacked,
    "mark-tuple-cell.svg": build_mark_tuple_cell,
    "mark-claim-glyph.svg": build_mark_claim_glyph,
    "mark-verified.svg": build_mark_verified,
    "og-card.svg": build_og_card,
    "social-preview.svg": build_social_preview,
    "github-avatar.svg": build_github_avatar,
}


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    global FONT_DIR
    FONT_DIR, outdir = sys.argv[1], sys.argv[2]
    for required in ("spacegrotesk.ttf", "plexmono-regular.ttf",
                     "plexmono-semibold.ttf", "archivo-black.ttf"):
        if not os.path.isfile(os.path.join(FONT_DIR, required)):
            sys.exit(f"missing font: {os.path.join(FONT_DIR, required)}\n\n{__doc__}")
    os.makedirs(outdir, exist_ok=True)
    for name, fn in BUILDERS.items():
        svg, vb = fn()
        with open(os.path.join(outdir, name), "w") as fh:
            fh.write(svg)
        print(f"{name}: viewBox={vb} ({len(svg)} bytes)")


if __name__ == "__main__":
    main()
