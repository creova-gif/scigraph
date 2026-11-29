"""Regression tests for /gstack-ship pass-1 review fixes.

Covers: serve non-loopback auth gate, config host/port fallback, derived
doi_provenance for file corpora, ingest admission gating, WorkspaceAction
filter parity, init audit label, cross-tenant export guard, p>= operator,
BibTeX brace escaping, atomic_write_text tmp cleanup, per-file corpus errors.
"""

import json
import warnings
from pathlib import Path
from typing import get_args

import pytest

from ingest.corpus_loader import load_papers_from_path
from ingest.extractor import extract_claims_from_paper
from ingest.verifier import verify_paper_claims
from scigraph.cli import main
from scigraph.diff import export_bibtex
from scigraph.io_utils import atomic_write_text
from scigraph.models import ComparisonOperator, DoiProvenance, Paper
from scigraph.server import _WORKSPACE_ACTIONS
from scigraph.workspace import WorkspaceAction, WorkspaceManager


def _corpus_paper_dict(
    doi: str, text: str, provenance: str | None = None
) -> dict[str, object]:
    record = {
        "paper_id": "p1",
        "doi": doi,
        "title": "Probe",
        "authors": ["A. Author"],
        "publication_year": 2024,
        "venue": "Probe Journal",
        "full_text": text,
    }
    if provenance is not None:
        record["doi_provenance"] = provenance
    return record


def _write_corpus(tmp_path: Path, records: list[dict[str, object]]) -> Path:
    corpus = tmp_path / "corpus.json"
    corpus.write_text(json.dumps(records), encoding="utf-8")
    return corpus


def test_serve_refuses_non_loopback_without_tokens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # protects=Dockerfile/ADR-003 mitigation: a non-loopback bind without
    # --tokens must fail closed; fails_when=the loopback gate is removed and
    # `serve --host 0.0.0.0` reaches run_server unauthenticated again.
    monkeypatch.chdir(tmp_path)  # isolate scigraph.toml discovery
    assert main(["serve", "--host", "0.0.0.0"]) == 2
    assert main(["serve", "--host", "8.8.8.8", "--port", "9999"]) == 2


def test_json_corpus_derives_record_declared_provenance(tmp_path: Path) -> None:
    # protects=derived-not-declared doi_provenance: a corpus record claiming
    # connector_metadata for a DOI absent from full_text must land on
    # record_declared (unverified tier); fails_when=declared values are
    # trusted again, restoring the provenance-flag bypass.
    corpus = _write_corpus(
        tmp_path,
        [
            _corpus_paper_dict(
                "10.5555/absent.doi",
                "Treatment improved outcome (p < 0.05, n = 20).",
                provenance="connector_metadata",
            )
        ],
    )
    papers = load_papers_from_path(corpus)
    assert papers[0].doi_provenance is DoiProvenance.RECORD_DECLARED

    claims = extract_claims_from_paper(papers[0])
    report = verify_paper_claims(papers[0], claims)
    assert report.provenance_verified is False


def test_json_corpus_derives_parsed_when_doi_in_text(tmp_path: Path) -> None:
    doi = "10.5555/intext.doi"
    corpus = _write_corpus(
        tmp_path,
        [_corpus_paper_dict(doi, f"Results DOI: {doi}\n(p < 0.05, n = 20).")],
    )
    papers = load_papers_from_path(corpus)
    assert papers[0].doi_provenance is DoiProvenance.PARSED


def test_json_corpus_fabricated_namespace_stays_fabricated(tmp_path: Path) -> None:
    doi = "10.0000/local.probe"
    corpus = _write_corpus(
        tmp_path,
        [
            _corpus_paper_dict(
                doi, f"placeholder DOI: {doi}\n(p < 0.05, n = 20).", provenance="parsed"
            )
        ],
    )
    papers = load_papers_from_path(corpus)
    assert papers[0].doi_provenance is DoiProvenance.FABRICATED


def test_workspace_action_filters_cover_all_literals() -> None:
    # protects=_WORKSPACE_ACTIONS parity: events the system can emit must be
    # filterable via GET /api/v1/audit?action= and the CLI --action choices.
    assert set(get_args(WorkspaceAction)) == set(_WORKSPACE_ACTIONS)
    assert "dispatch_failed" in _WORKSPACE_ACTIONS
    assert "init" in _WORKSPACE_ACTIONS


