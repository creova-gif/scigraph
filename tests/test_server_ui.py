"""Route tests for the AXIOM branded product UI (src/scigraph/ui)."""

from __future__ import annotations

import json
from pathlib import Path

from scigraph.models import Paper
from scigraph.security import AuthGate, TokenPolicy, hash_bearer_token
from scigraph.server import SciGraphApp
from scigraph.workspace import WorkspaceManager


def test_app_shell_served_at_root_and_app() -> None:
    app = SciGraphApp()
    for path in ("/", "/app"):
        status, ctype, body = app.handle_request("GET", path)
        assert status == 200
        assert ctype == "text/html; charset=utf-8"
        assert "window.SG_CTX" in body
        assert "sg-main" in body
        assert "scigraph" in body.lower()


def test_app_shell_injects_workspace_context() -> None:
    app = SciGraphApp(org_id="org-x", workspace_id="ws-y")
    _, _, body = app.handle_request("GET", "/")
    marker = "window.SG_CTX = "
    start = body.index(marker) + len(marker)
    end = body.index(";", start)
    ctx = json.loads(body[start:end])
    assert ctx["org_id"] == "org-x"
    assert ctx["workspace_id"] == "ws-y"
    assert ctx["api_version"] == "0.1.0"
    assert ctx["mode"] in {"workspace", "local"}
    assert ctx["auth_required"] is False


def test_classic_explorer_preserved() -> None:
    app = SciGraphApp()
    for path in ("/classic", "/explorer"):
        status, ctype, body = app.handle_request("GET", path)
        assert status == 200
        assert "text/html" in ctype
        assert "SciGraph" in body


def test_ui_assets_served_and_traversal_blocked() -> None:
    app = SciGraphApp()
    status, ctype, body = app.handle_request("GET", "/ui/sg.css")
    assert status == 200
    assert ctype == "text/css; charset=utf-8"
    assert "--sg-ink" in body
    assert "--sg-signal" in body

    status, ctype, body = app.handle_request("GET", "/ui/sg.js")
    assert status == 200
    assert "javascript" in ctype
    assert "sha256Hex" in body

    status, ctype, body = app.handle_request("GET", "/ui/screens.js")
    assert status == 200
    assert "screenStudio" in body or "Research Studio" in body

    status, _, _ = app.handle_request("GET", "/ui/brand/favicon.svg")
    assert status == 200

    # traversal + unknown + disallowed extensions (index.html is shell-only)
    for bad in ("/ui/../server.py", "/ui/%2e%2e/server.py", "/ui/nope.js",
                "/ui/index.html.bak", "/ui/index.html", "/ui"):
        status, _, _ = app.handle_request("GET", bad)
        assert status == 404, (bad, status)


def test_ui_design_tokens_and_honesty_contract_in_assets() -> None:
    """Content assertions: AXIOM tokens + honesty line ship in the bundle."""
    app = SciGraphApp()
    _, _, css = app.handle_request("GET", "/ui/sg.css")
    for token in ("--sg-ink:", "--sg-paper:", "--sg-signal:", "--sg-signal-text:",
                  "--sg-font-grotesk", "--sg-font-mono", "prefers-reduced-motion"):
        assert token in css
    _, _, js = app.handle_request("GET", "/ui/sg.js")
    assert "Verified source" in js or "scientific truth" in js
    assert "UNMAPPED" in js


def test_edges_and_benchmark_endpoints() -> None:
    app = SciGraphApp()
    status, ctype, body = app.handle_request("GET", "/api/v1/edges")
    assert status == 200
    assert json.loads(body)["count"] == 0

    status, ctype, body = app.handle_request("GET", "/api/v1/benchmark")
    assert status == 200
    payload = json.loads(body)
    assert payload["total_papers"] >= 1
    assert "f1_score" in payload
    assert "precision" in payload
    # Metrics slice stays additive — no audit internals leak into it.
    assert "papers" not in payload
    assert "decoys" not in payload


