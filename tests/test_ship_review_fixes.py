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
from scigraph.watch import ConsensusFlip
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
    def _forbidden_bind(*args: object, **kwargs: object) -> None:
        raise AssertionError("unauthenticated non-loopback bind reached")

    monkeypatch.chdir(tmp_path)  # isolate scigraph.toml discovery
    monkeypatch.setattr("scigraph.cli.run_server", _forbidden_bind)
    monkeypatch.setattr("scigraph.cli_handlers.run_server", _forbidden_bind)
    monkeypatch.setattr("scigraph.cli_handlers.create_http_server", _forbidden_bind)
    monkeypatch.setattr("scigraph.cli.create_http_server", _forbidden_bind)
    assert main(["serve", "--host", "0.0.0.0"]) == 2
    assert main(["serve", "--host", "8.8.8.8", "--port", "9999"]) == 2


def test_create_http_server_enforces_loopback_invariant() -> None:
    # protects=programmatic bind paths: run_server/create_http_server (not
    # just the CLI) refuse a non-loopback bind with no AuthGate — a library
    # consumer cannot bypass the _cmd_serve gate.
    from scigraph.server import SciGraphApp, create_http_server, run_server

    app = SciGraphApp()
    with pytest.raises(ValueError, match="non-loopback"):
        create_http_server("0.0.0.0", 0, app)
    with pytest.raises(ValueError, match="non-loopback"):
        run_server(host="0.0.0.0")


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
    expected = {
        "init",
        "ingest",
        "verify",
        "query",
        "export",
        "remove",
        "contradiction_scan",
        "watch_fire",
        "watch_suppress",
        "dispatch_failed",
        "adjudicate",
        "needs_review",
    }
    assert expected <= set(_WORKSPACE_ACTIONS)
    assert set(_WORKSPACE_ACTIONS) <= set(get_args(WorkspaceAction))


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
    with pytest.raises(ValueError, match="outside the workspace root"):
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


# ---------- pass-2 review regression tests ----------


def test_store_load_rederives_doi_provenance() -> None:
    # protects=store boundary: a crafted graph.json cannot self-assert
    # connector_metadata trust — declared tiers re-derive from evidence.
    # fails_when=ClaimGraph.from_dict trusts declared doi_provenance again.
    from graph.claim_graph import ClaimGraph

    raw = {
        "papers": [
            _corpus_paper_dict(
                "10.5555/forged.doi",
                "No DOI string in this text.",
                provenance="connector_metadata",
            )
        ],
        "claims": [],
        "edges": [],
    }
    graph = ClaimGraph.from_dict(raw)
    assert graph.papers[0].doi_provenance is DoiProvenance.RECORD_DECLARED


def test_trust_connector_provenance_flag(tmp_path: Path) -> None:
    # protects=fetch->ingest roundtrip: an operator-produced corpus may carry
    # connector-tier provenance when the operator explicitly asserts trust.
    corpus = _write_corpus(
        tmp_path,
        [
            _corpus_paper_dict(
                "10.5555/connector.doi",
                "Abstract without its own DOI string.",
                provenance="connector_metadata",
            )
        ],
    )
    untrusted = load_papers_from_path(corpus)
    assert untrusted[0].doi_provenance is DoiProvenance.RECORD_DECLARED
    trusted = load_papers_from_path(corpus, trust_connector_provenance=True)
    assert trusted[0].doi_provenance is DoiProvenance.CONNECTOR_METADATA


def test_doi_verbatim_requires_token_boundary() -> None:
    # protects=attestation primitive: a declared DOI must appear as a complete
    # token — prefix/suffix collisions do not attest.
    from scigraph.models import doi_is_verbatim

    assert doi_is_verbatim("10.1234/abc", "See 10.1234/abc. Results...")
    assert not doi_is_verbatim("10.1234/a", "See 10.1234/abc.")
    assert not doi_is_verbatim("10.1234/bc", "See 10.1234/abc.")


def test_empty_canonical_topic_key_claims_skipped() -> None:
    # protects=post-commit crash: a claim whose intervention/outcome
    # canonicalizes to "" (emoji-only) must be skipped by edges, consensus,
    # and watch touched-set instead of crashing min_length=1 models.
    from graph.claim_graph import ClaimGraph
    from graph.scoring import compute_topic_consensus
    from scigraph.models import (
        ClaimTuple,
        EffectDirection,
        EvidenceSpan,
        ScientificClaim,
        SectionKind,
        StatisticalEvidence,
    )
    from scigraph.watch import touched_topics_for_paper

    paper = Paper(
        paper_id="p-emoji",
        doi="10.5555/emoji.001",
        doi_provenance=DoiProvenance.RECORD_DECLARED,
        title="Emoji probe",
        authors=("A",),
        publication_year=2024,
        venue="J",
        full_text="x",
        sections=(),
    )
    claim = ScientificClaim(
        claim_id="c-emoji",
        paper_id="p-emoji",
        doi=paper.doi,
        claim_tuple=ClaimTuple(
            intervention="💊",
            condition="cond",
            outcome="📉",
            direction=EffectDirection.DECREASES,
        ),
        statistics=StatisticalEvidence(
            p_operator=ComparisonOperator.LT,
            p_value=0.05,
            p_value_raw="p < 0.05",
            sample_size=10,
            sample_size_raw="n = 10",
        ),
        evidence_span=EvidenceSpan(
            section=SectionKind.ABSTRACT,
            start_char=0,
            end_char=1,
            verbatim_text="x",
        ),
    )
    graph = ClaimGraph()
    graph.add_paper(paper)
    graph._claims[claim.claim_id] = claim
    edges = graph.build_edges()
    consensus = compute_topic_consensus(graph)
    touched = touched_topics_for_paper(graph, "p-emoji")
    assert edges == ()
    assert consensus == ()
    assert touched == set()


