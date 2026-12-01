"""EXP-F: MCP tool surface — registry, dispatch parity with REST, auth boundary."""

from __future__ import annotations

import asyncio
import json
import tempfile
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest

from scigraph.mcp_server import (
    BEARER_TOKEN_ENV,
    BEARER_TOKEN_FILE_ENV,
    MCP_EXTRA_HINT,
    MCP_TOOLS,
    McpExtraMissingError,
    McpToolError,
    SciGraphTokenVerifier,
    ToolCallResult,
    authorization_header_from_context,
    build_mcp_server,
    client_addr_from_context,
    dispatch_tool_call,
    format_tool_result,
    list_tool_specs,
    require_mcp_sdk,
    resolve_stdio_bearer_token,
    run_mcp_http,
    run_mcp_stdio,
    stdio_authorization_header,
)
from scigraph.models import Paper
from scigraph.security import (
    ApiRole,
    AuthGate,
    TokenPolicy,
    hash_bearer_token,
)
from scigraph.server import SciGraphApp
from scigraph.signatures import contradiction_signature_for_pair
from scigraph.workspace import WorkspaceManager
from solver.symbolic import detect_contradictions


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


def _opposing_papers() -> tuple[Paper, Paper]:
    return (
        _make_paper(
            paper_id="p-dec",
            doi="10.5555/mcp.001",
            sentence=(
                "Treatment with DrugX under fatigue decreased reaction time "
                "compared with placebo (n = 100, p = 0.01)."
            ),
        ),
        _make_paper(
            paper_id="p-inc",
            doi="10.5555/mcp.002",
            sentence=(
                "Treatment with DrugX under fatigue increased reaction time "
                "compared with placebo (n = 90, p = 0.03)."
            ),
        ),
    )


def _workspace_app(tmp_path: Path) -> tuple[WorkspaceManager, SciGraphApp, str]:
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org-mcp", "ws-mcp", "MCP Workspace")
    p_dec, p_inc = _opposing_papers()
    manager.ingest_papers("org-mcp", "ws-mcp", [p_dec, p_inc])
    graph = manager.load_graph("org-mcp", "ws-mcp")
    pairs = detect_contradictions(graph)
    assert len(pairs) == 1
    signature = contradiction_signature_for_pair(graph, pairs[0])
    app = SciGraphApp(
        workspace_manager=manager,
        org_id="org-mcp",
        workspace_id="ws-mcp",
    )
    return manager, app, signature


class _FakeHeaders(Mapping[str, str]):
    """Case-insensitive header mapping stand-in for Starlette Headers."""

    def __init__(self, headers: dict[str, str]) -> None:
        self._headers = {k.lower(): v for k, v in headers.items()}

    def __getitem__(self, key: str) -> str:
        return self._headers[key.lower()]

    def __iter__(self) -> Iterator[str]:
        return iter(self._headers)

    def __len__(self) -> int:
        return len(self._headers)

    def get(self, key: str, default: Any = None) -> Any:
        return self._headers.get(key.lower(), default)


class _FakeRequest:
    def __init__(self, headers: dict[str, str] | None = None) -> None:
        self.headers = _FakeHeaders(headers or {})


class _FakeCtx:
    def __init__(self, request: _FakeRequest | None = None) -> None:
        self.request = request


def _token(raw: str, role: ApiRole) -> TokenPolicy:
    return TokenPolicy(
        token_sha256=hash_bearer_token(raw),
        org_id="org-mcp",
        role=role,
        label=raw,
    )


def _policies_gate() -> tuple[AuthGate, dict[str, ApiRole]]:
    entries: tuple[tuple[str, ApiRole], ...] = (
        ("reader-tok", "reader"),
        ("ingestor-tok", "ingestor"),
        ("adj-tok", "adjudicator"),
    )
    policies = tuple(_token(raw, role) for raw, role in entries)
    return AuthGate(policies), {raw: role for raw, role in entries}


def test_tool_registry_listing_and_roles() -> None:
    specs = list_tool_specs()
    assert specs == MCP_TOOLS
    names = [spec.name for spec in specs]
    assert len(names) == len(set(names))
    assert all(name.startswith("scigraph_") for name in names)
    for spec in specs:
        assert spec.input_schema.get("type") == "object"
        assert spec.required_role in {"reader", "ingestor", "adjudicator", "admin"}
    by_name = {spec.name: spec for spec in specs}
    assert by_name["scigraph_adjudicate"].required_role == "adjudicator"
    assert by_name["scigraph_verify_papers"].required_role == "ingestor"
    assert by_name["scigraph_list_claims"].required_role == "reader"


