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

from graph.claim_graph import ClaimGraph
from ingest.corpus_loader import load_papers_from_path
from ingest.extractor import extract_claims_from_paper
from ingest.verifier import verify_claim_verbatim, verify_paper_claims
from scigraph.cli import main
from scigraph.diff import export_bibtex
from scigraph.io_utils import atomic_write_text
from scigraph.models import (
    ClaimTuple,
    ComparisonOperator,
    ContradictionKind,
    DoiProvenance,
    EdgeRelation,
    EffectDirection,
    EvidenceEdge,
    EvidenceSpan,
    Paper,
    ScientificClaim,
    SectionKind,
    StatisticalEvidence,
    VerificationFailureReason,
    doi_is_verbatim,
)
from scigraph.server import _WORKSPACE_ACTIONS
from scigraph.watch import ConsensusFlip
from scigraph.workspace import WorkspaceAction, WorkspaceManager
from solver.symbolic import (
    check_claim_set_satisfiability,
    detect_contradictions,
)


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
    assert doi_is_verbatim("10.1234/abc", "See 10.1234/abc. Results...")
    assert not doi_is_verbatim("10.1234/a", "See 10.1234/abc.")
    assert not doi_is_verbatim("10.1234/bc", "See 10.1234/abc.")


def test_doi_verbatim_ignores_format_chars() -> None:
    # protects=attestation primitive: invisible Cf chars count as rendered —
    # a word joiner cannot fabricate the left token boundary, and a ZWSP
    # inside an otherwise-verbatim DOI does not break attestation.
    wj = "⁠"  # WORD JOINER (Cf)
    zwsp = "​"  # ZERO WIDTH SPACE (Cf)
    assert not doi_is_verbatim("10.1234/x", f"pmid=99{wj}10.1234/x")
    assert not doi_is_verbatim("10.1234/x", f"v1.2{wj}10.1234/x")
    assert doi_is_verbatim("10.1234/x", f"doi: 10.1234/{zwsp}x")
    assert doi_is_verbatim("10.1234/x", f"doi:{wj} 10.1234/x")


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


# --- Step-11 adversarial delta (F1-F4) regression tests ---


# EXP-A: the strengthened gate requires claim_tuple fields (intervention /
# condition / outcome / comparator / direction cue) to appear verbatim in the
# evidence span. ``_claim_for_text`` spans the whole ``full_text``, so every
# probe text gets this appended canonical sentence — it carries both direction
# cues plus unique stat raws ("n = 4242" / "p = 0.0007") that no test claims,
# so stat-attestation probes are unaffected. Appended (not prepended) to keep
# every existing character offset stable.
_CANONICAL_EVIDENCE = (
    " Treatment with drug under cond increased outcome compared with control, "
    "then drug under cond decreased outcome compared with control "
    "(n = 4242, p = 0.0007)."
)


def _text_paper(paper_id: str, text: str) -> Paper:
    return Paper(
        paper_id=paper_id,
        doi="10.5555/x.001",
        title="T",
        authors=("A",),
        publication_year=2024,
        venue="J",
        full_text=text + _CANONICAL_EVIDENCE,
        sections=(),
    )


def _claim_for_text(
    paper: Paper, claim_id: str, *, condition: str = "cond",
    direction: EffectDirection = EffectDirection.DECREASES, p_raw: str = "p < 0.05",
    p_value: float = 0.05, n_raw: str = "n = 10", n: int = 10,
) -> ScientificClaim:
    return ScientificClaim(
        claim_id=claim_id,
        paper_id=paper.paper_id,
        doi=paper.doi,
        claim_tuple=ClaimTuple(
            intervention="drug",
            condition=condition,
            outcome="outcome",
            direction=direction,
        ),
        statistics=StatisticalEvidence(
            p_operator=ComparisonOperator.LT,
            p_value=p_value,
            p_value_raw=p_raw,
            sample_size=n,
            sample_size_raw=n_raw,
        ),
        evidence_span=EvidenceSpan(
            section=SectionKind.RESULTS,
            start_char=0,
            end_char=len(paper.full_text),
            verbatim_text=paper.full_text,
        ),
    )


def test_stat_raws_reject_prefix_substring_attestation() -> None:
    # protects=attestation integrity: a claimed raw that is a prefix of the
    # real token must not verify ("p < 0.05" inside "p < 0.051").
    paper = _text_paper("p1", "DOI: 10.5555/x.001 Results: n = 100, p < 0.051 overall.")
    bad_p = _claim_for_text(
        paper, "c-p", p_raw="p < 0.05", p_value=0.05, n_raw="n = 100", n=100
    )
    res = verify_claim_verbatim(paper, bad_p)
    assert not res.verified
    assert VerificationFailureReason.P_VALUE_NOT_VERBATIM in res.failures

    bad_n = _claim_for_text(
        paper, "c-n", p_raw="p < 0.051", p_value=0.051, n_raw="n = 1", n=1
    )
    res = verify_claim_verbatim(paper, bad_n)
    assert not res.verified
    assert VerificationFailureReason.SAMPLE_SIZE_NOT_VERBATIM in res.failures

    good = _claim_for_text(
        paper, "c-ok", p_raw="p < 0.051", p_value=0.051, n_raw="n = 100", n=100
    )
    assert verify_claim_verbatim(paper, good).verified


def test_stat_raws_must_share_one_sentence_in_span() -> None:
    # protects=attestation integrity (TODO-11 v): every raw attested
    # verbatim somewhere in the span let a multi-sentence quote recombine
    # statistics stated in different sentences.
    paper = _text_paper(
        "p1",
        "DOI: 10.5555/x.001 Results: enrollment covered n = 400 patients. "
        "Later, drug under cond decreased outcome vs control (p < 0.05).",
    )
    split = _claim_for_text(
        paper, "c-split", p_raw="p < 0.05", p_value=0.05,
        n_raw="n = 400", n=400,
    )
    res = verify_claim_verbatim(paper, split)
    assert not res.verified
    assert VerificationFailureReason.STAT_EVIDENCE_NOT_COLOCATED in res.failures

    together = _text_paper(
        "p2",
        "DOI: 10.5555/x.001 Results: enrollment covered n = 400 patients. "
        "Drug under cond decreased outcome vs control (n = 400, p < 0.05).",
    )
    ok = _claim_for_text(
        together, "c-ok", p_raw="p < 0.05", p_value=0.05,
        n_raw="n = 400", n=400,
    )
    assert verify_claim_verbatim(together, ok).verified


def test_stat_co_location_respects_abbreviation_boundaries() -> None:
    # protects=verifier recall: ``et al.`` is not a sentence end, so stats
    # straddling it still co-locate; a false split would reject an honest
    # claim.
    paper = _text_paper(
        "p1",
        "DOI: 10.5555/x.001 Results: n = 400 patients, as Smith et al. "
        "reported, showed drug under cond decreased outcome vs control "
        "with p < 0.05.",
    )
    claim = _claim_for_text(
        paper, "c-al", p_raw="p < 0.05", p_value=0.05,
        n_raw="n = 400", n=400,
    )
    assert verify_claim_verbatim(paper, claim).verified


def test_effect_size_raw_also_requires_co_location() -> None:
    paper = _text_paper(
        "p1",
        "DOI: 10.5555/x.001 Results: the hazard ratio was 1.8-fold. "
        "Separately, drug under cond decreased outcome vs control "
        "(n = 400, p < 0.05).",
    )
    claim = _claim_for_text(
        paper, "c-eff", p_raw="p < 0.05", p_value=0.05,
        n_raw="n = 400", n=400,
    )
    claim = claim.model_copy(
        update={
            "statistics": claim.statistics.model_copy(
                update={"effect_size_raw": "1.8-fold"}
            )
        }
    )
    res = verify_claim_verbatim(paper, claim)
    assert not res.verified
    assert VerificationFailureReason.STAT_EVIDENCE_NOT_COLOCATED in res.failures


def test_from_dict_reverifies_claims_against_joined_paper() -> None:
    # protects=store boundary: a serialized graph may not self-assert claims
    # whose statistics never appear in the parent paper's text.
    paper = _text_paper("p1", "DOI: 10.5555/x.001 Results: n = 100, p < 0.051 overall.")
    claim = _claim_for_text(
        paper, "c-forged", p_raw="p < 0.05", p_value=0.05, n_raw="n = 100", n=100
    )
    payload = {
        "papers": [paper.model_dump(mode="json")],
        "claims": [claim.model_dump(mode="json")],
        "edges": [],
    }
    with pytest.raises(ValueError, match="failed verbatim re-verification"):
        ClaimGraph.from_dict(payload)

    honest = ClaimGraph()
    honest.add_paper(paper)
    honest.add_verified_claim(
        paper,
        _claim_for_text(paper, "c-ok", p_raw="p < 0.051", p_value=0.051, n_raw="n = 100", n=100),
    )
    assert len(ClaimGraph.from_dict(honest.to_dict()).claims) == 1


def test_doi_attestation_requires_left_token_boundary() -> None:
    # protects=attestation integrity: a DOI embedded in a longer token is not
    # a verbatim occurrence ("pmid=9910.1234/x" must not attest "10.1234/x").
    assert not doi_is_verbatim("10.1234/x", "pmid=9910.1234/x")
    assert not doi_is_verbatim("10.1234/x", "v1.10.1234/x")
    assert doi_is_verbatim("10.1234/x", "see DOI: 10.1234/x.")


def test_empty_canonical_conditions_compare_raw_not_identical() -> None:
    # protects=consensus integrity: two different raw conditions that both
    # canonicalize to "" must not merge into one "identical condition" key.
    paper = _text_paper("p1", "DOI: 10.5555/x.001 Results: n = 100, p < 0.051 overall.")
    claim_a = _claim_for_text(
        paper, "c-a", condition="🧪",
        p_raw="p < 0.051", p_value=0.051, n_raw="n = 100", n=100,
    )
    claim_b = _claim_for_text(
        paper, "c-b", condition="🧫", direction=EffectDirection.INCREASES,
        p_raw="p < 0.051", p_value=0.051, n_raw="n = 100", n=100,
    )

    satisfiable, unsat_core = check_claim_set_satisfiability((claim_a, claim_b))
    assert satisfiable and unsat_core == ()

    graph = ClaimGraph()
    graph.add_paper(paper)
    graph._claims[claim_a.claim_id] = claim_a
    graph._claims[claim_b.claim_id] = claim_b
    kinds = {c.kind for c in detect_contradictions(graph)}
    assert kinds == {ContradictionKind.CONDITION_DEPENDENT_DIVERGENCE}


def test_from_dict_recomputes_edges_not_payload() -> None:
    # protects=store boundary: a serialized graph may not self-assert edge
    # relations — edges are recomputed from verified claims on load.
    paper = _text_paper("p1", "DOI: 10.5555/x.001 Results: n = 100, p < 0.051.")
    claim_a = _claim_for_text(
        paper, "c-a", p_raw="p < 0.051", p_value=0.051, n_raw="n = 100", n=100
    )
    claim_b = _claim_for_text(
        paper, "c-b", direction=EffectDirection.INCREASES,
        p_raw="p < 0.051", p_value=0.051, n_raw="n = 100", n=100,
    )
    forged = EvidenceEdge(
        edge_id="edge-9999",
        source_claim_id="c-a",
        target_claim_id="c-b",
        relation=EdgeRelation.REPLICATES,
        shared_intervention="drug",
        shared_outcome="outcome",
        rationale="forged replication between opposing directions",
    )
    payload = {
        "papers": [paper.model_dump(mode="json")],
        "claims": [
            claim_a.model_dump(mode="json"),
            claim_b.model_dump(mode="json"),
        ],
        "edges": [forged.model_dump(mode="json")],
    }
    loaded = ClaimGraph.from_dict(payload)
    assert "edge-9999" not in {e.edge_id for e in loaded.edges}


def test_effect_size_raw_requires_verbatim_attestation() -> None:
    # protects=attestation integrity: effect_size_raw must appear in the span
    # (it feeds evidence_strength and powered-n computations).
    paper = _text_paper("p1", "DOI: 10.5555/x.001 Results: n = 100, p < 0.051.")
    claim = _claim_for_text(
        paper, "c-es", p_raw="p < 0.051", p_value=0.051, n_raw="n = 100", n=100
    )
    forged = claim.model_copy(update={"statistics": claim.statistics.model_copy(
        update={"effect_size_raw": "d = 9.9"}
    )})
    res = verify_claim_verbatim(paper, forged)
    assert not res.verified
    assert VerificationFailureReason.EFFECT_SIZE_NOT_VERBATIM in res.failures


def test_stat_raws_reject_digit_grouping_continuations() -> None:
    # protects=attestation integrity: "n = 1" must not verify inside
    # "n = 1,000" / "n = 10 000" / "n = 10-15" digit-grouped continuations.
    cases = (
        ("n = 1,000 enrolled, p < 0.051.", "n = 1", 1),
        ("n = 10 000 enrolled, p < 0.051.", "n = 10", 10),
        ("n = 10-15 enrolled, p < 0.051.", "n = 10", 10),
        ("n = 1'000 enrolled, p < 0.051.", "n = 1", 1),
        ("n = 10/15 enrolled, p < 0.051.", "n = 10", 10),
        ("n = 10±5 enrolled, p < 0.051.", "n = 10", 10),
        ("n = 10% of cohort, p < 0.051.", "n = 10", 10),
    )
    for text, n_raw, n in cases:
        paper = _text_paper("p1", f"DOI: 10.5555/x.001 Results: {text}")
        claim = _claim_for_text(
            paper, "c-g", p_raw="p < 0.051", p_value=0.051, n_raw=n_raw, n=n
        )
        assert not verify_claim_verbatim(paper, claim).verified


# --- Step-11 adversarial pass-3 (span boundary, canonical edges) ---


def test_carved_span_cannot_fabricate_token_boundary() -> None:
    # protects=attestation integrity: boundaries are judged in the full text,
    # so a span cut mid-token cannot attest a prefix raw ("p < 0.05" carved
    # out of "p < 0.051", "n = 1" carved out of "n = 1,000").
    text = "DOI: 10.5555/x.001 Results: n = 100, p < 0.051 overall."
    paper = _text_paper("p1", text)
    claim = _claim_for_text(
        paper, "c-carve", p_raw="p < 0.05", p_value=0.05, n_raw="n = 100", n=100
    )
    start = text.index("p < 0.051")
    carved = claim.model_copy(
        update={
            "evidence_span": EvidenceSpan(
                section=SectionKind.RESULTS,
                start_char=start,
                end_char=start + len("p < 0.05"),
                verbatim_text="p < 0.05",
            )
        }
    )
    res = verify_claim_verbatim(paper, carved)
    assert not res.verified
    assert VerificationFailureReason.P_VALUE_NOT_VERBATIM in res.failures

    text = "DOI: 10.5555/x.001 Results: n = 1,000 enrolled, p < 0.051."
    paper = _text_paper("p1", text)
    claim = _claim_for_text(
        paper, "c-carve-n", p_raw="p < 0.051", p_value=0.051, n_raw="n = 1", n=1
    )
    start = text.index("n = 1")
    carved = claim.model_copy(
        update={
            "evidence_span": EvidenceSpan(
                section=SectionKind.RESULTS,
                start_char=start,
                end_char=start + len("n = 1"),
                verbatim_text="n = 1",
            )
        }
    )
    res = verify_claim_verbatim(paper, carved)
    assert not res.verified
    assert VerificationFailureReason.SAMPLE_SIZE_NOT_VERBATIM in res.failures


def test_raw_boundary_allows_trailing_prose_punctuation() -> None:
    # protects=attestation recall: "p = 0.01" inside "p = 0.01, 95% CI ..." is
    # a complete token and must attest; only digit continuations are blocked.
    text = (
        "DOI: 10.5555/x.001 Results: p = 0.01, 95% CI [0.2, 0.8]; "
        "n = 40, 20 males."
    )
    paper = _text_paper("p1", text)
    claim = _claim_for_text(
        paper, "c-ci", p_raw="p = 0.01", p_value=0.01, n_raw="n = 40", n=40
    )
    claim = claim.model_copy(
        update={
            "statistics": claim.statistics.model_copy(
                update={"p_operator": ComparisonOperator.EQ}
            )
        }
    )
    assert verify_claim_verbatim(paper, claim).verified


def test_effect_size_raw_requires_metric_shape() -> None:
    # protects=evidence_strength integrity: effect_size_raw must carry a real
    # effect-size token, not any substring of the span ("0.05" lifted from the
    # p-value earns the +0.15 weight only if it is an attested metric).
    text = "DOI: 10.5555/x.001 Results: n = 100, p < 0.05 overall."
    paper = _text_paper("p1", text)
    claim = _claim_for_text(paper, "c-es-shape")
    forged = claim.model_copy(
        update={
            "statistics": claim.statistics.model_copy(
                update={"effect_size_raw": "0.05"}
            )
        }
    )
    res = verify_claim_verbatim(paper, forged)
    assert not res.verified
    assert VerificationFailureReason.EFFECT_SIZE_NOT_VERBATIM in res.failures

    paper = _text_paper(
        "p1", "DOI: 10.5555/x.001 Results: n = 100, p < 0.05, d = 0.50."
    )
    claim = _claim_for_text(paper, "c-es-ok", n_raw="n = 100", n=100)
    legit = claim.model_copy(
        update={
            "statistics": claim.statistics.model_copy(
                update={"effect_size_raw": "d = 0.50"}
            )
        }
    )
    assert verify_claim_verbatim(paper, legit).verified


def test_from_dict_rejects_duplicate_ids() -> None:
    # protects=store boundary: a payload listing one id twice must not load a
    # silently deduplicated graph.
    paper = _text_paper("p1", "DOI: 10.5555/x.001 Results: n = 100, p < 0.051.")
    claim = _claim_for_text(
        paper, "c-dup", p_raw="p < 0.051", p_value=0.051, n_raw="n = 100", n=100
    )
    with pytest.raises(ValueError, match="Duplicate claim_id"):
        ClaimGraph.from_dict(
            {
                "papers": [paper.model_dump(mode="json")],
                "claims": [
                    claim.model_dump(mode="json"),
                    claim.model_dump(mode="json"),
                ],
                "edges": [],
            }
        )
    with pytest.raises(ValueError, match="Duplicate paper_id"):
        ClaimGraph.from_dict(
            {
                "papers": [
                    paper.model_dump(mode="json"),
                    paper.model_dump(mode="json"),
                ],
                "claims": [],
                "edges": [],
            }
        )


def test_from_dict_edge_ids_canonical_under_claim_reordering() -> None:
    # protects=edge-id stability: edge-NNNN ids bind claim pairs in sorted
    # claim_id order, so a payload that permutes the claims list cannot
    # cross-wire edge ids between different claim pairs.
    paper = _text_paper("p1", "DOI: 10.5555/x.001 Results: n = 100, p < 0.051.")
    directions = (
        EffectDirection.DECREASES,
        EffectDirection.DECREASES,
        EffectDirection.INCREASES,
    )
    claims = [
        _claim_for_text(
            paper,
            f"c-{i}",
            direction=direction,
            p_raw="p < 0.051",
            p_value=0.051,
            n_raw="n = 100",
            n=100,
        )
        for i, direction in enumerate(directions, start=1)
    ]
    forward = {
        "papers": [paper.model_dump(mode="json")],
        "claims": [c.model_dump(mode="json") for c in claims],
        "edges": [],
    }
    permuted = {
        "papers": [paper.model_dump(mode="json")],
        "claims": [c.model_dump(mode="json") for c in reversed(claims)],
        "edges": [],
    }
    edges_forward = ClaimGraph.from_dict(forward).edges
    edges_permuted = ClaimGraph.from_dict(permuted).edges
    assert len(edges_forward) == 3
    assert [e.model_dump(mode="json") for e in edges_forward] == [
        e.model_dump(mode="json") for e in edges_permuted
    ]


