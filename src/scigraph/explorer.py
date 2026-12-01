import html
from collections.abc import Sequence

from graph.claim_graph import ClaimGraph
from graph.scoring import compute_topic_consensus
from scigraph.adjudication import (
    AdjudicationReadModel,
    pair_adjudication_status,
)
from scigraph.models import (
    BenchmarkMetrics,
    ContradictionKind,
    ContradictionPair,
    EdgeRelation,
    FalsifiableExperiment,
    ScientificClaim,
)
from scigraph.signatures import (
    contradiction_signature_for_pair,
    pair_condition_keys,
)
from scigraph.watch import topic_anchor_id

_CSP_POLICY = (
    "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline';"
)

# AXIOM token layer — verbatim from docs/design/SCIGRAPH_DESIGN_TOKENS.json via
# src/scigraph/ui/sg.css (the report is a portable product surface and cannot
# link /ui assets, so the token block + needed component CSS is inlined here).
# CSP is default-src 'none', so the font stacks degrade to system-ui offline;
# --sg-signal* stays reserved for verification-pass chrome per the handoff.
_STYLESHEET = """
  :root {
    --sg-ink: #0E0E0D;
    --sg-ink-70: rgba(14, 13, 12, 0.70);
    --sg-ink-45: rgba(14, 13, 12, 0.45);
    --sg-ink-25: rgba(14, 13, 12, 0.25);
    --sg-ink-10: rgba(14, 13, 12, 0.10);
    --sg-paper: #FAFAF7;
    --sg-well: #F2F2EE;
    --sg-inkfield: #111110;
    --sg-signal: #00E053;
    --sg-signal-text: #0A7A3B;
    --sg-signal-dark: #3DFF8A;
    --sg-font-grotesk: "Space Grotesk", system-ui, -apple-system, sans-serif;
    --sg-font-mono: "IBM Plex Mono", ui-monospace, SFMono-Regular, Menlo, monospace;
    --sg-font-poster: "Archivo Black", sans-serif;
    --sg-hairline: 1px;
    --sg-rule: 1.5px;
    --sg-frame: 2px;
    --sg-motion-step: 120ms steps(1);
    --sg-motion-commit: 140ms ease-out;
    --sg-motion-traverse: 240ms cubic-bezier(.2, .6, .2, 1);
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; font-family: var(--sg-font-grotesk);
    background: var(--sg-paper); color: var(--sg-ink); line-height: 1.6;
  }
  .mono {
    font-family: var(--sg-font-mono);
    font-variant-numeric: tabular-nums;
  }
  .sr-only {
    position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px;
    overflow: hidden; clip: rect(0, 0, 0, 0); white-space: nowrap; border: 0;
  }
  .skip-link {
    position: absolute; left: -9999px; top: auto; width: 1px; height: 1px;
    overflow: hidden;
  }
  .skip-link:focus, .skip-link:focus-visible {
    position: fixed; left: 16px; top: 16px; width: auto; height: auto;
    overflow: visible; padding: 8px 14px; background: var(--sg-ink);
    color: var(--sg-paper); font-family: var(--sg-font-mono); font-weight: 600;
    border-radius: 0; z-index: 1000;
    text-decoration: none; outline: 2px solid var(--sg-ink); outline-offset: 2px;
  }
  .wrap { max-width: 1200px; margin: 0 auto; padding: 24px 16px 48px; }
  h1, h2 { margin: 0 0 12px; }
  h1 { font-size: 28px; line-height: 1.15; font-weight: 600; letter-spacing: -0.01em; }
  h2 { font-size: 20px; line-height: 1.25; font-weight: 600; }
  .kpis {
    display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
    gap: 12px; margin: 16px 0 28px;
  }
  .kpi {
    background: var(--sg-paper); border: var(--sg-rule) solid var(--sg-ink-25);
    border-radius: 0; padding: 14px;
  }
  .kpi-val { font-size: 1.5rem; font-weight: 600; color: var(--sg-ink); }
  .kpi-lbl { font-size: 0.82rem; color: var(--sg-ink-70); }
  .filters { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 14px; }
  .search-wrap { margin-bottom: 14px; }
  #claim-search {
    width: 100%; max-width: 520px; padding: 9px 12px; border-radius: 0;
    background: var(--sg-paper); color: var(--sg-ink);
    border: var(--sg-rule) solid var(--sg-ink-25);
    font-family: var(--sg-font-mono); font-size: 0.9rem;
  }
  #claim-search::placeholder { color: var(--sg-ink-45); }
  #claim-search:focus-visible {
    outline: 2px solid var(--sg-ink); outline-offset: 2px; border-color: var(--sg-ink);
  }
  .filter-status { margin-bottom: 18px; }
  .filter-btn {
    background: transparent; color: var(--sg-ink); border: var(--sg-rule) solid var(--sg-ink);
    border-radius: 0; padding: 6px 12px; cursor: pointer;
    font-family: var(--sg-font-mono); font-size: 0.75rem; letter-spacing: 0.1em;
    text-transform: uppercase;
  }
  .filter-btn[aria-pressed="true"] { background: var(--sg-well); }
  .filter-btn[aria-pressed="false"] { border-color: var(--sg-ink-25); color: var(--sg-ink-70); }
  .filter-btn:focus-visible { outline: 2px solid var(--sg-ink); outline-offset: 2px; }
  .card {
    background: var(--sg-paper); border: var(--sg-frame) solid var(--sg-ink-25);
    border-radius: 0; padding: 16px; margin-bottom: 16px; overflow-wrap: anywhere;
  }
  .card-head {
    display: flex; justify-content: space-between; align-items: center;
    gap: 8px; margin-bottom: 8px;
  }
  .badge {
    display: inline-block; padding: 2px 8px; border-radius: 0;
    font-family: var(--sg-font-mono); font-size: 0.72rem; letter-spacing: 0.08em;
    border: var(--sg-hairline) solid var(--sg-ink-25); background: var(--sg-well);
    color: var(--sg-ink-70); text-transform: uppercase;
  }
  /* State is shape + glyph + label, never color alone (handoff hard rule 2):
     conflict kinds get a heavier ink rule, adjudicated states carry text. */
  .badge-direct_direction_conflict {
    border: var(--sg-rule) solid var(--sg-ink); color: var(--sg-ink); font-weight: 600;
  }
  .badge-null_vs_significant_conflict {
    border: var(--sg-rule) dashed var(--sg-ink); color: var(--sg-ink);
  }
  .badge-condition_dependent_divergence {
    border: var(--sg-hairline) solid var(--sg-ink-45); color: var(--sg-ink-70);
  }
  .badge-adj-upheld { border-color: var(--sg-signal-text); color: var(--sg-signal-text); }
  .badge-adj-dismissed { border-style: dashed; color: var(--sg-ink); }
  .badge-adj-split { border-style: dashed; color: var(--sg-ink-70); }
  .badge-adj-current { border-color: var(--sg-ink); color: var(--sg-ink); font-weight: 600; }
  .badge-adj-orphaned { border-style: dashed; color: var(--sg-ink-45); }
  .badge-adj-superseded { color: var(--sg-ink-45); }
  tr.adj-orphaned-row td { color: var(--sg-ink-45); }
  .topic-focused { outline: 2px solid var(--sg-ink); outline-offset: -2px; }
  .badge-consensus-increases { border-color: var(--sg-signal-text); color: var(--sg-signal-text); }
  .badge-consensus-decreases {
    border: var(--sg-rule) solid var(--sg-ink); color: var(--sg-ink); font-weight: 600;
  }
  .badge-consensus-no_effect { border-color: var(--sg-ink-45); color: var(--sg-ink-70); }
  .badge-consensus-none { color: var(--sg-ink-45); }
  .badge-consensus-contested { border-style: dashed; color: var(--sg-ink); }
  .factor { font-size: 0.92rem; color: var(--sg-ink); margin-bottom: 8px; }
  .unsat-row { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 12px; }
  .unsat-chip {
    font-family: var(--sg-font-mono); font-size: 0.72rem;
    background: var(--sg-inkfield); border: var(--sg-hairline) solid var(--sg-inkfield);
    padding: 2px 6px; color: var(--sg-paper);
  }
  .split { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
  @media (max-width: 768px) { .split { grid-template-columns: 1fr; } }
  .claim-pane {
    background: var(--sg-well); border: var(--sg-hairline) solid var(--sg-ink-25);
    padding: 12px;
  }
  .pane-head {
    display: flex; justify-content: space-between; gap: 8px;
    font-family: var(--sg-font-mono); font-size: 0.85rem; margin-bottom: 6px;
  }
  .doi { color: var(--sg-ink); font-weight: 600; }
  .claim-meta { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 8px; }
  .pill {
    font-family: var(--sg-font-mono); font-size: 0.72rem;
    border: var(--sg-hairline) solid var(--sg-ink-25); padding: 2px 7px;
    color: var(--sg-ink-70);
  }
  .condition { font-size: 0.85rem; margin: 6px 0; }
  .quote {
    margin: 8px 0 0; padding: 8px 10px; border-left: var(--sg-rule) solid var(--sg-ink);
    background: var(--sg-paper); font-size: 0.85rem;
  }
  .offset {
    font-family: var(--sg-font-mono); font-size: 0.72rem; color: var(--sg-ink-45);
    margin-bottom: 4px;
  }
  .exp-box {
    margin-top: 12px; padding: 10px 12px;
    border: var(--sg-rule) dashed var(--sg-ink-45); font-size: 0.86rem;
  }
  .exp-box p { margin: 4px 0; }
  .table-scroll {
    overflow-x: auto; -webkit-overflow-scrolling: touch;
    border: var(--sg-rule) solid var(--sg-ink-25);
  }
  .table-scroll:focus-visible { outline: 2px solid var(--sg-ink); outline-offset: 2px; }
  .edge-table {
    width: 100%; min-width: 640px; border-collapse: collapse;
    font-family: var(--sg-font-mono); font-size: 0.85rem;
    font-variant-numeric: tabular-nums;
    background: var(--sg-paper); color: var(--sg-ink);
  }
  .edge-table th, .edge-table td {
    padding: 8px 10px; border-bottom: var(--sg-hairline) solid var(--sg-ink-10);
    text-align: left; overflow-wrap: anywhere;
  }
  .edge-table th {
    font-size: 0.68rem; letter-spacing: 0.14em; text-transform: uppercase;
    color: var(--sg-ink-45); font-weight: 500;
    border-bottom: var(--sg-rule) solid var(--sg-ink);
  }
  .empty-state, .filter-empty-banner {
    padding: 14px; border: var(--sg-hairline) dashed var(--sg-ink-45);
    color: var(--sg-ink-45); font-family: var(--sg-font-mono); font-size: 0.8rem;
    margin-bottom: 16px;
  }
  .hidden { display: none; }

  /* Honesty line — mandatory wherever a citation/quote can be produced
     (SCIGRAPH_EPISTEMIC_TRANSPARENCY; mirrors SG.honestyLine in sg.js). */
  .sg-honesty {
    border-top: var(--sg-hairline) solid var(--sg-ink-10);
    padding: 10px 0 0; margin-top: 24px;
    font-family: var(--sg-font-mono); font-size: 9px; letter-spacing: 0.08em;
    color: var(--sg-ink-45); line-height: 1.7; text-transform: uppercase;
  }
  .sg-honesty b { color: var(--sg-ink-70); font-weight: 600; }

  @media (prefers-reduced-motion: reduce) {
    *, *::before, *::after {
      animation-duration: 0.01ms !important;
      animation-iteration-count: 1 !important;
      transition-duration: 0.01ms !important;
    }
  }
"""

