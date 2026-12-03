"""Author and citation entity resolution (ADR-017).

Derived entities — never stored on ``Paper``. Resolution is deterministic:
same corpus in, same ids out. Merging is conservative: only identical
normalized name token-multisets merge; near-matches stay separate and are
flagged ``ambiguous_candidate``. Citation edges form only on exact DOI
matches between a paper's ``reference_dois`` and corpus paper DOIs.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Sequence

from scigraph.models import Author, CitationEdge, Paper

_PUNCT_RE = re.compile(r"[^\w\s]", re.UNICODE)
_WS_RE = re.compile(r"\s+")
_COMBINING_RE = re.compile(r"[̀-ͯ]")


def normalize_author_name(raw: str) -> str:
    """Normalize an author name for resolution.

    NFKD → strip diacritics → casefold → punctuation to space → collapse
    whitespace. Word order is preserved in the output but resolution keys
    on the token multiset, so "Smith, J." and "J Smith" normalize equal.
    """
    decomposed = unicodedata.normalize("NFKD", raw)
    stripped = _COMBINING_RE.sub("", decomposed)
    lowered = stripped.casefold()
    depunct = _PUNCT_RE.sub(" ", lowered)
    return _WS_RE.sub(" ", depunct).strip()


def _name_signature(normalized: str) -> tuple[str, ...]:
    """Resolution key: sorted token multiset of the normalized name."""
    return tuple(sorted(normalized.split()))


def author_id_for(normalized_signature: tuple[str, ...]) -> str:
    """Deterministic author id from the normalized token signature."""
    digest = hashlib.sha256(" ".join(normalized_signature).encode("utf-8"))
    return f"auth-{digest.hexdigest()[:16]}"


def _display_name(variants: Sequence[str]) -> str:
    """Pick the most informative raw variant deterministically."""
    return max(variants, key=lambda v: (len(normalize_author_name(v)), v))


def resolve_authors(papers: Sequence[Paper]) -> tuple[Author, ...]:
    """Resolve corpus papers' raw author strings into Author entities.

    Merge rule: two raw variants merge iff their normalized token
    multisets are identical (covers reorderings and initial punctuation).
    A group is flagged ``ambiguous_candidate`` when it shares any
    multi-character token with a different group — e.g. "J. Smith" and
    "John Smith" stay separate but are marked as possible duplicates.
    """
    # signature -> {normalized_variant -> set of raw variants}
    groups: dict[tuple[str, ...], dict[str, set[str]]] = {}
    paper_ids_by_sig: dict[tuple[str, ...], set[str]] = {}
    for paper in papers:
        for raw in paper.authors:
            normalized = normalize_author_name(raw)
            if not normalized:
                continue
            sig = _name_signature(normalized)
            groups.setdefault(sig, {}).setdefault(normalized, set()).add(raw)
            paper_ids_by_sig.setdefault(sig, set()).add(paper.paper_id)

    # ambiguity: share a multi-char token with another signature
    token_owner: dict[str, set[tuple[str, ...]]] = {}
    for sig in groups:
        for tok in set(sig):
            if len(tok) > 1:
                token_owner.setdefault(tok, set()).add(sig)
    ambiguous_sigs: set[tuple[str, ...]] = set()
    for owners in token_owner.values():
        if len(owners) > 1:
            ambiguous_sigs.update(owners)

    authors: list[Author] = []
    for sig in groups:
        variant_norms = groups[sig]
        raw_variants = sorted({v for s in variant_norms.values() for v in s})
        authors.append(
            Author(
                author_id=author_id_for(sig),
                display_name=_display_name(raw_variants),
                name_variants=tuple(raw_variants),
                paper_ids=tuple(sorted(paper_ids_by_sig[sig])),
                ambiguous_candidate=sig in ambiguous_sigs,
            )
        )
    authors.sort(key=lambda a: a.author_id)
    return tuple(authors)


def _doi_key(doi: str) -> str:
    """DOI identity for citation matching — DOIs are case-insensitive."""
    return doi.casefold()


def derive_citation_edges(papers: Sequence[Paper]) -> tuple[CitationEdge, ...]:
    """Derive paper→paper citation edges from structured reference DOIs.

    A ``reference_dois`` entry produces an edge only when it exactly
    matches (case-insensitive) the DOI of another corpus paper. Entries
    matching nothing — or matching ambiguously (two papers sharing a
    DOI) — produce no edge: fail closed, never guess.
    """
    doi_to_papers: dict[str, set[str]] = {}
    for paper in papers:
        # The 10.0000/* namespace holds fabricated placeholder DOIs derived
        # from paper identity — they can never be a real citation target.
        if paper.doi.startswith("10.0000/"):
            continue
        doi_to_papers.setdefault(_doi_key(paper.doi), set()).add(paper.paper_id)

    edges: list[CitationEdge] = []
    seen: set[tuple[str, str]] = set()
    for paper in papers:
        for ref_doi in paper.reference_dois:
            targets = doi_to_papers.get(_doi_key(ref_doi), set())
            # Only unambiguous single-target matches produce edges.
            if len(targets) != 1:
                continue
            target_id = next(iter(targets))
            if target_id == paper.paper_id:
                continue
            pair = (paper.paper_id, target_id)
            if pair in seen:
                continue
            seen.add(pair)
            edges.append(
                CitationEdge(
                    edge_id=(
                        "cit-"
                        + hashlib.sha256(
                            f"{paper.paper_id}>{target_id}".encode()
                        ).hexdigest()[:16]
                    ),
                    source_paper_id=paper.paper_id,
                    target_paper_id=target_id,
                    reference_doi=ref_doi,
                )
            )
    edges.sort(key=lambda e: e.edge_id)
    return tuple(edges)
