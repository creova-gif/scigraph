#!/usr/bin/env python3
"""Generate AXIOM v1.0 print/ID collateral and backdrop drops as SVGs.

KIT-01 (Print & ID): business cards, staff badge, letterhead, mail label,
decal — all text outlined from the brand typefaces so the files render
identically in print, <img>, and PDF pipelines.

KIT-02 (Backdrop Drops): six pattern tiles. Glyph primitives (□ ◆ ◇ ▢ ▨
╳ ╱ ╲ ○ ● ─ ┼ ∥ ┄) are drawn as vector shapes — they are absent from the
brand fonts' cmap, and shape-drawing keeps tiles resolution-independent.

Usage:
    uv run --with fonttools scripts/generate_collateral_assets.py <fonts_dir> <out_dir>

<fonts_dir>: same OFL fonts as generate_brand_assets.py (see its docstring).
<out_dir>: typically docs/design/collateral/ (created if missing).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import generate_brand_assets as gb  # noqa: E402

INK = gb.INK
PAPER = gb.PAPER
WELL = "#F2F2EE"
HAIR = "#D9D9D4"
DIM = gb.DIM
SIGNAL = gb.SIGNAL
SIGNAL_TEXT = "#0A7A3B"  # signal-ink — legible green on light fields
INKFIELD = gb.INKFIELD
MID = "#3D3D39"      # hair-strong, used in artboards for secondary ink
FAINT = "#8A8A82"    # muted mono ink on dark
PHOSPHOR_DIM = "#2A2A26"  # dim cells on inkfield
PHOSPHOR_BRIGHT = "#3DFF8A"  # signal-text on dark
WHITE = "#FFFFFF"


# ---------------------------------------------------------------------------
# glyph primitives — drawn shapes (fonts lack these codepoints)
# ---------------------------------------------------------------------------

def _prim(ch, cx, cy, s, color, sw=2.0):
    """One glyph primitive centered at (cx, cy), nominal size s."""
    h = s / 2
    if ch == "□" or ch == "▪":  # white square
        return f'<rect x="{cx-h:.1f}" y="{cy-h:.1f}" width="{s:.1f}" height="{s:.1f}" fill="none" stroke="{color}" stroke-width="{sw}"/>'
    if ch == "■":
        return f'<rect x="{cx-h:.1f}" y="{cy-h:.1f}" width="{s:.1f}" height="{s:.1f}" fill="{color}"/>'
    if ch == "◆":
        return f'<path d="M{cx} {cy-h} L{cx+h} {cy} L{cx} {cy+h} L{cx-h} {cy} Z" fill="{color}"/>'
    if ch == "◇":
        return f'<path d="M{cx} {cy-h} L{cx+h} {cy} L{cx} {cy+h} L{cx-h} {cy} Z" fill="none" stroke="{color}" stroke-width="{sw}"/>'
    if ch == "▢":  # rounded square
        r = s * 0.18
        return (f'<rect x="{cx-h+r:.1f}" y="{cy-h+r:.1f}" width="{s-2*r:.1f}" height="{s-2*r:.1f}" rx="{r:.1f}" '
                f'fill="none" stroke="{color}" stroke-width="{sw}"/>')
    if ch == "▨":  # square, upper-left→lower-right half fill
        return (f'<path d="M{cx-h} {cy-h} L{cx+h} {cy-h} L{cx+h} {cy+h} Z" fill="{color}"/>'
                f'<path d="M{cx-h} {cy-h} L{cx+h} {cy-h} L{cx-h} {cy+h} Z" fill="none" stroke="{color}" stroke-width="{sw}"/>')
    if ch == "▩":  # four quadrants
        q = s / 2
        return (f'<rect x="{cx-q:.1f}" y="{cy-q:.1f}" width="{q:.1f}" height="{q:.1f}" fill="{color}"/>'
                f'<rect x="{cx:.1f}" y="{cy:.1f}" width="{q:.1f}" height="{q:.1f}" fill="{color}"/>'
                f'<rect x="{cx-h:.1f}" y="{cy-h:.1f}" width="{s:.1f}" height="{s:.1f}" fill="none" stroke="{color}" stroke-width="{sw}"/>')
    if ch == "╳":
        d = h * 0.75
        return (f'<path d="M{cx-d} {cy-d} L{cx+d} {cy+d} M{cx+d} {cy-d} L{cx-d} {cy+d}" '
                f'stroke="{color}" stroke-width="{sw}" fill="none"/>')
    if ch == "╱":
        d = h * 0.8
        return f'<path d="M{cx-d} {cy+d} L{cx+d} {cy-d}" stroke="{color}" stroke-width="{sw}"/>'
    if ch == "╲":
        d = h * 0.8
        return f'<path d="M{cx-d} {cy-d} L{cx+d} {cy+d}" stroke="{color}" stroke-width="{sw}"/>'
    if ch == "○":
        return f'<circle cx="{cx}" cy="{cy}" r="{h*0.85:.1f}" fill="none" stroke="{color}" stroke-width="{sw}"/>'
    if ch == "●":
        return f'<circle cx="{cx}" cy="{cy}" r="{h*0.8:.1f}" fill="{color}"/>'
    if ch == "─":
        return f'<path d="M{cx-h} {cy} L{cx+h} {cy}" stroke="{color}" stroke-width="{sw*1.4}"/>'
    if ch == "┄":  # dashed line
        seg = s / 4
        parts = "".join(
            f'M{cx-h+i*seg*2:.1f} {cy} l{seg:.1f} 0 ' for i in range(4)
        )
        return f'<path d="{parts}" stroke="{color}" stroke-width="{sw}"/>'
    if ch == "┼":
        return (f'<path d="M{cx} {cy-h} L{cx} {cy+h} M{cx-h} {cy} L{cx+h} {cy}" '
                f'stroke="{color}" stroke-width="{sw}" fill="none"/>')
    if ch == "∥":
        o = s * 0.22
        return (f'<path d="M{cx-o} {cy-h} L{cx-o} {cy+h} M{cx+o} {cy-h} L{cx+o} {cy+h}" '
                f'stroke="{color}" stroke-width="{sw}" fill="none"/>')
    return ""


def glyph_grid(rows, cell=28.0, ox=0.0, oy=0.0, color=INK, sw=2.0):
    """rows: list of strings; each char is a primitive cell."""
    body = ""
    for r, row in enumerate(rows):
        for c, ch in enumerate(row.strip()):
            body += _prim(ch, ox + c * cell + cell / 2, oy + r * cell + cell / 2, cell * 0.62, color, sw)
    return body


# ---------------------------------------------------------------------------
# KIT-01 · Print & ID
# ---------------------------------------------------------------------------

def card_front():
    # 3.5x2in @96dpi = 336x192
    W, H = 336, 192
    body = f'<rect width="{W}" height="{H}" fill="{INK}"/>'
    fg, fm = gb.load_grotesk(700), gb.load_plex("Regular")
    body += gb.text_paths(fg, "scigraph", 26, 28, 52, PAPER, ls=-0.8)[0]
    # suffix aligned after wordmark
    gw, _, _ = gb.measure(fg, "scigraph", 26, ls=-0.8)
    body += gb.text_paths(fm, "[I×C×O]", 12, 28 + gw + 8, 52, FAINT)[0]
    body += _prim("■", 28 + 4, H - 30, 8, SIGNAL, 0)
    body += gb.text_paths(fm, "VERIFIED SOURCE ≠ SCIENTIFIC TRUTH", 7.5, 44, H - 27, SIGNAL, ls=1.2)[0]
    return gb.svg_wrap(body, f"0 0 {W} {H}", "SciGraph business card — front"), f"{W}x{H}"


def card_back():
    W, H = 336, 192
    body = f'<rect width="{W}" height="{H}" fill="{PAPER}" stroke="{INK}" stroke-width="3"/>'
    fg, fm = gb.load_grotesk(600), gb.load_plex("Regular")
    body += gb.text_paths(fg, "Alex Rivera", 17, 26, 56, INK)[0]
    body += gb.text_paths(fm, "RESEARCH ENGINEERING", 7, 26, 74, DIM, ls=1.5)[0]
    body += gb.text_paths(fm, "scigraph.dev", 9, 26, H - 52, INK)[0]
    body += gb.text_paths(fm, "@scigraph · hello@scigraph.dev", 9, 26, H - 38, INK)[0]
    tw, _, _ = gb.measure(fm, "CLM-BIZ-0001", 7)
    body += gb.text_paths(fm, "CLM-BIZ-0001", 7, W - 26 - tw, H - 30, DIM)[0]
    return gb.svg_wrap(body, f"0 0 {W} {H}", "SciGraph business card — back"), f"{W}x{H}"


def id_badge():
    # portrait staff badge ~ CR80-ish; artboard 300x420 -> scale to 340x480
    W, H = 340, 480
    body = f'<rect width="{W}" height="{H}" fill="{INK}"/>'
    fm, fg = gb.load_plex("Regular"), gb.load_grotesk(700)
    body += gb.text_paths(fm, "SCIGRAPH · STAFF", 8, 24, 34, SIGNAL, ls=1.8)[0]
    # photo well
    body += (f'<rect x="{W//2-55}" y="70" width="110" height="130" fill="none" '
             f'stroke="{PAPER}" stroke-width="3"/>')
    body += gb.text_paths(fm, "PHOTO", 10, W // 2 - 22, 140, FAINT)[0]
    body += gb.text_paths(fg, "Alex Rivera", 20, 24, 250, PAPER)[0]
    body += gb.text_paths(fm, "RESEARCH ENGINEERING", 8, 24, 272, FAINT)[0]
    body += f'<line x1="24" y1="{H-64}" x2="{W-24}" y2="{H-64}" stroke="{MID}" stroke-width="1"/>'
    body += gb.text_paths(fm, "ACC-2026-0142", 7.5, 24, H - 40, FAINT)[0]
    body += _prim("■", W - 34, H - 46, 9, SIGNAL, 0)
    return gb.svg_wrap(body, f"0 0 {W} {H}", "SciGraph staff ID badge"), f"{W}x{H}"


def letterhead():
    # US Letter @96dpi = 816x1056
    W, H = 816, 1056
    body = f'<rect width="{W}" height="{H}" fill="{WHITE}" stroke="{INK}" stroke-width="4"/>'
    fg, fm = gb.load_grotesk(700), gb.load_plex("Regular")
    # masthead
    body += gb.text_paths(fg, "scigraph", 30, 56, 92, INK, ls=-1)[0]
    body += gb.text_paths(fm, "PPR-LTR-0001", 9, W - 56 - 90, 88, DIM)[0]
    body += f'<line x1="56" y1="112" x2="{W-56}" y2="112" stroke="{INK}" stroke-width="4"/>'
    body += gb.text_paths(fm, "2026-11-28 · TO: REVIEW BOARD", 10, 56, 150, DIM, ls=1)[0]
    paras = [
        "Dear reviewers,",
        "",
        "Enclosed: claim register CLM-0001–0311 with verbatim span bindings, contradiction specimens CONTRA-0001–0019, and the retained reject drawer. Every figure carries its corpus qualifier.",
        "",
        "Verified source ≠ scientific truth — the distinction is printed on every surface, and it is the product.",
    ]
    y = 190
    for line in paras:
        if line:
            body += gb.text_paths(fg, line, 13, 56, y, "#3D3D39")[0]
        y += 24
    # footer rule
    body += f'<line x1="56" y1="{H-72}" x2="{W-56}" y2="{H-72}" stroke="{HAIR}" stroke-width="1.5"/>'
    body += gb.text_paths(fm, "scigraph.dev · scigraph[I×C×O]", 8, 56, H - 46, DIM)[0]
    for i, ch in enumerate("■□▢▨"):
        body += _prim(ch, W - 56 - 60 + i * 16, H - 42, 8, DIM, 1.5)
    return gb.svg_wrap(body, f"0 0 {W} {H}", "SciGraph letterhead A4/US"), f"{W}x{H}"


def mail_label():
    # specimen shipping label, landscape 600x400
    W, H = 600, 400
    body = f'<rect width="{W}" height="{H}" fill="{WELL}" stroke="{INK}" stroke-width="3" stroke-dasharray="10 6"/>'
    fm = gb.load_plex("Regular")
    body += gb.text_paths(fm, "SPECIMEN · CONTRA-0027", 10, 30, 44, INK, ls=1.5)[0]
    lines = [
        "HANDLE: verbatim-bound",
        "STATE: ▨ contested",
        "DO NOT resolve — name it.",
    ]
    glyphs = "□◆◇▢▨▩╳╱╲○●─┼∥┄■"
    y = 92
    for line in lines:
        x = 30
        i = 0
        while i < len(line):
            ch = line[i]
            if ch in glyphs:
                body += _prim(ch, x + 5, y - 4, 10, INK, 1.5)
                x += 15
                i += 1
            else:
                j = i
                while j < len(line) and line[j] not in glyphs:
                    j += 1
                seg = line[i:j]
                body += gb.text_paths(fm, seg, 10, x, y, MID)[0]
                sw, _, _ = gb.measure(fm, seg, 10)
                x += sw + 2
                i = j
        y += 30
    return gb.svg_wrap(body, f"0 0 {W} {H}", "SciGraph specimen mail label"), f"{W}x{H}"


def decal():
    # C-register sticker: inkfield square, Archivo Black headline
    S = 480
    body = f'<rect width="{S}" height="{S}" fill="{INK}"/>'
    fa, fm = gb.load_archivo(), gb.load_plex("Regular")
    body += gb.text_paths(fa, "EVIDENCE,", 52, 36, 190, PAPER)[0]
    body += gb.text_paths(fa, "WITH RECEIPTS.", 52, 36, 262, PAPER)[0]
    body += gb.text_paths(fm, "C-REGISTER · STICKER/DECAL", 10, 36, S - 44, FAINT, ls=1.5)[0]
    return gb.svg_wrap(body, f"0 0 {S} {S}", "SciGraph evidence decal"), f"{S}x{S}"


# ---------------------------------------------------------------------------
# KIT-02 · Backdrop drops — 600x600 pattern tiles
# ---------------------------------------------------------------------------

def backdrop_a():
    # claim-glyph field: deterministic mix of □ ◆ ◇ ▢ on paper
    tile = 600
    body = f'<rect width="{tile}" height="{tile}" fill="{PAPER}"/>'
    import random
    rng = random.Random(20261128)
    pool = "□□□□◆◇▢"
    for r in range(0, tile, 30):
        row = "".join(rng.choice(pool) for _ in range(tile // 30))
        body += glyph_grid([row], cell=30, ox=0, oy=r, color=INK, sw=1.8)
    return gb.svg_wrap(body, f"0 0 {tile} {tile}", "AXIOM backdrop A — claim-glyph field"), "600x600"


def backdrop_b():
    # contour density: nested chevron contours on ink
    tile = 600
    body = f'<rect width="{tile}" height="{tile}" fill="{INK}"/>'
    # concentric downward chevrons (mountain/section contours)
    for i, w in enumerate(range(60, 560, 62)):
        y = 60 + i * 78
        col = SIGNAL if i == 4 else MID
        sw = 5 if i == 4 else 3
        body += (f'<path d="M{tile/2-w/2} {y} L{tile/2} {y+44} L{tile/2+w/2} {y}" '
                 f'fill="none" stroke="{col}" stroke-width="{sw}"/>')
    return gb.svg_wrap(body, f"0 0 {tile} {tile}", "AXIOM backdrop B — contour density"), "600x600"


def backdrop_c():
    # edge-grammar stripe: bands of ─ ∥ ╳ ┄ across paper
    tile = 600
    body = f'<rect width="{tile}" height="{tile}" fill="{PAPER}"/>'
    bands = ["─" * 24, "∥" * 24, "╳" * 24, "┄" * 24]
    for i, band in enumerate(bands * 3):
        y = i * 50 + 25
        col = INK if i % 4 != 3 else DIM
        row = band
        body += glyph_grid([row], cell=25, ox=0, oy=y - 12, color=col, sw=1.6)
    return gb.svg_wrap(body, f"0 0 {tile} {tile}", "AXIOM backdrop C — edge grammar"), "600x600"


def backdrop_d():
    # phosphor moment: dim □ grid on inkfield, one signal ■
    tile = 600
    body = f'<rect width="{tile}" height="{tile}" fill="{INKFIELD}"/>'
    n = 10
    for r in range(n):
        for c in range(n):
            cx, cy = 30 + c * 60, 30 + r * 60
            if r == 4 and c == 5:
                body += _prim("■", cx, cy, 34, SIGNAL, 0)
            else:
                body += _prim("□", cx, cy, 30, PHOSPHOR_DIM, 1.8)
    return gb.svg_wrap(body, f"0 0 {tile} {tile}", "AXIOM backdrop D — phosphor moment"), "600x600"


def backdrop_e():
    # accession register: mono register lines on paper
    tile = 600
    body = f'<rect width="{tile}" height="{tile}" fill="{PAPER}"/>'
    fm = gb.load_plex("Regular")
    lines = [
        "CLM-0001 · CLM-0002 · CLM-0003",
        "PPR-0117 · PPR-0118 · PPR-0119",
        "CONTRA-0019 · CONTRA-0020",
        "BENCH-0027 · EXP-0004 · GAP-0008",
    ]
    y = 120
    for line in lines:
        body += gb.text_paths(fm, line, 22, 40, y, DIM, ls=2)[0]
        y += 120
    return gb.svg_wrap(body, f"0 0 {tile} {tile}", "AXIOM backdrop E — accession register"), "600x600"


def backdrop_f():
    # ×-node tile: two stacked X motifs, signal node over paper node
    tile = 600
    body = f'<rect width="{tile}" height="{tile}" fill="{INK}"/>'
    cx = tile / 2
    h = 110
    for cy, node_ch, node_col, stroke_col, sw in (
        (tile / 2 - 110, "■", SIGNAL, PAPER, 12),
        (tile / 2 + 110, "□", PAPER, MID, 10),
    ):
        body += (f'<path d="M{cx-h} {cy-h} L{cx+h} {cy+h} M{cx+h} {cy-h} L{cx-h} {cy+h}" '
                 f'stroke="{stroke_col}" stroke-width="{sw}" fill="none"/>')
        body += _prim(node_ch, cx, cy, 46 if node_ch == "■" else 40, node_col, 4)
    return gb.svg_wrap(body, f"0 0 {tile} {tile}", "AXIOM backdrop F — ×-node tile"), "600x600"


# ---------------------------------------------------------------------------
# S15 · Flyer / Poster / Banner / Spec card (C-register print)
# ---------------------------------------------------------------------------

def _footer_rule(body, y, left, right, fg, fm):
    """Shared poster footer: ink rule + wordmark + honesty line."""
    body += f'<line x1="{left}" y1="{y}" x2="{right}" y2="{y}" stroke="{MID}" stroke-width="3"/>'
    body += gb.text_paths(fg, "scigraph", 30, left + 20, y + 52, PAPER, ls=-0.8)[0]
    gw, _, _ = gb.measure(fg, "scigraph", 30, ls=-0.8)
    body += gb.text_paths(fm, "[I×C×O]", 13, left + 20 + gw + 10, y + 50, FAINT)[0]
    honesty = "■ VERIFIED SOURCE ≠ SCIENTIFIC TRUTH"
    tw, _, _ = gb.measure(fm, honesty, 12)
    body += gb.text_paths(fm, honesty, 12, right - 20 - tw, y + 48, FAINT)[0]
    return body


def poster_a3():
    # A3 portrait @96dpi = 1122x1587
    W, H = 1122, 1587
    m = 64
    body = f'<rect width="{W}" height="{H}" fill="{INK}"/>'
    fa, fg, fm = gb.load_archivo(), gb.load_grotesk(700), gb.load_plex("Regular")
    body += gb.text_paths(fm, "SCIGRAPH · EVIDENCE ENGINE", 20, m, 150, SIGNAL, ls=2.5)[0]
    body += gb.text_paths(fa, "EVIDENCE,", 170, m, 380, PAPER)[0]
    body += gb.text_paths(fa, "WITH", 170, m, 570, PAPER)[0]
    body += gb.text_paths(fa, "RECEIPTS.", 170, m, 760, PAPER)[0]
    body_text = ("Claims bound to verbatim spans. Contradictions named, never "
                 "smoothed. Rejects retained with reasons. Runs on your "
                 "infrastructure — nothing leaves.")
    body += gb.text_paths(fg, body_text, 32, m, 900, "#B8B8B0")[0]
    body = _footer_rule(body, H - 200, m, W - m, fg, fm)
    return gb.svg_wrap(body, f"0 0 {W} {H}", "SciGraph A3 poster"), f"{W}x{H}"


def hand_bill():
    # 5x7in @96dpi = 480x672
    W, H = 480, 672
    body = f'<rect width="{W}" height="{H}" fill="{PAPER}" stroke="{INK}" stroke-width="6"/>'
    fa, fg, fm = gb.load_archivo(), gb.load_grotesk(700), gb.load_plex("Regular")
    body += gb.text_paths(fm, "HAND-BILL · 5×7in", 11, 30, 48, DIM, ls=1.5)[0]
    body += gb.text_paths(fa, "Claims.", 46, 30, 150, INK)[0]
    body += gb.text_paths(fa, "Quotes.", 46, 30, 215, INK)[0]
    body += gb.text_paths(fa, "Receipts.", 46, 30, 280, INK)[0]
    body += gb.text_paths(fg, "Your literature review, but every claim shows its "
                          "source span — and conflicts get named, not averaged away.",
                          15, 30, 350, "#3D3D39")[0]
    stats = ("311 accepted · 189 rejected\n19 contradictions · 8 gaps\n"
             "bench-corpus-27 — not a promise")
    y = 460
    for line in stats.split("\n"):
        col = DIM if "bench" in line else INK
        body += gb.text_paths(fm, line, 12, 30, y, col)[0]
        y += 24
    # CTA box
    body += (f'<rect x="30" y="{H-110}" width="{W-60}" height="52" fill="none" '
             f'stroke="{INK}" stroke-width="4"/>')
    tw, _, _ = gb.measure(fm, "scigraph.dev/try", 15)
    body += gb.text_paths(fm, "scigraph.dev/try", 15, W / 2 - tw / 2, H - 76, INK)[0]
    body += gb.text_paths(fm, "■ verified source ≠ scientific truth", 9, 30, H - 30, DIM)[0]
    return gb.svg_wrap(body, f"0 0 {W} {H}", "SciGraph hand-bill 5x7"), f"{W}x{H}"


def banner_2x1m():
    # conference banner 2x1m -> 2000x1000
    W, H = 2000, 1000
    body = f'<rect width="{W}" height="{H}" fill="{INK}"/>'
    fa, fm = gb.load_archivo(), gb.load_plex("Regular")
    body += gb.text_paths(fm, "SCIGRAPH · EVIDENCE ENGINE", 30, 120, 300, SIGNAL, ls=3)[0]
    body += gb.text_paths(fa, "EVIDENCE, WITH RECEIPTS.", 170, 120, 560, PAPER)[0]
    body += _prim("■", W - 200, 300, 60, SIGNAL, 0)
    return gb.svg_wrap(body, f"0 0 {W} {H}", "SciGraph conference banner 2x1m"), f"{W}x{H}"


def spec_card():
    # handout spec card ~5x8in -> 480x768
    W, H = 480, 768
    body = f'<rect width="{W}" height="{H}" fill="{PAPER}" stroke="{INK}" stroke-width="5"/>'
    fg, fm = gb.load_grotesk(700), gb.load_plex("Regular")
    body += gb.text_paths(fm, "SPEC CARD · HANDOUT", 11, 30, 48, DIM, ls=1.5)[0]
    body += gb.text_paths(fg, "What verification", 20, 30, 100, INK)[0]
    body += gb.text_paths(fg, "means here", 20, 30, 126, INK)[0]
    rows = [
        ("quotation bound to span", True),
        ("statistic cross-checked", True),
        ("DOI provenance recorded", True),
        ("rejects retained", True),
        ("deterministic re-runs", True),
        ("study quality", False),
        ("truth", False),
    ]
    y = 190
    for label, ok in rows:
        col = SIGNAL_TEXT if ok else DIM
        # check / cross glyphs drawn as shapes (✓/✗ absent from fonts)
        cx, cy = 44, y - 5
        if ok:
            body += (f'<path d="M{cx-7} {cy} L{cx-2} {cy+5} L{cx+8} {cy-6}" '
                     f'stroke="{col}" stroke-width="3" fill="none"/>')
        else:
            body += (f'<path d="M{cx-6} {cy-6} L{cx+6} {cy+6} M{cx+6} {cy-6} L{cx-6} {cy+6}" '
                     f'stroke="{col}" stroke-width="3" fill="none"/>')
        body += gb.text_paths(fm, label, 13, 70, y, INK if ok else DIM)[0]
        y += 44
    body += f'<line x1="30" y1="{H-110}" x2="{W-30}" y2="{H-110}" stroke="{INK}" stroke-width="3"/>'
    body += gb.text_paths(fg, "scigraph", 20, 30, H - 70, INK, ls=-0.6)[0]
    gw, _, _ = gb.measure(fg, "scigraph", 20, ls=-0.6)
    body += gb.text_paths(fm, "[I×C×O]", 10, 30 + gw + 8, H - 66, DIM)[0]
    return gb.svg_wrap(body, f"0 0 {W} {H}", "SciGraph spec card"), f"{W}x{H}"


# ---------------------------------------------------------------------------
# KIT-03 · Social kit — banner + launch card + avatar
# ---------------------------------------------------------------------------

def social_avatar():
    # 400x400 avatar: inkfield + ×-node mark
    S = 400
    body = f'<rect width="{S}" height="{S}" fill="{INKFIELD}"/>'
    cx = cy = S / 2
    h = 120
    body += (f'<path d="M{cx-h} {cy-h} L{cx+h} {cy+h} M{cx+h} {cy-h} L{cx-h} {cy+h}" '
             f'stroke="{PAPER}" stroke-width="16" fill="none"/>')
    body += _prim("■", cx, cy, 54, SIGNAL, 0)
    return gb.svg_wrap(body, f"0 0 {S} {S}", "SciGraph social avatar"), f"{S}x{S}"


def social_banner():
    # header banner 1500x500
    W, H = 1500, 500
    body = f'<rect width="{W}" height="{H}" fill="{INK}"/>'
    fa, fg, fm = gb.load_archivo(), gb.load_grotesk(700), gb.load_plex("Regular")
    body += gb.text_paths(fg, "scigraph", 44, 90, 200, PAPER, ls=-1.2)[0]
    gw, _, _ = gb.measure(fg, "scigraph", 44, ls=-1.2)
    body += gb.text_paths(fm, "[I×C×O]", 18, 90 + gw + 14, 196, FAINT)[0]
    body += gb.text_paths(fa, "EVIDENCE,", 72, 90, 360, PAPER)[0]
    body += gb.text_paths(fa, "WITH RECEIPTS.", 72, 90, 448, PAPER)[0]
    tag = "■ ≠ truth · deterministic · local-first"
    tw, _, _ = gb.measure(fm, tag, 14, ls=1)
    body += gb.text_paths(fm, tag, 14, W - 90 - tw, H - 60, FAINT, ls=1)[0]
    # right: glyph field strip
    for i, ch in enumerate("□◆◇▢"):
        body += _prim(ch, W - 380 + i * 80, 250, 44, MID, 2.5)
    return gb.svg_wrap(body, f"0 0 {W} {H}", "SciGraph header banner"), f"{W}x{H}"


def social_launch_card():
    # launch post card 1080x1080 (paper field, ink keyline)
    S = 1080
    body = f'<rect width="{S}" height="{S}" fill="{PAPER}" stroke="{INK}" stroke-width="10"/>'
    fg, fm = gb.load_grotesk(700), gb.load_plex("Regular")
    body += gb.text_paths(fm, "■ BENCH-CORPUS-27 · REPRODUCIBLE", 16, 70, 110, SIGNAL_TEXT, ls=2)[0]
    lines = ["311 accepted", "189 rejected · kept", "19 contradictions · named"]
    y = 240
    for i, line in enumerate(lines):
        col = INK if i == 0 else DIM
        body += gb.text_paths(fm, line, 52, 70, y, col)[0]
        y += 110
    body += gb.text_paths(fm, "not a promise about your papers — "
                          "scigraph benchmark --corpus bench-0027", 15, 70, y + 30, DIM)[0]
    rule = (f'<line x1="70" y1="{S-110}" x2="{S-70}" y2="{S-110}" '
            f'stroke="{HAIR}" stroke-width="2"/>')
    body += rule
    body += gb.text_paths(fg, "scigraph", 30, 70, S - 60, INK, ls=-0.8)[0]
    gw, _, _ = gb.measure(fg, "scigraph", 30, ls=-0.8)
    body += gb.text_paths(fm, "[I×C×O]", 13, 70 + gw + 10, S - 56, DIM)[0]
    return gb.svg_wrap(body, f"0 0 {S} {S}", "SciGraph launch post card"), f"{S}x{S}"


BUILDERS = {
    "poster-a3.svg": poster_a3,
    "hand-bill.svg": hand_bill,
    "banner-2x1m.svg": banner_2x1m,
    "spec-card.svg": spec_card,
    "social-avatar.svg": social_avatar,
    "social-banner.svg": social_banner,
    "social-launch-card.svg": social_launch_card,
    "business-card-front.svg": card_front,
    "business-card-back.svg": card_back,
    "id-badge.svg": id_badge,
    "letterhead.svg": letterhead,
    "mail-label.svg": mail_label,
    "decal.svg": decal,
    "backdrop-a-claim-glyph-field.svg": backdrop_a,
    "backdrop-b-contour-density.svg": backdrop_b,
    "backdrop-c-edge-grammar.svg": backdrop_c,
    "backdrop-d-phosphor-moment.svg": backdrop_d,
    "backdrop-e-accession-register.svg": backdrop_e,
    "backdrop-f-x-node-tile.svg": backdrop_f,
}


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    gb.FONT_DIR = sys.argv[1]
    outdir = sys.argv[2]
    os.makedirs(outdir, exist_ok=True)
    for name, fn in BUILDERS.items():
        svg, size = fn()
        with open(os.path.join(outdir, name), "w") as fh:
            fh.write(svg)
        print(f"{name}: {size} ({len(svg)} bytes)")


if __name__ == "__main__":
    main()