_SCRIPT = """
const filterState = { contra: 'ALL', edge: 'ALL', adj: 'ALL', query: '' };

function applyFilters() {
  const q = filterState.query;
  const contraEls = document.querySelectorAll('.contra-card');
  let contraVisible = 0;
  contraEls.forEach((el) => {
    const kindMatch = filterState.contra === 'ALL' || el.dataset.kind === filterState.contra;
    const adjMatch = filterState.adj === 'ALL' || el.dataset.adj === filterState.adj;
    const textMatch = q === '' || (el.textContent || '').toLowerCase().includes(q);
    const match = kindMatch && adjMatch && textMatch;
    el.classList.toggle('hidden', !match);
    if (match) contraVisible += 1;
  });
  const contraBanner = document.getElementById('contra-empty-filter');
  if (contraBanner) {
    contraBanner.classList.toggle('hidden', contraVisible > 0 || contraEls.length === 0);
  }

  const edgeEls = document.querySelectorAll('.edge-row');
  let edgeVisible = 0;
  edgeEls.forEach((el) => {
    const relMatch = filterState.edge === 'ALL' || el.dataset.relation === filterState.edge;
    const textMatch = q === '' || (el.textContent || '').toLowerCase().includes(q);
    const match = relMatch && textMatch;
    el.classList.toggle('hidden', !match);
    if (match) edgeVisible += 1;
  });
  const edgeBanner = document.getElementById('edge-empty-filter');
  if (edgeBanner) {
    edgeBanner.classList.toggle('hidden', edgeVisible > 0 || edgeEls.length === 0);
  }

  const statusEl = document.getElementById('filter-status');
  if (statusEl) {
    statusEl.textContent =
      'Showing ' + contraVisible + ' of ' + contraEls.length +
      ' contradictions and ' + edgeVisible + ' of ' + edgeEls.length +
      ' evidence edges.';
  }
}

document.querySelectorAll('.filter-btn').forEach((btn) => {
  btn.addEventListener('click', () => {
    const group = btn.dataset.group;
    const filter = btn.dataset.filter || 'ALL';
    const groupBtns = '.filter-btn[data-group="' + group + '"]';
    document.querySelectorAll(groupBtns).forEach((b) => {
      b.setAttribute('aria-pressed', String(b === btn));
    });
    if (group === 'contra' || group === 'edge' || group === 'adj') {
      filterState[group] = filter;
    }
    applyFilters();
  });
});

const searchInput = document.getElementById('claim-search');
if (searchInput) {
  searchInput.addEventListener('input', () => {
    filterState.query = searchInput.value.trim().toLowerCase();
    applyFilters();
  });
}
"""


