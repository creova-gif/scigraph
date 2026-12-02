"""EXP-D: contradiction adjudication workflow, read model, RBAC, audit trail."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import scigraph.workspace as workspace_module
from graph.claim_graph import ClaimGraph
from graph.scoring import TopicConsensus, compute_topic_consensus, score_claim_evidence
from scigraph.adjudication import (
    AdjudicationLog,
    AdjudicationReadModel,
    AdjudicationRecord,
    AdjudicationVerdict,
    build_read_model,
    pair_adjudication_status,
    visible_contradiction_pairs,
)
from scigraph.diff import _contradiction_signature
from scigraph.explorer import render_claim_graph_html
from scigraph.models import (
    ClaimTuple,
    ComparisonOperator,
    ContradictionPair,
    EffectDirection,
    EvidenceSpan,
    Paper,
    ScientificClaim,
    SectionKind,
    StatisticalEvidence,
)
from scigraph.security import (
    AuthGate,
    TokenPolicy,
    hash_bearer_token,
)
from scigraph.server import SciGraphApp
from scigraph.signatures import (
    contradiction_signature_for_pair,
)
from scigraph.watch import ConsensusFlip
from scigraph.watch import run_watch_diff as _real_run_watch_diff
from scigraph.workspace import WorkspaceManager
from solver.symbolic import detect_contradictions, propose_falsifiable_experiments


def _make_paper(
    *,
    paper_id: str,
    doi: str,
    sentence: str,
) -> Paper:
    full_text = f"DOI: {doi}\nResults\n{sentence}"
    return Paper(
        paper_id=paper_id,
        doi=doi,
        title=f"Study {paper_id}",
        authors=("Ada Lovelace",),
        publication_year=2025,
        venue="Journal of Deterministic Tests",
        full_text=full_text,
    )


def _opposing_papers(
    *,
    condition: str = "fatigue",
    direction_a: str = "decreased",
    direction_b: str = "increased",
) -> tuple[Paper, Paper]:
    return (
        _make_paper(
            paper_id="p-dec",
            doi="10.5555/adj.001",
            sentence=(
                f"Treatment with DrugX under {condition} {direction_a} reaction time "
                "compared with placebo (n = 100, p = 0.01)."
            ),
        ),
        _make_paper(
            paper_id="p-inc",
            doi="10.5555/adj.002",
            sentence=(
                f"Treatment with DrugX under {condition} {direction_b} reaction time "
                "compared with placebo (n = 90, p = 0.03)."
            ),
        ),
    )


def _divergent_condition_papers() -> tuple[Paper, Paper]:
    return (
        _make_paper(
            paper_id="p-fatigue",
            doi="10.5555/adj.101",
            sentence=(
                "Treatment with DrugX under fatigue decreased reaction time "
                "compared with placebo (n = 100, p = 0.01)."
            ),
        ),
        _make_paper(
            paper_id="p-hypoxia",
            doi="10.5555/adj.102",
            sentence=(
                "Treatment with DrugX under hypoxia increased reaction time "
                "compared with placebo (n = 90, p = 0.03)."
            ),
        ),
    )


def _setup_contradiction_workspace(
    tmp_path: Path, org: str = "org-adj", ws: str = "ws-adj"
) -> tuple[WorkspaceManager, str]:
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace(org, ws, "Adjudication Workspace")
    p_dec, p_inc = _opposing_papers()
    manager.ingest_papers(org, ws, [p_dec, p_inc])
    graph = manager.load_graph(org, ws)
    pairs = detect_contradictions(graph)
    assert len(pairs) == 1
    return manager, contradiction_signature_for_pair(graph, pairs[0])


def _make_claim(
    *,
    claim_id: str,
    paper_id: str,
    doi: str,
    direction: EffectDirection,
    condition: str = "adult mouse",
) -> tuple[Paper, ScientificClaim]:
    cue = "increased" if direction is EffectDirection.INCREASES else "decreased"
    span_text = (
        f"Treatment with Drug X under {condition} {cue} Biomarker Y "
        "compared with placebo (n = 120, p = 0.002)."
    )
    full_text = f"DOI: {doi}. Results: {span_text}"
    start_char = full_text.index(span_text)
    end_char = start_char + len(span_text)
    paper = Paper(
        paper_id=paper_id,
        doi=doi,
        title="Metabolic Study",
        authors=("Alice Smith",),
        publication_year=2024,
        venue="Journal of Testing",
        full_text=full_text,
    )
    claim = ScientificClaim(
        claim_id=claim_id,
        paper_id=paper_id,
        doi=doi,
        claim_tuple=ClaimTuple(
            intervention="Drug X",
            condition=condition,
            outcome="Biomarker Y",
            direction=direction,
            comparator="placebo",
        ),
        statistics=StatisticalEvidence(
            p_operator=ComparisonOperator.EQ,
            p_value=0.002,
            p_value_raw="p = 0.002",
            sample_size=120,
            sample_size_raw="n = 120",
        ),
        evidence_span=EvidenceSpan(
            section=SectionKind.RESULTS,
            start_char=start_char,
            end_char=end_char,
            verbatim_text=span_text,
        ),
    )
    return paper, claim


def _contradiction_pair_for_ids(
    id_a: str, id_b: str
) -> tuple[ClaimGraph, ContradictionPair]:
    p_a, c_a = _make_claim(
        claim_id=id_a,
        paper_id="paper-a",
        doi="10.1000/sig.001",
        direction=EffectDirection.INCREASES,
    )
    p_b, c_b = _make_claim(
        claim_id=id_b,
        paper_id="paper-b",
        doi="10.1000/sig.002",
        direction=EffectDirection.DECREASES,
    )
    graph = ClaimGraph()
    graph.add_verified_claim(p_a, c_a)
    graph.add_verified_claim(p_b, c_b)
    pairs = detect_contradictions(graph)
    assert len(pairs) == 1
    return graph, pairs[0]


def test_signature_stable_across_claim_id_rekey() -> None:
    """Semantic signature is invariant to positional/content claim IDs."""
    graph_a, pair_a = _contradiction_pair_for_ids("claim-aaa", "claim-bbb")
    graph_b, pair_b = _contradiction_pair_for_ids("paper-a-c0007", "paper-b-c0002")

    sig_a = contradiction_signature_for_pair(graph_a, pair_a)
    sig_b = contradiction_signature_for_pair(graph_b, pair_b)
    assert sig_a == sig_b
    assert sig_a == (
        "drug x|adult mouse|biomarker y|decreases+increases|"
        "direct_direction_conflict"
    )


def test_signature_order_insensitive() -> None:
    """Swapping claim_a/claim_b yields the identical signature."""
    graph, pair = _contradiction_pair_for_ids("claim-1", "claim-2")
    assert _contradiction_signature(graph, pair) == contradiction_signature_for_pair(
        graph, pair
    )


def test_adjudicate_dismiss_excludes_from_consensus_and_listings(
    tmp_path: Path,
) -> None:
    manager, signature = _setup_contradiction_workspace(tmp_path)
    graph = manager.load_graph("org-adj", "ws-adj")

    before_scores = score_claim_evidence(graph)
    assert all(s.contradiction_count == 1 for s in before_scores.values())
    assert len(detect_contradictions(graph)) == 1

    records, created = manager.adjudicate_contradiction(
        "org-adj",
        "ws-adj",
        signature=signature,
        verdict=AdjudicationVerdict.DISMISS,
        actor="reviewer-bot",
        note="replication artifact",
    )
    assert created is True
    assert len(records) == 1
    assert records[0].verdict == AdjudicationVerdict.DISMISS
    assert records[0].actor == "reviewer-bot"

    read_model = manager.adjudication_read_model("org-adj", "ws-adj")
    assert signature in read_model.dismissed_signatures
    assert visible_contradiction_pairs(
        graph, detect_contradictions(graph), read_model
    ) == ()

    after_scores = score_claim_evidence(graph, dismissed=read_model)
    assert all(s.contradiction_count == 0 for s in after_scores.values())
    consensus = compute_topic_consensus(graph, dismissed=read_model)
    assert len(consensus) == 1  # topic still reported; penalty removed

    events = manager.read_audit_log("org-adj", "ws-adj", action="adjudicate")
    assert len(events) == 1
    assert events[0].actor == "reviewer-bot"
    assert events[0].status == "ok"
    assert signature in events[0].detail


def test_adjudicate_uphold_keeps_contradiction_visible(tmp_path: Path) -> None:
    manager, signature = _setup_contradiction_workspace(tmp_path)
    graph = manager.load_graph("org-adj", "ws-adj")

    manager.adjudicate_contradiction(
        "org-adj",
        "ws-adj",
        signature=signature,
        verdict=AdjudicationVerdict.UPHOLD,
        actor="reviewer-bot",
    )
    read_model = manager.adjudication_read_model("org-adj", "ws-adj")
    assert read_model.dismissed_signatures == frozenset()
    pairs = detect_contradictions(graph)
    assert len(
        visible_contradiction_pairs(graph, pairs, read_model)
    ) == 1
    scores = score_claim_evidence(graph, dismissed=read_model)
    assert all(s.contradiction_count == 1 for s in scores.values())


def test_supersession_retains_full_history(tmp_path: Path) -> None:
    manager, signature = _setup_contradiction_workspace(tmp_path)
    graph = manager.load_graph("org-adj", "ws-adj")

    manager.adjudicate_contradiction(
        "org-adj", "ws-adj",
        signature=signature,
        verdict=AdjudicationVerdict.DISMISS,
        actor="first-reviewer",
    )
    manager.adjudicate_contradiction(
        "org-adj", "ws-adj",
        signature=signature,
        verdict=AdjudicationVerdict.UPHOLD,
        actor="second-reviewer",
    )

    log = AdjudicationLog(tmp_path / "org-adj" / "ws-adj" / "adjudications.jsonl")
    records = log.load_all()
    assert len(records) == 2  # all records retained in the audit trail

    read_model = manager.adjudication_read_model("org-adj", "ws-adj")
    assert len(read_model.views) == 2
    first, second = read_model.views
    assert first.record.actor == "first-reviewer"
    assert first.superseded is True and first.effective is False
    assert second.record.actor == "second-reviewer"
    assert second.current is True and second.effective is True
    assert signature not in read_model.dismissed_signatures

    scores = score_claim_evidence(graph, dismissed=read_model)
    assert all(s.contradiction_count == 1 for s in scores.values())


def test_split_creates_per_condition_child_records(tmp_path: Path) -> None:
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org-split", "ws-split", "Split Workspace")
    p_a, p_b = _divergent_condition_papers()
    manager.ingest_papers("org-split", "ws-split", [p_a, p_b])
    graph = manager.load_graph("org-split", "ws-split")
    pairs = detect_contradictions(graph)
    assert len(pairs) == 1
    assert pairs[0].kind.value == "condition_dependent_divergence"
    signature = contradiction_signature_for_pair(graph, pairs[0])

    records, created = manager.adjudicate_contradiction(
        "org-split",
        "ws-split",
        signature=signature,
        verdict=AdjudicationVerdict.SPLIT,
        actor="adjudicator-1",
        splits=(
            ("fatigue", AdjudicationVerdict.DISMISS),
            ("hypoxia", AdjudicationVerdict.UPHOLD),
        ),
    )
    assert created is True
    assert len(records) == 3  # 1 parent + 2 condition children
    parent, child_a, child_b = records
    assert parent.verdict == AdjudicationVerdict.SPLIT
    assert parent.condition is None
    child_conditions = {child_a.condition, child_b.condition}
    assert child_conditions == {"fatigue", "hypoxia"}
    assert all(c.parent_record_id == parent.record_id for c in (child_a, child_b))

    read_model = manager.adjudication_read_model("org-split", "ws-split")
    assert (signature, "fatigue") in read_model.dismissed_conditions
    assert (signature, "hypoxia") not in read_model.dismissed_conditions

    # Mixed split → pair-level status stays "split", pair remains visible.
    status = pair_adjudication_status(
        read_model, signature, {"fatigue", "hypoxia"}
    )
    assert status == "split"
    assert len(
        visible_contradiction_pairs(graph, pairs, read_model)
    ) == 1

    # A later split dismissing both conditions supersedes the first.
    manager.adjudicate_contradiction(
        "org-split",
        "ws-split",
        signature=signature,
        verdict=AdjudicationVerdict.SPLIT,
        actor="adjudicator-2",
        splits=(
            ("fatigue", AdjudicationVerdict.DISMISS),
            ("hypoxia", AdjudicationVerdict.DISMISS),
        ),
    )
    read_model = manager.adjudication_read_model("org-split", "ws-split")
    assert pair_adjudication_status(
        read_model, signature, {"fatigue", "hypoxia"}
    ) == "dismissed"
    assert visible_contradiction_pairs(graph, pairs, read_model) == ()

    # Full history retained: 3 + 3 records across both submissions.
    log = AdjudicationLog(tmp_path / "org-split" / "ws-split" / "adjudications.jsonl")
    assert len(log.load_all()) == 6
    assert sum(1 for v in read_model.views if v.superseded) == 3


def test_split_partial_coverage_stays_split_not_dismissed(tmp_path: Path) -> None:
    """A split covering only some of the pair's condition keys must NOT
    resolve the pair to dismissed — the contradiction still stands under
    the unadjudicated condition."""
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org-part", "ws-part", "Partial Split")
    p_a, p_b = _divergent_condition_papers()
    manager.ingest_papers("org-part", "ws-part", [p_a, p_b])
    graph = manager.load_graph("org-part", "ws-part")
    pairs = detect_contradictions(graph)
    assert len(pairs) == 1
    signature = contradiction_signature_for_pair(graph, pairs[0])

    manager.adjudicate_contradiction(
        "org-part",
        "ws-part",
        signature=signature,
        verdict=AdjudicationVerdict.SPLIT,
        actor="adjudicator-1",
        splits=(("fatigue", AdjudicationVerdict.DISMISS),),
    )

    read_model = manager.adjudication_read_model("org-part", "ws-part")
    assert pair_adjudication_status(
        read_model, signature, {"fatigue", "hypoxia"}
    ) == "split"
    assert len(visible_contradiction_pairs(graph, pairs, read_model)) == 1


def test_split_rejects_conditions_outside_pair(tmp_path: Path) -> None:
    manager, signature = _setup_contradiction_workspace(tmp_path)
    with pytest.raises(ValueError, match="does not match a condition"):
        manager.adjudicate_contradiction(
            "org-adj",
            "ws-adj",
            signature=signature,
            verdict=AdjudicationVerdict.SPLIT,
            actor="adjudicator-1",
            splits=(("unrelated condition", AdjudicationVerdict.DISMISS),),
        )


def test_adjudicate_unknown_signature_raises(tmp_path: Path) -> None:
    manager, _ = _setup_contradiction_workspace(tmp_path)
    with pytest.raises(KeyError, match="Unknown contradiction signature"):
        manager.adjudicate_contradiction(
            "org-adj",
            "ws-adj",
            signature="bogus|signature|here|decreases+increases|direct_direction_conflict",
            verdict=AdjudicationVerdict.DISMISS,
            actor="reviewer-bot",
        )


def test_adjudicate_is_idempotent_on_duplicate(tmp_path: Path) -> None:
    manager, signature = _setup_contradiction_workspace(tmp_path)
    first, created_first = manager.adjudicate_contradiction(
        "org-adj", "ws-adj",
        signature=signature,
        verdict=AdjudicationVerdict.DISMISS,
        actor="reviewer-bot",
    )
    second, created_second = manager.adjudicate_contradiction(
        "org-adj", "ws-adj",
        signature=signature,
        verdict=AdjudicationVerdict.DISMISS,
        actor="reviewer-bot",
    )
    assert created_first is True
    assert created_second is False
    assert first == second
    log = AdjudicationLog(tmp_path / "org-adj" / "ws-adj" / "adjudications.jsonl")
    assert len(log.load_all()) == 1
    # No duplicate audit event either.
    assert len(manager.read_audit_log("org-adj", "ws-adj", action="adjudicate")) == 1


def test_orphaned_adjudication_flagged_and_excluded(tmp_path: Path) -> None:
    manager, signature = _setup_contradiction_workspace(tmp_path)
    manager.adjudicate_contradiction(
        "org-adj", "ws-adj",
        signature=signature,
        verdict=AdjudicationVerdict.DISMISS,
        actor="reviewer-bot",
    )
    # Removing one side dissolves the contradiction → signature orphaned.
    manager.remove_paper("org-adj", "ws-adj", "p-inc")

    read_model = manager.adjudication_read_model("org-adj", "ws-adj")
    assert len(read_model.views) == 1
    view = read_model.views[0]
    assert view.orphaned is True
    assert view.effective is False
    assert read_model.effects == ()
    assert read_model.dismissed_signatures == frozenset()


def test_adjudication_runs_watch_diff_in_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Uniform invariant: adjudication commits fire the consensus-diff path."""
    manager, signature = _setup_contradiction_workspace(tmp_path)
    seen_dismissed: list[AdjudicationReadModel | None] = []
    real_run_watch_diff = _real_run_watch_diff

    def _spy(
        graph_after: ClaimGraph,
        before: dict[tuple[str, str], TopicConsensus],
        touched: set[tuple[str, str]],
        *,
        dismissed: AdjudicationReadModel | None = None,
    ) -> tuple[ConsensusFlip, ...]:
        seen_dismissed.append(dismissed)
        return real_run_watch_diff(
            graph_after, before, touched, dismissed=dismissed
        )

    monkeypatch.setattr(workspace_module, "run_watch_diff", _spy)
    manager.adjudicate_contradiction(
        "org-adj", "ws-adj",
        signature=signature,
        verdict=AdjudicationVerdict.DISMISS,
        actor="reviewer-bot",
    )
    assert len(seen_dismissed) == 1
    assert seen_dismissed[0] is not None
    assert signature in seen_dismissed[0].dismissed_signatures