# --- Step-11 adversarial pass-4 (spaced continuations, replay guards) ---


def test_stat_raws_reject_whitespace_bridged_continuations() -> None:
    # protects=attestation integrity: a boundary may not be fabricated by a
    # whitespace bridge ("n = 10" inside "n = 10, 000" / "n = 10 %")
    # ( French-style "10 %" / NBSP) / "n = 100 ± 5" / "n = 10 - 15").
    n_cases = (
        "n = 10, 000 enrolled, p < 0.051.",
        "n = 10 % of screened, p < 0.051.",
        "n = 10\u00a0% of screened, p < 0.051.",
        "n = 10\u2007% of screened, p < 0.051.",
        "n = 10 / 15 responded, p < 0.051.",
        "n = 10 - 15 per arm, p < 0.051.",
        "n = 10 , 500 enrolled, p < 0.051.",
        "n = 10 ‰ attrition, p < 0.051.",
        "n = 10\u00a0000 enrolled, p < 0.051.",
    )
    for text in n_cases:
        paper = _text_paper("p1", f"DOI: 10.5555/x.001 Results: {text}")
        claim = _claim_for_text(
            paper, "c-ws", p_raw="p < 0.051", p_value=0.051, n_raw="n = 10", n=10
        )
        assert not verify_claim_verbatim(paper, claim).verified, text

    paper = _text_paper(
        "p1", "DOI: 10.5555/x.001 Results: n = 100 ± 5 enrolled, p < 0.051."
    )
    claim = _claim_for_text(
        paper, "c-pm", p_raw="p < 0.051", p_value=0.051, n_raw="n = 100", n=100
    )
    assert not verify_claim_verbatim(paper, claim).verified

    paper = _text_paper(
        "p1", "DOI: 10.5555/x.001 Results: n = 40, p = 0.05 - 0.09 window."
    )
    claim = _claim_for_text(
        paper, "c-range", p_raw="p = 0.05", p_value=0.05, n_raw="n = 40", n=40
    )
    claim = claim.model_copy(
        update={
            "statistics": claim.statistics.model_copy(
                update={"p_operator": ComparisonOperator.EQ}
            )
        }
    )
    assert not verify_claim_verbatim(paper, claim).verified


def test_effect_size_raw_requires_metric_separator() -> None:
    # protects=evidence_strength integrity: bare "<word> <digit>" or a
    # number-unit substring must not attest as an effect size — the +0.15
    # weight needs a real metric token (label = number, label <signed
    # number>, or number-fold/x).
    rejects = ("week 12", "arm 2", "table 1", "section 5", "95%", "patients 100")
    for effect_raw in rejects:
        paper = _text_paper(
            "p1",
            f"DOI: 10.5555/x.001 Results: n = 100, p < 0.05, {effect_raw} noted.",
        )
        claim = _claim_for_text(paper, "c-es", n_raw="n = 100", n=100)
        forged = claim.model_copy(
            update={
                "statistics": claim.statistics.model_copy(
                    update={"effect_size_raw": effect_raw}
                )
            }
        )
        res = verify_claim_verbatim(paper, forged)
        assert not res.verified, effect_raw
        assert VerificationFailureReason.EFFECT_SIZE_NOT_VERBATIM in res.failures

    accepts = (
        "d = 0.50",
        "or = 1.5",
        "delta = -12%",
        "beta -0.3",
        "smd: 0.4",
        "mean diff -1.4 mmol/L",
        "fade = 0.028%/cycle",
        "1.8-fold",
        "1.8x",
    )
    for effect_raw in accepts:
        paper = _text_paper(
            "p1",
            f"DOI: 10.5555/x.001 Results: n = 100, p < 0.05; {effect_raw} reported.",
        )
        claim = _claim_for_text(paper, "c-es-ok", n_raw="n = 100", n=100)
        legit = claim.model_copy(
            update={
                "statistics": claim.statistics.model_copy(
                    update={"effect_size_raw": effect_raw}
                )
            }
        )
        assert verify_claim_verbatim(paper, legit).verified, effect_raw


def test_from_dict_rejects_replayed_papers() -> None:
    # protects=store boundary: replaying one source as N papers (shared DOI
    # or identical text) mints fake cross-paper REPLICATES edges, the
    # highest-trust edge relation.
    paper = _text_paper("p1", "DOI: 10.5555/x.001 Results: n = 100, p < 0.051.")
    twin = paper.model_copy(update={"paper_id": "p2"})
    with pytest.raises(ValueError, match="shared by papers"):
        ClaimGraph.from_dict(
            {
                "papers": [
                    paper.model_dump(mode="json"),
                    twin.model_dump(mode="json"),
                ],
                "claims": [],
                "edges": [],
            }
        )

    rekeyed = paper.model_copy(
        update={"paper_id": "p2", "doi": "10.5555/x.002", "full_text": "  " + paper.full_text + " "}
    )
    with pytest.raises(ValueError, match="identical full text"):
        ClaimGraph.from_dict(
            {
                "papers": [
                    paper.model_dump(mode="json"),
                    rekeyed.model_dump(mode="json"),
                ],
                "claims": [],
                "edges": [],
            }
        )

    # Repeated same-content claims on one paper are legitimate (the
    # extractor's ordinal ids cover repeated statements) — they only mint
    # same-paper SUPPORTS edges, so they must still load.
    claim_a = _claim_for_text(
        paper, "c-a", p_raw="p < 0.051", p_value=0.051, n_raw="n = 100", n=100
    )
    claim_b = claim_a.model_copy(update={"claim_id": "c-b"})
    loaded = ClaimGraph.from_dict(
        {
            "papers": [paper.model_dump(mode="json")],
            "claims": [
                claim_a.model_dump(mode="json"),
                claim_b.model_dump(mode="json"),
            ],
            "edges": [],
        }
    )
    assert len(loaded.claims) == 2


def test_add_verified_claim_rejects_cross_paper_id_collision() -> None:
    # protects=claim admission: reusing a claim_id owned by a different
    # claim must raise instead of silently overwriting (parity with
    # from_dict's duplicate-id rejection). Idempotent re-adds still pass.
    paper = _text_paper("p1", "DOI: 10.5555/x.001 Results: n = 100, p < 0.051.")
    graph = ClaimGraph()
    graph.add_paper(paper)
    claim = _claim_for_text(
        paper, "c-1", p_raw="p < 0.051", p_value=0.051, n_raw="n = 100", n=100
    )
    graph.add_verified_claim(paper, claim)
    graph.add_verified_claim(paper, claim)

    other = claim.model_copy(
        update={
            "claim_tuple": claim.claim_tuple.model_copy(
                update={"direction": EffectDirection.INCREASES}
            )
        }
    )
    with pytest.raises(ValueError, match="already held by a different claim"):
        graph.add_verified_claim(paper, other)
    # Same-paper claim_id reuse is replacement semantics, not a collision:
    # content-hash ids omit stats/span, so stat-corrected re-ingests reuse
    # the id legitimately.
    graph.replace_paper_claims(paper, [other])
    assert graph.claims == (other,)


# --- Step-11 adversarial pass-5 (write-path replay guards, connector
# --- boundary escapes) ---


def test_stat_raws_reject_non_enumerated_connector_continuations() -> None:
    # protects=attestation integrity: whitespace-bridged continuations are
    # blocked for ANY non-word connector, not just ASCII — U+2212, colon
    # ratios, spaced decimals, word markers all misrepresent the token.
    n_cases = (
        "n = 10 − 15 per arm, p < 0.051.",   # U+2212 minus
        "n = 10 : 15 per arm, p < 0.051.",
        "n = 10 . 5 per arm, p < 0.051.",
        "n = 10 ÷ 2 per arm, p < 0.051.",
        "n = 10 ， 000 enrolled, p < 0.051.",  # fullwidth comma
        "n = 10 to 15 per arm, p < 0.051.",
        "n = 10 vs 15 per arm, p < 0.051.",
        "n = 10 and 15 per arm, p < 0.051.",
        "n = 10 ∕ 15 responded, p < 0.051.",   # fraction slash
        "n = 10 -- 15 per arm, p < 0.051.",    # LaTeX en-dash idiom
        "n = 10 -> 15 per arm, p < 0.051.",
        "n = 10 - - 15 per arm, p < 0.051.",
        "n = 10 .. 5 enrolled, p < 0.051.",
        "n = 10 == 15 per arm, p < 0.051.",
        "n = 10 TO 15 per arm, p < 0.051.",
        "n = 10 versus 15 per arm, p < 0.051.",
        "n = 10 or 15 per arm, p < 0.051.",
        "n = 10 per 100 screened, p < 0.051.",
    )
    for text in n_cases:
        paper = _text_paper("p1", f"DOI: 10.5555/x.001 Results: {text}")
        claim = _claim_for_text(
            paper, "c-conn", p_raw="p < 0.051", p_value=0.051,
            n_raw="n = 10", n=10,
        )
        assert not verify_claim_verbatim(paper, claim).verified, text

    legit = (
        "n = 10 (3 replicates), p < 0.051.",
        "n = 10 (of 15 screened), p < 0.051.",
        "p < 0.051, n = 10 completed.",
        "n = 10, p < 0.051 overall.",
    )
    for text in legit:
        paper = _text_paper("p1", f"DOI: 10.5555/x.001 Results: {text}")
        claim = _claim_for_text(
            paper, "c-legit", p_raw="p < 0.051", p_value=0.051,
            n_raw="n = 10", n=10,
        )
        assert verify_claim_verbatim(paper, claim).verified, text

    paper = _text_paper(
        "p1", "DOI: 10.5555/x.001 Results: n = 40, p = 0.05 (±0.01 SE)."
    )
    claim = _claim_for_text(
        paper, "c-se", p_raw="p = 0.05", p_value=0.05, n_raw="n = 40", n=40
    )
    claim = claim.model_copy(
        update={
            "statistics": claim.statistics.model_copy(
                update={"p_operator": ComparisonOperator.EQ}
            )
        }
    )
    assert verify_claim_verbatim(paper, claim).verified


def test_write_path_enforces_replay_guards() -> None:
    # protects=store integrity: the write path must never persist a state
    # from_dict rejects — duplicate DOI (any tier, any case) or identical
    # normalized text across distinct paper_ids.
    paper = _text_paper("p1", "DOI: 10.5555/x.001 Results: n = 100, p < 0.051.")
    graph = ClaimGraph()
    graph.add_paper(paper)

    dup_doi = paper.model_copy(update={"paper_id": "p2"})
    with pytest.raises(ValueError, match="already held by paper"):
        graph.add_paper(dup_doi)

    cased_doi = paper.model_copy(
        update={"paper_id": "p2", "doi": "10.5555/X.001",
                "full_text": "DOI: 10.5555/X.001 different text."}
    )
    with pytest.raises(ValueError, match="already held by paper"):
        graph.add_paper(cased_doi)

    padded = paper.model_copy(
        update={"paper_id": "p2", "doi": "10.5555/x.002",
                "full_text": paper.full_text.replace("Results", "Res\u200bults")}
    )
    with pytest.raises(ValueError, match="identical full text"):
        graph.add_paper(padded)

    # Fabricated 10.0000/* DOIs are auto-generated identities — sanitized
    # stem collisions are legitimate, so different text with the same
    # fabricated DOI admits; only identical text still rejects.
    fabricated = paper.model_copy(
        update={"paper_id": "p2", "doi": "10.0000/local.x",
                "full_text": "Different source text entirely."}
    )
    graph.add_paper(fabricated)
    fabricated_dup = fabricated.model_copy(
        update={"paper_id": "p3", "full_text": "Another different source."}
    )
    graph.add_paper(fabricated_dup)
    fabricated_replay = fabricated.model_copy(update={"paper_id": "p4"})
    with pytest.raises(ValueError, match="identical full text"):
        graph.add_paper(fabricated_replay)


def test_replay_guard_indexes_track_remove_replace_and_load() -> None:
    # protects=store integrity: admit guards run off maintained DOI/text
    # indexes — removal, DOI-replacing rewrites, from_dict loads, and
    # snapshots must keep them exact, or a stale entry falsely blocks a
    # legitimate paper while a missing one admits replayed source text.
    paper = _text_paper("p1", "DOI: 10.5555/x.001 Results: n = 100, p < 0.051.")
    graph = ClaimGraph()
    graph.add_paper(paper)

    # from_dict populates the same indexes: a loaded graph still rejects.
    loaded = ClaimGraph.from_dict(graph.to_dict())
    assert loaded.papers == graph.papers
    with pytest.raises(ValueError, match="already held by paper"):
        loaded.add_paper(paper.model_copy(update={"paper_id": "p9"}))

    # remove_paper frees both identities for a different paper_id.
    graph.remove_paper("p1")
    heir = paper.model_copy(update={"paper_id": "p2"})
    graph.add_paper(heir)

    # Re-admitting p2 under a new DOI frees the old DOI for p3.
    moved = heir.model_copy(
        update={"doi": "10.5555/x.777",
                "full_text": "DOI: 10.5555/x.777 Fresh text."}
    )
    graph.add_paper(moved)
    takeover = paper.model_copy(
        update={"paper_id": "p3",
                "full_text": "DOI: 10.5555/x.001 Third text."}
    )
    graph.add_paper(takeover)

    # p2's old text no longer blocks (it was rewritten), but p3's
    # identical-text replay still does.
    stale_text = heir.model_copy(
        update={"paper_id": "p4", "doi": "10.5555/x.999"}
    )
    graph.add_paper(stale_text)
    replay = takeover.model_copy(
        update={"paper_id": "p5", "doi": "10.5555/x.998"}
    )
    with pytest.raises(ValueError, match="identical full text"):
        graph.add_paper(replay)

    # snapshot() carries the indexes — guards still fire on the copy.
    snap = graph.snapshot()
    with pytest.raises(ValueError, match="already held by paper"):
        snap.add_paper(takeover.model_copy(update={"paper_id": "p6"}))


def test_add_paper_content_change_evicts_stale_claims() -> None:
    # protects=store integrity: overwriting a paper with different content
    # invalidates its claims — they are evicted so a save/load roundtrip
    # cannot hit unverifiable claims.
    paper = _text_paper("p1", "DOI: 10.5555/x.001 Results: n = 100, p < 0.051.")
    graph = ClaimGraph()
    graph.add_verified_claim(
        paper,
        _claim_for_text(
            paper, "c-1", p_raw="p < 0.051", p_value=0.051,
            n_raw="n = 100", n=100,
        ),
    )
    revised = paper.model_copy(
        update={"full_text": "DOI: 10.5555/x.001 Results: n = 50, p < 0.051." + _CANONICAL_EVIDENCE}
    )
    graph.add_paper(revised)
    assert graph.claims == ()
    graph.add_paper(revised)  # idempotent re-add keeps claims
    graph.add_verified_claim(
        revised,
        _claim_for_text(
            revised, "c-1", p_raw="p < 0.051", p_value=0.051,
            n_raw="n = 50", n=50,
        ),
    )
    assert len(graph.claims) == 1


def test_replace_paper_claims_allows_same_paper_content_update() -> None:
    # protects=re-ingest flow: content-hash claim_ids exclude stats/span, so
    # a stat-corrected paper re-ingest collides on claim_id — it must
    # replace, not raise. Cross-paper collisions still raise.
    paper = _text_paper("p1", "DOI: 10.5555/x.001 Results: n = 100, p < 0.051.")
    graph = ClaimGraph()
    graph.replace_paper_claims(
        paper,
        [
            _claim_for_text(
                paper, "c-1", p_raw="p < 0.051", p_value=0.051,
                n_raw="n = 100", n=100,
            )
        ],
    )
    revised = paper.model_copy(
        update={"full_text": "DOI: 10.5555/x.001 Results: n = 50, p < 0.051." + _CANONICAL_EVIDENCE}
    )
    updated = _claim_for_text(
        revised, "c-1", p_raw="p < 0.051", p_value=0.051,
        n_raw="n = 50", n=50,
    )
    graph.replace_paper_claims(revised, [updated])
    assert graph.claims == (updated,)

    dup_batch = [updated, updated.model_copy(update={
        "claim_tuple": updated.claim_tuple.model_copy(
            update={"direction": EffectDirection.INCREASES}
        )
    })]
    with pytest.raises(ValueError, match="Duplicate claim_id"):
        graph.replace_paper_claims(revised, dup_batch)


def test_from_dict_rejects_cased_doi_replay() -> None:
    # protects=store boundary: DOI dedup is case-insensitive; the
    # fabricated 10.0000/* tier is exempt (auto-generated stems legitimately
    # collide) but identical normalized text is still rejected.
    paper = _text_paper("p1", "DOI: 10.5555/x.001 Results: n = 100, p < 0.051.")
    cased = paper.model_copy(
        update={"paper_id": "p2", "doi": "10.5555/X.001",
                "full_text": "DOI: 10.5555/X.001 other text."}
    )
    with pytest.raises(ValueError, match="shared by papers"):
        ClaimGraph.from_dict(
            {
                "papers": [
                    paper.model_dump(mode="json"),
                    cased.model_dump(mode="json"),
                ],
                "claims": [],
                "edges": [],
            }
        )

    fab_a = paper.model_copy(
        update={"doi": "10.0000/local.x",
                "full_text": "First fabricated source text."}
    )
    fab_b = paper.model_copy(
        update={"paper_id": "p2", "doi": "10.0000/local.x",
                "full_text": "Second fabricated source text."}
    )
    loaded = ClaimGraph.from_dict(
        {
            "papers": [
                fab_a.model_dump(mode="json"),
                fab_b.model_dump(mode="json"),
            ],
            "claims": [],
            "edges": [],
        }
    )
    assert len(loaded.papers) == 2

    zwsp = paper.model_copy(
        update={"paper_id": "p2", "doi": "10.5555/x.002",
                "full_text": paper.full_text.replace("Results", "Res\u200bults")}
    )
    with pytest.raises(ValueError, match="identical full text"):
        ClaimGraph.from_dict(
            {
                "papers": [
                    paper.model_dump(mode="json"),
                    zwsp.model_dump(mode="json"),
                ],
                "claims": [],
                "edges": [],
            }
        )


def test_admit_paper_evicts_claims_on_byte_exact_content_change() -> None:
    # protects=store boundary: normalized-key equality is NOT attestation
    # equality — a case-only DOI or whitespace-only text rewrite must evict
    # claims, or the persisted graph fails its own byte-exact load check.
    graph = ClaimGraph()
    text = "Alpha arm enrolled n = 10, p < 0.05, d = 0.50. doi: 10.5555/x.001"
    paper = _text_paper("p1", text)
    graph.add_paper(paper)
    claim = _claim_for_text(paper, "c1")
    graph.add_verified_claim(paper, claim)
    assert len(graph.claims) == 1

    # Metadata-only rewrite keeps claims.
    meta_only = paper.model_copy(update={"title": "Retracted: Alpha"})
    graph.add_paper(meta_only)
    assert len(graph.claims) == 1

    # Case-only DOI rewrite evicts (claim.doi is byte-compared on load).
    cased = paper.model_copy(update={"doi": "10.5555/X.001"})
    graph.add_paper(cased)
    assert len(graph.claims) == 0

    # Whitespace-only text rewrite evicts (spans are byte-compared).
    graph2 = ClaimGraph()
    paper2 = _text_paper("p1", text)
    graph2.add_paper(paper2)
    graph2.add_verified_claim(paper2, _claim_for_text(paper2, "c1"))
    respaced = paper2.model_copy(update={"full_text": text.replace("enrolled n", "enrolled  n")})
    graph2.add_paper(respaced)
    assert len(graph2.claims) == 0

    # The post-eviction state round-trips cleanly.
    ClaimGraph.from_dict(graph.to_dict())
    ClaimGraph.from_dict(graph2.to_dict())