def test_benchmark_audit_endpoint_shape() -> None:
    """/api/v1/benchmark/audit serves the full bundle as clean JSON."""
    app = SciGraphApp()
    status, _, body = app.handle_request("GET", "/api/v1/benchmark/audit")
    assert status == 200
    payload = json.loads(body)
    assert set(payload) == {
        "metrics",
        "papers",
        "decoys",
        "reports",
        "contradictions",
        "experiments",
    }

    metrics = payload["metrics"]
    papers = payload["papers"]
    assert len(papers) == metrics["total_papers"]
    for row in papers:
        assert set(row) == {
            "paper_id",
            "doi",
            "title",
            "extraction_path",
            "true_positives",
            "false_positives",
            "false_negatives",
            "verified_claims",
            "rejected_claims",
            "review_items",
            "admitted",
        }
        assert row["extraction_path"] in ("pdf_bytes", "layout_blocks")

    # Per-paper rows are the same counts the aggregate metrics report.
    assert sum(r["true_positives"] for r in papers) == metrics["true_positives"]
    assert sum(r["false_positives"] for r in papers) == metrics["false_positives"]
    assert sum(r["false_negatives"] for r in papers) == metrics["false_negatives"]

    # Retained failure cases: one decoy result per planted adversarial claim.
    assert len(payload["decoys"]) > 0
    for decoy in payload["decoys"]:
        assert set(decoy) == {"claim_id", "paper_id", "verified", "failures"}

    # Payload is cached: a second request returns the identical body.
    _, _, body_again = app.handle_request("GET", "/api/v1/benchmark/audit")
    assert body_again == body


def test_contradictions_endpoint_shape() -> None:
    """Empty graph returns the contradictions/experiments envelope."""
    from graph.claim_graph import ClaimGraph

    app = SciGraphApp(graph=ClaimGraph())
    status, _, body = app.handle_request("GET", "/api/v1/contradictions")
    assert status == 200
    payload = json.loads(body)
    assert payload["contradictions"] == []
    assert payload["experiments"] == []


def test_auth_gate_covers_ui_pages() -> None:
    """/, /classic, /explorer and /api/* require auth; /app + /ui/* do not."""
    raw = "test-token-123"
    policy = TokenPolicy(
        token_sha256=hash_bearer_token(raw),
        org_id="org1",
        role="reader",
        label="tester",
    )
    app = SciGraphApp(auth_gate=AuthGate([policy]), org_id="org1")

    for path in (
        "/",
        "/classic",
        "/explorer",
        "/api/v1/claims",
        "/api/v1/benchmark/audit",
        "/api/v1/needs-review",
    ):
        status, _, body = app.handle_request("GET", path)
        assert status == 401, (path, status)
        assert "error" in json.loads(body)

    # /app shell and static assets stay reachable so a token can be entered.
    status, _, _ = app.handle_request("GET", "/app")
    assert status == 200
    status, _, _ = app.handle_request("GET", "/ui/sg.css")
    assert status == 200

    # With a valid Bearer token the gated pages open.
    status, _, body = app.handle_request(
        "GET", "/", incoming_header=f"Bearer {raw}"
    )
    assert status == 200
    assert "window.SG_CTX" in body


def _review_line(paper_id: str, claim_id: str, verbatim: str) -> str:
    return json.dumps(
        {
            "paper_id": paper_id,
            "claim_id": claim_id,
            "reason": "span_not_found",
            "verbatim_text": verbatim,
            "detail": "no unique verbatim span",
        }
    )


def test_needs_review_requires_bound_workspace() -> None:
    app = SciGraphApp()
    status, _, body = app.handle_request("GET", "/api/v1/needs-review")
    assert status == 400
    assert "workspace" in json.loads(body)["error"].lower()


def test_needs_review_empty_and_populated(tmp_path: Path) -> None:
    wm = WorkspaceManager(tmp_path)
    wm.init_workspace("org-rv", "ws-rv", "Review Workspace")
    app = SciGraphApp(
        workspace_manager=wm, org_id="org-rv", workspace_id="ws-rv"
    )

    # Missing needs_review.jsonl reads as an empty queue (designed absence).
    status, _, body = app.handle_request("GET", "/api/v1/needs-review")
    assert status == 200
    assert json.loads(body) == {"items": []}

    ws_dir = tmp_path / "org-rv" / "ws-rv"
    review_path = ws_dir / "needs_review.jsonl"
    review_path.write_text(
        _review_line("p1", "c1", "first staged span")
        + "\n"
        + _review_line("p1", "c2", "second staged span")
        + "\n",
        encoding="utf-8",
    )

    status, _, body = app.handle_request("GET", "/api/v1/needs-review")
    assert status == 200
    items = json.loads(body)["items"]
    assert [i["claim_id"] for i in items] == ["c1", "c2"]
    assert items[0]["reason"] == "span_not_found"
    assert items[0]["paper_id"] == "p1"

    # limit takes the most recent tail entries.
    status, _, body = app.handle_request("GET", "/api/v1/needs-review?limit=1")
    assert status == 200
    assert [i["claim_id"] for i in json.loads(body)["items"]] == ["c2"]


