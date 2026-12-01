"""Route tests for the AXIOM branded product UI (src/scigraph/ui)."""

from __future__ import annotations

import json

from scigraph.security import AuthGate, TokenPolicy, hash_bearer_token
from scigraph.server import SciGraphApp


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

    for path in ("/", "/classic", "/explorer", "/api/v1/claims"):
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