def test_replace_paper_claims_atomic_on_replay_guard_raise() -> None:
    # protects=atomicity: a rejected replace must leave the graph byte-
    # identical — no stale eviction before the admission guards run.
    graph = ClaimGraph()
    text_a = "Alpha arm enrolled n = 10, p < 0.05, d = 0.50. doi: 10.5555/x.001"
    text_b = "Beta arm enrolled n = 12, p < 0.01, d = 0.30. doi: 10.5555/x.001"
    paper_a = _text_paper("p1", text_a)
    paper_b = _text_paper("p2", text_b).model_copy(update={"doi": "10.5555/y.002"})
    graph.add_paper(paper_a)
    graph.add_paper(paper_b)
    claim_a = _claim_for_text(paper_a, "c1")
    graph.add_verified_claim(paper_a, claim_a)
    before_papers = dict(graph._papers)
    before_claims = dict(graph._claims)

    # A forged p1 carrying p2's DOI verifies its claims but collides on
    # DOI — the raise must not have evicted c1.
    forged = paper_a.model_copy(
        update={
            "doi": "10.5555/y.002",
            "full_text": (
                "Forged alpha text n = 10, p < 0.05, d = 0.50. "
                "doi: 10.5555/y.002" + _CANONICAL_EVIDENCE
            ),
        }
    )
    claim_forged = _claim_for_text(forged, "c2")
    with pytest.raises(ValueError, match="already held by paper"):
        graph.replace_paper_claims(forged, [claim_forged])
    assert graph._papers == before_papers
    assert graph._claims == before_claims


def test_ingest_replay_rejection_writes_error_audit_event(tmp_path: Path) -> None:
    # protects=audit trail: an ingest that dies on the replay guard records
    # an ingest event with status=error and leaves the store unchanged.
    from scigraph.workspace import WorkspaceManager

    manager = WorkspaceManager(tmp_path / "ws")
    manager.init_workspace("org-a", "ws-a", "A")
    base = (
        "Treatment with Metformin under normoxia decreased blood glucose "
        "compared with placebo (n = 40, p < 0.01). doi: 10.5555/a.1"
    )
    paper_a = _text_paper("p1", base)
    paper_a = paper_a.model_copy(update={"doi": "10.5555/a.1"})
    manager.ingest_papers("org-a", "ws-a", [paper_a])

    # EXP-C dedup: a shared canonical DOI under a different paper_id now
    # supersedes (merges) rather than raising — the replay guard that still
    # rejects is identical full_text under a DISTINCT dedup key. A fabricated
    # 10.0000/* DOI dedups on paper_id, so p2 stays a separate identity.
    paper_b = _text_paper("p2", base)
    paper_b = paper_b.model_copy(
        update={"doi": "10.0000/b.2", "doi_provenance": DoiProvenance.FABRICATED}
    )
    with pytest.raises(ValueError, match="identical full text"):
        manager.ingest_papers("org-a", "ws-a", [paper_b])
    events = manager.read_audit_log("org-a", "ws-a")
    error_events = [e for e in events if e.status == "error"]
    assert any(e.action == "ingest" for e in error_events)


def test_boundary_blocks_extended_word_marker_forms() -> None:
    # protects=attestation integrity: hyphen-joined, compound and synonym
    # range/comparison markers must block prefix-raw attestation.
    for text in (
        "n = 10-to-15 per arm, p < 0.051.",
        "n = 10 till 15 per arm, p < 0.051.",
        "n = 10 'til 15 per arm, p < 0.051.",
        "n = 10 upto 15 per arm, p < 0.051.",
        "n = 10 v 15 per arm, p < 0.051.",
        "n = 10 plus or minus 5 enrolled, p < 0.051.",
        "n = 10 give or take 5 enrolled, p < 0.051.",
        "n = 10 and/or 15 per arm, p < 0.051.",
    ):
        paper = _text_paper("p1", text)
        claim = _claim_for_text(
            paper, "c1", p_raw="p < 0.051", p_value=0.051
        )
        result = verify_claim_verbatim(paper, claim)
        assert not result.verified, f"prefix raw attested inside: {text!r}"
        assert (
            VerificationFailureReason.SAMPLE_SIZE_NOT_VERBATIM
            in result.failures
        )


def test_boundary_blocks_separator_bridged_marker_forms() -> None:
    # protects=attestation integrity: a separator (`,` `;` `:` symbol) before
    # a marker word must not let a range/comparison continuation attest.
    for text in (
        "n = 10, to 15 per arm, p < 0.051.",
        "n = 10; vs 15 per arm, p < 0.051.",
        "n = 10: to 15 per arm, p < 0.051.",
        "n = 10 → to 15 per arm, p < 0.051.",
        "n = 10 to +15 per arm, p < 0.051.",
        "n = 10 to ~15 per arm, p < 0.051.",
        "n = 10 (to 15) per arm, p < 0.051.",
    ):
        paper = _text_paper("p1", text)
        claim = _claim_for_text(
            paper, "c1", p_raw="p < 0.051", p_value=0.051
        )
        result = verify_claim_verbatim(paper, claim)
        assert not result.verified, f"prefix raw attested inside: {text!r}"
        assert (
            VerificationFailureReason.SAMPLE_SIZE_NOT_VERBATIM
            in result.failures
        )


def test_admit_paper_evicts_claims_on_provenance_flip() -> None:
    # protects=attestation integrity: doi_provenance gates the PARSED
    # verbatim check — a RECORD_DECLARED → PARSED rewrite must evict claims
    # that would now fail verification in-memory.
    graph = ClaimGraph()
    text = "Narrative with no DOI token. Results: n = 10, p < 0.05, d = 0.50."
    paper = _text_paper("p1", text)
    paper = paper.model_copy(
        update={"doi_provenance": DoiProvenance.RECORD_DECLARED}
    )
    graph.add_paper(paper)
    graph.add_verified_claim(paper, _claim_for_text(paper, "c1"))
    assert len(graph.claims) == 1

    flipped = paper.model_copy(
        update={"doi_provenance": DoiProvenance.PARSED}
    )
    graph.add_paper(flipped)
    assert len(graph.claims) == 0


def test_boundary_blocks_cf_split_marker_and_allows_cf_annotation() -> None:
    # protects=attestation integrity: invisible format chars (Cf) can
    # neither hide a range marker nor fabricate a blocked continuation.
    zwsp = "​"
    for text in (
        f"n = 10 t{zwsp}o 15 per arm, p < 0.051.",
        f"n = 10 to{zwsp} 15 per arm, p < 0.051.",
        f"n = 10 versu{zwsp}s 15 per arm, p < 0.051.",
        f"n = 10 an{zwsp}d 15 per arm, p < 0.051.",
        f"n = 10 v{zwsp}s 15 per arm, p < 0.051.",
    ):
        paper = _text_paper("p1", text)
        claim = _claim_for_text(
            paper, "c1", p_raw="p < 0.051", p_value=0.051
        )
        result = verify_claim_verbatim(paper, claim)
        assert not result.verified, f"prefix raw attested inside: {text!r}"
        assert (
            VerificationFailureReason.SAMPLE_SIZE_NOT_VERBATIM
            in result.failures
        )

    # A ZWSP before a parenthesized annotation does not fabricate a block.
    ok = _text_paper(
        "p2",
        f"n = 10{zwsp} (3 replicates), p < 0.051. doi: 10.5555/x.001",
    )
    claim_ok = _claim_for_text(
        ok, "c1", p_raw="p < 0.051", p_value=0.051
    )
    assert verify_claim_verbatim(ok, claim_ok).verified


def test_boundary_window_counts_post_strip_chars() -> None:
    # protects=attestation integrity: the boundary window is measured in
    # NON-Cf chars — invisible or whitespace spam cannot push a
    # continuation digit outside the evaluated tail.
    zwsp = "​"
    for text in (
        f"n = 10 {zwsp * 60}to 15 per arm, p < 0.051.",
        f"n = 10{' ' * 65}to 15 per arm, p < 0.051.",
        f"n = 10{' -' * 33} 5 per arm, p < 0.051.",
        f"n = 10{',' * 65}000 enrolled, p < 0.051.",
    ):
        paper = _text_paper("p1", text)
        claim = _claim_for_text(
            paper, "c1", p_raw="p < 0.051", p_value=0.051
        )
        result = verify_claim_verbatim(paper, claim)
        assert not result.verified, f"prefix raw attested inside: {text!r}"
        assert (
            VerificationFailureReason.SAMPLE_SIZE_NOT_VERBATIM
            in result.failures
        )


def test_boundary_left_glue_counts_past_cf_chars() -> None:
    # protects=attestation integrity: an invisible Cf between a word char
    # and the raw does not fabricate a left token boundary.
    wj = "⁠"  # WORD JOINER (Cf)
    for text in (
        f"x{wj}n = 10 per arm, p < 0.051.",
        f"mea{wj}n = 10 per arm, p < 0.051.",
        f"1{wj}n = 10 per arm, p < 0.051.",
    ):
        paper = _text_paper("p1", text)
        claim = _claim_for_text(
            paper, "c1", p_raw="p < 0.051", p_value=0.051
        )
        result = verify_claim_verbatim(paper, claim)
        assert not result.verified, f"glued raw attested inside: {text!r}"
        assert (
            VerificationFailureReason.SAMPLE_SIZE_NOT_VERBATIM
            in result.failures
        )


def test_boundary_or_wide_introducer_and_comma_accepted() -> None:
    # protects=attestation contract: `or` + digit blocks under any non-word
    # introducer (disjunction misrepresentation); `and` + digit only blocks
    # after whitespace/dash — `, and N` enumeration is accepted prose.
    paper = _text_paper("p1", "n = 10, or 15 per arm, p < 0.051.")
    claim = _claim_for_text(paper, "c1", p_raw="p < 0.051", p_value=0.051)
    result = verify_claim_verbatim(paper, claim)
    assert not result.verified
    assert (
        VerificationFailureReason.SAMPLE_SIZE_NOT_VERBATIM in result.failures
    )

    ok = _text_paper(
        "p2", "n = 10, and 15 males enrolled, p < 0.051. doi: 10.5555/x.001"
    )
    claim_ok = _claim_for_text(
        ok, "c1", p_raw="p < 0.051", p_value=0.051
    )
    assert verify_claim_verbatim(ok, claim_ok).verified


def test_boundary_window_survives_format_char_flood() -> None:
    # protects=attestation integrity: the window is measured on normalized
    # text — any volume of invisible Cf filler cannot push a continuation
    # digit out of the evaluated tail.
    zwsp = "​"
    for text in (
        f"n = 10{zwsp * 2100}5 per arm, p < 0.051.",
        f"n = 10{zwsp * 5000} to 15 per arm, p < 0.051.",
        f"n = 10{(' ' + zwsp) * 2000}to 15 per arm, p < 0.051.",
    ):
        paper = _text_paper("p1", text)
        claim = _claim_for_text(
            paper, "c1", p_raw="p < 0.051", p_value=0.051
        )
        result = verify_claim_verbatim(paper, claim)
        assert not result.verified, f"prefix raw attested inside: {text[:40]!r}…"
        assert (
            VerificationFailureReason.SAMPLE_SIZE_NOT_VERBATIM
            in result.failures
        )


def test_boundary_punct_run_collapse_keeps_strong_char() -> None:
    # protects=attestation integrity: a list-separator lead char in a
    # punct run cannot shield a connector or percent sign — the run
    # collapses to its strongest char.
    for text in (
        "n = 10 ,% of cohort, p < 0.051.",
        "n = 10 - % attrition, p < 0.051.",
        "n = 10 , -15 per arm, p < 0.051.",
        "n = 10 ; -500 enrolled, p < 0.051.",
        "n = 10 ;, -, 15 per arm, p < 0.051.",
    ):
        paper = _text_paper("p1", text)
        claim = _claim_for_text(
            paper, "c1", p_raw="p < 0.051", p_value=0.051
        )
        result = verify_claim_verbatim(paper, claim)
        assert not result.verified, f"shielded continuation attested: {text!r}"
        assert (
            VerificationFailureReason.SAMPLE_SIZE_NOT_VERBATIM
            in result.failures
        )


def test_boundary_blocks_marker_homoglyphs() -> None:
    # protects=attestation integrity: Cyrillic/Greek lookalike letters in
    # range markers render identically — the normalized tail maps them to
    # Latin before marker matching.
    for text in (
        "n = 10 tο 15 per arm, p < 0.051.",  # Cyrillic o
        "n = 10 аnd 15 per arm, p < 0.051.",  # Cyrillic a
        "n = 10 οr 15 per arm, p < 0.051.",  # Greek omicron
        "n = 10 νs 15 per arm, p < 0.051.",  # Greek nu
        "n = 10 ｔｏ 15 per arm, p < 0.051.",  # fullwidth to
    ):
        paper = _text_paper("p1", text)
        claim = _claim_for_text(
            paper, "c1", p_raw="p < 0.051", p_value=0.051
        )
        result = verify_claim_verbatim(paper, claim)
        assert not result.verified, f"homoglyph marker attested: {text!r}"
        assert (
            VerificationFailureReason.SAMPLE_SIZE_NOT_VERBATIM
            in result.failures
        )


def test_boundary_left_glue_counts_past_combining_marks() -> None:
    # protects=attestation integrity: a combining mark between a word char
    # and the raw does not fabricate a boundary — it renders on the
    # neighbor (``x̀n = 10`` is glued).
    for text in (
        "x̀n = 10 per arm, p < 0.051.",  # combining grave
        "xःn = 10 per arm, p < 0.051.",  # Devanagari visarga (Mc)
        "7̀n = 10 per arm, p < 0.051.",
    ):
        paper = _text_paper("p1", text)
        claim = _claim_for_text(
            paper, "c1", p_raw="p < 0.051", p_value=0.051
        )
        result = verify_claim_verbatim(paper, claim)
        assert not result.verified, f"mark-glued raw attested: {text!r}"
        assert (
            VerificationFailureReason.SAMPLE_SIZE_NOT_VERBATIM
            in result.failures
        )


def test_doi_verbatim_ignores_combining_marks() -> None:
    # protects=attestation primitive: a combining mark cannot fabricate a
    # DOI token boundary (renders ``x̀10.1234/x`` — glued) nor truncate a
    # longer real token (``10.1234/x̀y`` renders ``10.1234/x̀y`` ≠ x).
    cg = "̀"  # COMBINING GRAVE (Mn)
    assert not doi_is_verbatim("10.1234/x", f"x{cg}10.1234/x")
    assert not doi_is_verbatim("10.1234/x", f"10.1234/x{cg}y")
    assert doi_is_verbatim("10.1234/x", f"doi: 10.1234/x{cg}")


def _boundary_fail(text: str, label: str) -> None:
    paper = _text_paper("p1", text)
    claim = _claim_for_text(paper, "c1", p_raw="p < 0.051", p_value=0.051)
    result = verify_claim_verbatim(paper, claim)
    assert not result.verified, f"{label} attested: {text!r}"
    assert VerificationFailureReason.SAMPLE_SIZE_NOT_VERBATIM in result.failures


def test_boundary_invisible_controls_fabricate_left_glue() -> None:
    # protects=attestation integrity: non-printing chars (Cc controls,
    # Cn unassigned, Co private-use) are not boundaries — ``x\x01n = 10``
    # renders ``xn = 10`` (glued). Real whitespace still delimits.
    for text in (
        "x\x01n = 10 per arm, p < 0.051.",
        "x\x7fn = 10 per arm, p < 0.051.",
        "x\u0378n = 10 per arm, p < 0.051.",
        "x\ue000n = 10 per arm, p < 0.051.",
    ):
        _boundary_fail(text, "invisible-glue")
    paper = _text_paper(
        "p1", "DOI: 10.5555/x.001\nx\nn = 10 per arm, p < 0.051."
    )
    claim = _claim_for_text(paper, "c1", p_raw="p < 0.051", p_value=0.051)
    assert verify_claim_verbatim(paper, claim).verified


def test_boundary_left_glue_unicode_sign_variants() -> None:
    # protects=attestation integrity: Unicode dash/dot/plus/minus
    # variants glue exactly like ``._+-`` (``x−n`` / ``x․n`` / ``x．n``).
    for glue in ("\u2212", "\u2024", "\ufe63", "\u2010", "\uff0b", "\uff0e"):
        _boundary_fail(
            f"x{glue}n = 10 per arm, p < 0.051.", "glue-variant"
        )


def test_boundary_word_continuations() -> None:
    # protects=attestation integrity: word continuations rescale the
    # value — ``10-fold`` (10x), ``10 percent`` (10%), ``10 or more``
    # (>=10), ``10 e5`` (scientific notation).
    for text in (
        "n = 10-fold higher, p < 0.051.",
        "n = 10 times higher, p < 0.051.",
        "n = 10 percent of cohort, p < 0.051.",
        "n = 10 per cent of cohort, p < 0.051.",
        "n = 10 pct of cohort, p < 0.051.",
        "n = 10 ppm, p < 0.051.",
        "n = 10 or more, p < 0.051.",
        "n = 10 or greater, p < 0.051.",
        "n = 10 or so, p < 0.051.",
        "n = 10 and more, p < 0.051.",
        "n = 10 e5, p < 0.051.",
        "n = 10 e-5, p < 0.051.",
    ):
        _boundary_fail(text, "word-continuation")


def test_boundary_marker_punct_bridges() -> None:
    # protects=attestation integrity: punct bridges after a range marker
    # still count (``to:15``, ``or,15``, ``vs/15``, ``vs;15``).
    for text in (
        "n = 10 to:15, p < 0.051.",
        "n = 10 to,15, p < 0.051.",
        "n = 10 vs/15, p < 0.051.",
        "n = 10 vs;15, p < 0.051.",
        "n = 10 or,15, p < 0.051.",
        "n = 10 per:15, p < 0.051.",
    ):
        _boundary_fail(text, "marker-bridge")


def test_boundary_close_bracket_no_shield() -> None:
    # protects=attestation integrity: a close bracket in a punct run must
    # not shield a connector — ``n = 10 )-15`` renders the minus.
    for text in (
        "n = 10 )-15, p < 0.051.",
        "n = 10 ]-15, p < 0.051.",
        "n = 10 )\u00b15, p < 0.051.",
        "n = 10 ) -15, p < 0.051.",
    ):
        _boundary_fail(text, "close-bracket-shield")
    # open-bracket lead keeps the annotation exemption
    paper = _text_paper(
        "p1", "DOI: 10.5555/x.001 n = 10 (-15 outliers), p < 0.051."
    )
    claim = _claim_for_text(paper, "c1", p_raw="p < 0.051", p_value=0.051)
    assert verify_claim_verbatim(paper, claim).verified