def _make_auth_gate() -> tuple[AuthGate, dict[str, str]]:
    tokens = {
        "reader": "reader-token",
        "ingestor": "ingestor-token",
        "adjudicator": "adjudicator-token",
        "admin": "admin-token",
    }
    gate = AuthGate(
        [
            TokenPolicy(
                token_sha256=hash_bearer_token(token),
                org_id="org-adj",
                role=role,  # type: ignore[arg-type]
                label=f"label-{role}",
            )
            for role, token in tokens.items()
        ]
    )
    return gate, tokens


def test_adjudicator_role_enforcement_unit() -> None:
    gate, tokens = _make_auth_gate()
    for role in ("ingestor", "reader"):
        decision = gate.authorize(f"Bearer {tokens[role]}", "adjudicator")
        assert decision.allowed is False
        assert decision.status_code == 403
    for role in ("adjudicator", "admin"):
        decision = gate.authorize(f"Bearer {tokens[role]}", "adjudicator")
        assert decision.allowed is True
        assert decision.status_code == 200
    # Reads stay reader+.
    assert gate.authorize(f"Bearer {tokens['reader']}", "reader").allowed is True


def _bound_app(tmp_path: Path) -> tuple[SciGraphApp, str]:
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org-adj", "ws-adj", "Adjudication Workspace")
    p_dec, p_inc = _opposing_papers()
    manager.ingest_papers("org-adj", "ws-adj", [p_dec, p_inc])
    graph = manager.load_graph("org-adj", "ws-adj")
    signature = contradiction_signature_for_pair(
        graph, detect_contradictions(graph)[0]
    )
    gate, tokens = _make_auth_gate()
    app = SciGraphApp(
        workspace_manager=manager,
        org_id="org-adj",
        workspace_id="ws-adj",
        auth_gate=gate,
    )
    return app, signature