def test_needs_review_invalid_params_and_missing_workspace(tmp_path: Path) -> None:
    wm = WorkspaceManager(tmp_path)
    wm.init_workspace("org-rv", "ws-rv", "Review Workspace")
    app = SciGraphApp(
        workspace_manager=wm, org_id="org-rv", workspace_id="ws-rv"
    )

    for bad in ("limit=0", "limit=-3", "limit=abc"):
        status, _, body = app.handle_request(
            "GET", f"/api/v1/needs-review?{bad}"
        )
        assert status == 400, (bad, status)
        assert "error" in json.loads(body)

    # Malformed staging lines are skipped (torn-append tolerance), not fatal.
    ws_dir = tmp_path / "org-rv" / "ws-rv"
    (ws_dir / "needs_review.jsonl").write_text(
        _review_line("p1", "c1", "still readable")
        + "\n{not json}\n"
        + _review_line("p1", "c2", "also readable")
        + "\n",
        encoding="utf-8",
    )
    status, _, body = app.handle_request("GET", "/api/v1/needs-review")
    assert status == 200
    assert [i["claim_id"] for i in json.loads(body)["items"]] == ["c1", "c2"]

    # Workspace config removed after bind -> 404 (SciGraphApp loads the graph
    # eagerly, so a never-existent workspace cannot be bound at construction).
    (ws_dir / "workspace.json").unlink()
    status, _, _ = app.handle_request("GET", "/api/v1/needs-review")
    assert status == 404


def _resolve_body(
    paper_id: str, claim_id: str, status: str = "accepted", note: str = ""
) -> bytes:
    return json.dumps(
        {
            "paper_id": paper_id,
            "claim_id": claim_id,
            "status": status,
            "note": note,
        }
    ).encode("utf-8")


def test_needs_review_resolve_flow(tmp_path: Path) -> None:
    wm = WorkspaceManager(tmp_path)
    wm.init_workspace("org-rv", "ws-rv", "Review Workspace")
    ws_dir = tmp_path / "org-rv" / "ws-rv"
    (ws_dir / "needs_review.jsonl").write_text(
        _review_line("p1", "c1", "first staged span")
        + "\n"
        + _review_line("p1", "c2", "second staged span")
        + "\n",
        encoding="utf-8",
    )
    app = SciGraphApp(
        workspace_manager=wm, org_id="org-rv", workspace_id="ws-rv"
    )

    # Unknown staged key -> 404.
    status, _, body = app.handle_request(
        "POST",
        "/api/v1/needs-review/resolve",
        _resolve_body("p1", "nope"),
    )
    assert status == 404
    assert "error" in json.loads(body)

    # Invalid status -> 400.
    status, _, _ = app.handle_request(
        "POST",
        "/api/v1/needs-review/resolve",
        _resolve_body("p1", "c1", status="bogus"),
    )
    assert status == 400

    # GET on the resolve path -> 405.
    status, _, _ = app.handle_request("GET", "/api/v1/needs-review/resolve")
    assert status == 405

    # Resolve c1 as accepted.
    status, _, body = app.handle_request(
        "POST",
        "/api/v1/needs-review/resolve",
        _resolve_body("p1", "c1", "accepted", note="verified manually"),
    )
    assert status == 200
    payload = json.loads(body)
    assert payload["created"] is True
    assert payload["resolution"]["status"] == "accepted"
    assert payload["resolution"]["actor"] == "local"

    # Pending queue drops c1; include_resolved shows both.
    status, _, body = app.handle_request("GET", "/api/v1/needs-review")
    assert [i["claim_id"] for i in json.loads(body)["items"]] == ["c2"]
    status, _, body = app.handle_request(
        "GET", "/api/v1/needs-review?include_resolved=true"
    )
    assert [i["claim_id"] for i in json.loads(body)["items"]] == ["c1", "c2"]

    # Same status again -> idempotent, created=False, no extra audit event.
    status, _, body = app.handle_request(
        "POST",
        "/api/v1/needs-review/resolve",
        _resolve_body("p1", "c1", "accepted"),
    )
    assert status == 200
    assert json.loads(body)["created"] is False

    # Flip to dismissed -> new resolution record.
    status, _, body = app.handle_request(
        "POST",
        "/api/v1/needs-review/resolve",
        _resolve_body("p1", "c1", "dismissed"),
    )
    assert status == 200
    assert json.loads(body)["created"] is True

    # c2 remains pending; resolutions file holds c1's history.
    status, _, body = app.handle_request("GET", "/api/v1/needs-review")
    assert [i["claim_id"] for i in json.loads(body)["items"]] == ["c2"]
    resolutions = (ws_dir / "needs_review_resolutions.jsonl").read_text(
        encoding="utf-8"
    ).splitlines()
    assert len(resolutions) == 2

    events = wm.read_audit_log("org-rv", "ws-rv", action="needs_review_resolve")
    assert len(events) == 2
    assert events[-1].detail.endswith("-> dismissed")


