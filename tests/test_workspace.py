from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import NoReturn

import pytest

import scigraph.workspace as workspace_module
from graph.claim_graph import ClaimGraph
from graph.store import GraphSQLiteStore, load_graph_json
from ingest.extractor import extract_claims_from_paper
from scigraph.cli import main
from scigraph.models import (
    DoiProvenance,
    EdgeRelation,
    EffectDirection,
    ExperimentRunOutcome,
    Paper,
    ScientificClaim,
)
from scigraph.provenance import ProvenanceManifest, verify_provenance_manifest
from scigraph.watch import ConsensusFlip
from scigraph.workspace import AuditEvent, WorkspaceConfig, WorkspaceManager


def _make_paper(
    *,
    paper_id: str,
    doi: str,
    sentence: str,
    include_doi_in_text: bool = True,
) -> Paper:
    header = f"DOI: {doi}\n" if include_doi_in_text else "DOI: redacted\n"
    full_text = f"{header}Results\n{sentence}"
    return Paper(
        paper_id=paper_id,
        doi=doi,
        title=f"Study {paper_id}",
        authors=("Ada Lovelace",),
        publication_year=2025,
        venue="Journal of Deterministic Tests",
        full_text=full_text,
    )


def test_init_get_and_list_workspaces(tmp_path: Path) -> None:
    manager = WorkspaceManager(tmp_path)
    assert manager.list_workspaces() == []

    cfg_a1 = manager.init_workspace("org-alpha", "ws-one", "Alpha One")
    cfg_a2 = manager.init_workspace("org-alpha", "ws-two", "Alpha Two")
    cfg_b1 = manager.init_workspace("org-beta", "ws-one", "Beta One")

    assert cfg_a1.org_id == "org-alpha"
    assert cfg_a1.workspace_id == "ws-one"
    assert cfg_a1.name == "Alpha One"
    assert (tmp_path / "org-alpha" / "ws-one" / "workspace.json").is_file()
    assert (tmp_path / "org-alpha" / "ws-one" / "graph.db").is_file()
    assert (tmp_path / "org-alpha" / "ws-one" / "audit.jsonl").is_file()

    loaded = manager.get_workspace("org-alpha", "ws-one")
    assert loaded == cfg_a1

    alpha_list = manager.list_workspaces(org_id="org-alpha")
    assert [c.workspace_id for c in alpha_list] == ["ws-one", "ws-two"]
    assert all(c.org_id == "org-alpha" for c in alpha_list)

    all_list = manager.list_workspaces()
    assert [(c.org_id, c.workspace_id) for c in all_list] == [
        ("org-alpha", "ws-one"),
        ("org-alpha", "ws-two"),
        ("org-beta", "ws-one"),
    ]
    assert cfg_a2 in all_list
    assert cfg_b1 in all_list

    with pytest.raises(FileExistsError):
        manager.init_workspace("org-alpha", "ws-one", "Duplicate")

    with pytest.raises(FileNotFoundError):
        manager.get_workspace("org-alpha", "ws-missing")


def test_tenant_isolation_across_orgs(tmp_path: Path) -> None:
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org-alpha", "shared-name", "Alpha Shared")
    manager.init_workspace("org-beta", "shared-name", "Beta Shared")

    paper_alpha = _make_paper(
        paper_id="p-alpha-1",
        doi="10.1234/alpha.001",
        sentence=(
            "Treatment with Metformin under normoxia decreased blood glucose "
            "compared with placebo (mean diff -1.4 mmol/L; n = 120, p < 0.001)."
        ),
    )
    paper_beta = _make_paper(
        paper_id="p-beta-1",
        doi="10.1234/beta.001",
        sentence=(
            "Treatment with Rapamycin under hypoxia increased autophagy flux "
            "compared with vehicle (1.8-fold; n = 45, p = 0.004)."
        ),
    )

    manager.ingest_papers("org-alpha", "shared-name", [paper_alpha])
    manager.ingest_papers("org-beta", "shared-name", [paper_beta])

    graph_alpha = manager.load_graph("org-alpha", "shared-name")
    graph_beta = manager.load_graph("org-beta", "shared-name")

    assert [p.paper_id for p in graph_alpha.papers] == ["p-alpha-1"]
    assert [c.claim_tuple.intervention for c in graph_alpha.claims] == ["Metformin"]

    assert [p.paper_id for p in graph_beta.papers] == ["p-beta-1"]
    assert [c.claim_tuple.intervention for c in graph_beta.claims] == ["Rapamycin"]

    alpha_events = manager.read_audit_log("org-alpha", "shared-name")
    beta_events = manager.read_audit_log("org-beta", "shared-name")
    assert all(e.org_id == "org-alpha" for e in alpha_events)
    assert all(e.org_id == "org-beta" for e in beta_events)


@pytest.mark.parametrize(
    "bad_slug",
    [
        "",
        "a",
        "-leading-dash",
        ".leading-dot",
        "../escape",
        "org..sub",
        "org/sub",
        "org\\sub",
        "org with space",
        "org\ttab",
        "a" * 65,
    ],
)
def test_invalid_slugs_and_path_traversal_raise_value_error(
    tmp_path: Path,
    bad_slug: str,
) -> None:
    manager = WorkspaceManager(tmp_path)

    with pytest.raises(ValueError):
        WorkspaceConfig(
            org_id=bad_slug,
            workspace_id="valid-ws",
            name="Bad",
            created_at_utc="2026-01-01T00:00:00+00:00",
        )

    with pytest.raises(ValueError):
        AuditEvent(
            event_id="evt-1",
            timestamp_utc="2026-01-01T00:00:00+00:00",
            org_id="valid-org",
            workspace_id=bad_slug,
            action="query",
            paper_count=0,
            claim_count=0,
            status="ok",
            detail="test",
        )

    with pytest.raises(ValueError):
        manager._resolve_workspace_dir(bad_slug, "valid-ws")

    with pytest.raises(ValueError):
        manager._resolve_workspace_dir("valid-org", bad_slug)

    with pytest.raises(ValueError):
        manager.init_workspace(bad_slug, "valid-ws", "Bad")

    with pytest.raises(ValueError):
        manager.list_workspaces(org_id=bad_slug)


