# ADR-011: MCP Server Surface — Adapter Over SciGraphApp, Optional `scigraph[mcp]` Extra

- **Status:** Accepted
- **Owner:** Justin Mafie
- **Implements:** CEO plan EXP-F (D8, D10), plan threat-model note (F9 row 10)

## Context

Agents increasingly call tools natively over MCP rather than REST. The plan
approved an MCP adapter **over the existing server layer** — `SciGraphApp`
(`server.py`) plus `TokenPolicy`/`ApiRole` (`security.py`) — explicitly
forbidding reimplemented authz. D10 carved out optional-dependency extras so
the core install stays stdlib + pydantic. The plan amendment pinned v1
transports: **stdio-primary + Streamable HTTP**; SSE is excluded (superseded
by Streamable HTTP in spec revision 2025-03-26). MCP transports may not carry
per-call `Authorization`, so the auth boundary had to be decided and
documented before the "S–M" effort estimate was trusted.

## Decision

1. **Leaf adapter, zero duplicated logic.** `src/scigraph/mcp_server.py`
   holds a stdlib-only tool registry (`MCP_TOOLS`): each `McpToolSpec`
   carries a JSON Schema `input_schema` and a pure `build_request` that maps
   tool arguments to an `(method, target, body)` triple dispatched through
   `SciGraphApp.handle_request`. Routing, validation, workspace scoping,
   rate limiting, and RBAC are therefore *identical* to REST by
   construction. Nothing in `server.py`/`workspace.py`/store imports
   `mcp_server` (import-boundary leaf; enforced by convention).

   Tools (API `0.1.0`, `scigraph_*` prefix): `scigraph_health`,
   `scigraph_list_claims`, `scigraph_list_papers`, `scigraph_get_paper`,
   `scigraph_contradictions`, `scigraph_consensus`, `scigraph_prioritize`,
   `scigraph_report`, `scigraph_adjudications`, `scigraph_audit`,
   `scigraph_adjudicate` (adjudicator+), `scigraph_verify_papers`
   (ingestor+ for `persist=true`). Role-scoped tokens suffice; there are no
   per-tool scopes in v1.

2. **New REST read route.** `GET /api/v1/papers` (list; `paper_id` filter;
   `include_full_text` flag, default off) was added to `SciGraphApp` so the
   papers read surface dispatches through the same handler path as every
   other tool. `GET /api/v1/papers/{id}` remains 405 (DELETE-only), preserving
   the existing contract.

3. **Dependency policy (D10).** `pyproject.toml` gains
   `[project.optional-dependencies] mcp = ["mcp>=2.3,<3"]` (official
   `modelcontextprotocol/python-sdk`; pinned release 2.3.0, published
   2026-10-02). All SDK imports are lazy via `importlib` inside
   `require_mcp_sdk()` / `build_mcp_server()` / transport runners; a missing
   SDK raises `McpExtraMissingError` (an `ImportError`) whose message names
   `pip install 'scigraph[mcp]'`. Core install, tests, and `mypy --strict`
   never require the extra.

4. **Auth boundary (the threat-model note).**
   - **stdio — local trust boundary.** Stdio carries no per-call
     `Authorization`. Whoever launches `scigraph mcp` controls the
     environment; an optional static bearer token is resolved from
     `--bearer-token`, `--bearer-token-file`, `SCIGRAPH_MCP_BEARER_TOKEN`, or
     `SCIGRAPH_MCP_BEARER_TOKEN_FILE` and applied as
     `Authorization: Bearer …` on every dispatch. With an `AuthGate`
     configured and no token, every `/api` tool call fails closed with the
     REST layer's own 401. With no policies, the gate is open local mode —
     identical to unauthenticated loopback `serve`.
   - **streamable-http — per-call bearer required.** Each MCP request is an
     HTTP request. When policies are configured, the SDK bearer middleware
     (`SciGraphTokenVerifier`, backed by the same `TokenPolicy` SHA-256
     digests and constant-time comparison as `AuthGate`) rejects
     unauthenticated transport requests; the `Authorization` header is then
     forwarded into `handle_request` so role checks per tool are identical
     to REST. Non-loopback binds without `--tokens` are refused, mirroring
     the `serve` invariant. SSE is not implemented.

5. **API versioning.** The MCP surface tracks `server._API_VERSION`
   (`0.1.0`). Within `0.x`, tools and optional arguments may be added;
   renames, removals, or required-argument changes bump the minor and are
   changelogged. Tool results are JSON (parsed `ServerResponse` bodies) or
   raw text for non-JSON report formats; upstream errors surface as MCP
   `is_error` content, never protocol-level failures, so agents can
   self-correct.

## Alternatives Considered

- **FastMCP high-level API** — rejected: typed-signature tools fight the
  pass-through-arguments model and make per-call auth-header extraction
  harder; the lowlevel `Server` + `on_list_tools`/`on_call_tool` handlers
  give exact control over dispatch and context headers.
- **Reimplementing handlers per tool** — rejected by spec; would duplicate
  authz and drift from REST.
- **SSE transport** — excluded per plan amendment (superseded 2025-03-26).
- **SDK-level OAuth `AuthSettings`** — deferred; `token_verifier` alone
  enforces bearer presence/validity, and role enforcement stays in
  `AuthGate`. OAuth metadata endpoints are a later hardening option.

## Consequences & Failure Modes

- `scigraph mcp` on a core install exits 2 with the `scigraph[mcp]` hint —
  intended, tested.
- stdio without a token against a policy-configured app: every call 401s
  (fail-closed, documented). Operators must pass `--bearer-token-file` or
  env vars; token material in env is visible to the spawning user — the
  documented trust boundary.
- Streamable HTTP without `--tokens` binds loopback only; remote exposure
  requires the token policy file (same rule as `serve`).
- `adjudicate` is naturally idempotent (EXP-D supersession semantics), so
  MCP retries are safe; `verify_papers` with `persist=true` re-ingests are
  deduplicated by the workspace ingest path.
- MCP adds no new write surface beyond what REST already exposes
  (adjudicate + verify-persist); `DELETE /papers` is intentionally not
  exposed as a tool in v1.