def test_dispatch_read_round_trip(tmp_path: Path) -> None:
    _, app, _ = _workspace_app(tmp_path)

    health = dispatch_tool_call(app, "scigraph_health", {})
    assert health.status == 200
    assert health.data["papers"] == 2
    assert health.data["claims"] == 2

    papers = dispatch_tool_call(app, "scigraph_list_papers", {})
    assert papers.status == 200
    assert papers.data["count"] == 2
    assert all("full_text" not in p for p in papers.data["papers"])

    paper = dispatch_tool_call(app, "scigraph_get_paper", {"paper_id": "p-dec"})
    assert paper.status == 200
    assert paper.data["count"] == 1
    assert paper.data["papers"][0]["paper_id"] == "p-dec"
    assert "full_text" not in paper.data["papers"][0]

    full = dispatch_tool_call(
        app,
        "scigraph_get_paper",
        {"paper_id": "p-dec", "include_full_text": True},
    )
    assert full.status == 200
    assert "full_text" in full.data["papers"][0]

    claims = dispatch_tool_call(app, "scigraph_list_claims", {"paper_id": "p-dec"})
    assert claims.status == 200
    assert claims.data["count"] == 1

    contradictions = dispatch_tool_call(app, "scigraph_contradictions", {})
    assert contradictions.status == 200
    assert len(contradictions.data["contradictions"]) == 1

    consensus = dispatch_tool_call(app, "scigraph_consensus", {})
    assert consensus.status == 200
    assert "consensus" in consensus.data

    audit = dispatch_tool_call(app, "scigraph_audit", {"limit": 5})
    assert audit.status == 200
    assert isinstance(audit.data["events"], list)

    adjudications = dispatch_tool_call(app, "scigraph_adjudications", {})
    assert adjudications.status == 200
    assert adjudications.data["adjudications"] == []


def test_dispatch_report_and_prioritize(tmp_path: Path) -> None:
    _, app, _ = _workspace_app(tmp_path)
    report = dispatch_tool_call(app, "scigraph_report", {"format": "markdown"})
    assert report.status == 200
    assert isinstance(report.data, str)
    assert "#" in report.data
    bad = dispatch_tool_call(app, "scigraph_report", {"format": "xml"})
    assert bad.status == 400
    assert bad.is_error

    prioritized = dispatch_tool_call(app, "scigraph_prioritize", {})
    assert prioritized.status == 200
    assert "prioritized" in prioritized.data


def test_dispatch_unknown_tool_and_bad_args(tmp_path: Path) -> None:
    _, app, _ = _workspace_app(tmp_path)
    with pytest.raises(McpToolError, match="unknown tool"):
        dispatch_tool_call(app, "scigraph_nope", {})
    with pytest.raises(McpToolError, match="paper_id"):
        dispatch_tool_call(app, "scigraph_get_paper", {})
    with pytest.raises(McpToolError, match="papers"):
        dispatch_tool_call(app, "scigraph_verify_papers", {})
    with pytest.raises(McpToolError, match="splits"):
        dispatch_tool_call(
            app,
            "scigraph_adjudicate",
            {"signature": "s", "verdict": "uphold", "splits": "nope"},
        )


def test_verify_papers_tool_round_trip(tmp_path: Path) -> None:
    _, app, _ = _workspace_app(tmp_path)
    paper_dict = _make_paper(
        paper_id="p-verify",
        doi="10.5555/mcp.900",
        sentence=(
            "Treatment with DrugY under normoxia increased AMPK phosphorylation "
            "compared with vehicle (n = 48, p < 0.001)."
        ),
    ).model_dump(mode="json")
    result = dispatch_tool_call(app, "scigraph_verify_papers", {"papers": [paper_dict]})
    assert result.status == 200
    assert len(result.data["reports"]) == 1