def test_ingest_papers_and_load_graph_incremental(tmp_path: Path) -> None:
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org-lab", "metformin-study", "Metformin Study")

    p1 = _make_paper(
        paper_id="p-001",
        doi="10.5555/study.001",
        sentence=(
            "Treatment with Metformin under normoxia decreased blood glucose "
            "compared with placebo (mean diff -1.2 mmol/L; n = 80, p < 0.01)."
        ),
    )
    p2 = _make_paper(
        paper_id="p-002",
        doi="10.5555/study.002",
        sentence=(
            "Treatment with Metformin under normoxia increased blood glucose "
            "compared with placebo (mean diff +0.9 mmol/L; n = 64, p = 0.02)."
        ),
    )

    result_first = manager.ingest_papers("org-lab", "metformin-study", [p1])
    assert len(result_first.reports) == 1
    assert result_first.reports[0].provenance_verified is True
    assert len(result_first.reports[0].verified_claims) == 1
    assert result_first.total_papers == 1
    assert result_first.total_claims == 1
    assert result_first.total_edges == 0

    result_second = manager.ingest_papers("org-lab", "metformin-study", [p2])
    assert len(result_second.reports) == 1
    assert len(result_second.reports[0].verified_claims) == 1
    assert result_second.total_papers == 2
    assert result_second.total_claims == 2
    assert result_second.total_edges == 1

    reloaded = manager.load_graph("org-lab", "metformin-study")
    assert len(reloaded.papers) == 2
    assert len(reloaded.claims) == 2
    assert len(reloaded.edges) == 1
    assert reloaded.edges[0].relation == EdgeRelation.CONTRADICTS