def test_boundary_homoglyph_markers_extended_scripts() -> None:
    # protects=attestation integrity: marker words in lookalike scripts
    # without NFKC decompositions — Coptic, Lisu, small caps, subscripts.
    for marker in (
        "\u2ca7\u2c9f",  # Coptic tei+o -> to
        "\ua4d4\ua4f3",  # Lisu TSA+O -> to
        "\u1d1b\u1d0f",  # small caps T+O -> to
        "\u209c\u2092",  # subscripts t+o -> to
    ):
        _boundary_fail(f"n = 10 {marker} 15, p < 0.051.", "script-marker")


def test_boundary_spacing_mark_and_per_mille_lookalikes() -> None:
    # protects=attestation integrity: a spacing mark glued onto the last
    # digit is a continuation; Arabic percent/commercial-minus read as %.
    for text in (
        "n = 10\u093f, p < 0.051.",      # Devanagari vowel sign on the 0
        "n = 10 \u093f15, p < 0.051.",   # mark then digits
        "n = 10 \u066a, p < 0.051.",     # Arabic percent sign
        "n = 10 \u2052, p < 0.051.",     # commercial minus sign
    ):
        _boundary_fail(text, "mark/per-mille")


def test_boundary_fail_closed_on_raw_cap() -> None:
    # protects=attestation integrity + DoS bound: >16KiB of filler that
    # normalizes below the window means the boundary cannot be proven.
    text = "n = 10" + "\u200b" * 40000 + " to 15, p < 0.051."
    _boundary_fail(text, "raw-cap")


def test_doi_left_boundary_sign_variants() -> None:
    # protects=attestation primitive: ``-10.1234/x`` / ``+10.1234/x``
    # render as signed/glued tokens, not standalone DOIs.
    assert not doi_is_verbatim("10.1234/x", "value -10.1234/x")
    assert not doi_is_verbatim("10.1234/x", "value +10.1234/x")
    # a visible spacing mark inside the token truncates it — no attest
    assert not doi_is_verbatim("10.1234/xy", "doi 10.1234/x\u093fy")


def test_boundary_invisible_chars_inside_words() -> None:
    # protects=attestation integrity: invisible chars inside marker
    # words or before continuation letters strip away, exposing the
    # real token (``t\x01o`` -> ``to``, ``10\x01e5`` -> ``10e5``).
    for text in (
        "n = 10 t\x01o 15, p < 0.051.",
        "n = 10 pe\x01rcent, p < 0.051.",
        "n = 10 f\x01old, p < 0.051.",
        "n = 10 o\x01r more, p < 0.051.",
        "n = 10\x01 or more, p < 0.051.",
        "n = 10\x01e5, p < 0.051.",
        "n = 10 \x01e5, p < 0.051.",
        "n = 10\x01x, p < 0.051.",
        "n = 10⠀to 15, p < 0.051.",  # U+2800 braille blank
    ):
        _boundary_fail(text, "invisible-word")


def test_boundary_invisible_isspace_separators() -> None:
    # protects=attestation integrity: FS/GS/RS/US report isspace() but
    # render no gap — they are invisible glue, not boundaries.
    for text in (
        "n = 10\x1c5, p < 0.051.",
        "x\x1cn = 10, p < 0.051.",
        "n = 10\x1e to 15, p < 0.051.",
    ):
        _boundary_fail(text, "invisible-isspace")


def test_boundary_enotation_anchor_and_dash_signs() -> None:
    # protects=attestation integrity: e-notation needs a non-word
    # introducer; the sign may be any dash variant. Unsigned ``E``
    # survives (E5 antigen); lowercase ``e`` with no sign still blocks.
    for text in (
        "n = 10,e5, p < 0.051.",
        "n = 10-e5, p < 0.051.",
        "n = 10.e5, p < 0.051.",
        "n = 10 e\u22125, p < 0.051.",
        "n = 10 e\u20105, p < 0.051.",
        "n = 10 e\u20135, p < 0.051.",
        "n = 10 E\u22125, p < 0.051.",
    ):
        _boundary_fail(text, "e-notation")
    # legit: bare E5 antigen and e.g. prose
    for text in (
        "DOI: 10.5555/x.001 n = 10 E5 cells, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 e.g. patients, p < 0.051.",
    ):
        paper = _text_paper("p1", text)
        claim = _claim_for_text(paper, "c1", p_raw="p < 0.051", p_value=0.051)
        assert verify_claim_verbatim(paper, claim).verified, text


def test_boundary_marker_bridge_extended() -> None:
    # protects=attestation integrity: marker->digit bridges cover the
    # full dash set and math/ratio glyphs, and ``x`` itself is a range
    # marker (``n = 10 x 15``).
    for text in (
        "n = 10 to−15, p < 0.051.",
        "n = 10 to‐15, p < 0.051.",
        "n = 10 to‑15, p < 0.051.",
        "n = 10 and−15, p < 0.051.",
        "n = 10 or−15, p < 0.051.",
        "n = 10 to <15, p < 0.051.",
        "n = 10 to >15, p < 0.051.",
        "n = 10 vs ×15, p < 0.051.",
        "n = 10 vs ∓15, p < 0.051.",
        "n = 10 vs ⁄15, p < 0.051.",
        "n = 10 x 15, p < 0.051.",
        "n = 10 x15, p < 0.051.",
        "n = 10−and 5, p < 0.051.",
    ):
        _boundary_fail(text, "marker-bridge-ext")


def test_boundary_comparative_introducer_and_so() -> None:
    # protects=attestation integrity: comparative idioms block after any
    # non-word introducer (``, or more``); ``so`` is or-only so
    # ``and so on`` stays attested.
    for text in (
        "n = 10, or more, p < 0.051.",
        "n = 10; or so, p < 0.051.",
        "n = 10 (or greater), p < 0.051.",
        "n = 10 and more, p < 0.051.",
        "n = 10, and fewer, p < 0.051.",
    ):
        _boundary_fail(text, "comparative")
    paper = _text_paper(
        "p1", "DOI: 10.5555/x.001 n = 10 and so on, p < 0.051."
    )
    claim = _claim_for_text(paper, "c1", p_raw="p < 0.051", p_value=0.051)
    assert verify_claim_verbatim(paper, claim).verified


def test_boundary_connector_before_bracket_wins() -> None:
    # protects=attestation integrity: a connector earlier than a bracket
    # inside a punct run defeats the bracket's annotation exemption;
    # bracket-first keeps it (deferred: ``,(-15`` still annotates).
    for text in (
        "n = 10 ,-(500, p < 0.051.",
        "n = 10 -(15, p < 0.051.",
        "n = 10 =(-15, p < 0.051.",
        "n = 10 >(15, p < 0.051.",
    ):
        _boundary_fail(text, "connector-bracket")
    # documented residual: bracket-first ``,(`` keeps annotation
    paper = _text_paper(
        "p1", "DOI: 10.5555/x.001 n = 10 ,(-15 outliers), p < 0.051."
    )
    claim = _claim_for_text(paper, "c1", p_raw="p < 0.051", p_value=0.051)
    assert verify_claim_verbatim(paper, claim).verified


def test_doi_verbatim_boundary_scan_parity() -> None:
    # protects=attestation primitive: the DOI boundary uses the same
    # invisible-char walk-back and glue scan as stat raws — invisible
    # glue, Unicode dashes, and spacing marks can neither fabricate a
    # left boundary nor silently extend/truncate the token.
    assert not doi_is_verbatim("10.1234/x", "value 9\x0110.1234/x")
    assert not doi_is_verbatim("10.1234/x", "id=x‐10.1234/x")
    assert not doi_is_verbatim("10.1234/x", "id=x−10.1234/x")
    assert not doi_is_verbatim("10.1234/x", "id=x․10.1234/x")
    assert not doi_is_verbatim("10.1234/x", "xः10.1234/x")
    assert not doi_is_verbatim("10.1234/x", "10.1234/xिy")
    assert not doi_is_verbatim("10.1234/x", "10.1234/x\x019")
    assert not doi_is_verbatim("10.1234/x", "9\x1c10.1234/x")
    # legit boundary forms still attest
    assert doi_is_verbatim("10.1234/x", "doi: 10.1234/x")
    assert doi_is_verbatim("10.1234/x", "doi: 10.1234/x.")
    assert doi_is_verbatim("10.1234/x", "(10.1234/x)")


def test_boundary_separator_letter_lookalikes() -> None:
    # protects=attestation integrity: punctuation-shaped letter chars
    # (Lm/Lo modifier letters, hangul blank fillers) are \w so every
    # continuation arm skips them — they fold to their ASCII lookalikes
    # before the arms evaluate.
    for text in (
        "n = 10 ꞏ000, p < 0.051.",      # U+A78F sinological dot
        "n = 10 ꞉15, p < 0.051.",       # U+A789 modifier colon
        "n = 10 ʻ000, p < 0.051.",      # U+02BB modifier turned comma
        "n = 10 ʼ000, p < 0.051.",      # U+02BC modifier apostrophe
        "n = 10 ː000, p < 0.051.",      # U+02D0 modifier triangular colon
        "n = 10 ˍ000, p < 0.051.",      # U+02CD modifier low macron
        "n = 10ᅠ000, p < 0.051.",       # U+1160 hangul jungseong filler
        "n = 10 ᅠto 15, p < 0.051.",    # blank letter hides a marker word
        "n = 10 ㅤ000, p < 0.051.",      # U+3164 NFKC folds to U+1160
        "n = 10ﾠ000, p < 0.051.",       # U+FFA0 NFKC folds to U+1160
    ):
        _boundary_fail(text, "separator-letter")


def test_boundary_glue_ties_dots_dashes() -> None:
    # protects=attestation integrity: connector punctuation (Pc ties),
    # middle dots, unlisted dashes, and tilde/ellipsis variants glue
    # the same way ``._+-`` does on the left boundary.
    for glue in (
        "‿", "⁀", "⁔",          # Pc ties
        "·", "‧", "・", "∙", "⋅",  # middle dots
        "֊", "᐀", "᠆", "⸗", "⹀", "゠", "﹘", "➖",  # dashes
        "⁻", "₋",                      # super/subscript minus (NFKC U+2212)
        "∼", "⁓", "〜", "…", "⋯",      # tildes/ellipses
    ):
        _boundary_fail(f"x{glue}n = 10 per arm, p < 0.051.", "glue-ext")


def test_boundary_word_suffix_and_idiom_extensions() -> None:
    # protects=attestation integrity: suffixed percent/multiplier words
    # and additional magnitude idioms still count as continuations.
    for text in (
        "n = 10-folds higher, p < 0.051.",
        "n = 10 percentile, p < 0.051.",
        "n = 10 percentage points, p < 0.051.",
        "n = 10 per thousand, p < 0.051.",
        "n = 10 ppb, p < 0.051.",
        "n = 10 ppt, p < 0.051.",
        "n = 10 of 15, p < 0.051.",
        "n = 10 out of 15, p < 0.051.",
        "n = 10 down to 15, p < 0.051.",
        "n = 10 equal to 15, p < 0.051.",
        "n = 10 and up, p < 0.051.",
        "n = 10 or up to 15, p < 0.051.",
        "n = 10 v/s 15, p < 0.051.",
        "n = 10 per‑cent, p < 0.051.",      # U+2011 hyphen
        "n = 10 give-or-take 5, p < 0.051.",
        "n = 10 up‑to 15, p < 0.051.",       # U+2011 hyphen
        "n = 10 e₅, p < 0.051.",             # U+2085 subscript five
        "n = 10 to з15, p < 0.051.",         # Cyrillic ze looks like 3
        "n = 10 to ≈15, p < 0.051.",
    ):
        _boundary_fail(text, "word-suffix/idiom")


def test_boundary_comparative_hyphen_bridge() -> None:
    # protects=attestation integrity: comparative idioms allow
    # dash-bridged words, not just whitespace.
    for text in (
        "n = 10 or-more, p < 0.051.",
        "n = 10-or-more, p < 0.051.",
        "n = 10 and-more, p < 0.051.",
        "n = 10 or–more, p < 0.051.",      # U+2013 en dash
        "n = 10 or over 5, p < 0.051.",
        "n = 10 or under, p < 0.051.",
        "n = 10 or below 5, p < 0.051.",
        "n = 10 or beyond 5, p < 0.051.",
    ):
        _boundary_fail(text, "comparative-bridge")


def test_boundary_or_odds_ratio_and_version_recall() -> None:
    # protects=attestation recall: uppercase OR is odds-ratio prose, not
    # the ``or`` disjunction; bare v before digits is a version label;
    # ``over`` alone is a preposition. All attest.
    for text, n_raw, n in (
        ("DOI: 10.5555/x.001 n = 10, OR 1.5 reported, p < 0.051.", "n = 10", 10),
        ("DOI: 10.5555/x.001 n = 10 over 5 sites, p < 0.051.", "n = 10", 10),
        ("DOI: 10.5555/x.001 n = 10 v8 engines, p < 0.051.", "n = 10", 10),
        ("DOI: 10.5555/x.001 n = 10 timescale, p < 0.051.", "n = 10", 10),
        ("DOI: 10.5555/x.001 n = 10 percenter, p < 0.051.", "n = 10", 10),
    ):
        paper = _text_paper("p1", text)
        claim = _claim_for_text(
            paper, "c1", p_raw="p < 0.051", p_value=0.051, n_raw=n_raw, n=n
        )
        assert verify_claim_verbatim(paper, claim).verified, text
    # lowercase ``or`` disjunction still blocks (documented ambiguity)
    _boundary_fail("n = 10 or 15, p < 0.051.", "or-disjunction")


def test_doi_glue_parity_pc_ties_and_dots() -> None:
    # protects=attestation primitive: Pc ties/middle dots/unlisted
    # dash/tilde variants glue on both sides of a DOI exactly like
    # ``_``/``-`` do.
    assert not doi_is_verbatim("10.1234/x", "x‿10.1234/x")
    assert not doi_is_verbatim("10.1234/x", "x⁀10.1234/x")
    assert not doi_is_verbatim("10.1234/x", "x⁔10.1234/x")
    assert not doi_is_verbatim("10.1234/x", "x·10.1234/x")
    assert not doi_is_verbatim("10.1234/x", "x֊10.1234/x")
    assert not doi_is_verbatim("10.1234/x", "x∼10.1234/x")
    assert not doi_is_verbatim("10.1234/x", "x…10.1234/x")
    assert not doi_is_verbatim("10.1234/x", "10.1234/x‿y")
    assert not doi_is_verbatim("10.1234/x", "10.1234/x·y")
    # CJK sentence-ender still delimits (no NFKC fold, no glue)
    assert doi_is_verbatim("10.1234/x", "doi: 10.1234/x。")


def test_boundary_bracket_exempt_fraction_markers() -> None:
    # protects=attestation recall: parenthesized ``(of|out of|per N
    # screened)`` annotations attest; the same markers unbracketed, plus
    # paren'd comparatives that assert a different number, still block.
    for text in (
        "DOI: 10.5555/x.001 n = 10 (of 15 screened), p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 (out of 15 screened), p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 (per 100 screened), p < 0.051.",
    ):
        paper = _text_paper("p1", text)
        claim = _claim_for_text(
            paper, "c1", p_raw="p < 0.051", p_value=0.051, n_raw="n = 10", n=10
        )
        assert verify_claim_verbatim(paper, claim).verified, text
    for text in (
        "n = 10 of 15, p < 0.051.",
        "n = 10 OF 15, p < 0.051.",
        "n = 10 out of 15, p < 0.051.",
        "n = 10 OUT OF 15, p < 0.051.",
        "n = 10 per 15, p < 0.051.",
        "n = 10 PER 15, p < 0.051.",
        "n = 10 (equal to 15), p < 0.051.",
        "n = 10 (down to 15), p < 0.051.",
    ):
        _boundary_fail(text, "fraction-marker")


def test_boundary_extended_marker_and_word_forms() -> None:
    # protects=boundary coverage: middle-dot v·s, plural ``percentages``,
    # and the ``and`` comparative tail all continue the raw.
    for text in (
        "n = 10 v·s 15, p < 0.051.",
        "n = 10 v/s 15, p < 0.051.",
        "n = 10 percentages, p < 0.051.",
        "n = 10 and over, p < 0.051.",
        "n = 10 and under 15, p < 0.051.",
        "n = 10 and beyond 5, p < 0.051.",
    ):
        _boundary_fail(text, "extended-marker")


def test_boundary_magnitude_and_rescale_words() -> None:
    # protects=boundary semantics: magnitude/rescale words continue the
    # raw — ``n = 10 million`` is n = 10,000,000, ``n = 10 squared`` is
    # 100, ``n = 10 per million`` is 10 ppm.
    for text in (
        "n = 10 million enrolled, p < 0.051.",
        "n = 10 thousand, p < 0.051.",
        "n = 10 hundred, p < 0.051.",
        "n = 10 dozen, p < 0.051.",
        "n = 10 per million, p < 0.051.",
        "n = 10 parts per million, p < 0.051.",
        "n = 10 squared, p < 0.051.",
        "n = 10 doubled, p < 0.051.",
        "n = 10 halved, p < 0.051.",
        "n = 10 lakh, p < 0.051.",
    ):
        _boundary_fail(text, "magnitude")


def test_boundary_homoglyph_marker_letters() -> None:
    # protects=marker coverage: homoglyph letters with no NFKC fold must
    # not evade marker/comparative words (all \\uXXXX escapes so the file
    # write cannot mangle them).
    for text in (
        "n = 10 anԁ 15, p < 0.051.",  # komi DE
        "n = 10 foӀd, p < 0.051.",  # palochka
        "n = 10 or ɡreater, p < 0.051.",  # script g
        "n = 10 or møre, p < 0.051.",  # slashed o
        "n = 10 or beƚow, p < 0.051.",  # barred l
        "n = 10 ∨s 15, p < 0.051.",  # logical-or
        "n = 10 do₩n to 5, p < 0.051.",  # won sign
    ):
        _boundary_fail(text, "homoglyph-marker")


def test_boundary_quote_and_clone_glyphs() -> None:
    # protects=boundary normalization: quote-shaped modifier letters and
    # spacing-clone accents fold to their punct lookalikes *before* the
    # punct-run collapse, so ``n = 10 ,ꞏ15`` collapses like ``,.``.
    for text in (
        "n = 10 ʽ000, p < 0.051.",  # reversed comma
        "n = 10 ꞌ000, p < 0.051.",  # saltillo
        "n = 10 ˮ000, p < 0.051.",  # double apostrophe
        "n = 10˙5, p < 0.051.",  # dot above
        "n = 10 ˙5, p < 0.051.",
        "n = 10 ˜5, p < 0.051.",  # small tilde
        "n = 10 ,ꞏ15, p < 0.051.",  # fold-order race
        "n = 10 )ˍ15, p < 0.051.",
        "n = 10 ,ʻ000, p < 0.051.",
        "n = 10 ´000, p < 0.051.",  # acute accent
    ):
        _boundary_fail(text, "quote-clone")