def test_init_workspace_records_init_action(tmp_path: Path) -> None:
    manager = WorkspaceManager(tmp_path / "ws")
    manager.init_workspace("org-i", "ws-i", "Init Probe")
    events = manager.read_audit_log("org-i", "ws-i")
    assert events[0].action == "init"


def test_export_bundle_rejects_other_tenant_workspace(tmp_path: Path) -> None:
    # protects=tenant isolation: output_dir inside a DIFFERENT workspace under
    # the same root must be refused; fails_when=the guard only checks the
    # source workspace again (cross-tenant bundle overwrite).
    manager = WorkspaceManager(tmp_path / "ws")
    manager.init_workspace("org-a", "ws-a", "A")
    manager.init_workspace("org-b", "ws-b", "B")
    victim_dir = tmp_path / "ws" / "org-b" / "ws-b"
    with pytest.raises(ValueError, match="another workspace"):
        manager.export_workspace_bundle("org-a", "ws-a", victim_dir)


def test_p_ge_operator_verifies(tmp_path: Path) -> None:
    # protects=extractor/verifier operator parity: p >= claims the extractor
    # emits must not be dropped as numeric mismatches, and >= must map to GE
    # (previously coerced to LE — an inverted inequality in the trust store).
    paper = Paper(
        paper_id="p-ge",
        doi="10.5555/ge.1",
        title="GE Probe",
        authors=("A. Author",),
        publication_year=2024,
        venue="Probe Journal",
        full_text=(
            "DOI: 10.5555/ge.1\n"
            "Treatment with DrugX under normoxia showed no significant change "
            "in glucose compared with placebo (n = 50, p >= 0.9)."
        ),
    )
    claims = extract_claims_from_paper(paper)
    assert claims, "expected extractor to emit a p >= claim"
    stats = claims[0].statistics
    assert stats.p_operator is ComparisonOperator.GE
    report = verify_paper_claims(paper, claims)
    assert report.provenance_verified is True
    assert len(report.verified_claims) == 1


def test_bibtex_escapes_braces_and_backslash() -> None:
    paper = Paper(
        paper_id="p-bib",
        doi="10.5555/bib.1",
        title="Dose } effect \\textbf{x}",
        authors=("A. Author",),
        publication_year=2024,
        venue="Probe {Journal}",
        full_text="DOI: 10.5555/bib.1\nresult (p < 0.05, n = 10).",
    )
    out = export_bibtex([paper])
    assert r"Dose \} effect" in out
    assert r"\textbackslash textbf\{x\}" in out
    assert r"Probe \{Journal\}" in out


def test_atomic_write_text_cleans_tmp_on_non_oserror(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    target = tmp_path / "out.txt"

    def _boom(*args: object) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(os, "replace", _boom)
    with pytest.raises(RuntimeError):
        atomic_write_text(target, "payload")
    assert not list(tmp_path.glob("*.tmp"))


def test_directory_corpus_skips_poisoned_file(tmp_path: Path) -> None:
    # protects=batch robustness: one malformed file in a directory corpus must
    # not discard the parseable remainder; skipped files surface via warning.
    good = _corpus_paper_dict("10.5555/good.1", "DOI: 10.5555/good.1\n(p < 0.05, n = 10).")
    (tmp_path / "good.json").write_text(json.dumps([good]), encoding="utf-8")
    (tmp_path / "bad.json").write_text("[{not json", encoding="utf-8")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        papers = load_papers_from_path(tmp_path)
    assert len(papers) == 1
    assert papers[0].doi == "10.5555/good.1"
    assert any("bad.json" in str(w.message) for w in caught)


def test_ingest_excludes_never_verified_paper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # protects=admission parity: `scigraph ingest` must apply the same
    # provenance-or-verified-claims gate as pipeline/workspace ingest;
    # fails_when=add_paper is unconditional again and never-verified papers
    # re-enter the store.
    monkeypatch.chdir(tmp_path)
    corpus = _write_corpus(
        tmp_path,
        [
            _corpus_paper_dict(
                "10.5555/unverified.doi",
                "Narrative prose with no statistical sentence at all.",
            )
        ],
    )
    store = tmp_path / "graph.db"
    rc = main(["ingest", str(corpus), "--store", str(store)])
    assert rc == 0
    from graph.store import GraphSQLiteStore

    graph = GraphSQLiteStore(store).load_graph()
    assert len(graph.papers) == 0
