"""EXP-C corpus-scale ingestion: pagination, cursors, politeness, dedup,
incremental persistence, single-transaction commit, schema migration."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from graph.claim_graph import ClaimGraph, paper_dedup_key
from graph.scoring import compute_topic_consensus
from graph.store import GraphBatch, GraphSQLiteStore
from ingest.connectors import (
    ConnectorFetchError,
    SourcePullConfig,
    fetch_arxiv_page,
    fetch_europepmc_page,
    fetch_openalex_page,
    iter_source_pages,
)
from scigraph.models import (
    DoiProvenance,
    Paper,
)
from scigraph.workspace import WorkspaceManager

_CLAIM_SENTENCE = (
    "Treatment with Metformin under normoxia decreased blood glucose "
    "compared with placebo (mean diff -1.4 mmol/L; n = 120, p < 0.001)."
)


def _make_paper(
    *,
    paper_id: str,
    doi: str,
    sentence: str = _CLAIM_SENTENCE,
    year: int = 2025,
) -> Paper:
    full_text = f"DOI: {doi}\nResults\n{sentence}"
    return Paper(
        paper_id=paper_id,
        doi=doi,
        title=f"Study {paper_id}",
        authors=("Ada Lovelace",),
        publication_year=year,
        venue="Journal of Deterministic Tests",
        full_text=full_text,
    )


def _arxiv_feed(entries: int, *, total: int, start: int = 0) -> bytes:
    rows = []
    for i in range(entries):
        idx = start + i + 1
        rows.append(
            f"""  <entry>
    <id>http://arxiv.org/abs/2401.{idx:05d}v1</id>
    <published>2024-01-15T12:00:00Z</published>
    <title>Paper {idx}</title>
    <summary>Abstract {idx} text.</summary>
    <author><name>Author {idx}</name></author>
  </entry>"""
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<feed xmlns="http://www.w3.org/2005/Atom" '
        'xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/">\n'
        f"  <opensearch:totalResults>{total}</opensearch:totalResults>\n"
        + "\n".join(rows)
        + "\n</feed>\n"
    ).encode("utf-8")


def _epmc_payload(*, hit_count: int, page: int, page_size: int) -> bytes:
    first = (page - 1) * page_size + 1
    count = max(0, min(page_size, hit_count - first + 1))
    results = [
        {
            "id": f"EP{first + i}",
            "doi": f"10.1234/epmc.{first + i}",
            "title": f"EPMC Paper {first + i}",
            "abstractText": f"Abstract {first + i}.",
            "pubYear": "2024",
        }
        for i in range(count)
    ]
    return json.dumps({"hitCount": hit_count, "resultList": {"result": results}}).encode()


def _openalex_payload(*, count: int, page: int, per_page: int) -> bytes:
    first = (page - 1) * per_page + 1
    n = max(0, min(per_page, count - first + 1))
    results = [
        {
            "id": f"https://openalex.org/W{first + i}",
            "display_name": f"OpenAlex Paper {first + i}",
            "publication_year": 2024,
            "abstract_inverted_index": {"Abstract": [0], f"text{i}": [1]},
        }
        for i in range(n)
    ]
    return json.dumps(
        {"meta": {"count": count, "page": page, "per_page": per_page},
         "results": results}
    ).encode()


# ---------------------------------------------------------------------------
# Connector pagination + politeness
# ---------------------------------------------------------------------------


def test_fetch_arxiv_page_paginates_by_offset_cursor() -> None:
    calls: list[str] = []

    def fetcher(url: str) -> bytes:
        calls.append(url)
        if "start=0" in url:
            return _arxiv_feed(2, total=5, start=0)
        if "start=2" in url:
            return _arxiv_feed(2, total=5, start=2)
        return _arxiv_feed(1, total=5, start=4)

    page1 = fetch_arxiv_page("metformin", cursor=None, page_size=2, fetcher=fetcher)
    assert len(page1.papers) == 2
    assert page1.next_cursor == "2"
    assert page1.total_results == 5

    page2 = fetch_arxiv_page("metformin", cursor=page1.next_cursor, page_size=2, fetcher=fetcher)
    assert page2.next_cursor == "4"

    page3 = fetch_arxiv_page("metformin", cursor=page2.next_cursor, page_size=2, fetcher=fetcher)
    assert len(page3.papers) == 1
    assert page3.next_cursor is None
    assert len(calls) == 3


def test_fetch_europepmc_page_paginates_by_hitcount() -> None:
    seen_pages: list[int] = []

    def fetcher(url: str) -> bytes:
        page = int(url.split("page=")[1].split("&")[0])
        seen_pages.append(page)
        return _epmc_payload(hit_count=5, page=page, page_size=2)

    page1 = fetch_europepmc_page("sleep", cursor=None, page_size=2, fetcher=fetcher)
    assert len(page1.papers) == 2
    assert page1.next_cursor == "1"
    assert page1.total_results == 5

    page2 = fetch_europepmc_page("sleep", cursor=page1.next_cursor, page_size=2, fetcher=fetcher)
    assert page2.next_cursor == "2"

    page3 = fetch_europepmc_page("sleep", cursor=page2.next_cursor, page_size=2, fetcher=fetcher)
    assert len(page3.papers) == 1
    assert page3.next_cursor is None
    assert seen_pages == [1, 2, 3]


def test_fetch_openalex_page_paginates_by_page_cursor() -> None:
    seen_pages: list[int] = []

    def fetcher(url: str) -> bytes:
        page = int(url.rsplit("page=", 1)[1])
        seen_pages.append(page)
        return _openalex_payload(count=5, page=page, per_page=2)

    page1 = fetch_openalex_page("sleep", cursor=None, page_size=2, fetcher=fetcher)
    assert len(page1.papers) == 2
    assert page1.next_cursor == "1"
    assert page1.total_results == 5

    page2 = fetch_openalex_page("sleep", cursor=page1.next_cursor, page_size=2, fetcher=fetcher)
    assert page2.next_cursor == "2"

    page3 = fetch_openalex_page("sleep", cursor=page2.next_cursor, page_size=2, fetcher=fetcher)
    assert len(page3.papers) == 1
    assert page3.next_cursor is None
    assert seen_pages == [1, 2, 3]


def test_iter_source_pages_resumes_cursor_bounds_and_politeness() -> None:
    sleeps: list[float] = []

    def fetcher(url: str) -> bytes:
        if "start=0" in url:
            return _arxiv_feed(2, total=4, start=0)
        if "start=2" in url:
            return _arxiv_feed(2, total=6, start=2)
        return _arxiv_feed(2, total=6, start=4)

    config = SourcePullConfig(
        page_size=2,
        max_pages=1,
        min_interval_seconds=0.25,
        fetcher=fetcher,
        sleeper=sleeps.append,
    )
    pages = list(iter_source_pages("arxiv", "q", resume_cursor=None, config=config))
    assert len(pages) == 1
    assert pages[0].next_cursor == "2"
    assert sleeps == []  # politeness sleeps between fetches, never before the first

    config2 = SourcePullConfig(
        page_size=2,
        min_interval_seconds=0.5,
        fetcher=fetcher,
        sleeper=sleeps.append,
    )
    pages2 = list(iter_source_pages("arxiv", "q", resume_cursor="2", config=config2))
    assert len(pages2) == 2
    assert pages2[-1].next_cursor is None
    assert sleeps == [0.5]


def test_connector_page_fetch_wraps_failures() -> None:
    def bad_fetcher(url: str) -> bytes:
        raise TimeoutError("timed out")

    with pytest.raises(ConnectorFetchError):
        fetch_arxiv_page("q", page_size=2, fetcher=bad_fetcher)

    with pytest.raises(ConnectorFetchError):
        fetch_europepmc_page(
            "q",
            page_size=2,
            fetcher=lambda url: b"not json at all",
        )

    with pytest.raises(ConnectorFetchError):
        fetch_openalex_page(
            "q",
            page_size=2,
            fetcher=lambda url: b"not json at all",
        )

    with pytest.raises(ValueError, match="Unsupported connector source"):
        list(iter_source_pages("nope", "q"))

    with pytest.raises(ValueError, match="Invalid connector cursor"):
        fetch_arxiv_page("q", cursor="abc", page_size=2, fetcher=lambda u: b"")


# ---------------------------------------------------------------------------
# Dedup
# ---------------------------------------------------------------------------


def test_dedup_key_prefers_doi_and_falls_back_for_fabricated() -> None:
    real = _make_paper(paper_id="p1", doi="10.5555/Real.001")
    arxiv_synth = _make_paper(paper_id="arxiv:2401.00001", doi="10.48550/arXiv.2401.00001")
    fabricated = _make_paper(paper_id="p2", doi="10.0000/local.p2").model_copy(
        update={"doi_provenance": DoiProvenance.FABRICATED}
    )
    assert paper_dedup_key(real) == "doi:10.5555/real.001"
    assert paper_dedup_key(arxiv_synth) == "doi:10.48550/arxiv.2401.00001"
    assert paper_dedup_key(fabricated) == "paper:p2"


def test_ingest_dedups_same_doi_across_paper_ids(tmp_path: Path) -> None:
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org-d", "ws-d", "Dedup")

    sentence_v1 = _CLAIM_SENTENCE
    sentence_v2 = (
        "Treatment with Metformin under normoxia increased blood glucose "
        "compared with placebo (mean diff +0.9 mmol/L; n = 200, p = 0.02)."
    )
    p_arxiv = _make_paper(
        paper_id="arxiv:2401.00001",
        doi="10.48550/arXiv.2401.00001",
        sentence=sentence_v1,
    )
    result1 = manager.ingest_papers("org-d", "ws-d", [p_arxiv])
    assert result1.total_papers == 1
    assert result1.total_claims == 1

    # Same canonical DOI arrives from EuropePMC under a different paper_id:
    # dedup supersedes the arXiv row rather than erroring or duplicating.
    p_epmc = _make_paper(paper_id="PMC999", doi="10.48550/arXiv.2401.00001", sentence=sentence_v2)
    result2 = manager.ingest_papers("org-d", "ws-d", [p_epmc])
    assert result2.total_papers == 1
    graph = manager.load_graph("org-d", "ws-d")
    assert [p.paper_id for p in graph.papers] == ["PMC999"]
    assert len(graph.claims) == 1
    assert graph.claims[0].claim_tuple.direction.value == "increases"


def test_ingest_fabricated_doi_dedups_on_paper_id(tmp_path: Path) -> None:
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org-f", "ws-f", "Fabricated")

    p1 = _make_paper(paper_id="p1", doi="10.0000/local.p1").model_copy(
        update={"doi_provenance": DoiProvenance.FABRICATED}
    )
    p2 = _make_paper(
        paper_id="p2",
        doi="10.0000/local.p2",
        sentence=(
            "Treatment with Aspirin under stress decreased platelet aggregation "
            "compared with placebo (mean diff -0.3; n = 80, p = 0.04)."
        ),
    ).model_copy(update={"doi_provenance": DoiProvenance.FABRICATED})
    result = manager.ingest_papers("org-f", "ws-f", [p1, p2])
    # Fabricated DOIs are paper-scoped: distinct paper_ids coexist.
    assert result.total_papers == 2


def test_ingest_identical_text_under_distinct_dedup_key_rejected(tmp_path: Path) -> None:
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org-t", "ws-t", "TextGuard")
    manager.ingest_papers(
        "org-t", "ws-t", [_make_paper(paper_id="p1", doi="10.5555/t.1")]
    )
    # Same full_text, but a fabricated DOI → dedup key 'paper:p2' differs from
    # p1's DOI key, so the identical-text replay guard must still fire.
    replay = _make_paper(paper_id="p1", doi="10.5555/t.1").model_copy(
        update={
            "paper_id": "p2",
            "doi": "10.0000/t.2",
            "doi_provenance": DoiProvenance.FABRICATED,
        }
    )
    with pytest.raises(ValueError, match="identical full text"):
        manager.ingest_papers("org-t", "ws-t", [replay])


# ---------------------------------------------------------------------------
# Incremental persistence: batched == one-shot
# ---------------------------------------------------------------------------


def _corpus_papers() -> list[Paper]:
    sentences = [
        _CLAIM_SENTENCE,
        (
            "Treatment with Metformin under hypoxia increased blood glucose "
            "compared with placebo (mean diff +0.7 mmol/L; n = 90, p = 0.03)."
        ),
        (
            "Treatment with Aspirin under stress decreased platelet aggregation "
            "compared with placebo (mean diff -0.3; n = 80, p = 0.04)."
        ),
        (
            "Treatment with Aspirin under stress increased platelet aggregation "
            "compared with placebo (mean diff +0.2; n = 80, p = 0.045)."
        ),
        (
            "Treatment with Metformin under normoxia decreased blood glucose "
            "compared with placebo (mean diff -1.1 mmol/L; n = 150, p < 0.001)."
        ),
    ]
    return [
        _make_paper(
            paper_id=f"paper-{i:03d}",
            doi=f"10.5555/corpus.{i:03d}",
            sentence=sentences[i % len(sentences)],
            year=2024 + (i % 3),
        )
        for i in range(8)
    ]


def _graph_fingerprint(
    manager: WorkspaceManager, org: str, ws: str
) -> dict[str, object]:
    graph = manager.load_graph(org, ws)
    return {
        "papers": sorted(p.model_dump_json() for p in graph.papers),
        "claims": sorted(c.model_dump_json() for c in graph.claims),
        "edges": sorted(e.model_dump_json() for e in graph.edges),
        "consensus": [t.model_dump() for t in compute_topic_consensus(graph)],
    }


def test_batched_ingest_equals_one_shot_ingest(tmp_path: Path) -> None:
    papers = _corpus_papers()
    batches = [papers[:3], papers[3:6], papers[6:]]

    manager_one = WorkspaceManager(tmp_path / "one")
    manager_one.init_workspace("org-x", "ws-x", "OneShot")
    summary_one = manager_one.ingest_papers("org-x", "ws-x", papers)

    manager_batch = WorkspaceManager(tmp_path / "batch")
    manager_batch.init_workspace("org-x", "ws-x", "Batched")
    for batch in batches:
        manager_batch.ingest_papers("org-x", "ws-x", batch)

    assert summary_one.total_papers == 8
    last = manager_batch.ingest_papers("org-x", "ws-x", [])
    assert last.total_papers == 8

    assert _graph_fingerprint(manager_one, "org-x", "ws-x") == _graph_fingerprint(
        manager_batch, "org-x", "ws-x"
    )

    # Stored edge set (incremental path) must equal the rebuilt edge set.
    store = GraphSQLiteStore(tmp_path / "batch" / "org-x" / "ws-x" / "graph.db")
    _, stored_edges = store.load_claims_and_edges()
    rebuilt = manager_batch.load_graph("org-x", "ws-x")
    assert {e.model_dump_json() for e in stored_edges} == {
        e.model_dump_json() for e in rebuilt.edges
    }


def test_ingest_does_not_hydrate_full_graph(tmp_path: Path) -> None:
    # The ingest path must not call load_graph (full full_text hydration).
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org-m", "ws-m", "Memory")
    manager.ingest_papers("org-m", "ws-m", _corpus_papers()[:4])

    def _boom(self: GraphSQLiteStore) -> ClaimGraph:
        raise AssertionError("load_graph must not run on the ingest path")

    original = GraphSQLiteStore.load_graph
    GraphSQLiteStore.load_graph = _boom  # type: ignore[method-assign]
    try:
        manager.ingest_papers("org-m", "ws-m", _corpus_papers()[4:])
    finally:
        GraphSQLiteStore.load_graph = original  # type: ignore[method-assign]
    assert manager.load_graph("org-m", "ws-m").papers


def test_batch_commit_is_single_transaction(tmp_path: Path) -> None:
    # A failure inside the batch transaction rolls back papers, claims,
    # edges AND the resume cursor together.
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org-tx", "ws-tx", "Txn")
    manager.ingest_papers(
        "org-tx", "ws-tx", [_make_paper(paper_id="seed", doi="10.5555/tx.0")]
    )

    original = GraphBatch.replace_topic_edges

    def _explode(self: GraphBatch, edges_by_topic: object) -> None:
        raise RuntimeError("simulated mid-transaction crash")

    GraphBatch.replace_topic_edges = _explode  # type: ignore[method-assign]
    try:
        with pytest.raises(RuntimeError, match="mid-transaction"):
            manager.ingest_papers(
                "org-tx",
                "ws-tx",
                [_make_paper(paper_id="new", doi="10.5555/tx.1")],
                ingest_cursors={"arxiv": "77"},
            )
    finally:
        GraphBatch.replace_topic_edges = original  # type: ignore[method-assign]

    graph = manager.load_graph("org-tx", "ws-tx")
    assert [p.paper_id for p in graph.papers] == ["seed"]
    assert manager.get_ingest_cursor("org-tx", "ws-tx", "arxiv") is None


def test_ingest_cursors_commit_and_clear_atomically(tmp_path: Path) -> None:
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org-c", "ws-c", "Cursors")
    manager.ingest_papers(
        "org-c",
        "ws-c",
        [_make_paper(paper_id="p1", doi="10.5555/c.1")],
        ingest_cursors={"arxiv": "42"},
        ingest_seen_keys={"arxiv": ["doi:10.5555/c.1"]},
    )
    assert manager.get_ingest_cursor("org-c", "ws-c", "arxiv") == "42"

    conn = sqlite3.connect(tmp_path / "org-c" / "ws-c" / "graph.db")
    try:
        row = conn.execute(
            "SELECT seen_keys_json FROM ingest_state WHERE source='arxiv'"
        ).fetchone()
        assert row is not None
        assert json.loads(row[0]) == ["doi:10.5555/c.1"]
    finally:
        conn.close()

    # Empty cursor clears the resume state (pull completed).
    manager.ingest_papers("org-c", "ws-c", [], ingest_cursors={"arxiv": ""})
    assert manager.get_ingest_cursor("org-c", "ws-c", "arxiv") is None


# ---------------------------------------------------------------------------
# ingest_source end-to-end (injected fetcher — no network)
# ---------------------------------------------------------------------------


def _arxiv_url_fetcher(pages: dict[int, bytes]) -> Callable[[str], bytes]:
    def fetcher(url: str) -> bytes:
        if "start=0" in url:
            return pages[0]
        for start, payload in pages.items():
            if f"start={start}" in url:
                return payload
        raise AssertionError(f"unexpected arxiv url: {url}")

    return fetcher


def test_ingest_source_paginates_and_clears_cursor(tmp_path: Path) -> None:
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org-s", "ws-s", "Source")
    fetcher = _arxiv_url_fetcher(
        {0: _arxiv_feed(2, total=3, start=0), 2: _arxiv_feed(1, total=3, start=2)}
    )
    result = manager.ingest_source(
        "org-s",
        "ws-s",
        source="arxiv",
        query="metformin",
        page_size=2,
        delay_seconds=0.0,
        fetcher=fetcher,
        sleeper=lambda _: None,
    )
    assert result.completed is True
    assert result.pages_fetched == 2
    assert result.papers_submitted == 3
    assert result.cursor is None
    assert manager.get_ingest_cursor("org-s", "ws-s", "arxiv") is None
    graph = manager.load_graph("org-s", "ws-s")
    assert len(graph.papers) == 3


def test_ingest_source_resumes_from_committed_cursor(tmp_path: Path) -> None:
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org-r", "ws-r", "Resume")
    seen_starts: list[int] = []

    def fetcher(url: str) -> bytes:
        start = int(url.split("start=")[1].split("&")[0])
        seen_starts.append(start)
        if start == 0:
            return _arxiv_feed(2, total=4, start=0)
        return _arxiv_feed(2, total=4, start=2)

    first = manager.ingest_source(
        "org-r",
        "ws-r",
        source="arxiv",
        query="q",
        page_size=2,
        max_pages=1,
        delay_seconds=0.0,
        fetcher=fetcher,
        sleeper=lambda _: None,
    )
    assert first.completed is False
    assert first.cursor == "2"
    assert manager.get_ingest_cursor("org-r", "ws-r", "arxiv") == "2"

    second = manager.ingest_source(
        "org-r",
        "ws-r",
        source="arxiv",
        query="q",
        page_size=2,
        delay_seconds=0.0,
        fetcher=fetcher,
        sleeper=lambda _: None,
    )
    assert second.completed is True
    assert seen_starts == [0, 2]
    assert manager.load_graph("org-r", "ws-r") and len(
        manager.load_graph("org-r", "ws-r").papers
    ) == 4


# ---------------------------------------------------------------------------
# Schema migration v1 → v2
# ---------------------------------------------------------------------------

_V1_SCHEMA_SQL = """
CREATE TABLE papers (paper_id TEXT PRIMARY KEY, payload_json TEXT NOT NULL);
CREATE TABLE claims (
    claim_id TEXT PRIMARY KEY,
    paper_id TEXT NOT NULL,
    intervention TEXT NOT NULL,
    outcome TEXT NOT NULL,
    payload_json TEXT NOT NULL
);
CREATE TABLE edges (
    edge_id TEXT PRIMARY KEY,
    source_claim_id TEXT NOT NULL,
    target_claim_id TEXT NOT NULL,
    payload_json TEXT NOT NULL
);
"""


def test_v1_database_migrates_to_v2_additively(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    paper = _make_paper(paper_id="legacy-1", doi="10.5555/legacy.1")
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(_V1_SCHEMA_SQL)
        conn.execute(
            "INSERT INTO papers (paper_id, payload_json) VALUES (?, ?)",
            (paper.paper_id, paper.model_dump_json()),
        )
        conn.execute("PRAGMA user_version=1")
        conn.commit()
    finally:
        conn.close()

    store = GraphSQLiteStore(db_path)
    conn = sqlite3.connect(db_path)
    try:
        (version,) = conn.execute("PRAGMA user_version").fetchone()
        assert version == 2
        row = conn.execute(
            "SELECT doi_key, text_key, publication_year FROM papers"
        ).fetchone()
        assert row is not None
        assert row[0] == "10.5555/legacy.1"
        assert row[1]
        assert row[2] == 2025
        tables = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        assert "ingest_state" in tables
    finally:
        conn.close()

    loaded = store.load_graph()
    assert [p.paper_id for p in loaded.papers] == ["legacy-1"]