def test_boundary_case_and_bridge_extensions() -> None:
    # protects=marker coverage: mixed-case ``or`` (only all-caps OR is
    # odds-ratio), case-insensitive comparative targets, widened bridge
    # (``=``, ``≥``, quotes, brackets, non-ASCII tildes/dashes), and
    # extended comparative vocabulary.
    for text in (
        "n = 10 Or 15, p < 0.051.",
        "n = 10 oR 15, p < 0.051.",
        "n = 10 or More, p < 0.051.",
        "n = 10 and MORE, p < 0.051.",
        "n = 10 to =15, p < 0.051.",
        "n = 10 or ≥5, p < 0.051.",
        'n = 10 to "15", p < 0.051.',
        "n = 10 to (15), p < 0.051.",
        "n = 10 to∼15, p < 0.051.",
        "n = 10 to∕15, p < 0.051.",
        "n = 10 to➖15, p < 0.051.",
        "n = 10 v-s 15, p < 0.051.",
        "n = 10 v–s 15, p < 0.051.",
        "n = 10 v.s 15, p < 0.051.",
        "n = 10 or larger, p < 0.051.",
        "n = 10 or above, p < 0.051.",
        "n = 10 or later, p < 0.051.",
        "n = 10 at least 5, p < 0.051.",
        "n = 10 minimum 5, p < 0.051.",
        "n = 10 approx 15, p < 0.051.",
    ):
        _boundary_fail(text, "bridge-ext")
    # ``or =`` keeps its odds-ratio exemption
    _boundary_fail("n = 10 or 15, p < 0.051.", "or-disjunction")


def test_boundary_spelled_numerals_and_heads() -> None:
    # protects=boundary semantics: spelled-out numerals and non-``or``/
    # ``and`` comparative heads (``&``, ``+``, ``et``) continue the raw.
    for text in (
        "n = 10 to fifteen, p < 0.051.",
        "n = 10 - five, p < 0.051.",
        "n = 10 to one, p < 0.051.",
        "n = 10 of five, p < 0.051.",
        "n = 10 & more, p < 0.051.",
        "n = 10 + more, p < 0.051.",
        "n = 10 et more, p < 0.051.",
        "n = 10 or, so, p < 0.051.",
        "n = 10(and 15), p < 0.051.",
        "n = 10:and 15, p < 0.051.",
        "n = 10 in 15, p < 0.051.",
        "n = 10 from 15, p < 0.051.",
        "n = 10 among 15, p < 0.051.",
    ):
        _boundary_fail(text, "spelled-heads")
    # legit enumerations still attest
    for text in (
        "DOI: 10.5555/x.001 n = 40, two males, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10, one site, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 et al, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 (in 15 screened), p < 0.051.",
        "DOI: 10.5555/x.001 n = 10; and 15, p < 0.051.",  # documented
    ):
        paper = _text_paper("p1", text)
        claim = _claim_for_text(
            paper, "c1", p_raw="p < 0.051", p_value=0.051,
            n_raw="n = 40" if "n = 40" in text else "n = 10",
            n=40 if "n = 40" in text else 10,
        )
        assert verify_claim_verbatim(paper, claim).verified, text


def test_doi_trailing_punct_glue_is_boundary() -> None:
    # protects=DOI attestation: punct-shaped glue at token end is prose
    # punctuation (``x․``/``x…`` attest like ``x.``); a word char after
    # it keeps the token going (``x․y`` rejects).
    assert doi_is_verbatim("10.1234/x", "doi: 10.1234/x․")
    assert doi_is_verbatim("10.1234/x", "doi: 10.1234/x…")
    assert doi_is_verbatim("10.1234/x", "doi: 10.1234/x–")
    assert not doi_is_verbatim("10.1234/x", "doi: 10.1234/x․y")
    assert not doi_is_verbatim("10.1234/x", "doi: 10.1234/x…y")
    assert not doi_is_verbatim("10.1234/x", "doi: 10.1234/x‿")


def test_p_value_numeric_compare_is_exact() -> None:
    # protects=numeric fidelity: a raw whose parsed value differs from
    # the claimed p_value by < 1e-9 must not attest.
    paper = _text_paper(
        "p1", "DOI: 10.5555/x.001 n = 10, p < 0.0500000001."
    )
    claim = _claim_for_text(
        paper, "c1", p_raw="p < 0.0500000001", p_value=0.05, n_raw="n = 10", n=10
    )
    res = verify_claim_verbatim(paper, claim)
    assert not res.verified
    assert VerificationFailureReason.P_VALUE_NUMERIC_MISMATCH in res.failures


def test_boundary_midword_insertions_continue_raw() -> None:
    # protects=boundary semantics: insertable words (articles, approximators,
    # quantifiers) between a marker and the numeral must not reopen the raw
    # boundary — ``to about 15`` attests the unclaimed 15 the same as
    # ``to 15``.
    for text in (
        "n = 10 to about 15, p < 0.051.",
        "n = 10 to roughly 15, p < 0.051.",
        "n = 10 to approximately 15, p < 0.051.",
        "n = 10 to at least 15, p < 0.051.",
        "n = 10 to at most 15, p < 0.051.",
        "n = 10 to a hundred, p < 0.051.",
        "n = 10 to an estimated 15, p < 0.051.",
        "n = 10 or about 15, p < 0.051.",
        "n = 10 or even 15, p < 0.051.",
        "n = 10 or a dozen, p < 0.051.",
        "n = 10 or as many as 15, p < 0.051.",
        "n = 10 or no more than 15, p < 0.051.",
        "n = 10 and possibly more, p < 0.051.",
        "n = 10 up to about 15, p < 0.051.",
        "n = 10 out of a hundred, p < 0.051.",
        "n = 10 of a hundred, p < 0.051.",
        "n = 10 to some 15, p < 0.051.",
        "n = 10 to upwards of 15, p < 0.051.",
        "n = 10 through a hundred, p < 0.051.",
    ):
        _boundary_fail(text, "midword")
    # legit prose keeps attesting
    for text in (
        "DOI: 10.5555/x.001 n = 10, some people, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 (out of 15 screened), p < 0.051.",
        "DOI: 10.5555/x.001 n = 10, a value, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10, the same 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10, No. 5, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to affect 15, p < 0.051.",
    ):
        paper = _text_paper("p1", text)
        claim = _claim_for_text(paper, "c1", p_raw="p < 0.051", p_value=0.051)
        assert verify_claim_verbatim(paper, claim).verified, text


def test_boundary_approx_quantifier_markers() -> None:
    # protects=marker vocabulary: approximation/quantifier idioms introduce
    # a second statistic — they continue the raw boundary.
    for text in (
        "n = 10, ca. 15, p < 0.051.",
        "n = 10, circa 15, p < 0.051.",
        "n = 10, est. 15, p < 0.051.",
        "n = 10 almost 15, p < 0.051.",
        "n = 10 close to 15, p < 0.051.",
        "n = 10, some 15, p < 0.051.",
        "n = 10, a few, p < 0.051.",
        "n = 10, estimated 15, p < 0.051.",
        "n = 10, just 15, p < 0.051.",
        "n = 10, upwards of 15, p < 0.051.",
        "n = 10, no more than 15, p < 0.051.",
        "n = 10, as many as 15, p < 0.051.",
        "n = 10, in excess of 15, p < 0.051.",
        "n = 10, north of 15, p < 0.051.",
        "n = 10, a total of 15, p < 0.051.",
        "n = 10, a full 15, p < 0.051.",
        "n = 10, well over 15, p < 0.051.",
        "n = 10, exceeding 15, p < 0.051.",
        "n = 10 more than 15, p < 0.051.",
        "n = 10 fewer than 15, p < 0.051.",
        "n = 10 and a half, p < 0.051.",
        "n = 10 plus-minus 2, p < 0.051.",
        "n = 10 give or take, p < 0.051.",
        "n = 10, thereabouts, p < 0.051.",
        "n = 10-odd, p < 0.051.",
        "n = 10 and change, p < 0.051.",
        "n = 10 grand, p < 0.051.",
        "n = 10 hundredfold, p < 0.051.",
        "n = 10 by 15, p < 0.051.",
        "n = 10 et 15, p < 0.051.",
        "n = 10 and-or 15, p < 0.051.",
    ):
        _boundary_fail(text, "approx-marker")
    # legit controls keep attesting
    for text in (
        "DOI: 10.5555/x.001 n = 10 odd cases, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10, 20 males, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10, and 15, p < 0.051.",  # documented
        "DOI: 10.5555/x.001 n = 10 (of 15 screened), p < 0.051.",
    ):
        paper = _text_paper("p1", text)
        claim = _claim_for_text(paper, "c1", p_raw="p < 0.051", p_value=0.051)
        assert verify_claim_verbatim(paper, claim).verified, text


def test_boundary_atomic_homoglyph_letters() -> None:
    # protects=homoglyph folding: atomic IPA / Latin-Ext / Cherokee
    # lookalikes that NFKC leaves unchanged must not smuggle marker words.
    for text in (
        "n = 10 ꭓ 15, p < 0.051.",          # ꭓ looks like x
        "n = 10 ɑnd 15, p < 0.051.",        # ɑ -> a
        "n = 10 țo 15, p < 0.051.",         # ț -> t
        "n = 10 vȿ 15, p < 0.051.",         # ȿ -> s
        "n = 10 wɩthɩn 15, p < 0.051.",     # ɩ -> i
        "n = 10 oʊt of 15, p < 0.051.",     # ʊ -> u
        "n = 10 ʈo 15, p < 0.051.",         # ʈ -> t
        "n = 10 Ꭲo 15, p < 0.051.",         # Cherokee Ꭲ -> T
    ):
        _boundary_fail(text, "atomic-homoglyph")


def test_doi_punct_glue_run_is_boundary() -> None:
    # protects=DOI attestation: a *run* of punct-glue after the token is
    # still prose punctuation — ``x․.`` attests like ``x.`` while a word
    # char after the run keeps the token going (``x․.y`` rejects).
    assert doi_is_verbatim("10.1234/x", "doi: 10.1234/x․.")
    assert doi_is_verbatim("10.1234/x", "doi: 10.1234/x․․")
    assert doi_is_verbatim("10.1234/x", "doi: 10.1234/x．")
    assert doi_is_verbatim("10.1234/x", "doi: 10.1234/x․ y")
    assert not doi_is_verbatim("10.1234/x", "doi: 10.1234/x․.y")
    assert not doi_is_verbatim("10.1234/x", "doi: 10.1234/x(y)")


def test_boundary_minmax_and_extremum_midwords() -> None:
    # protects=marker vocabulary: extremum idioms (``min``/``max``/
    # ``a minimum of``/``well beyond``) and approximator verbs state a
    # value other than the raw — they continue the boundary.
    for text in (
        "n = 10 max 15, p < 0.051.",
        "n = 10 min 12, p < 0.051.",
        "n = 10 max. 15, p < 0.051.",
        "n = 10, a minimum of 15, p < 0.051.",
        "n = 10, a maximum of 15, p < 0.051.",
        "n = 10, well beyond 15, p < 0.051.",
        "n = 10, well above 15, p < 0.051.",
        "n = 10, well below 15, p < 0.051.",
        "n = 10, well past 15, p < 0.051.",
        "n = 10, well short of 15, p < 0.051.",
        "n = 10, northward of 15, p < 0.051.",
        "n = 10, southward of 15, p < 0.051.",
        "n = 10, approaching 15, p < 0.051.",
        "n = 10, nearing 15, p < 0.051.",
        "n = 10, pushing 15, p < 0.051.",
        "n = 10, ballpark 15, p < 0.051.",
        "n = 10, a good 15, p < 0.051.",
        "n = 10, some odd 15, p < 0.051.",
        "n = 10 and rising, p < 0.051.",
        "n = 10 and climbing, p < 0.051.",
        "n = 10, on the order of 15, p < 0.051.",
        "n = 10, dozens of cases, p < 0.051.",
        "n = 10-fold, p < 0.051.",
    ):
        _boundary_fail(text, "extremum-marker")
    # legit controls keep attesting
    for text in (
        "DOI: 10.5555/x.001 n = 10 on 15 sites, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10, score 4 on mRS, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 manifold cases, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 unfold errors, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10, a 15-item scale, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10, all 15 enrollees, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10, and a few dropped out, "
        "p < 0.051.",
    ):
        paper = _text_paper("p1", text)
        claim = _claim_for_text(paper, "c1", p_raw="p < 0.051", p_value=0.051)
        assert verify_claim_verbatim(paper, claim).verified, text
    # The sentence boundary still ends the ``n = 10`` raw cleanly — but
    # with ``p < 0.051`` stated in the next sentence the claim no longer
    # co-locates (TODO-11 v), so it fails on co-location, not on the
    # sample-size boundary.
    paper = _text_paper(
        "p1", "DOI: 10.5555/x.001 n = 10. The 15 patients, p < 0.051."
    )
    claim = _claim_for_text(paper, "c1", p_raw="p < 0.051", p_value=0.051)
    result = verify_claim_verbatim(paper, claim)
    assert not result.verified
    assert VerificationFailureReason.STAT_EVIDENCE_NOT_COLOCATED in result.failures
    assert (
        VerificationFailureReason.SAMPLE_SIZE_NOT_VERBATIM
        not in result.failures
    )


def test_boundary_armenian_homoglyphs() -> None:
    # protects=homoglyph folding: Armenian letter lookalikes must not
    # smuggle marker words (all ``\\w`` under NFKC).
    for text in (
        "n = 10, \u054fo 15, p < 0.051.",    # Տ -> T
        "n = 10, \u0585r 15, p < 0.051.",    # օ -> o
        "n = 10, \u0544ax 15, p < 0.051.",   # Մ -> M
        "n = 10, \u0570igher 15, p < 0.051.",  # հ -> h
        "n = 10, \u0586olds 15, p < 0.051.",  # ֆ -> f
        "n = 10, \u0544in 15, p < 0.051.",    # Մ -> M
    ):
        _boundary_fail(text, "armenian-homoglyph")


def test_doi_accent_lookalike_boundaries() -> None:
    # protects=DOI attestation: spacing-clone accents behave like the
    # ASCII punct they render — ``˙`` (``x˙y`` reads ``x.y``) binds the
    # token while ``´``/``¸`` (``x´y`` reads ``x'y``) are prose.
    assert not doi_is_verbatim("10.1234/x", "doi: 10.1234/x˙y end")
    assert doi_is_verbatim("10.1234/x", "doi: 10.1234/x˙ end")
    assert not doi_is_verbatim("10.1234/x", "doi: 10.1234/xˍy")
    assert not doi_is_verbatim("10.1234/x", "doi: 10.1234/xˉy")
    assert not doi_is_verbatim("10.1234/x", "doi: 10.1234/x˗y")
    assert not doi_is_verbatim("10.1234/x", "doi: 10.1234/x˜y")
    assert doi_is_verbatim("10.1234/x", "doi: 10.1234/x´y end")
    assert doi_is_verbatim("10.1234/x", "doi: 10.1234/x¸y end")
    assert doi_is_verbatim("10.1234/x", "doi: 10.1234/x˚ end")


def test_boundary_glued_abbreviation_tokens_attest() -> None:
    # protects=recall: letter-abbrev heads need a word boundary —
    # ``C57BL/6``/``C18``/``c15``/``min15`` are biomedical tokens, not
    # ``c.``/``min.``/``est.`` markers; the dotted/spaced forms still
    # block (``ca. 15``/``c 15``/``estimate 15``).
    for text in (
        "DOI: 10.5555/x.001 n = 10 C57BL/6 mice, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 C18 column runs, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 c15 cohort, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 min15 task, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 estimate15 sites, p < 0.051.",
    ):
        paper = _text_paper("p1", text)
        claim = _claim_for_text(paper, "c1", p_raw="p < 0.051", p_value=0.051)
        assert verify_claim_verbatim(paper, claim).verified, text
    for text in (
        "n = 10, c 15, p < 0.051.",
        "n = 10, ca 15, p < 0.051.",
        "n = 10, c. 15, p < 0.051.",
        "n = 10, cir 15, p < 0.051.",
        "n = 10, est. 15, p < 0.051.",
        "n = 10, estimate 15, p < 0.051.",
        "n = 10, estimates 15, p < 0.051.",
    ):
        _boundary_fail(text, "abbrev-marker")


def test_boundary_ordinal_prose_attests() -> None:
    # protects=recall: ordinals are prose, not numeral targets —
    # ``per second``/``in first place``/``from first principles``/
    # ``and second cohort`` must attest the raw.
    for text in (
        "DOI: 10.5555/x.001 n = 10 per second, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 within a second, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 in the first 15 minutes, "
        "p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 in first place, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 from first principles, "
        "p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 and second cohort, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10, an estimated second wave, "
        "p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to a second site, p < 0.051.",
    ):
        paper = _text_paper("p1", text)
        claim = _claim_for_text(paper, "c1", p_raw="p < 0.051", p_value=0.051)
        assert verify_claim_verbatim(paper, claim).verified, text


def test_boundary_clause_end_comparatives_block() -> None:
    # protects=marker vocabulary: ``10 more.``/``10 fewer.``/
    # ``10 and some.`` at clause end state a different value; the
    # lookahead keeps mid-clause uses (``more patients``) attesting.
    for text in (
        "n = 10 more, p < 0.051.",
        "n = 10 less. p < 0.051.",
        "n = 10 fewer. p < 0.051.",
        "n = 10 worse. p < 0.051.",
        "n = 10 better. p < 0.051.",
        "n = 10 and some. p < 0.051.",
        "n = 10 and then some. p < 0.051.",
    ):
        _boundary_fail(text, "clause-end-comparative")
    for text in (
        "DOI: 10.5555/x.001 n = 10 more patients, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 and some patients, p < 0.051.",
    ):
        paper = _text_paper("p1", text)
        claim = _claim_for_text(paper, "c1", p_raw="p < 0.051", p_value=0.051)
        assert verify_claim_verbatim(paper, claim).verified, text


def test_boundary_extremum_heads() -> None:
    # protects=marker vocabulary: bare extremum idioms state a value
    # other than the raw — ``beyond 15``/``short of 15`` block like
    # their ``well``-prefixed compounds.
    for text in (
        "n = 10, beyond 15, p < 0.051.",
        "n = 10, above 15, p < 0.051.",
        "n = 10, below 15, p < 0.051.",
        "n = 10, short of 15, p < 0.051.",
    ):
        _boundary_fail(text, "extremum-head")


def test_doi_lm_letter_lookalikes_fold_to_target_class() -> None:
    # protects=DOI attestation: ``ˊ``/``ˋ`` are ``\\w`` letters (Lm) but
    # render ``'``/````` `` `` — the lookalike fold decides the class
    # before the isalnum check; ``˘``->``~``/``˳``->``.`` mirror the
    # verifier table's punct-target folds.
    assert doi_is_verbatim("10.1234/x", "doi: 10.1234/xˊy end")
    assert doi_is_verbatim("10.1234/x", "doi: 10.1234/xˋy end")
    assert doi_is_verbatim("10.1234/x", "doi: 10.1234/x˚y end")
    assert doi_is_verbatim("10.1234/x", "doi: 10.1234/x¨y end")
    assert doi_is_verbatim("10.1234/x", "doi: 10.1234/x˝y end")
    assert not doi_is_verbatim("10.1234/x", "doi: 10.1234/x˘y end")
    assert not doi_is_verbatim("10.1234/x", "doi: 10.1234/x˳y end")
    assert not doi_is_verbatim("10.1234/x", "doi: 10.1234/x¯y end")
    assert not doi_is_verbatim("10.1234/x", "doi: 10.1234/x‾y end")
    assert doi_is_verbatim("10.1234/x", "doi: 10.1234/x˘ end")