def test_adjudicate_role_gating(tmp_path: Path) -> None:
    manager, _, signature = _workspace_app(tmp_path)
    gate, tokens = _policies_gate()
    app = SciGraphApp(
        workspace_manager=manager,
        org_id="org-mcp",
        workspace_id="ws-mcp",
        auth_gate=gate,
    )

    args = {"signature": signature, "verdict": "uphold", "note": "via mcp"}

    # No header -> 401 (same as REST without Authorization)
    denied = dispatch_tool_call(app, "scigraph_adjudicate", args)
    assert denied.status == 401
    assert denied.is_error

    # reader token -> 403 insufficient role
    reader = dispatch_tool_call(
        app,
        "scigraph_adjudicate",
        args,
        authorization_header="Bearer reader-tok",
    )
    assert reader.status == 403

    # ingestor token -> still 403 (adjudicator required)
    ingestor = dispatch_tool_call(
        app,
        "scigraph_adjudicate",
        args,
        authorization_header="Bearer ingestor-tok",
    )
    assert ingestor.status == 403

    # adjudicator token -> 200, record persisted with token label as actor
    ok = dispatch_tool_call(
        app,
        "scigraph_adjudicate",
        args,
        authorization_header="Bearer adj-tok",
    )
    assert ok.status == 200
    assert ok.data["created"] is True
    assert ok.data["adjudications"][0]["actor"] == "adj-tok"

    # Idempotent replay -> created False, same record
    replay = dispatch_tool_call(
        app,
        "scigraph_adjudicate",
        args,
        authorization_header="Bearer adj-tok",
    )
    assert replay.status == 200
    assert replay.data["created"] is False

    # Read tools work with reader token
    claims = dispatch_tool_call(
        app,
        "scigraph_list_claims",
        {},
        authorization_header="Bearer reader-tok",
    )
    assert claims.status == 200


def test_verify_persist_requires_ingestor_role(tmp_path: Path) -> None:
    manager, _, _ = _workspace_app(tmp_path)
    gate, tokens = _policies_gate()
    app = SciGraphApp(
        workspace_manager=manager,
        org_id="org-mcp",
        workspace_id="ws-mcp",
        auth_gate=gate,
    )
    paper_dict = _make_paper(
        paper_id="p-x",
        doi="10.5555/mcp.901",
        sentence=(
            "Treatment with DrugZ increased marker X expression versus control "
            "(n = 30, p = 0.02)."
        ),
    ).model_dump(mode="json")
    args = {"papers": [paper_dict], "persist": True}
    reader = dispatch_tool_call(
        app,
        "scigraph_verify_papers",
        args,
        authorization_header="Bearer reader-tok",
    )
    assert reader.status == 403
    ok = dispatch_tool_call(
        app,
        "scigraph_verify_papers",
        args,
        authorization_header="Bearer ingestor-tok",
    )
    assert ok.status == 200


def test_stdio_token_resolution() -> None:
    # explicit arg wins over env
    assert (
        resolve_stdio_bearer_token(
            bearer_token="  arg-token  ", environ={BEARER_TOKEN_ENV: "env-token"}
        )
        == "arg-token"
    )
    # env var, whitespace stripped
    assert (
        resolve_stdio_bearer_token(environ={BEARER_TOKEN_ENV: " env-token "})
        == "env-token"
    )
    with tempfile.TemporaryDirectory() as td:
        tf = Path(td) / "tok"
        tf.write_text("  file-token\n", encoding="utf-8")
        # token file via env path
        assert (
            resolve_stdio_bearer_token(environ={BEARER_TOKEN_FILE_ENV: str(tf)})
            == "file-token"
        )
        # explicit file arg wins over env var
        assert (
            resolve_stdio_bearer_token(
                bearer_token_file=str(tf), environ={BEARER_TOKEN_ENV: "env-token"}
            )
            == "file-token"
        )
    # nothing configured -> None (open local mode / fail-closed at dispatch)
    assert resolve_stdio_bearer_token(environ={}) is None
    # unreadable file -> McpToolError
    with pytest.raises(McpToolError, match="token file"):
        resolve_stdio_bearer_token(
            bearer_token_file="/nonexistent/definitely/missing", environ={}
        )


def test_stdio_authorization_header_and_context_extraction() -> None:
    assert stdio_authorization_header(None) is None
    assert stdio_authorization_header("abc") == "Bearer abc"

    # starlette-like request on ctx.request
    ctx = _FakeCtx(_FakeRequest({"Authorization": "Bearer xyz"}))
    assert authorization_header_from_context(ctx) == "Bearer xyz"

    # headers mapping directly on ctx
    class CtxHeaders:
        headers = {"authorization": "Bearer h2"}

    assert authorization_header_from_context(CtxHeaders()) == "Bearer h2"

    # transport.headers fallback
    class CtxTransport:
        class transport:
            headers = {"Authorization": "Bearer t3"}

    assert authorization_header_from_context(CtxTransport()) == "Bearer t3"

    # stdio-like ctx: nothing -> None
    assert authorization_header_from_context(object()) is None
    assert authorization_header_from_context(_FakeCtx(None)) is None