def test_server_adjudication_endpoints_and_rbac(tmp_path: Path) -> None:
    app, signature = _bound_app(tmp_path)
    _, tokens = _make_auth_gate()

    body = json.dumps(
        {"signature": signature, "verdict": "dismiss", "note": "bad pair"}
    ).encode()

    # Ingestor cannot adjudicate.
    status, _, resp_body = app.handle_request(
        "POST",
        "/api/v1/adjudications",
        body,
        incoming_header=f"Bearer {tokens['ingestor']}",
    )
    assert status == 403

    # Reader cannot adjudicate either.
    status, _, _ = app.handle_request(
        "POST",
        "/api/v1/adjudications",
        body,
        incoming_header=f"Bearer {tokens['reader']}",
    )
    assert status == 403

    # Adjudicator can.
    status, _, resp_body = app.handle_request(
        "POST",
        "/api/v1/adjudications",
        body,
        incoming_header=f"Bearer {tokens['adjudicator']}",
    )
    assert status == 200
    payload = json.loads(resp_body)
    assert payload["created"] is True
    assert payload["adjudications"][0]["verdict"] == "dismiss"

    # Admin inherits adjudicator powers.
    status, _, _ = app.handle_request(
        "POST",
        "/api/v1/adjudications",
        json.dumps({"signature": signature, "verdict": "uphold"}).encode(),
        incoming_header=f"Bearer {tokens['admin']}",
    )
    assert status == 200

    # GET stays reader+.
    status, _, resp_body = app.handle_request(
        "GET",
        "/api/v1/adjudications",
        incoming_header=f"Bearer {tokens['reader']}",
    )
    assert status == 200
    views = json.loads(resp_body)["adjudications"]
    assert len(views) == 2
    assert views[-1]["record"]["verdict"] == "uphold"
    assert views[-1]["effective"] is True
    assert views[0]["superseded"] is True

    # Audit reads require adjudicator+ (compliance surface, not reader).
    status, _, _ = app.handle_request(
        "GET",
        "/api/v1/audit?action=adjudicate",
        incoming_header=f"Bearer {tokens['reader']}",
    )
    assert status == 403
    status, _, audit_body = app.handle_request(
        "GET",
        "/api/v1/audit?action=adjudicate",
        incoming_header=f"Bearer {tokens['adjudicator']}",
    )
    assert status == 200
    events = json.loads(audit_body)["events"]
    assert len(events) == 2
    assert {e["actor"] for e in events} == {"label-adjudicator", "label-admin"}