def test_boundary_glued_word_heads_attest() -> None:
    # protects=recall: word-char continuations after a head candidate mean
    # the head is a word prefix (``often``=``of``+``ten``, ``pastor``=
    # ``past``+``or``) — letter continuations free the raw, digit
    # continuations (``x15``=``x``+``15``) keep blocking. ``amongst``/
    # ``inside`` are not prefix accidents — quantity-scoping prepositions
    # like ``within``/``among``, they block (pass-21).
    for text in (
        "DOI: 10.5555/x.001 n = 10 often suffices, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 into two arms, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 someone enrolled, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10, pastor 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 moreover, 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 xor 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 Andrew enrolled, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 etcetera 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 organ donors, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 perform 15, p < 0.051.",
    ):
        paper = _text_paper("p1", text)
        claim = _claim_for_text(paper, "c1", p_raw="p < 0.051", p_value=0.051)
        assert verify_claim_verbatim(paper, claim).verified, text
    for text in (
        "n = 10 x15, p < 0.051.",
        "n = 10 to15, p < 0.051.",
        "n = 10 of15, p < 0.051.",
        "n = 10 and15, p < 0.051.",
        "n = 10 or15, p < 0.051.",
        "n = 10 per15, p < 0.051.",
    ):
        _boundary_fail(text, "glued-numeral")


def test_boundary_punct_merge_preserves_brackets() -> None:
    # protects=recall: ``, (``/``; (`` introduce parenthesized annotations —
    # the punct-space merge must not fuse them into a stat connector.
    for text in (
        "DOI: 10.5555/x.001 n = 10, (3 replicates), p < 0.051.",
        "DOI: 10.5555/x.001 n = 10; (3 replicates), p < 0.051.",
        "DOI: 10.5555/x.001 n = 10, [15 sites], p < 0.051.",
    ):
        paper = _text_paper("p1", text)
        claim = _claim_for_text(paper, "c1", p_raw="p < 0.051", p_value=0.051)
        assert verify_claim_verbatim(paper, claim).verified, text
    # ``n = 10. (3 replicates), p < 0.051.`` still attests both raws, but
    # they sit in different sentences — co-location (TODO-11 v) rejects.
    paper = _text_paper(
        "p1", "DOI: 10.5555/x.001 n = 10. (3 replicates), p < 0.051."
    )
    claim = _claim_for_text(paper, "c1", p_raw="p < 0.051", p_value=0.051)
    result = verify_claim_verbatim(paper, claim)
    assert not result.verified
    assert VerificationFailureReason.STAT_EVIDENCE_NOT_COLOCATED in result.failures
    assert (
        VerificationFailureReason.SAMPLE_SIZE_NOT_VERBATIM
        not in result.failures
    )


def test_boundary_additive_and_approximator_vocab() -> None:
    # protects=marker vocabulary: additive idioms (``a further``/
    # ``another``/``an additional``/``a combined``) and hedge
    # approximators (``perhaps``/``virtually``/``barely``) state or
    # hedge a different value — they continue the boundary.
    for text in (
        "n = 10 and a further 5, p < 0.051.",
        "n = 10, a further 15, p < 0.051.",
        "n = 10 and another 5, p < 0.051.",
        "n = 10, another 15, p < 0.051.",
        "n = 10, or another 15, p < 0.051.",
        "n = 10, an additional 15, p < 0.051.",
        "n = 10, an extra 5, p < 0.051.",
        "n = 10 plus an additional 5, p < 0.051.",
        "n = 10, some other 5, p < 0.051.",
        "n = 10, a combined 15, p < 0.051.",
        "n = 10 and some 15 more, p < 0.051.",
        "n = 10, or perhaps 15, p < 0.051.",
        "n = 10, or rather 15, p < 0.051.",
        "n = 10, or alternatively 15, p < 0.051.",
        "n = 10, or else 15, p < 0.051.",
        "n = 10, or practically 15, p < 0.051.",
        "n = 10, or virtually 15, p < 0.051.",
        "n = 10, perhaps 15, p < 0.051.",
        "n = 10, barely 15, p < 0.051.",
        "n = 10, as much as 15, p < 0.051.",
        "n = 10, as little as 15, p < 0.051.",
        "n = 10, as large as 15, p < 0.051.",
        "n = 10, as small as 15, p < 0.051.",
        "n = 10, as high as 15, p < 0.051.",
        "n = 10, as low as 15, p < 0.051.",
        "n = 10, as far as 15, p < 0.051.",
        "n = 10, as early as 15, p < 0.051.",
        "n = 10, as late as 15, p < 0.051.",
        "n = 10, to as high as 15, p < 0.051.",
        "n = 10, or as much as 15, p < 0.051.",
    ):
        _boundary_fail(text, "additive-approximator")


def test_boundary_comparison_and_totaling_vocab() -> None:
    # protects=marker vocabulary: comparison idioms (``toward``/
    # ``compared to``/``as opposed to``/``against``), multipliers
    # (``twice``/``double``/``triple``/``scores``) and totaling verbs
    # assert a different value — they continue the boundary.
    for text in (
        "n = 10, toward 15, p < 0.051.",
        "n = 10, towards 15, p < 0.051.",
        "n = 10, compared to 15, p < 0.051.",
        "n = 10, relative to 15, p < 0.051.",
        "n = 10, as opposed to 15, p < 0.051.",
        "n = 10, against 15, p < 0.051.",
        "n = 10, twice 15, p < 0.051.",
        "n = 10, double 15, p < 0.051.",
        "n = 10, triple 15, p < 0.051.",
        "n = 10 scores, p < 0.051.",
        "n = 10, totaling 15, p < 0.051.",
        "n = 10, totalling 15, p < 0.051.",
        "n = 10, amounting to 15, p < 0.051.",
        "n = 10, equaling 15, p < 0.051.",
        "n = 10, equals 15, p < 0.051.",
        "n = 10, up to and including 15, p < 0.051.",
        "n = 10, 1.5-fold, p < 0.051.",
        "n = 10, in the ballpark of 15, p < 0.051.",
        "n = 10, or south of 15, p < 0.051.",
        "n = 10, or pushing 15, p < 0.051.",
        "n = 10, or upward of 15, p < 0.051.",
    ):
        _boundary_fail(text, "comparison-totaling")
    # legit controls keep attesting
    for text in (
        "DOI: 10.5555/x.001 n = 10, score 4 on mRS, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 double-blind study, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 twice weekly, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 vs5 version, p < 0.051.",
    ):
        paper = _text_paper("p1", text)
        claim = _claim_for_text(paper, "c1", p_raw="p < 0.051", p_value=0.051)
        assert verify_claim_verbatim(paper, claim).verified, text


def test_boundary_article_quantifier_vocab() -> None:
    # protects=marker vocabulary: article+quantifier compounds
    # (``a gross``/``a lakh``/``a crore``/``a half``/``a quarter``)
    # assert quantities other than the raw.
    for text in (
        "n = 10, a gross, p < 0.051.",
        "n = 10, a lakh, p < 0.051.",
        "n = 10, a crore, p < 0.051.",
        "n = 10, a half, p < 0.051.",
        "n = 10, a quarter, p < 0.051.",
    ):
        _boundary_fail(text, "article-quantifier")


def test_claimed_adjacent_stat_exemption() -> None:
    # protects=attestation integrity: an adjacent stat-shaped
    # continuation blocks only when it is *unclaimed* — a stat the
    # claim itself attests (``p < 0.05; 1.8-fold`` with the fold
    # claimed as the effect size) is accounted for.
    paper = _text_paper(
        "p1", "DOI: 10.5555/x.001 n = 100, p < 0.05; 1.8-fold reported."
    )
    claim = _claim_for_text(
        paper, "c-es", p_raw="p < 0.05", p_value=0.05, n_raw="n = 100", n=100
    )
    with_effect = claim.model_copy(
        update={
            "statistics": claim.statistics.model_copy(
                update={"effect_size_raw": "1.8-fold"}
            )
        }
    )
    assert verify_claim_verbatim(paper, with_effect).verified
    # unclaimed fold still blocks the p-value raw
    res = verify_claim_verbatim(paper, claim)
    assert not res.verified
    assert VerificationFailureReason.P_VALUE_NOT_VERBATIM in res.failures


def test_doi_supplemental_punct_glue() -> None:
    # protects=DOI attestation: supplemental punctuation (U+2E00 block)
    # and U+2043 render as dash/dot word-glue on both DOI sides.
    for text in (
        "doi: 10.1234/x\u2043y",
        "doi: 10.1234/x\u2e3ay",
        "doi: 10.1234/x\u2e3by",
        "doi: 10.1234/x\u2e31y",
        "doi: 10.1234/x\u2e33y",
        "doi: 10.1234/x\u2e3cy",
        "doi: 10.1234/x\u2e3dy",
        "a\u204310.1234/x",
        "a\u2e1a10.1234/x",
    ):
        assert not doi_is_verbatim("10.1234/x", text), text
    # U+2E03 is a closing bracket (Pf) — prose separator, not glue;
    # a *spaced* glue char attests like spaced ``-``/``.``/``·``.
    for text in (
        "doi: 10.1234/x\u2043 end",
        "doi: 10.1234/x\u2e03y end",
        "a\u2043 10.1234/x",
        "a\u2e03 10.1234/x",
    ):
        assert doi_is_verbatim("10.1234/x", text), text


def test_claimed_exemption_rejects_marker_headed_segs() -> None:
    # protects=attestation integrity: the claimed-adjacent-stat
    # exemption only covers digit-leading segs (real effect raws like
    # ``1.8-fold``); a letter-leading seg is a marker-headed poison
    # continuation — claiming ``or -5``/``to -5`` as the effect raw must
    # not launder ``n = 10 or -5`` into attesting ``n = 10``.
    for text, effect in (
        ("DOI: 10.5555/x.001 p < 0.051 and n = 10 or -5", "or -5"),
        ("DOI: 10.5555/x.001 p < 0.051 and n = 10 to -5", "to -5"),
        ("DOI: 10.5555/x.001 p < 0.051 and n = 10 and -5", "and -5"),
        ("DOI: 10.5555/x.001 p < 0.051 and n = 10 or +5", "or +5"),
    ):
        paper = _text_paper("p1", text)
        claim = _claim_for_text(paper, "c1", p_raw="p < 0.051", p_value=0.051)
        claim = claim.model_copy(
            update={
                "statistics": claim.statistics.model_copy(
                    update={"effect_size_raw": effect}
                )
            }
        )
        res = verify_claim_verbatim(paper, claim)
        assert not res.verified, f"{effect!r} laundered: {text!r}"
        assert (
            VerificationFailureReason.SAMPLE_SIZE_NOT_VERBATIM in res.failures
        )


def test_claimed_exemption_requires_effect_shaped_raw() -> None:
    # protects=attestation integrity: raws that cannot be claimed stats
    # (``"5"``/``"0"`` fail the effect-token shape) never exempt —
    # ``n = 105`` claiming ``"5"`` still fails the digit-glue boundary.
    for text, effect in (
        ("DOI: 10.5555/x.001 n = 105, p < 0.051.", "5"),
        ("DOI: 10.5555/x.001 n = 10,000, p < 0.051.", "0"),
    ):
        paper = _text_paper("p1", text)
        claim = _claim_for_text(paper, "c1", p_raw="p < 0.051", p_value=0.051)
        claim = claim.model_copy(
            update={
                "statistics": claim.statistics.model_copy(
                    update={"effect_size_raw": effect}
                )
            }
        )
        res = verify_claim_verbatim(paper, claim)
        assert not res.verified, f"{effect!r} exempted glue: {text!r}"
        assert (
            VerificationFailureReason.SAMPLE_SIZE_NOT_VERBATIM in res.failures
        )
    # whitespace-padded claimed raws still exempt — normalization strips
    paper = _text_paper(
        "p1", "DOI: 10.5555/x.001 n = 100, p < 0.05; 1.5-fold reported."
    )
    claim = _claim_for_text(
        paper, "c-es", p_raw="p < 0.05", p_value=0.05, n_raw="n = 100", n=100
    )
    claim = claim.model_copy(
        update={
            "statistics": claim.statistics.model_copy(
                update={"effect_size_raw": "1.5-fold "}
            )
        }
    )
    assert verify_claim_verbatim(paper, claim).verified


def test_boundary_glued_midword_digit_compounds() -> None:
    # protects=attestation integrity: a glued head+midword(+digit)
    # compound asserts the same stat the spaced idiom does —
    # ``ofmore15`` reads ``of more 15``. All-letter compounds stay
    # prose (``often``/``ofafew``).
    for text in (
        "n = 10 ofmore15, p < 0.051.",
        "n = 10 tomore15, p < 0.051.",
        "n = 10 toatleast15, p < 0.051.",
        "n = 10 andup15, p < 0.051.",
        "n = 10 tothe15, p < 0.051.",
        "n = 10 into15, p < 0.051.",
        "n = 10 anywhere from 15, p < 0.051.",
        "n = 10 or from 15, p < 0.051.",
    ):
        _boundary_fail(text, "glued-midword-compound")


def test_boundary_approximator_and_totaling_vocab() -> None:
    # protects=attestation integrity: approximator/comparison vocab —
    # ``but not``, ``somewhere``, ``anywhere``, ``shy``, ``something``,
    # ``such``, ``say``, ``like``, ``outside``, ``comprising``,
    # ``subtotal``, ``all told``, ``near``/``nearer``/``beneath``/
    # ``except``/``save`` and totaling inflections assert a value
    # different from the raw.
    for text in (
        "n = 10 up to but not including 15, p < 0.051.",
        "n = 10 but not 15, p < 0.051.",
        "n = 10 somewhere around 15, p < 0.051.",
        "n = 10 just shy of 15, p < 0.051.",
        "n = 10 something like 15, p < 0.051.",
        "n = 10 such as 15, p < 0.051.",
        "n = 10 say 15, p < 0.051.",
        "n = 10 like 15, p < 0.051.",
        "n = 10 outside of 15, p < 0.051.",
        "n = 10 comprising 15, p < 0.051.",
        "n = 10 subtotal 15, p < 0.051.",
        "n = 10 all told 15, p < 0.051.",
        "n = 10 near 15, p < 0.051.",
        "n = 10 nearer 15, p < 0.051.",
        "n = 10 beneath 15, p < 0.051.",
        "n = 10 except 15, p < 0.051.",
        "n = 10 save 15, p < 0.051.",
        "n = 10, equaled 15, p < 0.051.",
        "n = 10, equalled 15, p < 0.051.",
        "n = 10, totaled 15, p < 0.051.",
        "n = 10, totalled 15, p < 0.051.",
        "n = 10, doubles 15, p < 0.051.",
        "n = 10, doubling 15, p < 0.051.",
        "n = 10, triples 15, p < 0.051.",
        "n = 10, tripling 15, p < 0.051.",
        "n = 10, half as many enrolled, p < 0.051.",
        "n = 10, twice as many enrolled, p < 0.051.",
        "n = 10, double that, p < 0.051.",
        "n = 10, half that, p < 0.051.",
    ):
        _boundary_fail(text, "approximator-vocab")


def test_boundary_total_family_digit_only_targets() -> None:
    # protects=pinned legits: ``total``/``equals``/``amount to`` heads
    # take digit-only targets — ``total score``/``equal parts``/
    # ``amount due`` prose attests while ``total 15`` still blocks.
    for text in (
        "DOI: 10.5555/x.001 n = 10, scores on all items, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10, total score 45 at baseline, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10, but the 15 patients, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10, overall the 15 patients, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10, equal parts mixture, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10, the amount due was 15, p < 0.051.",
    ):
        paper = _text_paper("p1", text)
        claim = _claim_for_text(
            paper, "c1", p_raw="p < 0.051", p_value=0.051
        )
        res = verify_claim_verbatim(paper, claim)
        assert (
            VerificationFailureReason.SAMPLE_SIZE_NOT_VERBATIM
            not in res.failures
        ), text
    for text in (
        "n = 10, total 15 enrolled, p < 0.051.",
        "n = 10, equals 15, p < 0.051.",
        "n = 10, amounting to 15, p < 0.051.",
        "n = 10 scores, p < 0.051.",
        "n = 10, scores of sites, p < 0.051.",
    ):
        _boundary_fail(text, "total-digit-target")


def test_doi_dot_family_glue() -> None:
    # protects=DOI attestation: the U+2056-205E/2E2A-2E2B dot family and
    # dotted dashes (U+2E13, U+2E4A) glue like ``⋮``/``-``; U+2057 is a
    # prime (apostrophe-class prose) and attests.
    for text in (
        "x⁖10.1234/x",
        "x⁘10.1234/x",
        "x⁝10.1234/x",
        "x⁞10.1234/x",
        "x⸪10.1234/x",
        "x⸫10.1234/x",
        "x⸓10.1234/x",
        "x⹊10.1234/x",
        "doi: 10.1234/x⁝y",
        "doi: 10.1234/x⁞y",
    ):
        assert not doi_is_verbatim("10.1234/x", text), text
    assert doi_is_verbatim("10.1234/x", "x⁗10.1234/x")


def test_boundary_terminal_rescale_targets() -> None:
    # protects=fail-closed: rescale heads take ``the``/``as much``/``thrice``
    # targets too — ``twice the rate``/``half the patients``/``thrice that``
    # assert a quantity the numeral alone never stated.
    for text in (
        "n = 10, twice the rate, p < 0.051.",
        "n = 10, twice the size, p < 0.051.",
        "n = 10, half the patients, p < 0.051.",
        "n = 10, half the cohort, p < 0.051.",
        "n = 10, double the dose, p < 0.051.",
        "n = 10, triple the dose, p < 0.051.",
        "n = 10, twice as much, p < 0.051.",
        "n = 10, half as much, p < 0.051.",
        "n = 10, thrice that, p < 0.051.",
    ):
        _boundary_fail(text, "terminal-rescale")


def test_boundary_approximator_inflections() -> None:
    # protects=fail-closed: the pass-20 approximator stems take their
    # inflections — ``says``/``comprises``/``saved``/``except for``/
    # ``nearest``/``likes``/``shyly`` all assert quantities.
    for text in (
        "n = 10 says 15, p < 0.051.",
        "n = 10 saying 15, p < 0.051.",
        "n = 10 comprised 15, p < 0.051.",
        "n = 10 comprises 15, p < 0.051.",
        "n = 10 saved 15, p < 0.051.",
        "n = 10 saving 15, p < 0.051.",
        "n = 10 savings 15, p < 0.051.",
        "n = 10 excepted 15, p < 0.051.",
        "n = 10 excepting 15, p < 0.051.",
        "n = 10 except for 15, p < 0.051.",
        "n = 10 nears 15, p < 0.051.",
        "n = 10 neared 15, p < 0.051.",
        "n = 10 nearest 15, p < 0.051.",
        "n = 10 likes 15, p < 0.051.",
        "n = 10 liked 15, p < 0.051.",
        "n = 10 shyly 15, p < 0.051.",
        "n = 10 shying 15, p < 0.051.",
        "n = 10 everywhere 15, p < 0.051.",
        "n = 10 exactly 15, p < 0.051.",
        "n = 10 precisely 15, p < 0.051.",
        "n = 10 amongst 15, p < 0.051.",
        "n = 10 inside 15, p < 0.051.",
    ):
        _boundary_fail(text, "approx-inflections")


def test_boundary_range_idioms() -> None:
    # protects=fail-closed: ``between``/``range``/``ranging`` idioms assert
    # bounded quantities — ``between 15 and 20`` claims a range the numeral
    # ``15`` alone did not state.
    for text in (
        "n = 10, between 15 and 20, p < 0.051.",
        "n = 10, ranging between 15 and 20, p < 0.051.",
        "n = 10, ranging from 15 to 20, p < 0.051.",
        "n = 10, range 15 to 20, p < 0.051.",
        "n = 10, ranging 15-20, p < 0.051.",
        "n = 10, anywhere between 15 and 20, p < 0.051.",
    ):
        _boundary_fail(text, "range-idioms")