def test_export_bundle_rejects_sibling_org_dir(tmp_path: Path) -> None:
    # protects=tenant isolation at org granularity: an export may not write
    # bundle files into another org's directory or anywhere under the root.
    manager = WorkspaceManager(tmp_path / "ws")
    manager.init_workspace("org-a", "ws-a", "A")
    manager.init_workspace("org-b", "ws-b", "B")
    with pytest.raises(ValueError, match="outside the workspace root"):
        manager.export_workspace_bundle("org-a", "ws-a", tmp_path / "ws" / "org-b")
    with pytest.raises(ValueError, match="outside the workspace root"):
        manager.export_workspace_bundle("org-a", "ws-a", tmp_path / "ws" / "ORG-B" / "ws-x")


def test_dispatch_generic_exception_records_dispatch_failed(tmp_path: Path) -> None:
    # protects=the "never raises across the commit boundary" contract: a
    # dispatcher raising TypeError/RuntimeError must be caught and audited,
    # not propagate post-commit.
    manager = WorkspaceManager(tmp_path / "ws")
    manager.init_workspace("org-a", "ws-a", "A")
    def _bad_dispatcher(flips: object) -> None:
        raise TypeError("boom")

    # Force a flip by ingesting claims that change a touched topic — but the
    # simplest deterministic path is calling the dispatch seam directly.
    manager._dispatch_consensus_flips(
        "org-a",
        "ws-a",
        (
            _make_flip(),
        ),
        _bad_dispatcher,
        paper_count=1,
        claim_count=1,
    )
    events = manager.read_audit_log("org-a", "ws-a", action="dispatch_failed")
    assert len(events) == 1
    assert events[0].status == "error"


def _make_flip() -> ConsensusFlip:
    return ConsensusFlip(
        intervention_key="a",
        outcome_key="b",
        before_direction=None,
        after_direction=None,
        before_contested=False,
        after_contested=True,
        before_score=0.0,
        after_score=0.5,
    )


def _make_paper() -> Paper:
    return Paper(
        paper_id="p-x",
        doi="10.5555/x.001",
        title="T",
        authors=("A",),
        publication_year=2024,
        venue="J",
        full_text="x",
        sections=(),
    )


def test_bibtex_key_and_ris_fields_sanitized() -> None:
    # protects=export injection: hostile paper_id/title cannot inject BibTeX
    # fields or forged RIS records.
    from scigraph.diff import export_ris

    paper = Paper(
        paper_id="x,\n  note={injected}",
        doi="10.5555/inj.001",
        title="Safe title",
        authors=("A",),
        publication_year=2024,
        venue="Evil\nTY  - JOUR\nID  - forged",
        full_text="x",
        sections=(),
    )
    bib = export_bibtex([paper])
    assert "note={injected}" not in bib
    assert bib.startswith("@article{x_note_injected_,")
    assert "\nTY  - " not in bib
    ris = export_ris([paper])
    assert ris.startswith("TY  - JOUR")
    assert "\nTY  - " not in ris
    assert "\nID  - forged" not in ris


def test_serve_rejects_out_of_range_port(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["serve", "--host", "127.0.0.1", "--port", "-1"]) == 2
    assert main(["serve", "--host", "127.0.0.1", "--port", "65536"]) == 2


def test_ge_operator_extracts() -> None:
    # protects=operator parity: p >= claims the extractor emits verify as GE
    # (not silently dropped, not inverted to LE). Unicode ≥ is normalized to
    # >= only on the PDF path (normalize_pdf_text); corpus full_text is used
    # verbatim, so this exercises the ASCII form end-to-end.
    paper = Paper(
        paper_id="p-ge-u",
        doi="10.5555/ge.001",
        title="T",
        authors=("A",),
        publication_year=2024,
        venue="J",
        full_text=(
            "Treatment with Metformin under normoxia decreased blood glucose "
            "compared with placebo (n = 100, p >= 0.05)."
        ),
        sections=(),
    )
    claims = extract_claims_from_paper(paper)
    assert len(claims) >= 1
    assert claims[0].statistics.p_operator is ComparisonOperator.GE


def test_workspace_slug_rejects_uppercase(tmp_path: Path) -> None:
    # protects=case-insensitive-FS tenant collision: "Acme" and "acme" would
    # resolve to one directory on APFS/Windows.
    manager = WorkspaceManager(tmp_path / "ws")
    with pytest.raises(ValueError):
        manager.init_workspace("Acme", "ws-a", "A")