def _esc(value: str) -> str:
    return html.escape(value, quote=True)


def _render_claim_pane(label: str, claim: ScientificClaim) -> str:
    stats = claim.statistics
    effect_badge = (
        f'<span class="pill">{_esc(stats.effect_size_raw)}</span>'
        if stats.effect_size_raw
        else ""
    )
    span = claim.evidence_span
    return (
        f'<div class="claim-pane">'
        f'<div class="pane-head">'
        f'<span class="pane-label">{_esc(label)}</span>'
        f'<span class="mono doi">{_esc(claim.doi)}</span>'
        f"</div>"
        f'<div class="claim-meta">'
        f'<span class="pill">{_esc(claim.claim_tuple.direction.value)}</span>'
        f'<span class="pill mono">{_esc(stats.sample_size_raw)}</span>'
        f'<span class="pill mono">{_esc(stats.p_value_raw)}</span>'
        f"{effect_badge}"
        f"</div>"
        f'<p class="condition"><strong>Condition:</strong> {_esc(claim.claim_tuple.condition)}</p>'
        f'<blockquote class="quote">'
        f'<div class="offset mono">[{_esc(span.section.value)} '
        f"{span.start_char}:{span.end_char}]</div>"
        f"{_esc(span.verbatim_text)}"
        f"</blockquote>"
        f"</div>"
    )