def test_needs_review_resolve_requires_workspace(tmp_path: Path) -> None:
    app = SciGraphApp()
    status, _, body = app.handle_request(
        "POST",
        "/api/v1/needs-review/resolve",
        _resolve_body("p1", "c1"),
    )
    assert status == 400
    assert "workspace" in json.loads(body)["error"].lower()


def _opposing_paper(paper_id: str, doi: str, direction: str) -> Paper:
    sentence = (
        f"Treatment with DrugX under fatigue {direction} reaction time "
        "compared with placebo (n = 100, p = 0.01)."
    )
    return Paper(
        paper_id=paper_id,
        doi=doi,
        title=f"Study {paper_id}",
        authors=("Ada Lovelace",),
        publication_year=2025,
        venue="Journal of Deterministic Tests",
        full_text=f"DOI: {doi}\nResults\n{sentence}",
    )


def _contradiction_workspace(tmp_path: Path) -> WorkspaceManager:
    wm = WorkspaceManager(tmp_path)
    wm.init_workspace("org-exp", "ws-exp", "Experiment Workspace")
    wm.ingest_papers(
        "org-exp",
        "ws-exp",
        [
            _opposing_paper("p-dec", "10.5555/exp.001", "decreased"),
            _opposing_paper("p-inc", "10.5555/exp.002", "increased"),
        ],
    )
    return wm


def _run_body(
    experiment_id: str, outcome: str, note: str = "", evidence_ref: str = ""
) -> bytes:
    return json.dumps(
        {
            "experiment_id": experiment_id,
            "outcome": outcome,
            "note": note,
            "evidence_ref": evidence_ref,
        }
    ).encode("utf-8")


def test_experiment_runs_require_workspace(tmp_path: Path) -> None:
    app = SciGraphApp()
    status, _, body = app.handle_request("GET", "/api/v1/experiments/runs")
    assert status == 400
    assert "workspace" in json.loads(body)["error"].lower()

    status, _, body = app.handle_request(
        "POST", "/api/v1/experiments/runs", _run_body("exp-0001", "supported")
    )
    assert status == 400