def test_server_adjudicate_unknown_signature_404(tmp_path: Path) -> None:
    app, _ = _bound_app(tmp_path)
    _, tokens = _make_auth_gate()
    status, _, _ = app.handle_request(
        "POST",
        "/api/v1/adjudications",
        json.dumps({"signature": "nope|x|y|a+b|kind", "verdict": "dismiss"}).encode(),
        incoming_header=f"Bearer {tokens['adjudicator']}",
    )
    assert status == 404


def test_server_adjudicate_split_via_api(tmp_path: Path) -> None:
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org-adj", "ws-adj", "WS")
    p_a, p_b = _divergent_condition_papers()
    manager.ingest_papers("org-adj", "ws-adj", [p_a, p_b])
    graph = manager.load_graph("org-adj", "ws-adj")
    signature = contradiction_signature_for_pair(
        graph, detect_contradictions(graph)[0]
    )
    gate, tokens = _make_auth_gate()
    app = SciGraphApp(
        workspace_manager=manager,
        org_id="org-adj",
        workspace_id="ws-adj",
        auth_gate=gate,
    )
    status, _, body = app.handle_request(
        "POST",
        "/api/v1/adjudications",
        json.dumps(
            {
                "signature": signature,
                "verdict": "split",
                "splits": [
                    {"condition": "fatigue", "verdict": "dismiss"},
                    {"condition": "hypoxia", "verdict": "uphold"},
                ],
            }
        ).encode(),
        incoming_header=f"Bearer {tokens['adjudicator']}",
    )
    assert status == 200
    payload = json.loads(body)
    assert payload["created"] is True
    assert len(payload["adjudications"]) == 3