def test_audit_jsonl_logging_and_rejected_ingest(tmp_path: Path) -> None:
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org-audit", "ws-audit", "Audit Workspace")

    rejected_paper = _make_paper(
        paper_id="p-bad-doi",
        doi="10.9999/missing.doi",
        sentence=(
            "Treatment with Aspirin under baseline decreased platelet aggregation "
            "compared with control (n = 50, p < 0.05)."
        ),
        include_doi_in_text=False,
    )
    ingest = manager.ingest_papers("org-audit", "ws-audit", [rejected_paper])
    assert len(ingest.reports) == 1
    assert ingest.reports[0].provenance_verified is False
    assert len(ingest.reports[0].verified_claims) == 0
    assert len(ingest.reports[0].rejected_claim_ids) == 1
    assert ingest.total_claims == 0

    custom_event = manager.record_event(
        org_id="org-audit",
        workspace_id="ws-audit",
        action="contradiction_scan",
        paper_count=1,
        claim_count=0,
        status="ok",
        detail="Scanned workspace for contradictions",
    )
    assert custom_event.action == "contradiction_scan"

    events = manager.read_audit_log("org-audit", "ws-audit")
    assert [e.action for e in events] == ["init", "ingest", "contradiction_scan"]
    assert events[0].status == "ok"
    assert events[1].status == "rejected"
    assert events[1].paper_count == 1
    assert events[1].claim_count == 0
    assert events[2] == custom_event

    audit_lines = (
        (tmp_path / "org-audit" / "ws-audit" / "audit.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    )
    assert len(audit_lines) == 3
    for line in audit_lines:
        parsed = AuditEvent.model_validate_json(line)
        assert parsed.org_id == "org-audit"
        assert parsed.workspace_id == "ws-audit"


def test_unverified_doi_paper_gated_out_of_graph_papers(tmp_path: Path) -> None:
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org-gate", "ws-gate", "DOI Gate Workspace")

    unverified_paper = _make_paper(
        paper_id="p-unverified",
        doi="10.9999/unverified.001",
        sentence=(
            "Treatment with Aspirin under baseline decreased platelet aggregation "
            "compared with control (n = 50, p < 0.05)."
        ),
        include_doi_in_text=False,
    )
    verified_paper = _make_paper(
        paper_id="p-verified",
        doi="10.9999/verified.001",
        sentence=(
            "Treatment with Metformin under normoxia decreased blood glucose "
            "compared with placebo (mean diff -1.4 mmol/L; n = 120, p < 0.001)."
        ),
        include_doi_in_text=True,
    )

    ingest = manager.ingest_papers(
        "org-gate",
        "ws-gate",
        [unverified_paper, verified_paper],
    )
    assert [r.provenance_verified for r in ingest.reports] == [False, True]
    assert ingest.total_papers == 1
    assert ingest.total_claims == 1

    reloaded = manager.load_graph("org-gate", "ws-gate")
    assert [p.paper_id for p in reloaded.papers] == ["p-verified"]
    assert (tmp_path / "org-gate" / "ws-gate" / ".workspace.lock").is_file()


def test_read_audit_log_filtering_and_limit(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org-filter", "ws-filter", "Filter Workspace")

    e1 = manager.record_event(
        org_id="org-filter",
        workspace_id="ws-filter",
        action="query",
        paper_count=0,
        claim_count=1,
        status="ok",
        detail="query-1",
    )
    e2 = manager.record_event(
        org_id="org-filter",
        workspace_id="ws-filter",
        action="export",
        paper_count=1,
        claim_count=2,
        status="ok",
        detail="export-1",
    )
    e3 = manager.record_event(
        org_id="org-filter",
        workspace_id="ws-filter",
        action="query",
        paper_count=0,
        claim_count=3,
        status="ok",
        detail="query-2",
    )
    e4 = manager.record_event(
        org_id="org-filter",
        workspace_id="ws-filter",
        action="query",
        paper_count=0,
        claim_count=4,
        status="ok",
        detail="query-3",
    )

    all_events = manager.read_audit_log("org-filter", "ws-filter")
    assert len(all_events) == 5
    assert all_events[0].action == "init"
    assert all_events[1:] == [e1, e2, e3, e4]
    assert manager.read_audit_log("org-filter", "ws-filter", action="query") == [e1, e3, e4]
    assert manager.read_audit_log("org-filter", "ws-filter", action="export") == [e2]
    assert manager.read_audit_log("org-filter", "ws-filter", limit=2) == [e3, e4]
    assert manager.read_audit_log("org-filter", "ws-filter", action="query", limit=2) == [e3, e4]

    for bad_limit in (0, -1):
        with pytest.raises(ValueError, match="limit must be >= 1"):
            manager.read_audit_log("org-filter", "ws-filter", limit=bad_limit)

    rc = main(
        [
            "workspace",
            "audit",
            "--root",
            str(tmp_path),
            "--org",
            "org-filter",
            "--workspace",
            "ws-filter",
            "--action",
            "query",
            "--limit",
            "2",
            "--json",
        ]
    )
    captured = capsys.readouterr()
    assert rc == 0
    payload = json.loads(captured.out)
    assert [item["detail"] for item in payload] == ["query-2", "query-3"]

    rc_bad = main(
        [
            "workspace",
            "audit",
            "--root",
            str(tmp_path),
            "--org",
            "org-filter",
            "--workspace",
            "ws-filter",
            "--limit",
            "0",
        ]
    )
    bad_captured = capsys.readouterr()
    assert rc_bad == 2
    assert "limit must be >= 1" in bad_captured.err


def test_reimport_revised_paper_removes_obsolete_claims(tmp_path: Path) -> None:
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org-rev", "ws-rev", "Revision Workspace")

    paper_v1 = _make_paper(
        paper_id="p-rev-001",
        doi="10.5555/rev.001",
        sentence=(
            "Treatment with Metformin under normoxia decreased blood glucose "
            "compared with placebo (mean diff -1.4 mmol/L; n = 120, p < 0.001).\n"
            "Treatment with Metformin under hypoxia increased lactate "
            "compared with placebo (mean diff +0.6 mmol/L; n = 120, p = 0.01)."
        ),
    )
    result_v1 = manager.ingest_papers("org-rev", "ws-rev", [paper_v1])
    assert len(result_v1.reports[0].verified_claims) == 2
    assert result_v1.total_claims == 2

    paper_v2 = _make_paper(
        paper_id="p-rev-001",
        doi="10.5555/rev.001",
        sentence=(
            "Treatment with Metformin under normoxia decreased blood glucose "
            "compared with placebo (mean diff -1.4 mmol/L; n = 120, p < 0.001)."
        ),
    )
    result_v2 = manager.ingest_papers("org-rev", "ws-rev", [paper_v2])
    assert len(result_v2.reports[0].verified_claims) == 1
    assert result_v2.total_papers == 1

    reloaded_v2 = manager.load_graph("org-rev", "ws-rev")
    assert [c.claim_tuple.outcome for c in reloaded_v2.claims] == ["blood glucose"]

    paper_v3_zero_claims = _make_paper(
        paper_id="p-rev-001",
        doi="10.5555/rev.001",
        sentence="No quantitative treatment effects were observed in this revision.",
    )
    result_v3 = manager.ingest_papers(
        "org-rev", "ws-rev", [paper_v3_zero_claims]
    )
    assert result_v3.reports[0].provenance_verified is True
    assert len(result_v3.reports[0].verified_claims) == 0
    assert result_v3.total_papers == 1
    assert result_v3.total_claims == 0

    reloaded_v3 = manager.load_graph("org-rev", "ws-rev")
    assert len(reloaded_v3.papers) == 1
    assert len(reloaded_v3.claims) == 0


def test_interleaved_ingest_papers_do_not_overwrite_each_other(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org-interleave", "ws-interleave", "Interleave Workspace")

    paper_first = _make_paper(
        paper_id="p-first",
        doi="10.5555/interleave.001",
        sentence=(
            "Treatment with Metformin under normoxia decreased blood glucose "
            "compared with placebo (mean diff -1.2 mmol/L; n = 80, p < 0.01)."
        ),
    )
    paper_second = _make_paper(
        paper_id="p-second",
        doi="10.5555/interleave.002",
        sentence=(
            "Treatment with Metformin under normoxia increased blood glucose "
            "compared with placebo (mean diff +0.9 mmol/L; n = 64, p = 0.02)."
        ),
    )

    interleaved_once = False

    def interleaved_extract(paper: Paper) -> tuple[ScientificClaim, ...]:
        nonlocal interleaved_once
        if paper.paper_id == "p-first" and not interleaved_once:
            interleaved_once = True
            manager.ingest_papers("org-interleave", "ws-interleave", [paper_second])
        return extract_claims_from_paper(paper)

    monkeypatch.setattr(workspace_module, "extract_claims_from_paper", interleaved_extract)

    result_first = manager.ingest_papers(
        "org-interleave", "ws-interleave", [paper_first]
    )
    assert interleaved_once is True
    assert result_first.total_papers == 2
    assert result_first.total_claims == 2
    assert result_first.total_edges == 1

    reloaded = manager.load_graph("org-interleave", "ws-interleave")
    assert sorted(p.paper_id for p in reloaded.papers) == ["p-first", "p-second"]
    assert sorted(c.paper_id for c in reloaded.claims) == ["p-first", "p-second"]
    assert len(reloaded.edges) == 1


def test_export_workspace_bundle_unsigned_and_verified(tmp_path: Path) -> None:
    manager = WorkspaceManager(tmp_path / "workspaces")
    cfg = manager.init_workspace("org-export", "ws-export", "Export Workspace")

    paper = _make_paper(
        paper_id="p-exp-1",
        doi="10.5555/export.001",
        sentence=(
            "Treatment with Metformin under normoxia decreased blood glucose "
            "compared with placebo (mean diff -1.4 mmol/L; n = 120, p < 0.001)."
        ),
    )
    manager.ingest_papers("org-export", "ws-export", [paper])

    bundle_dir = tmp_path / "bundles" / "unsigned"
    manifest = manager.export_workspace_bundle("org-export", "ws-export", bundle_dir)

    expected_files = {"graph.json", "provenance.json", "workspace.json", "audit.jsonl"}
    assert expected_files.issubset({p.name for p in bundle_dir.iterdir() if p.is_file()})

    loaded_graph = load_graph_json(bundle_dir / "graph.json")
    loaded_manifest = ProvenanceManifest.model_validate_json(
        (bundle_dir / "provenance.json").read_text(encoding="utf-8")
    )
    loaded_config = WorkspaceConfig.model_validate_json(
        (bundle_dir / "workspace.json").read_text(encoding="utf-8")
    )
    bundle_events = [
        AuditEvent.model_validate_json(line)
        for line in (bundle_dir / "audit.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    assert loaded_manifest == manifest
    assert loaded_manifest.signature_hmac_sha256 is None
    assert loaded_config == cfg
    assert [e.action for e in bundle_events] == ["init", "ingest"]

    ok, reasons = verify_provenance_manifest(
        loaded_graph,
        loaded_manifest,
        audit_events=bundle_events,
    )
    assert ok is True
    assert reasons == ()

    workspace_events = manager.read_audit_log("org-export", "ws-export")
    assert [e.action for e in workspace_events] == ["init", "ingest", "export"]
    export_event = workspace_events[-1]
    assert export_event.status == "ok"
    assert export_event.paper_count == 1
    assert export_event.claim_count == 1


def test_export_workspace_bundle_with_hmac_key(tmp_path: Path) -> None:
    manager = WorkspaceManager(tmp_path / "workspaces")
    manager.init_workspace("org-hmac", "ws-hmac", "HMAC Workspace")

    paper = _make_paper(
        paper_id="p-hmac-1",
        doi="10.5555/hmac.001",
        sentence=(
            "Treatment with Rapamycin under hypoxia increased autophagy flux "
            "compared with vehicle (1.8-fold; n = 45, p = 0.004)."
        ),
    )
    manager.ingest_papers("org-hmac", "ws-hmac", [paper])

    hmac_key = b"deterministic-test-hmac-key"
    bundle_dir = tmp_path / "bundles" / "signed"
    manifest = manager.export_workspace_bundle(
        "org-hmac",
        "ws-hmac",
        bundle_dir,
        hmac_key=hmac_key,
    )

    assert manifest.signature_hmac_sha256 is not None

    loaded_graph = load_graph_json(bundle_dir / "graph.json")
    loaded_manifest = ProvenanceManifest.model_validate_json(
        (bundle_dir / "provenance.json").read_text(encoding="utf-8")
    )
    bundle_events = [
        AuditEvent.model_validate_json(line)
        for line in (bundle_dir / "audit.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    ok, reasons = verify_provenance_manifest(
        loaded_graph,
        loaded_manifest,
        audit_events=bundle_events,
        hmac_key=hmac_key,
    )
    assert ok is True
    assert reasons == ()

    wrong_ok, wrong_reasons = verify_provenance_manifest(
        loaded_graph,
        loaded_manifest,
        audit_events=bundle_events,
        hmac_key=b"wrong-key",
    )
    assert wrong_ok is False
    assert "hmac_signature_mismatch" in wrong_reasons

    missing_key_ok, missing_key_reasons = verify_provenance_manifest(
        loaded_graph,
        loaded_manifest,
        audit_events=bundle_events,
    )
    assert missing_key_ok is False
    assert "hmac_key_required" in missing_key_reasons

    export_events = manager.read_audit_log("org-hmac", "ws-hmac", action="export")
    assert len(export_events) == 1
    assert export_events[0].status == "ok"


def test_export_workspace_bundle_rejects_workspace_or_subdir_output_dir(tmp_path: Path) -> None:
    manager = WorkspaceManager(tmp_path / "workspaces")
    manager.init_workspace("org-safe", "ws-safe", "Safe Export")
    ws_dir = tmp_path / "workspaces" / "org-safe" / "ws-safe"

    with pytest.raises(
        ValueError,
        match="Export output_dir must not be inside the source workspace directory",
    ):
        manager.export_workspace_bundle("org-safe", "ws-safe", ws_dir)

    with pytest.raises(
        ValueError,
        match="Export output_dir must not be inside the source workspace directory",
    ):
        manager.export_workspace_bundle("org-safe", "ws-safe", ws_dir / "nested" / "bundle")


def test_claim_graph_remove_paper_and_unknown_paper() -> None:
    p1 = _make_paper(
        paper_id="p-cg-1",
        doi="10.5555/cg.001",
        sentence=(
            "Treatment with Metformin under normoxia decreased blood glucose "
            "compared with placebo (mean diff -1.4 mmol/L; n = 120, p < 0.001).\n"
            "Treatment with Metformin under hypoxia increased lactate "
            "compared with placebo (mean diff +0.6 mmol/L; n = 120, p = 0.01)."
        ),
    )
    p2 = _make_paper(
        paper_id="p-cg-2",
        doi="10.5555/cg.002",
        sentence=(
            "Treatment with Metformin under normoxia increased blood glucose "
            "compared with placebo (mean diff +0.9 mmol/L; n = 64, p = 0.02)."
        ),
    )
    p3 = _make_paper(
        paper_id="p-cg-3",
        doi="10.5555/cg.003",
        sentence=(
            "Treatment with Metformin under normoxia decreased blood glucose "
            "compared with placebo (mean diff -1.1 mmol/L; n = 90, p < 0.01)."
        ),
    )

    graph = ClaimGraph()
    for paper in (p1, p2, p3):
        claims = extract_claims_from_paper(paper)
        graph.replace_paper_claims(paper, claims)
    graph.build_edges()

    assert len(graph.papers) == 3
    assert len(graph.claims) == 4
    assert len(graph.edges) == 3

    removed_count = graph.remove_paper("p-cg-1")
    assert removed_count == 2
    assert sorted(p.paper_id for p in graph.papers) == ["p-cg-2", "p-cg-3"]
    assert sorted(c.paper_id for c in graph.claims) == ["p-cg-2", "p-cg-3"]
    assert len(graph.edges) == 1
    assert graph.edges[0].relation == EdgeRelation.CONTRADICTS

    with pytest.raises(KeyError, match="Unknown paper_id: p-does-not-exist"):
        graph.remove_paper("p-does-not-exist")


def test_workspace_remove_paper_cleans_graph_and_logs_audit(tmp_path: Path) -> None:
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org-rem", "ws-rem", "Removal Workspace")

    p_retracted = _make_paper(
        paper_id="p-retracted",
        doi="10.5555/rem.001",
        sentence=(
            "Treatment with Metformin under normoxia decreased blood glucose "
            "compared with placebo (mean diff -1.4 mmol/L; n = 120, p < 0.001).\n"
            "Treatment with Metformin under hypoxia increased lactate "
            "compared with placebo (mean diff +0.6 mmol/L; n = 120, p = 0.01)."
        ),
    )
    p_keep_a = _make_paper(
        paper_id="p-keep-a",
        doi="10.5555/rem.002",
        sentence=(
            "Treatment with Metformin under normoxia increased blood glucose "
            "compared with placebo (mean diff +0.9 mmol/L; n = 64, p = 0.02)."
        ),
    )
    p_keep_b = _make_paper(
        paper_id="p-keep-b",
        doi="10.5555/rem.003",
        sentence=(
            "Treatment with Metformin under normoxia decreased blood glucose "
            "compared with placebo (mean diff -1.1 mmol/L; n = 90, p < 0.01)."
        ),
    )

    manager.ingest_papers("org-rem", "ws-rem", [p_retracted, p_keep_a, p_keep_b])

    with pytest.raises(KeyError, match="Unknown paper_id: p-unknown"):
        manager.remove_paper("org-rem", "ws-rem", "p-unknown")
    assert manager.read_audit_log("org-rem", "ws-rem", action="remove") == []

    removed_claims = manager.remove_paper("org-rem", "ws-rem", "p-retracted")
    assert removed_claims == 2

    reloaded = manager.load_graph("org-rem", "ws-rem")
    assert sorted(p.paper_id for p in reloaded.papers) == ["p-keep-a", "p-keep-b"]
    assert sorted(c.paper_id for c in reloaded.claims) == ["p-keep-a", "p-keep-b"]
    assert len(reloaded.edges) == 1
    assert reloaded.edges[0].relation == EdgeRelation.CONTRADICTS

    remove_events = manager.read_audit_log("org-rem", "ws-rem", action="remove")
    assert len(remove_events) == 1
    assert remove_events[0].paper_count == 1
    assert remove_events[0].claim_count == 2
    assert remove_events[0].status == "ok"
    assert "p-retracted" in remove_events[0].detail



def test_ingest_fires_consensus_flip_after_commit(tmp_path: Path) -> None:
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org-watch", "ws-watch", "Watched Workspace")

    for idx in (1, 2):
        manager.ingest_papers(
            "org-watch",
            "ws-watch",
            [
                _make_paper(
                    paper_id=f"p-dec-{idx}",
                    doi=f"10.1234/dec.{idx:03d}",
                    sentence=(
                        "Treatment with DrugX under fatigue decreased reaction time "
                        "compared with placebo (n = 100, p = 0.01)."
                    ),
                )
            ],
        )

    captured: list[ConsensusFlip] = []
    ingest_events_at_dispatch: list[int] = []

    def _dispatcher(flips: tuple[ConsensusFlip, ...]) -> None:
        # Dispatch must run post-commit: the ingest audit event is already durable.
        ingest_events_at_dispatch.append(
            len(manager.read_audit_log("org-watch", "ws-watch", action="ingest"))
        )
        captured.extend(flips)

    challenger = _make_paper(
        paper_id="p-inc-1",
        doi="10.1234/inc.001",
        sentence=(
            "Treatment with DrugX under fatigue increased reaction time "
            "compared with placebo (n = 90, p = 0.03)."
        ),
    )
    manager.ingest_papers(
        "org-watch", "ws-watch", [challenger], on_consensus_flips=_dispatcher
    )

    assert len(captured) == 1
    flip = captured[0]
    assert flip.intervention_key == "drugx"
    assert flip.outcome_key == "reaction time"
    assert flip.before_contested is False
    assert flip.after_contested is True
    assert ingest_events_at_dispatch == [3]


def test_dispatch_failure_records_audit_event_and_ingest_succeeds(
    tmp_path: Path,
) -> None:
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org-fail", "ws-fail", "Fail Workspace")

    p_dec = _make_paper(
        paper_id="p-dec-1",
        doi="10.1234/dec.001",
        sentence=(
            "Treatment with DrugX under fatigue decreased reaction time "
            "compared with placebo (n = 100, p = 0.01)."
        ),
    )
    p_inc = _make_paper(
        paper_id="p-inc-1",
        doi="10.1234/inc.001",
        sentence=(
            "Treatment with DrugX under fatigue increased reaction time "
            "compared with placebo (n = 90, p = 0.03)."
        ),
    )
    manager.ingest_papers("org-fail", "ws-fail", [p_dec, p_inc])
    # Baseline: 1 vs 1 — contested already, so a third DEC tips direction.

    def _failing_dispatcher(flips: tuple[ConsensusFlip, ...]) -> None:
        raise OSError("webhook target unreachable")

    p_dec2 = _make_paper(
        paper_id="p-dec-2",
        doi="10.1234/dec.002",
        sentence=(
            "Treatment with DrugX under fatigue decreased reaction time "
            "compared with placebo (n = 80, p = 0.02)."
        ),
    )
    manager.ingest_papers(
        "org-fail", "ws-fail", [p_dec2], on_consensus_flips=_failing_dispatcher
    )

    graph = manager.load_graph("org-fail", "ws-fail")
    assert len(graph.claims) == 3

    failed_events = manager.read_audit_log(
        "org-fail", "ws-fail", action="dispatch_failed"
    )
    assert len(failed_events) == 1
    assert failed_events[0].status == "error"
    assert "webhook target unreachable" in failed_events[0].detail


def test_remove_paper_fires_consensus_flip(tmp_path: Path) -> None:
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org-remwatch", "ws-remwatch", "Removal Watch")

    papers = [
        _make_paper(
            paper_id=f"p-rm-{idx}",
            doi=f"10.1234/rm.{idx:03d}",
            sentence=(
                "Treatment with DrugX under fatigue decreased reaction time "
                "compared with placebo (n = 100, p = 0.01)."
            ),
        )
        for idx in (1, 2)
    ]
    manager.ingest_papers("org-remwatch", "ws-remwatch", papers)

    captured: list[ConsensusFlip] = []
    removed = manager.remove_paper(
        "org-remwatch",
        "ws-remwatch",
        "p-rm-1",
        on_consensus_flips=lambda flips: captured.extend(flips),
    )
    assert removed == 1
    # Consensus DECREASES holds with 1 claim remaining → direction unchanged → no flip.
    assert captured == []

    removed2 = manager.remove_paper(
        "org-remwatch",
        "ws-remwatch",
        "p-rm-2",
        on_consensus_flips=lambda flips: captured.extend(flips),
    )
    assert removed2 == 1
    # Last claim removed → consensus dissolved (DECREASES → None) → flip fires.
    assert len(captured) == 1
    assert captured[0].before_direction == EffectDirection.DECREASES
    assert captured[0].after_direction is None


def test_ingest_admits_fabricated_doi_paper_claims(tmp_path: Path) -> None:
    # Value: protects=T1 "corpus_loader no-DOI papers no longer mass-rejected"
    # — the workspace admission gate is `provenance_verified or
    # verified_claims`, so a fabricated-DOI paper's verified claims must land
    # in the graph even though provenance stays unverified;
    # fails_when=the gate regresses to provenance_verified-only (old
    # doi_verified semantics) and fabricated-DOI local-PDF papers silently
    # contribute zero claims; why_new=every existing ingest test uses PARSED
    # papers, so the `or verified_claims` half of the gate is never
    # load-bearing; seam=none; no_claim=does not assert the fabricated DOI is
    # trusted — provenance_verified must stay False.
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org-fab", "ws-fab", "Fabricated Workspace")

    # Mirror corpus_loader: producers of fabricated DOIs set the field
    # explicitly (the reserved-namespace coercion on omitted defaults is
    # covered by test_paper_fabricated_doi_namespace_always_coerces).
    fabricated_paper = _make_paper(
        paper_id="p-fab",
        doi="10.0000/local.p-fab",
        sentence=(
            "Treatment with DrugX under fatigue decreased reaction time "
            "compared with placebo (n = 100, p = 0.01)."
        ),
        include_doi_in_text=False,
    ).model_copy(update={"doi_provenance": DoiProvenance.FABRICATED})
    assert fabricated_paper.doi_provenance is DoiProvenance.FABRICATED

    ingest = manager.ingest_papers("org-fab", "ws-fab", [fabricated_paper])
    assert ingest.reports[0].doi_provenance is DoiProvenance.FABRICATED
    assert ingest.reports[0].provenance_verified is False
    assert ingest.verified_claim_count == 1
    assert ingest.rejected_claim_count == 0
    assert ingest.total_claims == 1

    reloaded = manager.load_graph("org-fab", "ws-fab")
    assert [c.paper_id for c in reloaded.claims] == ["p-fab"]


def _needs_review_line(claim_id: str) -> str:
    return json.dumps(
        {
            "paper_id": "p-rv",
            "claim_id": claim_id,
            "reason": "span_not_found",
            "verbatim_text": "staged verbatim span",
            "detail": "no unique span",
        }
    )


def test_read_needs_review_empty_missing_and_unbounded(tmp_path: Path) -> None:
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org-rv", "ws-rv", "Review WS")

    # No file -> empty queue, not an error.
    assert manager.read_needs_review("org-rv", "ws-rv") == []

    ws_dir = tmp_path / "org-rv" / "ws-rv"
    review_path = ws_dir / "needs_review.jsonl"
    review_path.write_text(
        _needs_review_line("c1") + "\n\n" + _needs_review_line("c2") + "\n",
        encoding="utf-8",
    )

    items = manager.read_needs_review("org-rv", "ws-rv")
    assert [i.claim_id for i in items] == ["c1", "c2"]
    assert items[0].reason == "span_not_found"
    assert items[0].paper_id == "p-rv"

    # limit takes the tail (most recently staged) entries.
    tail = manager.read_needs_review("org-rv", "ws-rv", limit=1)
    assert [i.claim_id for i in tail] == ["c2"]

    with pytest.raises(ValueError, match="limit"):
        manager.read_needs_review("org-rv", "ws-rv", limit=0)

    # Unknown workspace fails closed.
    with pytest.raises(FileNotFoundError):
        manager.read_needs_review("org-rv", "ws-nope")


def test_read_needs_review_malformed_line_skipped(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Torn-append tolerance: malformed lines are skipped + surfaced via
    # safe_warn, matching the audit reader contract.
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org-rv", "ws-rv", "Review WS")
    ws_dir = tmp_path / "org-rv" / "ws-rv"
    (ws_dir / "needs_review.jsonl").write_text(
        _needs_review_line("c1") + "\n{corrupt}\n" + _needs_review_line("c2") + "\n",
        encoding="utf-8",
    )
    items = manager.read_needs_review("org-rv", "ws-rv")
    assert [i.claim_id for i in items] == ["c1", "c2"]
    capsys.readouterr()


def test_read_audit_log_tail_read_matches_full_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org-tail", "ws-tail", "Tail Workspace")
    for i in range(30):
        manager.record_event(
            org_id="org-tail",
            workspace_id="ws-tail",
            action="query",
            paper_count=0,
            claim_count=i,
            status="ok",
            detail=f"query-{i}",
        )

    full = manager.read_audit_log("org-tail", "ws-tail")
    assert len(full) == 31  # init + 30 queries
    assert manager.read_audit_log("org-tail", "ws-tail", limit=7) == full[-7:]
    assert manager.read_audit_log("org-tail", "ws-tail", limit=1) == full[-1:]
    # limit beyond file size returns everything.
    assert manager.read_audit_log("org-tail", "ws-tail", limit=100) == full

    # Force multi-chunk backward seeks — result must be identical.
    monkeypatch.setattr(workspace_module, "_AUDIT_TAIL_CHUNK_SIZE", 256)
    assert manager.read_audit_log("org-tail", "ws-tail", limit=7) == full[-7:]
    assert manager.read_audit_log("org-tail", "ws-tail", limit=30) == full[-30:]

    # Action filter still takes the full-scan path.
    manager.record_event(
        org_id="org-tail",
        workspace_id="ws-tail",
        action="export",
        paper_count=0,
        claim_count=0,
        status="ok",
        detail="export-1",
    )
    exports = manager.read_audit_log("org-tail", "ws-tail", action="export")
    assert [e.detail for e in exports] == ["export-1"]


def test_read_audit_log_tolerates_torn_and_malformed_lines(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org-torn", "ws-torn", "Torn Workspace")
    audit_path = tmp_path / "org-torn" / "ws-torn" / "audit.jsonl"

    # Simulate a crash mid-append: partial JSON, no trailing newline.
    with audit_path.open("ab") as handle:
        handle.write(b'{"torn": tru')
    events = manager.read_audit_log("org-torn", "ws-torn")
    assert [e.action for e in events] == ["init"]

    # The next append repairs the torn tail (append_jsonl writes a
    # newline first), so e2 lands as its own valid line — only the torn
    # fragment itself is skipped on read.
    e2 = manager.record_event(
        org_id="org-torn",
        workspace_id="ws-torn",
        action="query",
        paper_count=0,
        claim_count=1,
        status="ok",
        detail="after-torn",
    )
    events = manager.read_audit_log("org-torn", "ws-torn")
    assert [e.action for e in events] == ["init", "query"]
    assert events[-1] == e2
    capsys.readouterr()  # drain safe_warn stderr noise


def test_needs_review_resolve_and_queue_retention(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from scigraph.models import ReviewResolutionStatus

    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org-nr", "ws-nr", "Review Workspace")
    ws_dir = tmp_path / "org-nr" / "ws-nr"
    review_path = ws_dir / "needs_review.jsonl"
    review_path.write_text(
        json.dumps(
            {
                "paper_id": "p1",
                "claim_id": "c1",
                "reason": "span_not_found",
                "verbatim_text": "span one",
                "detail": "",
            }
        )
        + "\n"
        + json.dumps(
            {
                "paper_id": "p1",
                "claim_id": "c2",
                "reason": "span_ambiguous",
                "verbatim_text": "span two",
                "detail": "",
            }
        )
        + "\n",
        encoding="utf-8",
    )

    pending = manager.read_needs_review("org-nr", "ws-nr")
    assert [i.claim_id for i in pending] == ["c1", "c2"]

    resolution, created = manager.resolve_needs_review(
        "org-nr",
        "ws-nr",
        paper_id="p1",
        claim_id="c1",
        status=ReviewResolutionStatus.ACCEPTED,
        note="checked",
        actor="tester",
    )
    assert created is True
    assert resolution.status == ReviewResolutionStatus.ACCEPTED

    pending = manager.read_needs_review("org-nr", "ws-nr")
    assert [i.claim_id for i in pending] == ["c2"]
    everything = manager.read_needs_review("org-nr", "ws-nr", include_resolved=True)
    assert [i.claim_id for i in everything] == ["c1", "c2"]

    # Idempotent same-status resolve returns the existing record.
    again, created_again = manager.resolve_needs_review(
        "org-nr",
        "ws-nr",
        paper_id="p1",
        claim_id="c1",
        status=ReviewResolutionStatus.ACCEPTED,
    )
    assert created_again is False
    assert again.resolution_id == resolution.resolution_id

    with pytest.raises(KeyError, match="No staged review item"):
        manager.resolve_needs_review(
            "org-nr",
            "ws-nr",
            paper_id="p1",
            claim_id="missing",
            status=ReviewResolutionStatus.DISMISSED,
        )

    events = manager.read_audit_log("org-nr", "ws-nr", action="needs_review_resolve")
    assert len(events) == 1
    assert events[0].actor == "tester"

    # Retention bound: over-cap queue trims to the newest keep-lines.
    monkeypatch.setattr(workspace_module, "_REVIEW_QUEUE_MAX_LINES", 4)
    monkeypatch.setattr(workspace_module, "_REVIEW_QUEUE_KEEP_LINES", 2)
    review_path.write_text(
        "".join(
            json.dumps({"paper_id": "p", "claim_id": f"k{i}",
                        "reason": "span_not_found", "verbatim_text": "s",
                        "detail": ""}) + "\n"
            for i in range(5)
        ),
        encoding="utf-8",
    )
    manager._trim_jsonl_tail(review_path)
    kept = review_path.read_text(encoding="utf-8").splitlines()
    assert len(kept) == 2
    assert json.loads(kept[-1])["claim_id"] == "k4"


def test_init_workspace_concurrent_race_single_winner(tmp_path: Path) -> None:
    """Two threads racing init_workspace: exactly one wins, loser gets FileExistsError."""
    manager = WorkspaceManager(tmp_path / "ws-root")
    results: list[str] = []
    errors: list[BaseException] = []

    def _init() -> None:
        try:
            manager.init_workspace("org-race", "ws-race", "Race WS")
            results.append("ok")
        except FileExistsError:
            results.append("exists")
        except BaseException as exc:  # noqa: BLE001 - surface unexpected errors
            errors.append(exc)

    threads = [threading.Thread(target=_init) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)

    assert not errors
    assert sorted(results) == ["exists", "exists", "exists", "ok"]
    # Workspace is fully usable afterwards.
    config = manager.get_workspace("org-race", "ws-race")
    assert config.name == "Race WS"


def test_experiment_run_record_read_and_replication(tmp_path: Path) -> None:
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org-exp", "ws-exp", "Experiment Workspace")

    # Missing log reads as empty.
    assert manager.read_experiment_runs("org-exp", "ws-exp") == []

    run_a = manager.record_experiment_run(
        "org-exp",
        "ws-exp",
        experiment_id="exp-0001",
        contradiction_id="contra-0001",
        outcome=ExperimentRunOutcome.SUPPORTED,
        note="first replication",
        evidence_ref="10.5555/rep.001",
        actor="tester",
    )
    assert run_a.run_id.startswith("run-")
    assert run_a.actor == "tester"

    manager.record_experiment_run(
        "org-exp",
        "ws-exp",
        experiment_id="exp-0001",
        contradiction_id="contra-0001",
        outcome=ExperimentRunOutcome.REFUTED,
    )
    manager.record_experiment_run(
        "org-exp",
        "ws-exp",
        experiment_id="exp-0002",
        contradiction_id="contra-0002",
        outcome=ExperimentRunOutcome.INCONCLUSIVE,
    )

    runs = manager.read_experiment_runs("org-exp", "ws-exp")
    assert len(runs) == 3
    filtered = manager.read_experiment_runs(
        "org-exp", "ws-exp", experiment_id="exp-0001"
    )
    assert len(filtered) == 2

    summary = manager.experiment_replication_summary(runs)
    assert summary["exp-0001"].status.value == "contested"
    assert summary["exp-0001"].runs == 2
    assert summary["exp-0001"].supported == 1
    assert summary["exp-0001"].refuted == 1
    assert summary["exp-0002"].status.value == "inconclusive"

    events = manager.read_audit_log("org-exp", "ws-exp", action="experiment_run")
    assert len(events) == 3


def test_experiment_run_log_tolerates_malformed_lines(tmp_path: Path) -> None:
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org-exp", "ws-exp", "Experiment Workspace")
    ws_dir = tmp_path / "org-exp" / "ws-exp"
    (ws_dir / "experiment_runs.jsonl").write_text(
        '{"run_id": "run-x", "timestamp_utc": "t", "org_id": "org-exp",'
        ' "workspace_id": "ws-exp", "experiment_id": "exp-0001",'
        ' "contradiction_id": "contra-0001", "outcome": "supported"}\n'
        "not-json\n",
        encoding="utf-8",
    )
    runs = manager.read_experiment_runs("org-exp", "ws-exp")
    assert len(runs) == 1
    assert runs[0].experiment_id == "exp-0001"


def test_ingest_attaches_deterministic_quality_signals(tmp_path: Path) -> None:
    """EXP-E: design phrases in full_text become Paper.quality_signals."""
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org-quality", "ws-quality", "Quality WS")

    paper = _make_paper(
        paper_id="p-rct",
        doi="10.5555/quality.001",
        sentence=(
            "In this randomized controlled trial, Treatment with Metformin "
            "under normoxia decreased blood glucose compared with placebo "
            "(mean diff -1.2 mmol/L; n = 80, p < 0.01)."
        ),
    )
    result = manager.ingest_papers("org-quality", "ws-quality", [paper])
    assert result.reports[0].admitted

    reloaded = manager.load_graph("org-quality", "ws-quality")
    stored = next(p for p in reloaded.papers if p.paper_id == "p-rct")
    assert stored.quality_signals is not None
    assert stored.quality_signals.study_design is not None
    assert (
        stored.quality_signals.study_design.value
        == "randomized_controlled_trial"
    )
    assert stored.quality_signals.study_design_evidence is not None
    assert "randomized controlled trial" in stored.full_text


def test_ingest_without_design_label_leaves_signals_none(tmp_path: Path) -> None:
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org-quality", "ws-plain", "Plain WS")

    paper = _make_paper(
        paper_id="p-plain",
        doi="10.5555/plain.001",
        sentence=(
            "Treatment with Metformin under normoxia decreased blood glucose "
            "compared with placebo (mean diff -1.2 mmol/L; n = 80, p < 0.01)."
        ),
    )
    manager.ingest_papers("org-quality", "ws-plain", [paper])

    reloaded = manager.load_graph("org-quality", "ws-plain")
    stored = next(p for p in reloaded.papers if p.paper_id == "p-plain")
    assert stored.quality_signals is None


def test_ingest_commit_failure_records_error_audit_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # protects=audit completeness: every pre-commit ingest failure — not
    # just ValueError rejections — must leave an error audit event;
    # fails_when=the except narrows back to ValueError and a store/commit
    # error propagates with no audit trail; why_new=the audit boundary
    # only caught ValueError; seam=monkeypatch batch_transaction to raise
    # RuntimeError inside the commit block; no_claim=does not cover
    # post-commit failures (deliberately outside — the mutation already
    # persisted, so an "error" event would misreport it).
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org-audit-fail", "ws-audit-fail", "Audit Fail WS")

    paper = _make_paper(
        paper_id="p-commit-fail",
        doi="10.5555/commit.fail",
        sentence=(
            "Treatment with Metformin under normoxia decreased blood glucose "
            "compared with placebo (n = 80, p < 0.01)."
        ),
    )

    def _boom(self: GraphSQLiteStore) -> NoReturn:
        raise RuntimeError("disk on fire")

    monkeypatch.setattr("graph.store.GraphSQLiteStore.batch_transaction", _boom)
    with pytest.raises(RuntimeError, match="disk on fire"):
        manager.ingest_papers("org-audit-fail", "ws-audit-fail", [paper])

    events = manager.read_audit_log(
        "org-audit-fail", "ws-audit-fail", action="ingest"
    )
    assert len(events) == 1
    assert events[0].status == "error"
    assert "Ingest failed: disk on fire" in events[0].detail