_ADJUDICATION_BADGES: dict[str, str] = {
    "upheld": '<span class="badge badge-adj-upheld">&#10004; adjudicated: upheld</span>',
    "dismissed": '<span class="badge badge-adj-dismissed">&#10006; adjudicated: dismissed</span>',
    "split": '<span class="badge badge-adj-split">&#9684; adjudicated: split</span>',
}

_ADJUDICATION_FILTER_LABELS: tuple[tuple[str, str], ...] = (
    ("none", "UNADJUDICATED"),
    ("upheld", "UPHELD"),
    ("dismissed", "DISMISSED"),
    ("split", "SPLIT"),
)


def _render_adjudication_records(
    read_model: AdjudicationReadModel,
) -> str:
    """Audit-trail table for adjudication records (all retained, incl. history)."""
    if not read_model.views:
        return (
            '<div class="empty-state">No adjudication records in this workspace.</div>'
        )
    rows: list[str] = []
    for view in read_model.views:
        record = view.record
        verdict_badge = (
            f'<span class="badge badge-adj-{_esc(record.verdict.value)}">'
            f"{_esc(record.verdict.value)}</span>"
        )
        condition_cell = (
            f'<code class="mono">{_esc(record.condition)}</code>'
            if record.condition is not None
            else "&mdash;"
        )
        status_bits: list[str] = []
        if view.effective:
            status_bits.append(
                '<span class="badge badge-adj-current">&#9679; current</span>'
            )
        if view.superseded:
            status_bits.append(
                '<span class="badge badge-adj-superseded">&#8635; superseded</span>'
            )
        if view.orphaned:
            status_bits.append(
                '<span class="badge badge-adj-orphaned">&#9888; orphaned</span>'
            )
        row_class = ' class="adj-orphaned-row"' if view.orphaned else ""
        rows.append(
            f"<tr{row_class}>"
            f'<td class="mono">{_esc(record.record_id)}</td>'
            f"<td>{verdict_badge}</td>"
            f"<td>{condition_cell}</td>"
            f'<td class="mono" style="overflow-wrap:anywhere">{_esc(record.signature)}</td>'
            f"<td>{_esc(record.actor)}</td>"
            f'<td class="mono">{_esc(record.created_at_utc)}</td>'
            f"<td>{''.join(status_bits)}</td>"
            "</tr>"
        )
    return (
        '<div class="table-scroll" role="region" aria-label="Adjudication audit trail" '
        'tabindex="0">'
        '<table class="edge-table"><thead><tr>'
        "<th>Record</th><th>Verdict</th><th>Condition</th><th>Signature</th>"
        "<th>Actor</th><th>Timestamp (UTC)</th><th>Status</th>"
        f'</tr></thead><tbody>{"".join(rows)}</tbody></table></div>'
    )