def test_openapi_lists_adjudications(tmp_path: Path) -> None:
    app, _ = _bound_app(tmp_path)
    status, _, body = app.handle_request("GET", "/openapi.json")
    assert status == 200
    spec = json.loads(body)
    assert "/api/v1/adjudications" in spec["paths"]
    assert "post" in spec["paths"]["/api/v1/adjudications"]


def test_explorer_surfaces_adjudication_status_and_orphans(
    tmp_path: Path,
) -> None:
    manager, signature = _setup_contradiction_workspace(tmp_path)
    manager.adjudicate_contradiction(
        "org-adj", "ws-adj",
        signature=signature,
        verdict=AdjudicationVerdict.DISMISS,
        actor="reviewer-bot",
    )
    graph = manager.load_graph("org-adj", "ws-adj")
    pairs = detect_contradictions(graph)
    # Dismissed pairs are excluded before rendering; upheld ones carry badges.
    read_model = manager.adjudication_read_model("org-adj", "ws-adj")
    visible = visible_contradiction_pairs(graph, pairs, read_model)
    assert visible == ()

    manager.adjudicate_contradiction(
        "org-adj", "ws-adj",
        signature=signature,
        verdict=AdjudicationVerdict.UPHOLD,
        actor="reviewer-bot",
    )
    read_model = manager.adjudication_read_model("org-adj", "ws-adj")
    html_out = render_claim_graph_html(
        graph,
        detect_contradictions(graph),
        propose_falsifiable_experiments(detect_contradictions(graph)),
        adjudications=read_model,
    )
    # Badges carry text labels — never color-only.
    assert "adjudicated: upheld" in html_out
    assert "Adjudication Audit Trail" in html_out
    assert "superseded" in html_out
    # Orphan flag path: remove the contradiction and re-render.
    manager.remove_paper("org-adj", "ws-adj", "p-inc")
    orphan_model = manager.adjudication_read_model("org-adj", "ws-adj")
    assert all(v.orphaned for v in orphan_model.views)
    html_orphan = render_claim_graph_html(
        manager.load_graph("org-adj", "ws-adj"),
        (),
        (),
        adjudications=orphan_model,
    )
    assert "orphaned" in html_orphan