def test_stdio_auth_boundary_fail_closed(tmp_path: Path) -> None:
    """stdio with AuthGate configured and no token -> /api calls fail 401."""
    manager = WorkspaceManager(tmp_path)
    manager.init_workspace("org-mcp", "ws-mcp", "MCP Workspace")
    gate, tokens = _policies_gate()
    app = SciGraphApp(
        workspace_manager=manager,
        org_id="org-mcp",
        workspace_id="ws-mcp",
        auth_gate=gate,
    )
    # No authorization header (stdio without configured token)
    res = dispatch_tool_call(app, "scigraph_list_claims", {})
    assert res.status == 401
    assert res.is_error
    # Static stdio token -> allowed
    ok = dispatch_tool_call(
        app,
        "scigraph_list_claims",
        {},
        authorization_header=stdio_authorization_header("reader-tok"),
    )
    assert ok.status == 200


def _require_sdk_or_skip() -> None:
    try:
        require_mcp_sdk()
    except McpExtraMissingError:
        return
    pytest.skip("mcp extra is installed in this environment")


def test_absent_extra_raises_clean_error() -> None:
    _require_sdk_or_skip()
    with pytest.raises(McpExtraMissingError, match="scigraph\\[mcp\\]"):
        require_mcp_sdk()
    assert MCP_EXTRA_HINT in str(McpExtraMissingError(MCP_EXTRA_HINT))


def test_sdk_bound_entrypoints_require_extra(tmp_path: Path) -> None:
    _require_sdk_or_skip()
    _, app, _ = _workspace_app(tmp_path)
    with pytest.raises(McpExtraMissingError):
        build_mcp_server(app)
    with pytest.raises(McpExtraMissingError):
        run_mcp_stdio(app)
    with pytest.raises(McpExtraMissingError):
        run_mcp_http(app, host="127.0.0.1", port=0)


def test_token_verifier_matches_policies() -> None:
    try:
        require_mcp_sdk()
    except McpExtraMissingError:
        pytest.skip("mcp extra is not installed; AccessToken unavailable")
    gate, tokens = _policies_gate()
    verifier = SciGraphTokenVerifier(gate.policies)

    async def _check() -> None:
        good = await verifier.verify_token("adj-tok")
        assert good is not None
        assert good.client_id == "adj-tok"
        assert "adjudicator" in good.scopes
        assert await verifier.verify_token("wrong-token") is None

    asyncio.run(_check())


def test_run_mcp_http_refuses_non_loopback_without_policies(tmp_path: Path) -> None:
    """run_mcp_http self-enforces the loopback invariant before the SDK check."""
    _, app, _ = _workspace_app(tmp_path)
    with pytest.raises(ValueError, match="non-loopback"):
        run_mcp_http(app, host="0.0.0.0", port=0)


def test_format_tool_result() -> None:
    r = ToolCallResult(status=200, content_type="application/json", data={"a": 1})
    assert json.loads(format_tool_result(r)) == {"a": 1}
    r2 = ToolCallResult(status=200, content_type="text/markdown", data="# hi\n")
    assert format_tool_result(r2) == "# hi\n"


def test_run_mcp_http_rejects_policies_without_auth_gate(tmp_path: Path) -> None:
    """token_policies without app.auth_gate would enable transport auth while
    leaving SciGraph RBAC bypassed — refused before the SDK check."""
    _, app, _ = _workspace_app(tmp_path)
    with pytest.raises(ValueError, match="auth_gate"):
        run_mcp_http(
            app,
            host="127.0.0.1",
            port=0,
            token_policies=(_token("tok", "reader"),),
        )


def test_client_addr_from_context() -> None:
    class _Client:
        host = "203.0.113.7"

    class _Req:
        client = _Client()

    class _Ctx:
        request = _Req()

    assert client_addr_from_context(_Ctx()) == "203.0.113.7"
    assert client_addr_from_context(_FakeCtx(_FakeRequest())) is None
    assert client_addr_from_context(object()) is None