def _render_topic_consensus(
    graph: ClaimGraph,
    adjudications: AdjudicationReadModel | None,
    focus_topic: tuple[str, str] | None,
) -> str:
    """Topic consensus table — the deep-link target for consensus_flip alerts.

    Every row carries a stable ``topic_anchor_id`` anchor; ``focus_topic``
    (canonical intervention/outcome keys) highlights the matching row and
    renders a status banner. Badges always carry text labels — never
    color-only (a11y parity with the adjudication trail).
    """
    topics = compute_topic_consensus(graph, dismissed=adjudications)
    if not topics:
        return '<div class="empty-state">No topic consensus rows in this graph.</div>'

    banner = ""
    if focus_topic is not None:
        banner = (
            '<div class="filter-empty-banner" role="status">'
            "Focused topic: <strong>"
            f"{_esc(focus_topic[0])}</strong> &rarr; "
            f"<strong>{_esc(focus_topic[1])}</strong>"
            " (arrived via consensus-flip alert)</div>"
        )

    rows: list[str] = []
    for topic in topics:
        anchor = topic_anchor_id(topic.intervention, topic.outcome)
        direction = (
            topic.consensus_direction.value
            if topic.consensus_direction is not None
            else "none"
        )
        direction_badge = (
            f'<span class="badge badge-consensus-{_esc(direction)}">'
            f"&#8596; {_esc(direction.replace('_', ' '))}</span>"
        )
        contested_badge = (
            '<span class="badge badge-consensus-contested">'
            "&#9888; contested</span>"
            if topic.contested
            else '<span class="badge badge-consensus-none">uncontested</span>'
        )
        focused = (
            focus_topic is not None
            and topic.intervention == focus_topic[0]
            and topic.outcome == focus_topic[1]
        )
        row_attrs = (
            f' id="{anchor}" class="topic-focused" data-focused="true"'
            if focused
            else f' id="{anchor}"'
        )
        rows.append(
            f"<tr{row_attrs}>"
            f"<td>{direction_badge}</td>"
            f"<td class=\"mono\">{topic.consensus_score:.3f}</td>"
            f"<td>{contested_badge}</td>"
            f'<td style="overflow-wrap:anywhere">{_esc(topic.intervention)}</td>'
            f'<td style="overflow-wrap:anywhere">{_esc(topic.outcome)}</td>'
            "</tr>"
        )
    return (
        banner
        + '<div class="table-scroll" role="region" aria-label="Topic consensus" '
        'tabindex="0">'
        '<table class="edge-table"><thead><tr>'
        "<th>Direction</th><th>Score</th><th>Status</th>"
        "<th>Intervention</th><th>Outcome</th>"
        f'</tr></thead><tbody>{"".join(rows)}</tbody></table></div>'
    )