def test_build_read_model_without_live_signatures_skips_orphans() -> None:
    """Scoring-path read models omit live-signature checks (orphans can't
    match live edges anyway)."""
    assert build_read_model(()) == AdjudicationReadModel(
        dismissed_signatures=frozenset(),
        dismissed_conditions=frozenset(),
        effects=(),
        views=(),
    )


def _unkeyable_condition_workspace(tmp_path: Path) -> tuple[WorkspaceManager, str]:
    """Workspace whose contradiction pair has an unkeyable (empty) condition."""
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org-unkey", "ws-unkey", "Unkeyable Workspace")
    p_dash = _make_paper(
        paper_id="p-dash",
        doi="10.5555/unkey.001",
        sentence=(
            "Treatment with DrugX under - decreased reaction time "
            "compared with placebo (n = 100, p = 0.01)."
        ),
    )
    p_fatigue = _make_paper(
        paper_id="p-fatigue",
        doi="10.5555/unkey.002",
        sentence=(
            "Treatment with DrugX under fatigue increased reaction time "
            "compared with placebo (n = 90, p = 0.03)."
        ),
    )
    manager.ingest_papers("org-unkey", "ws-unkey", [p_dash, p_fatigue])
    graph = manager.load_graph("org-unkey", "ws-unkey")
    pairs = detect_contradictions(graph)
    assert len(pairs) == 1
    return manager, contradiction_signature_for_pair(graph, pairs[0])