def test_boundary_multiplier_magnitudes() -> None:
    # protects=fail-closed: ``Nx`` multipliers assert magnitudes — an
    # unclaimed ``2x``/``15x`` blocks; claimed ``10-fold``/``15x`` effect
    # raws are exempt like ``1.8-fold``.
    for text in (
        "n = 10, 2x increase, p < 0.051.",
        "n = 10, 15x, placebo 1x, p < 0.051.",
        "n = 10, 10-fold increase, p < 0.051.",
    ):
        _boundary_fail(text, "multiplier-magnitude")
    for effect in ("10-fold", "15x", "2x"):
        text = f"n = 10, {effect} increase, p < 0.051."
        paper = _text_paper("p1", text)
        claim = _claim_for_text(
            paper, "c1", p_raw="p < 0.051", p_value=0.051
        ).model_copy(
            update={
                "statistics": _claim_for_text(
                    paper, "c1", p_raw="p < 0.051", p_value=0.051
                ).statistics.model_copy(update={"effect_size_raw": effect})
            }
        )
        res = verify_claim_verbatim(paper, claim)
        assert (
            VerificationFailureReason.SAMPLE_SIZE_NOT_VERBATIM
            not in res.failures
        ), (text, effect)


def test_boundary_glued_midword_numword_fail() -> None:
    # Midwords that head quantity phrases stay decomposable when the glued
    # remainder ends in a numword: ``afew`` = a+few, never a real word.
    for cont in (
        "to afew", "of afew", "or afew", "and afew", "in afew",
        "per afew", "vs afew", "x afew", "to acouple", "to adozen",
        "to ascore", "to ahundred", "to ahandful", "to alot",
        "to ahalf", "to aquarter", "to aone", "to aten",
        "to amillion", "to alakh", "to anotherfew", "to thefew",
        "to thedozen", "to morefew", "to justfew", "to onlyfew",
        "to evenfew", "to fullfew", "to merefew", "to allfew",
        "to allthedozen", "to moreafew", "to at least afew",
        "to afew more", "to afew 15",
    ):
        text = f"n = 10 {cont}, p < 0.051."
        paper = _text_paper("p", text)
        res = verify_claim_verbatim(
            paper, _claim_for_text(paper, "c", p_raw="p < 0.051", p_value=0.051)
        )
        assert (
            VerificationFailureReason.SAMPLE_SIZE_NOT_VERBATIM in res.failures
        ), f"{text} should fail: glued midword+numword quantity phrase"


def test_boundary_loose_midword_real_words_attest() -> None:
    # Real words whose tail happens to end in a numword still free the raw
    # (strict midwords) or never decompose (loose midwords need a numword
    # AT the boundary: ``allow``=al+low has no numword split, ``thesis`` has
    # no numword at all).
    for cont in (
        "to someone", "to anyone", "to everyone", "to noone",
        "to often", "to atone", "to alone", "to stone", "to ozone",
        "to outscore", "to underscore", "to overscore",
        "to allow", "to allot", "to thesis", "to theme", "to then",
        "to them", "to they", "to there", "to their", "to theory",
        "to orange", "to android", "to anderson", "to person",
        "to notion", "to likewise", "to otherwise", "to justice",
        "to evening", "to merely", "to fully", "to mostly",
        "to thanks", "to otherworld", "to asymptote", "to abalone",
        "to asinine", "to oratorio",
    ):
        text = f"n = 10 {cont}, p < 0.051."
        paper = _text_paper("p", text)
        res = verify_claim_verbatim(
            paper, _claim_for_text(paper, "c", p_raw="p < 0.051", p_value=0.051)
        )
        assert (
            VerificationFailureReason.SAMPLE_SIZE_NOT_VERBATIM not in res.failures
        ), f"{text} should attest: real word, not a glued quantity phrase"


def test_boundary_glued_compound_heads() -> None:
    # protects=fail-closed: compound heads tolerate glued spelling —
    # ``downto15``/``giveortake15``/``tothepowerof15`` assert the same
    # quantity their spaced forms do.
    for text in (
        "n = 10 downto15, p < 0.051.",
        "n = 10 downto 15, p < 0.051.",
        "n = 10 equalto15, p < 0.051.",
        "n = 10 raisedto15, p < 0.051.",
        "n = 10 andup15, p < 0.051.",
        "n = 10 orupto15, p < 0.051.",
        "n = 10 atleast15, p < 0.051.",
        "n = 10 atmost15, p < 0.051.",
        "n = 10 giveortake15, p < 0.051.",
        "n = 10 tothepowerof15, p < 0.051.",
        "n = 10 butnot15, p < 0.051.",
        "n = 10 alltold15, p < 0.051.",
        "n = 10 comparedto15, p < 0.051.",
        "n = 10 amountto15, p < 0.051.",
        "n = 10 outof15, p < 0.051.",
        "n = 10 toafew15, p < 0.051.",
        "n = 10 toahundred15, p < 0.051.",
        "n = 10 up 15, p < 0.051.",
        "n = 10 down 15, p < 0.051.",
        "n = 10 up to 15, p < 0.051.",
    ):
        _boundary_fail(text, "glued-compound")


def test_boundary_midword_lookahead_real_words() -> None:
    # protects=pinned legits: midwords keep their digit-run lookahead — a
    # midword glued to a letter tail (``some``+``one``, ``of``+``ten``,
    # ``under``+``score``, ``at``+``one``) is a real word and frees the
    # raw; the same pieces glue into markers only when a digit lives in
    # the run (``of``+``more``+``15``, ``in``+``to``+``15``).
    for text in (
        "DOI: 10.5555/x.001 n = 10 to someone, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to often, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to underscore, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to atone, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to noone, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to outscore, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to outgross, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 or often, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 by someone, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 compared to someone, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 downtown, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 up to par, p < 0.051.",
    ):
        paper = _text_paper("p1", text)
        claim = _claim_for_text(
            paper, "c1", p_raw="p < 0.051", p_value=0.051
        )
        res = verify_claim_verbatim(paper, claim)
        assert (
            VerificationFailureReason.SAMPLE_SIZE_NOT_VERBATIM
            not in res.failures
        ), text
    for text in (
        "n = 10 ofmore15, p < 0.051.",
        "n = 10 toatleast15, p < 0.051.",
        "n = 10 into15, p < 0.051.",
        "n = 10 often15, p < 0.051.",
        "n = 10 toscore15, p < 0.051.",
        "n = 10 toatone15, p < 0.051.",
        "n = 10 tothe15, p < 0.051.",
        "n = 10 andup15, p < 0.051.",
    ):
        _boundary_fail(text, "midword-digit-run")


def test_doi_supplemental_dot_glue() -> None:
    # protects=DOI attestation: the U+2E06-2E08/U+2E16/U+2E2C-2E30 dotted
    # punctuation family glues like ``⋮`` — none is a boundary.
    for text in (
        "x⸆10.1234/x",
        "x⸇10.1234/x",
        "x⸈10.1234/x",
        "x⸖10.1234/x",
        "x⸬10.1234/x",
        "x⸭10.1234/x",
        "x⸰10.1234/x",
    ):
        assert not doi_is_verbatim("10.1234/x", text), text


def test_boundary_single_multiplier_determiner_midwords() -> None:
    # protects=quantity-idiom coverage: ``single``/``twice``/``thrice``/
    # ``double``/``triple``/``treble``/``quadruple``/``every``/``each``
    # joined the strict midword class — ``a single one``/``not a single
    # one``/``every single one``/``to single 15``/``to double the five``/
    # ``to each of the 15`` assert a different quantity and must block.
    for text in (
        "n = 10 to a single one, p < 0.051.",
        "n = 10 to single 15, p < 0.051.",
        "n = 10 to a single 15, p < 0.051.",
        "n = 10 not a single one, p < 0.051.",
        "n = 10 to every single one, p < 0.051.",
        "n = 10 to every 15, p < 0.051.",
        "n = 10 to each of the 15, p < 0.051.",
        "n = 10 to each 15, p < 0.051.",
        "n = 10 to each single one, p < 0.051.",
        "n = 10 to twice the ten, p < 0.051.",
        "n = 10 to double the five, p < 0.051.",
        "n = 10 to thrice the two, p < 0.051.",
        "n = 10 to treble the three, p < 0.051.",
        "n = 10 to quadruple the four, p < 0.051.",
        "n = 10 to double 15, p < 0.051.",
        "n = 10 to a double one, p < 0.051.",
        "n = 10 to doubled 15, p < 0.051.",
        "n = 10 to doubling 15, p < 0.051.",
        "n = 10 to doubles 15, p < 0.051.",
        "n = 10 to singles 15, p < 0.051.",
        "n = 10 to singled 15, p < 0.051.",
        "n = 10 to singling 15, p < 0.051.",
        "n = 10 to tripled 15, p < 0.051.",
        "n = 10 to triples 15, p < 0.051.",
        "n = 10 to tripling 15, p < 0.051.",
        "n = 10 to trebled 15, p < 0.051.",
        "n = 10 to trebling 15, p < 0.051.",
        "n = 10 to doubled the five, p < 0.051.",
        "n = 10 to quadrupled the five, p < 0.051.",
        "n = 10 to quadruples 15, p < 0.051.",
        "n = 10 to quadrupling 15, p < 0.051.",
        "n = 10 to twofold 15, p < 0.051.",
        "n = 10 to threefold 15, p < 0.051.",
        "n = 10 to fourfold 15, p < 0.051.",
        "n = 10 to tenfold 15, p < 0.051.",
        "n = 10 to hundredfold 15, p < 0.051.",
        "n = 10 to multifold 15, p < 0.051.",
        "n = 10 to twofolds 15, p < 0.051.",
        "n = 10 to twofold fifteen, p < 0.051.",
        "n = 10 to a threefold 15, p < 0.051.",
        "n = 10 to very 15, p < 0.051.",
        "n = 10 to nothing 15, p < 0.051.",
        "n = 10 or nothing 15, p < 0.051.",
        "n = 10 and nothing 15, p < 0.051.",
        "n = 10 to no 15, p < 0.051.",
    ):
        _boundary_fail(text, "determinant-midword")
    # protects=legit prose: the new midwords keep the strict digit-run
    # lookahead — bare multiplier/determiner words and real words that
    # merely start with them (``singles``/``singular``/``doubling``/
    # ``everyone``/``everything``/``teacher``/``approach``/``beach``)
    # attest.
    for text in (
        "DOI: 10.5555/x.001 n = 10 to single, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to twice, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to double, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to triple, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to treble, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to quadruple, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to singles, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to singled, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to singleness, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to singular, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to singularity, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to doubling, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to doubled, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to doubles, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to doublet, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to tripled, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to triples, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to tripling, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to trebling, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to quadrupled, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to quadruples, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to quadrupling, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to twicefold, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to last, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to last 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to every last one of the 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to the last one of the 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to the very last of the 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 in the last 15 years, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 within the last 15 months, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to twofold, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to threefold, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to twofolds, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to unfold 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to manifold 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to scaffold 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to blindfold 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to very, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to nothing, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to lasting, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to lastly, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to blast, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to verify, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to nothingness, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to triplet, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to singlet, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to everyone, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to everything, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to everybody, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to everyday, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to everywhere, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to everyman, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to each, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to eacher, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to reached, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to teacher, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to teachers, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to preach, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to approach, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to beach, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to impeach, p < 0.051.",
    ):
        paper = _text_paper("p1", text)
        claim = _claim_for_text(
            paper, "c1", p_raw="p < 0.051", p_value=0.051
        )
        res = verify_claim_verbatim(paper, claim)
        assert (
            VerificationFailureReason.SAMPLE_SIZE_NOT_VERBATIM
            not in res.failures
        ), text


def test_boundary_fold_compound_full_stem_coverage() -> None:
    # protects=Xfold evasion coverage: pass-26 expanded the compound-fold
    # stem set to full _NUMWORD parity plus multiplier stems in BOTH the
    # strict-midword alternative and the dedicated rescale arm —
    # ``billionfold``/``trillionfold``/``lakhfold``/``dozenfold``/
    # ``doublefold``/``twofolded``/``threefolding`` assert magnitudes and
    # must block after heads AND bare.
    for text in (
        "n = 10 to billionfold 15, p < 0.051.",
        "n = 10 to trillionfold 15, p < 0.051.",
        "n = 10 to lakhfold 15, p < 0.051.",
        "n = 10 to crorefold 15, p < 0.051.",
        "n = 10 to dozenfold 15, p < 0.051.",
        "n = 10 to scorefold 15, p < 0.051.",
        "n = 10 to grossfold 15, p < 0.051.",
        "n = 10 to halffold 15, p < 0.051.",
        "n = 10 to quarterfold 15, p < 0.051.",
        "n = 10 to couplefold 15, p < 0.051.",
        "n = 10 to handfulfold 15, p < 0.051.",
        "n = 10 to fewfold 15, p < 0.051.",
        "n = 10 to pairfold 15, p < 0.051.",
        "n = 10 to lotfold 15, p < 0.051.",
        "n = 10 to thereaboutsfold 15, p < 0.051.",
        "n = 10 to onefold 15, p < 0.051.",
        "n = 10 to doublefold 15, p < 0.051.",
        "n = 10 to triplefold 15, p < 0.051.",
        "n = 10 to treblefold 15, p < 0.051.",
        "n = 10 to quadruplefold 15, p < 0.051.",
        "n = 10 to quintuplefold 15, p < 0.051.",
        "n = 10 to decuplefold 15, p < 0.051.",
        "n = 10 to singlefold 15, p < 0.051.",
        "n = 10 to twofolded 15, p < 0.051.",
        "n = 10 to threefolding 15, p < 0.051.",
        "n = 10 to multifolded fifteen, p < 0.051.",
        "n = 10 billionfold 15, p < 0.051.",
        "n = 10 trillionfold 15, p < 0.051.",
        "n = 10 lakhfold 15, p < 0.051.",
        "n = 10 dozenfold 15, p < 0.051.",
        "n = 10 doublefold 15, p < 0.051.",
        "n = 10 triplefolded 15, p < 0.051.",
        "n = 10 1.5-folded, p < 0.051.",
        "n = 10 3-folding, p < 0.051.",
    ):
        _boundary_fail(text, "fold-compound")
    # protects=legit prose: non-numeral ``-fold`` words (``unfold``/
    # ``manifold``/``scaffold``/``blindfold``) and their inflections
    # attest, as do bare ``to Xfold`` uses without a numeral.
    for text in (
        "DOI: 10.5555/x.001 n = 10 to unfold 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to manifold 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to scaffold 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to blindfold 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to unfolded 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to manifoldly 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to folding 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to folder 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to fold 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 unfold 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to twofold, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to twofoldx15, p < 0.051.",
    ):
        paper = _text_paper("p1", text)
        claim = _claim_for_text(
            paper, "c1", p_raw="p < 0.051", p_value=0.051
        )
        res = verify_claim_verbatim(paper, claim)
        assert (
            VerificationFailureReason.SAMPLE_SIZE_NOT_VERBATIM
            not in res.failures
        ), text


def test_boundary_fold_compound_separated_and_plural_stems() -> None:
    # protects=spaced-fold evasion: pass-27 allowed internal separators
    # and plural stems inside the compound — ``to double fold 15``/
    # ``to double-fold 15``/``to single fold 15``/``to multi-fold 15``/
    # ``to pair fold 15``/``to number fold 15``/``to quintuple fold 15``
    # assert magnitudes and must block after heads AND bare; plural
    # stems (``dozensfold``/``lakhsfold``/``croresfold``/``halvesfold``/
    # ``grossesfold``) and ``twin`` join the stem set.
    for text in (
        "n = 10 to double fold 15, p < 0.051.",
        "n = 10 to double-fold 15, p < 0.051.",
        "n = 10 to single fold 15, p < 0.051.",
        "n = 10 to single-fold 15, p < 0.051.",
        "n = 10 to triple folding 15, p < 0.051.",
        "n = 10 to many fold 15, p < 0.051.",
        "n = 10 to multi-fold 15, p < 0.051.",
        "n = 10 to pair fold 15, p < 0.051.",
        "n = 10 to ton fold 15, p < 0.051.",
        "n = 10 to load fold 15, p < 0.051.",
        "n = 10 to number fold 15, p < 0.051.",
        "n = 10 to plenty fold 15, p < 0.051.",
        "n = 10 to quintuple fold 15, p < 0.051.",
        "n = 10 to double folded 15, p < 0.051.",
        "n = 10 to billion fold 15, p < 0.051.",
        "n = 10 to trillion-fold 15, p < 0.051.",
        "n = 10 to dozensfold 15, p < 0.051.",
        "n = 10 to scoresfold 15, p < 0.051.",
        "n = 10 to lakhsfold 15, p < 0.051.",
        "n = 10 to croresfold 15, p < 0.051.",
        "n = 10 to pairsfold 15, p < 0.051.",
        "n = 10 to halvesfold 15, p < 0.051.",
        "n = 10 to grossesfold 15, p < 0.051.",
        "n = 10 to twinfold 15, p < 0.051.",
        "n = 10 to twin fold 15, p < 0.051.",
        "n = 10 to twin-fold 15, p < 0.051.",
        "n = 10 double fold 15, p < 0.051.",
        "n = 10 single-fold 15, p < 0.051.",
        "n = 10 multi fold 15, p < 0.051.",
        "n = 10 dozensfold 15, p < 0.051.",
        "n = 10 lakhsfold 15, p < 0.051.",
        "n = 10 croresfold 15, p < 0.051.",
        "n = 10 twinfold 15, p < 0.051.",
        "n = 10 halvesfold 15, p < 0.051.",
    ):
        _boundary_fail(text, "fold-compound-separated")
    # protects=legit prose: the compound still requires a quantity
    # stem before ``fold`` — bare ``fold`` uses, non-fold words, and
    # ``-fold`` lookalikes attest.
    for text in (
        "DOI: 10.5555/x.001 n = 10 to fold 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to protein fold 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to double folder 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to double foldable 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to unfold fold 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to manifold fold 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to twofold, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to fold, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to twin, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to twins 15, p < 0.051.",
    ):
        paper = _text_paper("p1", text)
        claim = _claim_for_text(
            paper, "c1", p_raw="p < 0.051", p_value=0.051
        )
        res = verify_claim_verbatim(paper, claim)
        assert (
            VerificationFailureReason.SAMPLE_SIZE_NOT_VERBATIM
            not in res.failures
        ), text


