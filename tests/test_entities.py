"""ADR-017: author and citation entity resolution."""

import json

from graph.claim_graph import ClaimGraph
from graph.entities import (
    author_id_for,
    derive_citation_edges,
    normalize_author_name,
    resolve_authors,
)
from scigraph.models import Paper
from scigraph.server import SciGraphApp


def _paper(
    paper_id: str,
    doi: str,
    authors: tuple[str, ...],
    reference_dois: tuple[str, ...] = (),
) -> Paper:
    return Paper(
        paper_id=paper_id,
        doi=doi,
        title=f"Paper {paper_id}",
        authors=authors,
        publication_year=2025,
        venue="Test",
        full_text=f"Title: Paper {paper_id}\nDOI: {doi}\n",
        reference_dois=reference_dois,
    )


def test_normalize_author_name_strips_diacritics_and_punct() -> None:
    assert normalize_author_name("José García-López") == "jose garcia lopez"
    assert normalize_author_name("  Smith,   J.  ") == "smith j"
    assert normalize_author_name("Müller–Weiss") == "muller weiss"


def test_author_id_deterministic() -> None:
    sig = ("smith", "j")
    assert author_id_for(sig) == author_id_for(sig)
    assert author_id_for(sig).startswith("auth-")
    assert author_id_for(sig) != author_id_for(("smith", "john"))


def test_resolve_authors_merges_reorderings_and_initials() -> None:
    papers = [
        _paper("p1", "10.1234/a", ("Smith, J.",)),
        _paper("p2", "10.1234/b", ("J Smith",)),
        _paper("p3", "10.1234/c", ("John Smith",)),
    ]
    authors = resolve_authors(papers)
    assert len(authors) == 2
    merged = next(a for a in authors if set(a.paper_ids) == {"p1", "p2"})
    # "Smith, J." and "J Smith" share the token multiset {j, smith} → merge.
    assert set(merged.name_variants) == {"Smith, J.", "J Smith"}
    # "John Smith" stays separate but shares "smith" → ambiguous candidate.
    other = next(a for a in authors if a is not merged)
    assert other.ambiguous_candidate is True
    assert merged.ambiguous_candidate is True


def test_resolve_authors_distinct_people_not_flagged() -> None:
    papers = [
        _paper("p1", "10.1234/a", ("Alice Researcher",)),
        _paper("p2", "10.1234/b", ("Bob Scientist",)),
    ]
    authors = resolve_authors(papers)
    assert len(authors) == 2
    assert all(not a.ambiguous_candidate for a in authors)


def test_resolve_authors_deterministic_order() -> None:
    papers = [_paper("p1", "10.1234/a", ("Zed Alpha", "Amy Beta"))]
    first = resolve_authors(papers)
    second = resolve_authors(list(reversed(papers)))
    assert [a.author_id for a in first] == [a.author_id for a in second]


def test_derive_citation_edges_exact_doi_match() -> None:
    papers = [
        _paper("p1", "10.1234/a", ("A",), reference_dois=("10.1234/b",)),
        _paper("p2", "10.1234/b", ("B",)),
    ]
    edges = derive_citation_edges(papers)
    assert len(edges) == 1
    edge = edges[0]
    assert edge.source_paper_id == "p1"
    assert edge.target_paper_id == "p2"
    assert edge.reference_doi == "10.1234/b"
    assert edge.edge_id.startswith("cit-")


def test_derive_citation_edges_case_insensitive_doi() -> None:
    papers = [
        _paper("p1", "10.1234/a", ("A",), reference_dois=("10.1234/B",)),
        _paper("p2", "10.1234/b", ("B",)),
    ]
    assert len(derive_citation_edges(papers)) == 1


def test_derive_citation_edges_fail_closed() -> None:
    papers = [
        # unmatched ref, self-ref, ambiguous doi (two papers share a doi),
        # and a fabricated 10.0000 doi ref that matches nothing real
        _paper("p1", "10.1234/a", ("A",), reference_dois=(
            "10.9999/unknown", "10.1234/a", "10.0000/fake.1",
        )),
        _paper("p2", "10.1234/b", ("B",)),
        _paper("p3", "10.1234/b", ("C",)),  # duplicate doi → ambiguous target
        _paper("p4", "10.0000/fake.1", ("D",)),
    ]
    assert derive_citation_edges(papers) == ()


def test_derive_citation_edges_dedup_and_no_self() -> None:
    papers = [
        _paper("p1", "10.1234/a", ("A",), reference_dois=("10.1234/b", "10.1234/b")),
        _paper("p2", "10.1234/b", ("B",), reference_dois=("10.1234/a",)),
    ]
    edges = derive_citation_edges(papers)
    pairs = {(e.source_paper_id, e.target_paper_id) for e in edges}
    assert pairs == {("p1", "p2"), ("p2", "p1")}


def test_papers_endpoint_includes_author_ids() -> None:
    graph = ClaimGraph()
    graph.add_paper(_paper("p1", "10.1234/a", ("Smith, J.",)))
    graph.add_paper(_paper("p2", "10.1234/b", ("J Smith", "Doe, A.")))
    app = SciGraphApp(graph)
    status, _, body = app.handle_request("GET", "/api/v1/papers")
    assert status == 200
    payload = json.loads(body)
    by_id = {p["paper_id"]: p for p in payload["papers"]}
    assert by_id["p1"]["author_ids"]
    assert set(by_id["p1"]["author_ids"]) & set(by_id["p2"]["author_ids"])


def test_authors_and_citations_endpoints() -> None:
    graph = ClaimGraph()
    graph.add_paper(_paper("p1", "10.1234/a", ("Smith, J.",), ("10.1234/b",)))
    graph.add_paper(_paper("p2", "10.1234/b", ("Doe, A.",)))
    app = SciGraphApp(graph)

    status, _, body = app.handle_request("GET", "/api/v1/authors")
    assert status == 200
    payload = json.loads(body)
    assert payload["count"] == 2
    ids = {a["author_id"] for a in payload["authors"]}
    assert all(i.startswith("auth-") for i in ids)

    status, _, body = app.handle_request("GET", "/api/v1/citations")
    assert status == 200
    payload = json.loads(body)
    assert payload["count"] == 1
    assert payload["citations"][0]["source_paper_id"] == "p1"
    assert payload["citations"][0]["target_paper_id"] == "p2"


def test_citations_endpoint_empty_when_no_reference_data() -> None:
    graph = ClaimGraph()
    graph.add_paper(_paper("p1", "10.1234/a", ("A",)))
    app = SciGraphApp(graph)
    status, _, body = app.handle_request("GET", "/api/v1/citations")
    assert status == 200
    assert json.loads(body) == {"count": 0, "citations": []}