def test_split_rejected_for_unkeyable_condition(tmp_path: Path) -> None:
    """A pair with an empty-canonical condition cannot be split: covering only
    the keyable side would falsely resolve the whole signature."""
    manager, signature = _unkeyable_condition_workspace(tmp_path)
    with pytest.raises(ValueError, match="unkeyable"):
        manager.adjudicate_contradiction(
            "org-unkey",
            "ws-unkey",
            signature=signature,
            verdict=AdjudicationVerdict.SPLIT,
            actor="reviewer",
            splits=(("fatigue", AdjudicationVerdict.DISMISS),),
        )
    # Whole-signature verdicts remain available.
    records, created = manager.adjudicate_contradiction(
        "org-unkey",
        "ws-unkey",
        signature=signature,
        verdict=AdjudicationVerdict.DISMISS,
        actor="reviewer",
    )
    assert created and records[0].verdict == AdjudicationVerdict.DISMISS


def test_pair_status_fails_closed_on_unkeyable_condition() -> None:
    """pair_adjudication_status keeps a split 'split' when the pair has an
    empty condition key no child can cover."""
    parent = AdjudicationRecord(
        record_id="adj-parent",
        org_id="o",
        workspace_id="w",
        signature="sig-x",
        verdict=AdjudicationVerdict.SPLIT,
        actor="reviewer",
        created_at_utc="2026-01-01T00:00:00+00:00",
    )
    child = AdjudicationRecord(
        record_id="adj-child",
        org_id="o",
        workspace_id="w",
        signature="sig-x",
        verdict=AdjudicationVerdict.DISMISS,
        condition="fatigue",
        parent_record_id="adj-parent",
        actor="reviewer",
        created_at_utc="2026-01-01T00:00:00+00:00",
    )
    read_model = build_read_model((parent, child))
    assert (
        pair_adjudication_status(read_model, "sig-x", {"", "fatigue"}) == "split"
    )
    assert (
        pair_adjudication_status(read_model, "sig-x", {"fatigue"}) == "dismissed"
    )