def test_experiment_runs_flow_and_replication_join(tmp_path: Path) -> None:
    wm = _contradiction_workspace(tmp_path)
    app = SciGraphApp(
        workspace_manager=wm, org_id="org-exp", workspace_id="ws-exp"
    )

    # The ingested corpus yields one contradiction -> exp-0001 proposal.
    status, _, body = app.handle_request("GET", "/api/v1/contradictions")
    assert status == 200
    experiments = json.loads(body)["experiments"]
    assert len(experiments) == 1
    exp_id = experiments[0]["experiment_id"]
    assert experiments[0]["replication"]["status"] == "untested"
    assert experiments[0]["replication"]["runs"] == 0

    # Unknown experiment id -> 400 (ids are derived, never trusted).
    status, _, body = app.handle_request(
        "POST", "/api/v1/experiments/runs", _run_body("exp-9999", "supported")
    )
    assert status == 400
    assert "Unknown experiment_id" in json.loads(body)["error"]

    # Invalid outcome -> 400.
    status, _, _ = app.handle_request(
        "POST", "/api/v1/experiments/runs", _run_body(exp_id, "bogus")
    )
    assert status == 400

    # Record a supported run.
    status, _, body = app.handle_request(
        "POST",
        "/api/v1/experiments/runs",
        _run_body(exp_id, "supported", note="replication 1", evidence_ref="10.1/x"),
    )
    assert status == 200
    run = json.loads(body)["run"]
    assert run["experiment_id"] == exp_id
    assert run["outcome"] == "supported"
    assert run["actor"] == "local"

    # GET lists it; replication join flips to replicated.
    status, _, body = app.handle_request("GET", "/api/v1/experiments/runs")
    assert status == 200
    payload = json.loads(body)
    assert payload["count"] == 1
    assert payload["runs"][0]["run_id"] == run["run_id"]

    status, _, body = app.handle_request(
        "GET", f"/api/v1/experiments/runs?experiment_id={exp_id}"
    )
    assert json.loads(body)["count"] == 1
    status, _, body = app.handle_request(
        "GET", "/api/v1/experiments/runs?experiment_id=exp-9999"
    )
    assert json.loads(body)["count"] == 0

    status, _, body = app.handle_request("GET", "/api/v1/contradictions")
    rep = json.loads(body)["experiments"][0]["replication"]
    assert rep["status"] == "replicated"
    assert rep["runs"] == 1
    assert rep["supported"] == 1

    # A refuted run makes the experiment contested.
    app.handle_request(
        "POST", "/api/v1/experiments/runs", _run_body(exp_id, "refuted")
    )
    status, _, body = app.handle_request("GET", "/api/v1/contradictions")
    rep = json.loads(body)["experiments"][0]["replication"]
    assert rep["status"] == "contested"
    assert rep["runs"] == 2

    events = wm.read_audit_log("org-exp", "ws-exp", action="experiment_run")
    assert len(events) == 2


def test_experiment_runs_post_requires_adjudicator(tmp_path: Path) -> None:
    wm = _contradiction_workspace(tmp_path)
    gate = AuthGate(
        [
            TokenPolicy(
                token_sha256=hash_bearer_token("exp-reader"),
                org_id="org-exp",
                role="reader",
                label="exp-reader",
            ),
            TokenPolicy(
                token_sha256=hash_bearer_token("exp-adjudicator"),
                org_id="org-exp",
                role="adjudicator",
                label="exp-adjudicator",
            ),
        ]
    )
    app = SciGraphApp(
        auth_gate=gate,
        workspace_manager=wm,
        org_id="org-exp",
        workspace_id="ws-exp",
    )

    # Unauthenticated -> 401.
    status, _, _ = app.handle_request(
        "POST", "/api/v1/experiments/runs", _run_body("exp-0001", "supported")
    )
    assert status == 401

    # Reader role -> 403.
    status, _, _ = app.handle_request(
        "POST",
        "/api/v1/experiments/runs",
        _run_body("exp-0001", "supported"),
        incoming_header="Bearer exp-reader",
    )
    assert status == 403

    # Adjudicator -> 200, actor label recorded. Experiment IDs are
    # content-derived (TODO-11(o)); fetch the real one.
    status, _, body = app.handle_request(
        "GET", "/api/v1/contradictions", incoming_header="Bearer exp-adjudicator"
    )
    assert status == 200
    exp_id = json.loads(body)["experiments"][0]["experiment_id"]

    status, _, body = app.handle_request(
        "POST",
        "/api/v1/experiments/runs",
        _run_body(exp_id, "supported"),
        incoming_header="Bearer exp-adjudicator",
    )
    assert status == 200
    assert json.loads(body)["run"]["actor"] == "exp-adjudicator"

    # GET stays reader-accessible.
    status, _, body = app.handle_request(
        "GET",
        "/api/v1/experiments/runs",
        incoming_header="Bearer exp-reader",
    )
    assert status == 200
    assert json.loads(body)["count"] == 1