def test_boundary_fold_compound_bare_position_split() -> None:
    # Adversarial-28: the dedicated arm fires with no numeral lookahead,
    # so whitespace-separated ``<plural-noun> fold`` read as subject+verb
    # prose (``pairs fold together``/``scores fold into 15``) must attest.
    # Glue/dash forms stay unambiguous compounds and still block, as do
    # spaced non-plural stems (``double fold``) — pre-existing behavior.
    for text in (
        "DOI: 10.5555/x.001 n = 10 scores fold into 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 scores folded into 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 scores folding into 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 scores folded 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 numbers fold into 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 pairs fold together, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 loads fold under 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 tons fold into 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 halves fold into 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 twins fold 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 double folded mutants, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 double folding mutants, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 to scores fold into 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 the scores fold into 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 a double-fold increase, p < 0.051.",
    ):
        paper = _text_paper("p1", text)
        claim = _claim_for_text(
            paper, "c1", p_raw="p < 0.051", p_value=0.051
        )
        res = verify_claim_verbatim(paper, claim)
        assert (
            VerificationFailureReason.SAMPLE_SIZE_NOT_VERBATIM
            not in res.failures
        ), text
    # glued/hyphenated compounds and spaced non-plural stems still
    # block; U+2212 minus now joins the compound separator class.
    for text in (
        "n = 10 scoresfold 15, p < 0.051.",
        "n = 10 scores-fold 15, p < 0.051.",
        "n = 10 halvesfold 15, p < 0.051.",
        "n = 10 halves-fold 15, p < 0.051.",
        "n = 10 twinfold 15, p < 0.051.",
        "n = 10 twin fold 15, p < 0.051.",
        "n = 10 twin-fold 15, p < 0.051.",
        "n = 10 doublefold 15, p < 0.051.",
        "n = 10 double fold 15, p < 0.051.",
        "n = 10 double-fold 15, p < 0.051.",
        "n = 10 double-folded 15, p < 0.051.",
        "n = 10 double-folding 15, p < 0.051.",
        "n = 10 twofold 15, p < 0.051.",
        "n = 10 two fold 15, p < 0.051.",
        "n = 10 double folded 15, p < 0.051.",
        "n = 10 double folding 15, p < 0.051.",
        "n = 10 single fold proteins, p < 0.051.",
        "n = 10 double fold patients, p < 0.051.",
        "n = 10 to double\u2212fold 15, p < 0.051.",
        "n = 10 double\u2212fold 15, p < 0.051.",
        "n = 10 to pairs fold together 15, p < 0.051.",
        "n = 10 to scores fold 15, p < 0.051.",
    ):
        _boundary_fail(text, "fold-compound-bare-split")


def test_boundary_fold_compound_mixed_separator_suffix_lookahead() -> None:
    # Adversarial-29: the bare arm's separator-class split let any run
    # mixing a dash with whitespace fall through both alternatives
    # (``pairs - fold``/``double- folded`` attested while ``pairs-fold``
    # blocked). The dash variant now accepts mixed runs via a
    # dash-required lookahead; pass-30/31 replaced the stem-split with
    # a suffix+stem-class split — spaced ``folds``/``folded``/``folding``
    # need a following numeral (approximators tolerated), bare ``fold``
    # is unconditional only for magnitude-unambiguous stems and
    # numeral-gated for quantity-noun stems — so ``two folded 15``/
    # ``double folded about 15`` block while ``double folded mutants``/
    # ``scores folded into 15``/``multiple fold intermediates`` attest.
    for text in (
        "DOI: 10.5555/x.001 n = 10 pairs fold together, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 scores folded into 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 scores folding into 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 double folded mutants, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 two folded conformers, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 one folded domain, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 many folds of the membrane, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 several folds of the protein, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 two folds of the membrane, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 score folds of the membrane, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 single folds of the membrane, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 double folds of the protein, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 many folded proteins, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 several folding intermediates, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 three folding pathways, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 two folded mutants, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 multiple fold intermediates, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 load fold mutants, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 half fold intermediates, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 pair fold intermediates, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 many fold intermediates, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 several fold intermediates, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 score fold intermediates, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 number fold intermediates, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 ton fold mutants, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 couple fold intermediates, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 handful fold intermediates, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 gross fold intermediates, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 lot fold intermediates, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 quarter fold intermediates, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 multiple fold proteins, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 multi fold intermediates, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 multi fold proteins, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 half folded over the membrane, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 score folded under review, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 double folded vs placebo groups, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 score folded exceeding expectations, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 two folded up to interpretation, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 double folded vs 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 double folded over 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 double folded under 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 half fold vs 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 multi fold vs 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 double folded over half the membrane, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 half folded under three conditions, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 score folded vs several cohorts, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 double folded. Two cohorts were assayed, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 score folded. Two domains remain, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 score folded less than expected, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 double folded more than mutants, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 pair folded in excess of expectations, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 multiple folds of the membrane, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 multiple folded domains, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 double folded into 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 couples fold 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 singles fold 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 grosses fold 15, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 pairs fold 15, p < 0.051.",
        # pass-34: sentence-final-capable approximators keep the period
        # as a hard boundary (`or so.`/`at most.`/`at least.`/`give or
        # take.`/`plus or minus.` end real sentences); punctuation
        # connectors stay excluded.
        "DOI: 10.5555/x.001 n = 10 double folded or so. 15 mutants, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 double folded at most. 15 mutants, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 double folded at least. 15 mutants, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 double folded give or take. 15 mutants, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 double folded plus or minus. 15 mutants, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 score folded or so. 15 patients enrolled, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 double folded about, 15 mutants, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 double folded or so, 15 mutants, p < 0.051.",
        # pass-34: new magnitude comparators attest before non-numerals;
        # preposition-class connectors (above|below|past|beyond|north of)
        # stay excluded like over|under|vs.
        "DOI: 10.5555/x.001 n = 10 double folded greater than expected, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 double folded fewer than expected, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 double folded no less than expected, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 double folded as many as mutants, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 double folded as much as expected, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 double folded above two domains, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 double folded below three conditions, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 double folded past five attempts, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 double folded beyond expectations, p < 0.051.",
        "DOI: 10.5555/x.001 n = 10 double folded north of fifteen, p < 0.051.",
    ):
        paper = _text_paper("p1", text)
        claim = _claim_for_text(
            paper, "c1", p_raw="p < 0.051", p_value=0.051
        )
        res = verify_claim_verbatim(paper, claim)
        assert (
            VerificationFailureReason.SAMPLE_SIZE_NOT_VERBATIM
            not in res.failures
        ), text
    # mixed dash+space runs, nounless spaced -ed/-ing, and U+2212
    # numeric compounds all block.
    for text in (
        "n = 10 pairs -fold 15, p < 0.051.",
        "n = 10 pairs- fold 15, p < 0.051.",
        "n = 10 pairs - fold 15, p < 0.051.",
        "n = 10 pairs\u2212 fold 15, p < 0.051.",
        "n = 10 pairs \u2212fold 15, p < 0.051.",
        "n = 10 numbers -fold 15, p < 0.051.",
        "n = 10 tons -fold 15, p < 0.051.",
        "n = 10 halves - fold 15, p < 0.051.",
        "n = 10 grosses -folded 15, p < 0.051.",
        "n = 10 singles -fold 15, p < 0.051.",
        "n = 10 doubles- fold 15, p < 0.051.",
        "n = 10 twins - folded 15, p < 0.051.",
        "n = 10 double -folded 15, p < 0.051.",
        "n = 10 double- folded 15, p < 0.051.",
        "n = 10 double - folded 15, p < 0.051.",
        "n = 10 double\u2212 folded 15, p < 0.051.",
        "n = 10 scores -fold 15, p < 0.051.",
        "n = 10 scores - folded 15, p < 0.051.",
        "n = 10 two folded 15, p < 0.051.",
        "n = 10 three folding 15, p < 0.051.",
        "n = 10 hundred folded 15, p < 0.051.",
        "n = 10 million folding 15, p < 0.051.",
        "n = 10 many folded 15, p < 0.051.",
        "n = 10 several folding 15, p < 0.051.",
        "n = 10 much folded 15, p < 0.051.",
        "n = 10 few folding 15, p < 0.051.",
        "n = 10 plenty folded 15, p < 0.051.",
        "n = 10 thereabouts folded 15, p < 0.051.",
        "n = 10 multi folded 15, p < 0.051.",
        "n = 10 single folded 15, p < 0.051.",
        "n = 10 twin folded 15, p < 0.051.",
        "n = 10 score folded 15, p < 0.051.",
        "n = 10 quarter folding 15, p < 0.051.",
        "n = 10 half folded 15, p < 0.051.",
        "n = 10 pair folded 15, p < 0.051.",
        "n = 10 load folded 15, p < 0.051.",
        "n = 10 load fold 15, p < 0.051.",
        "n = 10 load folds 15, p < 0.051.",
        "n = 10 two folds 15, p < 0.051.",
        "n = 10 many folds 15, p < 0.051.",
        "n = 10 dozen folds 15, p < 0.051.",
        "n = 10 score folds 15, p < 0.051.",
        "n = 10 single folds 15, p < 0.051.",
        "n = 10 double folded fifteen, p < 0.051.",
        "n = 10 multiplefold 15, p < 0.051.",
        "n = 10 multiple-fold 15, p < 0.051.",
        "n = 10 multiple folded 15, p < 0.051.",
        "n = 10 multiple fold 15, p < 0.051.",
        "n = 10 multiple folding 15, p < 0.051.",
        "n = 10 to multiplefold 15, p < 0.051.",
        "n = 10 half fold 15, p < 0.051.",
        "n = 10 pair fold 15, p < 0.051.",
        "n = 10 dozen fold 15, p < 0.051.",
        "n = 10 score fold 15, p < 0.051.",
        "n = 10 number fold 15, p < 0.051.",
        "n = 10 ton fold 15, p < 0.051.",
        "n = 10 gross fold 15, p < 0.051.",
        "n = 10 couple fold 15, p < 0.051.",
        "n = 10 handful fold 15, p < 0.051.",
        "n = 10 lot fold 15, p < 0.051.",
        "n = 10 many fold 15, p < 0.051.",
        "n = 10 several fold 15, p < 0.051.",
        "n = 10 quarter fold 15, p < 0.051.",
        "n = 10 one fold 15, p < 0.051.",
        "n = 10 two fold 15, p < 0.051.",
        "n = 10 multi fold 15, p < 0.051.",
        "n = 10 double folded about 15, p < 0.051.",
        "n = 10 double folded roughly 15, p < 0.051.",
        "n = 10 double folded approximately 15, p < 0.051.",
        "n = 10 double folded nearly 15, p < 0.051.",
        "n = 10 two folds about 15, p < 0.051.",
        "n = 10 score folded approximately 15, p < 0.051.",
        "n = 10 load folded about 15, p < 0.051.",
        "n = 10 15\u2212fold 15, p < 0.051.",
        "n = 10 1.5\u2212fold 15, p < 0.051.",
        "n = 10 15 \u2212 fold 15, p < 0.051.",
        "n = 10 15\u2212x 15, p < 0.051.",
        "n = 10 2\u2212x 15, p < 0.051.",
        # pass-32: approximator glyphs + magnitude idioms in the
        # numeral lookahead, and U+2043/U+FE58 invisible hyphens
        # joining the compound separator classes.
        "n = 10 double folded ~15, p < 0.051.",
        "n = 10 double folded ≈15, p < 0.051.",
        "n = 10 double folded ⁓15, p < 0.051.",
        "n = 10 double folded 〜15, p < 0.051.",
        "n = 10 double folded ～15, p < 0.051.",
        "n = 10 double folded ±15, p < 0.051.",
        "n = 10 double folded ∓15, p < 0.051.",
        "n = 10 double folded up to 15, p < 0.051.",
        "n = 10 double folded at most 15, p < 0.051.",
        "n = 10 double folded at least 15, p < 0.051.",
        "n = 10 double folded or so 15, p < 0.051.",
        "n = 10 double folded give or take 15, p < 0.051.",
        "n = 10 double folded plus or minus 15, p < 0.051.",
        "n = 10 double folded exceeding 15, p < 0.051.",
        "n = 10 double folded surpassing 15, p < 0.051.",
        "n = 10 double folded topping 15, p < 0.051.",
        "n = 10 double folded reaching 15, p < 0.051.",
        "n = 10 double folded est 15, p < 0.051.",
        "n = 10 double folded approx 15, p < 0.051.",
        "n = 10 double folded ca 15, p < 0.051.",
        "n = 10 two folds up to 15, p < 0.051.",
        "n = 10 score folded give or take 15, p < 0.051.",
        "n = 10 multiple fold up to 15, p < 0.051.",
        "n = 10 double⁃fold 15, p < 0.051.",
        "n = 10 double ⁃folded 15, p < 0.051.",
        "n = 10 two⁃fold 15, p < 0.051.",
        "n = 10 pairs⁃fold 15, p < 0.051.",
        "n = 10 scores⁃folded 15, p < 0.051.",
        "n = 10 15⁃fold 15, p < 0.051.",
        "n = 10 15﹘fold 15, p < 0.051.",
        # pass-33: approximator-glyph family extension (∼≤≥≲≳<>),
        # period abbreviations, and bound idioms.
        "n = 10 double folded ∼15, p < 0.051.",
        "n = 10 double folded ∼ 15, p < 0.051.",
        "n = 10 double folded ≤15, p < 0.051.",
        "n = 10 double folded ≥15, p < 0.051.",
        "n = 10 double folded <15, p < 0.051.",
        "n = 10 double folded >15, p < 0.051.",
        "n = 10 double folded ≲15, p < 0.051.",
        "n = 10 double folded ≳15, p < 0.051.",
        "n = 10 double folded ca. 15, p < 0.051.",
        "n = 10 double folded est. 15, p < 0.051.",
        "n = 10 double folded approx. 15, p < 0.051.",
        "n = 10 double folded c. 15, p < 0.051.",
        "n = 10 double folded cir. 15, p < 0.051.",
        "n = 10 half fold ca. 15, p < 0.051.",
        "n = 10 multi fold ca. 15, p < 0.051.",
        "n = 10 double folded ca.15, p < 0.051.",
        "n = 10 double folded more than 15, p < 0.051.",
        "n = 10 double folded less than 15, p < 0.051.",
        "n = 10 double folded no more than 15, p < 0.051.",
        "n = 10 double folded upwards of 15, p < 0.051.",
        "n = 10 double folded in excess of 15, p < 0.051.",
        "n = 10 double folded on the order of 15, p < 0.051.",
        "n = 10 half fold more than 15, p < 0.051.",
        "n = 10 score folded less than 15, p < 0.051.",
        # pass-34: period forms generalized to every approximator that
        # cannot end a sentence — degree adverbs, complement-requiring
        # participles/idioms, and the new magnitude comparators; `c`/`cir`
        # bare abbreviations; cross-period `about. Two` reads as
        # "about two" (magnitude-leaning).
        "n = 10 double folded about. 15, p < 0.051.",
        "n = 10 double folded approximately. 15, p < 0.051.",
        "n = 10 double folded roughly. 15, p < 0.051.",
        "n = 10 double folded nearly. 15, p < 0.051.",
        "n = 10 double folded almost. 15, p < 0.051.",
        "n = 10 double folded around. 15, p < 0.051.",
        "n = 10 double folded circa. 15, p < 0.051.",
        "n = 10 double folded up to. 15, p < 0.051.",
        "n = 10 double folded exceeding. 15, p < 0.051.",
        "n = 10 double folded surpassing. 15, p < 0.051.",
        "n = 10 double folded topping. 15, p < 0.051.",
        "n = 10 double folded reaching. 15, p < 0.051.",
        "n = 10 double folded more than. 15, p < 0.051.",
        "n = 10 double folded less than. 15, p < 0.051.",
        "n = 10 double folded no more than. 15, p < 0.051.",
        "n = 10 double folded greater than. 15, p < 0.051.",
        "n = 10 double folded fewer than. 15, p < 0.051.",
        "n = 10 double folded no less than. 15, p < 0.051.",
        "n = 10 double folded no fewer than. 15, p < 0.051.",
        "n = 10 double folded upwards of. 15, p < 0.051.",
        "n = 10 double folded in excess of. 15, p < 0.051.",
        "n = 10 double folded on the order of. 15, p < 0.051.",
        "n = 10 double folded as many as. 15, p < 0.051.",
        "n = 10 double folded as much as. 15, p < 0.051.",
        "n = 10 double folded about. Two cohorts, p < 0.051.",
        "n = 10 double folded c 15, p < 0.051.",
        "n = 10 double folded cir 15, p < 0.051.",
        "n = 10 double folded greater than 15, p < 0.051.",
        "n = 10 double folded fewer than 15, p < 0.051.",
        "n = 10 double folded no less than 15, p < 0.051.",
        "n = 10 double folded no fewer than 15, p < 0.051.",
        "n = 10 double folded as many as 15, p < 0.051.",
        "n = 10 double folded as much as 15, p < 0.051.",
        # pass-34: accepted NUMWORD over-blocks — idiom+NUMWORD noun
        # phrases assert explicit bounds (magnitude-leaning, same class
        # as up to|at least), relation glyphs + NUMWORD same.
        "n = 10 score folded more than two domains, p < 0.051.",
        "n = 10 score folded greater than two domains, p < 0.051.",
        "n = 10 pair folded less than three conditions, p < 0.051.",
        "n = 10 double folded < two domains, p < 0.051.",
    ):
        _boundary_fail(text, "fold-compound-mixed-sep")


def test_doi_verbatim_is_case_insensitive() -> None:
    # protects=DOI identity: DOIs are case-insensitive per the DOI handbook —
    # a canonical-case record must attest lowercase prose (TODO-11k).
    assert doi_is_verbatim("10.1234/AbC", "see 10.1234/aBc. Results follow.")
    assert doi_is_verbatim("10.1234/ABC", "doi:10.1234/abc")
    # Case folding must not weaken token boundaries.
    assert not doi_is_verbatim("10.1234/a", "See 10.1234/ABC.")


def test_verify_claim_verbatim_honors_precomputed_doi_attestation() -> None:
    # protects=from_dict batch seam: paper_doi_verbatim lets batch callers
    # attest once per paper; the override must be honored exactly (TODO-11j).
    paper = _text_paper(
        "p1", "DOI: 10.5555/x.001 Results: n = 100, p < 0.051 overall."
    ).model_copy(update={"doi_provenance": DoiProvenance.PARSED})
    claim = _claim_for_text(
        paper, "c-ok", p_raw="p < 0.051", p_value=0.051, n_raw="n = 100", n=100
    )
    assert verify_claim_verbatim(paper, claim).verified
    assert verify_claim_verbatim(paper, claim, paper_doi_verbatim=True).verified
    res = verify_claim_verbatim(paper, claim, paper_doi_verbatim=False)
    assert not res.verified
    assert VerificationFailureReason.DOI_NOT_VERBATIM_IN_SOURCE in res.failures


def test_satisfiability_includes_empty_condition_canonical_claims() -> None:
    # protects=kind/UNSAT symmetry: claims whose condition canonicalizes to ""
    # must still enter the satisfiability check — same raw condition +
    # opposite directions is UNSAT, matching detect_contradictions (TODO-11l).
    paper = _text_paper("p1", "DOI: 10.5555/x.001 Results: n = 100, p < 0.051 overall.")
    claim_a = _claim_for_text(
        paper, "c-a", condition="🧪",
        p_raw="p < 0.051", p_value=0.051, n_raw="n = 100", n=100,
    )
    claim_b = _claim_for_text(
        paper, "c-b", condition="🧪", direction=EffectDirection.INCREASES,
        p_raw="p < 0.051", p_value=0.051, n_raw="n = 100", n=100,
    )
    satisfiable, unsat_core = check_claim_set_satisfiability((claim_a, claim_b))
    assert not satisfiable and unsat_core

    # Different raw conditions that both canonicalize to "" stay satisfiable —
    # the raw fallback keeps them distinct, matching CONDITION_DEPENDENT_DIVERGENCE.
    claim_c = _claim_for_text(
        paper, "c-c", condition="🧫", direction=EffectDirection.INCREASES,
        p_raw="p < 0.051", p_value=0.051, n_raw="n = 100", n=100,
    )
    satisfiable, _ = check_claim_set_satisfiability((claim_a, claim_c))
    assert satisfiable
