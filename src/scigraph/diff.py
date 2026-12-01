"""Graph diff / regression tracker and BibTeX/RIS reference exporters."""

from __future__ import annotations

import re
from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict

from graph.claim_graph import ClaimGraph
from scigraph.models import ContradictionPair, Paper
from scigraph.signatures import contradiction_signature_for_pair
from solver.symbolic import detect_contradictions

_LATEX_SPECIAL_CHARS: tuple[tuple[str, str], ...] = (
    ("\\", r"\textbackslash "),
    ("&", r"\&"),
    ("%", r"\%"),
    ("#", r"\#"),
    ("_", r"\_"),
    ("{", r"\{"),
    ("}", r"\}"),
)

_BIBTEX_KEY_SANITIZE = re.compile(r"[^A-Za-z0-9:._-]+")
_LINE_BREAK = re.compile(r"[\r\n]+")


def _bibtex_key(paper_id: str) -> str:
    """BibTeX citation keys admit only [A-Za-z0-9:._-] — anything else is
    replaced so a hostile paper_id cannot inject new fields or entries."""
    return _BIBTEX_KEY_SANITIZE.sub("_", paper_id) or "ref"


def _collapse_breaks(value: object) -> str:
    """Collapse line breaks so a value cannot inject new fields or records
    (RIS is one-field-per-line; BibTeX braces are escaped but breaks are
    still collapsed for hygiene)."""
    return _LINE_BREAK.sub(" ", str(value)).strip()


class GraphDiff(BaseModel):
    """Deterministic structural and contradiction diff between two ClaimGraphs."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    added_papers: tuple[str, ...]
    removed_papers: tuple[str, ...]
    added_claims: tuple[str, ...]
    removed_claims: tuple[str, ...]
    new_contradictions: tuple[str, ...]
    resolved_contradictions: tuple[str, ...]


def _contradiction_signature(graph: ClaimGraph, pair: ContradictionPair) -> str:
    """Return the canonical content signature for a contradiction pair.

    Keyed on normalized semantic content (intervention|condition|outcome|
    directions|kind), never on positional claim IDs, so signatures are stable
    across re-extraction and claim-ID re-keying (ADR-009, EXP-D).
    """
    return contradiction_signature_for_pair(graph, pair)


def live_contradiction_signatures(graph: ClaimGraph) -> frozenset[str]:
    """Signatures of every contradiction currently detectable in ``graph``.

    Used by the adjudication read model to flag records whose signature no
    longer appears in the graph as ``orphaned``.
    """
    return frozenset(
        _contradiction_signature(graph, pair)
        for pair in detect_contradictions(graph)
    )


def diff_claim_graphs(baseline: ClaimGraph, current: ClaimGraph) -> GraphDiff:
    """Compare baseline and current ClaimGraphs for paper, claim, and contradiction changes."""
    baseline_papers = {paper.paper_id for paper in baseline.papers}
    current_papers = {paper.paper_id for paper in current.papers}

    baseline_claims = {claim.claim_id for claim in baseline.claims}
    current_claims = {claim.claim_id for claim in current.claims}

    baseline_contradictions = {
        _contradiction_signature(baseline, pair)
        for pair in detect_contradictions(baseline)
    }
    current_contradictions = {
        _contradiction_signature(current, pair)
        for pair in detect_contradictions(current)
    }

    return GraphDiff(
        added_papers=tuple(sorted(current_papers - baseline_papers)),
        removed_papers=tuple(sorted(baseline_papers - current_papers)),
        added_claims=tuple(sorted(current_claims - baseline_claims)),
        removed_claims=tuple(sorted(baseline_claims - current_claims)),
        new_contradictions=tuple(sorted(current_contradictions - baseline_contradictions)),
        resolved_contradictions=tuple(sorted(baseline_contradictions - current_contradictions)),
    )


def _escape_latex(text: str) -> str:
    """Escape common LaTeX special characters for non-DOI BibTeX fields."""
    escaped = text
    for char, replacement in _LATEX_SPECIAL_CHARS:
        escaped = escaped.replace(char, replacement)
    return escaped


def export_bibtex(papers: Sequence[Paper]) -> str:
    """Export papers as deterministic BibTeX @article entries sorted by paper_id."""
    if not papers:
        return ""

    entries: list[str] = []
    for paper in sorted(papers, key=lambda p: p.paper_id):
        authors = " and ".join(
            _escape_latex(_collapse_breaks(author)) for author in paper.authors
        )
        title = _escape_latex(_collapse_breaks(paper.title))
        journal = _escape_latex(_collapse_breaks(paper.venue))
        entry = "\n".join(
            [
                f"@article{{{_bibtex_key(paper.paper_id)},",
                f"  title = {{{title}}},",
                f"  author = {{{authors}}},",
                f"  journal = {{{journal}}},",
                f"  year = {{{paper.publication_year}}},",
                f"  doi = {{{paper.doi}}},",
                "}",
            ]
        )
        entries.append(entry)

    return "\n\n".join(entries)


def export_ris(papers: Sequence[Paper]) -> str:
    """Export papers as deterministic RIS journal records sorted by paper_id."""
    if not papers:
        return ""

    records: list[str] = []
    for paper in sorted(papers, key=lambda p: p.paper_id):
        lines: list[str] = [
            "TY  - JOUR",
            f"ID  - {_bibtex_key(paper.paper_id)}",
            f"TI  - {_collapse_breaks(paper.title)}",
        ]
        for author in paper.authors:
            lines.append(f"AU  - {_collapse_breaks(author)}")
        lines.extend(
            [
                f"JO  - {_collapse_breaks(paper.venue)}",
                f"PY  - {_collapse_breaks(paper.publication_year)}",
                f"DO  - {_collapse_breaks(paper.doi)}",
                "ER  - ",
            ]
        )
        records.append("\n".join(lines))

    return "\n\n".join(records)