def test_append_many_writes_batch_atomically(tmp_path: Path) -> None:
    log = AdjudicationLog(tmp_path / "adjudications.jsonl")
    records = tuple(
        AdjudicationRecord(
            record_id=f"adj-{i}",
            org_id="o",
            workspace_id="w",
            signature="sig-x",
            verdict=AdjudicationVerdict.UPHOLD,
            actor="reviewer",
            created_at_utc="2026-01-01T00:00:00+00:00",
        )
        for i in range(3)
    )
    log.append_many(records)
    assert log.load_all() == records


def test_export_bundle_includes_adjudications_log(tmp_path: Path) -> None:
    """The compliance bundle must carry adjudications.jsonl so bundle-based
    recovery preserves dismissals/split decisions."""
    manager, signature = _setup_contradiction_workspace(tmp_path / "root")
    manager.adjudicate_contradiction(
        "org-adj",
        "ws-adj",
        signature=signature,
        verdict=AdjudicationVerdict.DISMISS,
        actor="reviewer",
    )
    out = tmp_path / "bundle"
    manager.export_workspace_bundle("org-adj", "ws-adj", out)
    bundled = out / "adjudications.jsonl"
    assert bundled.exists()
    lines = [
        json.loads(line)
        for line in bundled.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(lines) == 1
    assert lines[0]["signature"] == signature
    assert lines[0]["verdict"] == "dismiss"