def render_claim_graph_html(
    graph: ClaimGraph,
    contradictions: Sequence[ContradictionPair],
    experiments: Sequence[FalsifiableExperiment],
    metrics: BenchmarkMetrics | None = None,
    adjudications: AdjudicationReadModel | None = None,
    focus_topic: tuple[str, str] | None = None,
) -> str:
    exp_by_contra = {e.contradiction_id: e for e in experiments}

    def _pair_adjudication_status(pair: ContradictionPair) -> str:
        if adjudications is None:
            return "none"
        signature = contradiction_signature_for_pair(graph, pair)
        return pair_adjudication_status(
            adjudications, signature, pair_condition_keys(graph, pair)
        )

    f1_kpi = (
        f'<div class="kpi"><div class="kpi-val mono">{metrics.f1_score:.4f}</div>'
        f'<div class="kpi-lbl">Benchmark F1 ({metrics.adversarial_decoys_rejected} '
        f"decoys rejected)</div></div>"
        if metrics is not None
        else ""
    )

    contra_cards: list[str] = []
    for pair in contradictions:
        adj_status = _pair_adjudication_status(pair)
        adj_badge = _ADJUDICATION_BADGES.get(adj_status, "")
        exp = exp_by_contra.get(pair.contradiction_id)
        unsat_html = "".join(
            f'<code class="unsat-chip">{_esc(u)}</code>' for u in pair.unsat_constraints
        )
        exp_html = (
            f'<div class="exp-box">'
            f'<div class="exp-title">Proposed Experiment <code>{_esc(exp.experiment_id)}</code> '
            f'(<span class="mono">n = {exp.recommended_sample_size}</span>, '
            f'<span class="mono">alpha = {exp.alpha_threshold:.2f}</span>)</div>'
            f"<p><strong>Hypothesis:</strong> {_esc(exp.hypothesis)}</p>"
            f"<p><strong>Falsification:</strong> {_esc(exp.falsification_criterion)}</p>"
            f"</div>"
            if exp is not None
            else ""
        )
        contra_cards.append(
            f'<article class="card contra-card" data-kind="{_esc(pair.kind.value)}" '
            f'data-adj="{_esc(adj_status)}">'
            f'<header class="card-head">'
            f'<span class="mono">{_esc(pair.contradiction_id)}</span>'
            f'<span class="badge badge-{_esc(pair.kind.value)}">{_esc(pair.kind.value)}</span>'
            f"{adj_badge}"
            f"</header>"
            f'<div class="factor">{_esc(pair.discriminating_factor)}</div>'
            f'<div class="unsat-row">{unsat_html}</div>'
            f'<div class="split">'
            f'{_render_claim_pane("Claim A (" + pair.claim_a.paper_id + ")", pair.claim_a)}'
            f'{_render_claim_pane("Claim B (" + pair.claim_b.paper_id + ")", pair.claim_b)}'
            f"</div>"
            f"{exp_html}"
            f"</article>"
        )

    contra_section_body = (
        "".join(contra_cards)
        if contra_cards
        else '<div class="empty-state">No contradictions detected across verified claims.</div>'
    )

    edge_rows: list[str] = []
    for edge in graph.edges:
        edge_rows.append(
            f'<tr class="edge-row" data-relation="{_esc(edge.relation.value)}">'
            f'<td class="mono">{_esc(edge.edge_id)}</td>'
            f'<td><span class="badge">{_esc(edge.relation.value)}</span></td>'
            f'<td class="mono">{_esc(edge.source_claim_id)} &rarr; '
            f"{_esc(edge.target_claim_id)}</td>"
            f"<td>{_esc(edge.shared_intervention)} / {_esc(edge.shared_outcome)}</td>"
            f"<td>{_esc(edge.rationale)}</td>"
            f"</tr>"
        )

    edge_section_body = (
        '<div class="table-scroll" role="region" aria-label="Evidence edges" tabindex="0">'
        '<table class="edge-table"><thead><tr>'
        "<th>ID</th><th>Relation</th><th>Claims</th>"
        "<th>Intervention / Outcome</th><th>Rationale</th>"
        f'</tr></thead><tbody>{"".join(edge_rows)}</tbody></table></div>'
        if edge_rows
        else '<div class="empty-state">No evidence edges in graph.</div>'
    )

    contra_buttons = "".join(
        f'<button type="button" class="filter-btn" data-group="contra" '
        f'data-filter="{_esc(k.value)}" aria-pressed="false">{_esc(k.value)}</button>'
        for k in ContradictionKind
    )
    adj_buttons = "".join(
        f'<button type="button" class="filter-btn" data-group="adj" '
        f'data-filter="{_esc(status)}" aria-pressed="{str(status == "ALL").lower()}">'
        f"{_esc(label)}</button>"
        for status, label in (("ALL", "ALL"), *_ADJUDICATION_FILTER_LABELS)
    )
    edge_buttons = "".join(
        f'<button type="button" class="filter-btn" data-group="edge" '
        f'data-filter="{_esc(r.value)}" aria-pressed="false">{_esc(r.value)}</button>'
        for r in EdgeRelation
    )

    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f'<meta http-equiv="Content-Security-Policy" content="{_CSP_POLICY}">\n'
        "<title>SciGraph Claim-Graph &amp; Contradiction Studio</title>\n"
        f"<style>{_STYLESHEET}</style>\n"
        "</head>\n"
        "<body>\n"
        '<a class="skip-link" href="#main-content">Skip to main content</a>\n'
        '<main id="main-content" class="wrap">\n'
        "  <header>\n"
        "    <h1>SciGraph Claim-Graph &amp; Contradiction Studio</h1>\n"
        '    <p class="kpi-lbl">Deterministic verbatim-verified scientific claims, '
        "UNSAT contradiction cores, and falsifiable experiment designs.</p>\n"
        "  </header>\n"
        '  <section class="kpis" aria-label="Corpus metrics">\n'
        f'    <div class="kpi"><div class="kpi-val mono">{len(graph.papers)}</div>'
        '<div class="kpi-lbl">Papers Audited</div></div>\n'
        f'    <div class="kpi"><div class="kpi-val mono">{len(graph.claims)}</div>'
        '<div class="kpi-lbl">Verified Claims</div></div>\n'
        f'    <div class="kpi"><div class="kpi-val mono">{len(graph.edges)}</div>'
        '<div class="kpi-lbl">Evidence Edges</div></div>\n'
        f'    <div class="kpi"><div class="kpi-val mono">{len(contradictions)}</div>'
        '<div class="kpi-lbl">Contradictions</div></div>\n'
        f'    <div class="kpi"><div class="kpi-val mono">{len(experiments)}</div>'
        '<div class="kpi-lbl">Proposed Experiments</div></div>\n'
        f"    {f1_kpi}\n"
        "  </section>\n"
        '  <div class="search-wrap">\n'
        '    <label for="claim-search" class="sr-only">Search claims and evidence</label>\n'
        '    <input id="claim-search" type="search" '
        'placeholder="Filter by intervention, condition, outcome, DOI..." '
        'autocomplete="off">\n'
        "  </div>\n"
        '  <div id="filter-status" class="filter-status kpi-lbl" '
        'aria-live="polite" aria-atomic="true">'
        f"Showing {len(contradictions)} of {len(contradictions)} contradictions and "
        f"{len(graph.edges)} of {len(graph.edges)} evidence edges.</div>\n"
        '  <section aria-label="Contradiction Studio">\n'
        "    <h2>Contradiction &amp; Experiment Studio</h2>\n"
        '    <div class="filters" role="group" aria-label="Filter contradictions by kind">\n'
        '      <button type="button" class="filter-btn" data-group="contra" '
        'data-filter="ALL" aria-pressed="true">ALL</button>\n'
        f"      {contra_buttons}\n"
        "    </div>\n"
        '    <div class="filters" role="group"\n'
        '      aria-label="Filter contradictions by adjudication status">\n'
        f"      {adj_buttons}\n"
        "    </div>\n"
        '    <div id="contra-empty-filter" class="filter-empty-banner hidden">'
        "No items match the selected filter.</div>\n"
        f"    {contra_section_body}\n"
        "  </section>\n"
        '  <section aria-label="Evidence Edge Explorer">\n'
        "    <h2>Evidence Edge Explorer</h2>\n"
        '    <div class="filters" role="group" aria-label="Filter edges">\n'
        '      <button type="button" class="filter-btn" data-group="edge" '
        'data-filter="ALL" aria-pressed="true">ALL</button>\n'
        f"      {edge_buttons}\n"
        "    </div>\n"
        '    <div id="edge-empty-filter" class="filter-empty-banner hidden">'
        "No items match the selected filter.</div>\n"
        f"    {edge_section_body}\n"
        "  </section>\n"
        + '  <section aria-label="Topic Consensus">\n'
        "    <h2>Topic Consensus</h2>\n"
        '    <p class="kpi-lbl">Directional consensus per canonical '
        "(intervention, outcome) topic; consensus_flip watch alerts "
        "deep-link to these rows.</p>\n"
        f"    {_render_topic_consensus(graph, adjudications, focus_topic)}\n"
        "  </section>\n"
        + (
            '  <section aria-label="Adjudication Audit Trail">\n'
            "    <h2>Adjudication Audit Trail</h2>\n"
            '    <p class="kpi-lbl">Human adjudication records keyed on contradiction '
            "signatures; superseded and orphaned records are retained for audit.</p>\n"
            f"    {_render_adjudication_records(adjudications)}\n"
            "  </section>\n"
            if adjudications is not None
            else ""
        )
        + '  <p class="sg-honesty"><b>Verified source ≠ scientific truth.</b>'
        " Quotation, DOI, and statistics confirmed verbatim against the "
        "source text — not study quality, novelty, or truth.</p>\n"
        + "</main>\n"
        f"<script>{_SCRIPT}</script>\n"
        "</body>\n"
        "</html>\n"
    )
