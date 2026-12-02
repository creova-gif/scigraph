"""MCP server surface for agent-native access (EXP-F, decision D8/D10).

This module is a *leaf adapter*: it maps MCP tool calls onto the same
``SciGraphApp.handle_request`` dispatch the REST server uses, so routing,
validation, workspace scoping, and RBAC are identical to HTTP — no logic is
reimplemented here. It is imported lazily by ``scigraph mcp`` and never by
``scigraph.server``, ``scigraph.workspace``, or the store layer.

Dependency policy (D10 / ADR-007 carve-out): the core install stays
stdlib + pydantic. The official ``mcp`` SDK (modelcontextprotocol/
python-sdk) is an optional extra::

    pip install 'axiom-scigraph[mcp]'

Every entry point that needs the SDK calls :func:`require_mcp_sdk`, which
raises :class:`ImportError` naming the extra when it is absent. Everything
above that line — the tool registry, request builders, dispatch, auth-header
resolution, and the token verifier — is stdlib-only and unit-testable
without the extra installed. SDK modules are loaded via
:func:`importlib.import_module` so this file type-checks and imports cleanly
on a core install.

API versioning: the MCP surface tracks ``scigraph.server._API_VERSION``
(``0.1.0``). Tool names are ``scigraph_*``-prefixed; input schemas are JSON
Schema. Within ``0.x`` the surface may gain tools and optional arguments;
renames/removals of tools or required-argument changes bump the API minor
and are called out in the changelog. SSE transport is excluded (superseded
by Streamable HTTP, spec revision 2025-03-26).

Auth boundary (threat model — see docs/adr/011-mcp-surface.md):

- ``stdio`` transport: MCP stdio carries no per-call ``Authorization``
  header. The trust boundary is process launch: whoever spawns
  ``scigraph mcp`` controls the environment. An optional static bearer
  token may be supplied via ``--bearer-token``, ``--bearer-token-file``, or
  the ``SCIGRAPH_MCP_BEARER_TOKEN`` / ``SCIGRAPH_MCP_BEARER_TOKEN_FILE``
  environment variables; when an ``AuthGate`` is configured and no token is
  supplied, every tool call fails closed with the same 401 the REST layer
  returns. With no policies configured the gate is open local mode, exactly
  like loopback REST.
- ``streamable-http`` transport: each MCP request is an HTTP request, so a
  per-call ``Authorization: Bearer`` header is required whenever an
  ``AuthGate`` is configured. The SDK's bearer middleware
  (:class:`SciGraphTokenVerifier`) rejects unauthenticated transport
  requests, and the header is additionally forwarded into
  ``SciGraphApp.handle_request`` so per-tool role checks (reader /
  ingestor / adjudicator) are identical to REST.
"""

from __future__ import annotations

import asyncio
import hmac
import importlib
import json
import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.parse import quote, urlencode

from scigraph.security import ApiRole, TokenPolicy, hash_bearer_token
from scigraph.server import SciGraphApp, _is_loopback_host

MCP_EXTRA_HINT = "pip install 'axiom-scigraph[mcp]'"
"""Install hint embedded in the ImportError raised when the SDK is absent."""

BEARER_TOKEN_ENV = "SCIGRAPH_MCP_BEARER_TOKEN"
BEARER_TOKEN_FILE_ENV = "SCIGRAPH_MCP_BEARER_TOKEN_FILE"

_MAX_TOOL_ARGUMENT_BYTES = 2 * 1024 * 1024


class McpToolError(Exception):
    """Tool-call failure surfaced to the MCP client as ``is_error`` content."""


class McpExtraMissingError(ImportError):
    """Raised when the optional ``mcp`` SDK is not installed."""


@dataclass(frozen=True)
class ToolCallResult:
    """Normalized outcome of dispatching one MCP tool call through SciGraphApp."""

    status: int
    content_type: str
    data: Any

    @property
    def is_error(self) -> bool:
        return self.status >= 400


def _import_mcp_module(name: str) -> ModuleType:
    """Import an ``mcp`` submodule; raises McpExtraMissingError when absent."""
    try:
        return importlib.import_module(name)
    except ImportError as exc:
        raise McpExtraMissingError(
            "The 'mcp' optional dependency is not installed. "
            f"Install it with: {MCP_EXTRA_HINT}"
        ) from exc


def require_mcp_sdk() -> None:
    """Import the MCP SDK or raise ImportError naming the ``axiom-scigraph[mcp]`` extra."""
    _import_mcp_module("mcp.server")
    _import_mcp_module("mcp.types")


def _str_arg(args: Mapping[str, Any], key: str) -> str | None:
    value = args.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise McpToolError(f"argument {key!r} must be a string")
    return value


def _required_str_arg(args: Mapping[str, Any], key: str) -> str:
    value = _str_arg(args, key)
    if value is None or not value.strip():
        raise McpToolError(f"missing required argument {key!r}")
    return value


def _bool_arg(args: Mapping[str, Any], key: str) -> bool:
    value = args.get(key)
    if value is None:
        return False
    if not isinstance(value, bool):
        raise McpToolError(f"argument {key!r} must be a boolean")
    return value


def _int_arg(args: Mapping[str, Any], key: str) -> int | None:
    value = args.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise McpToolError(f"argument {key!r} must be an integer")
    return value


def _float_arg(args: Mapping[str, Any], key: str) -> float | None:
    value = args.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise McpToolError(f"argument {key!r} must be a number")
    return float(value)


def _query_target(path: str, params: Mapping[str, str | int | bool | None]) -> str:
    filtered = {k: v for k, v in params.items() if v is not None and v != ""}
    if not filtered:
        return path
    return f"{path}?{urlencode(filtered)}"


def _json_body(payload: Mapping[str, Any]) -> bytes:
    body = json.dumps(payload).encode("utf-8")
    if len(body) > _MAX_TOOL_ARGUMENT_BYTES:
        raise McpToolError(f"tool arguments exceed {_MAX_TOOL_ARGUMENT_BYTES} bytes")
    return body


@dataclass(frozen=True)
class McpToolSpec:
    """One MCP tool: wire schema plus a pure function mapping args to an HTTP dispatch."""

    name: str
    description: str
    input_schema: Mapping[str, Any]
    build_request: Callable[[Mapping[str, Any]], tuple[str, str, bytes]]

    @property
    def required_role(self) -> ApiRole:
        """Documented minimum role; enforcement lives in SciGraphApp's guard."""
        return _TOOL_REQUIRED_ROLES[self.name]


def _get(
    path: str, params: Mapping[str, str | int | bool | None] | None = None
) -> tuple[str, str, bytes]:
    return ("GET", _query_target(path, params or {}), b"")


def _build_health(args: Mapping[str, Any]) -> tuple[str, str, bytes]:
    del args
    return _get("/health")


def _build_list_claims(args: Mapping[str, Any]) -> tuple[str, str, bytes]:
    return _get(
        "/api/v1/claims",
        {
            "intervention": _str_arg(args, "intervention"),
            "condition": _str_arg(args, "condition"),
            "outcome": _str_arg(args, "outcome"),
            "direction": _str_arg(args, "direction"),
            "paper_id": _str_arg(args, "paper_id"),
        },
    )


def _build_list_papers(args: Mapping[str, Any]) -> tuple[str, str, bytes]:
    return _get(
        "/api/v1/papers",
        {"include_full_text": _bool_arg(args, "include_full_text") or None},
    )


def _build_get_paper(args: Mapping[str, Any]) -> tuple[str, str, bytes]:
    return _get(
        "/api/v1/papers",
        {
            "paper_id": _required_str_arg(args, "paper_id"),
            "include_full_text": _bool_arg(args, "include_full_text") or None,
        },
    )


def _build_contradictions(args: Mapping[str, Any]) -> tuple[str, str, bytes]:
    del args
    return _get("/api/v1/contradictions")


def _build_consensus(args: Mapping[str, Any]) -> tuple[str, str, bytes]:
    del args
    return _get("/api/v1/consensus")


def _build_prioritize(args: Mapping[str, Any]) -> tuple[str, str, bytes]:
    del args
    return _get("/api/v1/prioritize")


def _build_report(args: Mapping[str, Any]) -> tuple[str, str, bytes]:
    fmt = _str_arg(args, "format") or "json"
    return _get("/api/v1/report", {"format": fmt})


def _build_adjudications(args: Mapping[str, Any]) -> tuple[str, str, bytes]:
    del args
    return _get("/api/v1/adjudications")


def _build_audit(args: Mapping[str, Any]) -> tuple[str, str, bytes]:
    return _get(
        "/api/v1/audit",
        {
            "action": _str_arg(args, "action"),
            "limit": _int_arg(args, "limit"),
        },
    )


def _build_adjudicate(args: Mapping[str, Any]) -> tuple[str, str, bytes]:
    payload: dict[str, Any] = {
        "signature": _required_str_arg(args, "signature"),
        "verdict": _required_str_arg(args, "verdict"),
    }
    note = _str_arg(args, "note")
    if note is not None:
        payload["note"] = note
    splits = args.get("splits")
    if splits is not None:
        if not isinstance(splits, list):
            raise McpToolError("argument 'splits' must be an array of objects")
        payload["splits"] = splits
    return ("POST", "/api/v1/adjudications", _json_body(payload))


def _build_verify_papers(args: Mapping[str, Any]) -> tuple[str, str, bytes]:
    papers = args.get("papers")
    if not isinstance(papers, list):
        raise McpToolError("missing required argument 'papers' (array of Paper objects)")
    persist = _bool_arg(args, "persist")
    return (
        "POST",
        _query_target("/api/v1/verify", {"persist": persist or None}),
        _json_body({"papers": papers}),
    )


def _build_watches(args: Mapping[str, Any]) -> tuple[str, str, bytes]:
    del args
    return _get("/api/v1/watches")


def _build_watch_add(args: Mapping[str, Any]) -> tuple[str, str, bytes]:
    payload: dict[str, Any] = {
        "intervention": _required_str_arg(args, "intervention"),
        "outcome": _required_str_arg(args, "outcome"),
        "webhook_url": _required_str_arg(args, "webhook_url"),
    }
    watch_id = _str_arg(args, "watch_id")
    if watch_id is not None:
        payload["watch_id"] = watch_id
    min_consecutive = _int_arg(args, "min_consecutive_flips")
    if min_consecutive is not None:
        payload["min_consecutive_flips"] = min_consecutive
    min_score_delta = _float_arg(args, "min_score_delta")
    if min_score_delta is not None:
        payload["min_score_delta"] = min_score_delta
    daily_cap = _int_arg(args, "daily_digest_cap")
    if daily_cap is not None:
        payload["daily_digest_cap"] = daily_cap
    return ("POST", "/api/v1/watches", _json_body(payload))


def _build_watch_remove(args: Mapping[str, Any]) -> tuple[str, str, bytes]:
    watch_id = _required_str_arg(args, "watch_id")
    return ("DELETE", f"/api/v1/watches/{quote(watch_id, safe='')}", b"")


_EMPTY_SCHEMA: Mapping[str, Any] = {"type": "object", "properties": {}}

MCP_TOOLS: tuple[McpToolSpec, ...] = (
    McpToolSpec(
        name="scigraph_health",
        description="Report SciGraph service health and corpus counts.",
        input_schema=_EMPTY_SCHEMA,
        build_request=_build_health,
    ),
    McpToolSpec(
        name="scigraph_list_claims",
        description=(
            "Query verified claims in the claim graph, optionally filtered by "
            "intervention, condition, outcome, effect direction, or paper_id."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "intervention": {"type": "string"},
                "condition": {"type": "string"},
                "outcome": {"type": "string"},
                "direction": {
                    "type": "string",
                    "enum": ["increases", "decreases", "no_effect"],
                },
                "paper_id": {"type": "string"},
            },
        },
        build_request=_build_list_claims,
    ),
    McpToolSpec(
        name="scigraph_list_papers",
        description=(
            "List papers in the claim graph. Paper full_text is omitted unless "
            "include_full_text is true."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "include_full_text": {"type": "boolean", "default": False},
            },
        },
        build_request=_build_list_papers,
    ),
    McpToolSpec(
        name="scigraph_get_paper",
        description="Fetch one paper's metadata (and optionally full text) by paper_id.",
        input_schema={
            "type": "object",
            "required": ["paper_id"],
            "properties": {
                "paper_id": {"type": "string"},
                "include_full_text": {"type": "boolean", "default": False},
            },
        },
        build_request=_build_get_paper,
    ),
    McpToolSpec(
        name="scigraph_contradictions",
        description=(
            "Detect contradictions between claims and list proposed "
            "falsifiable experiments, with adjudication status when a "
            "workspace is bound."
        ),
        input_schema=_EMPTY_SCHEMA,
        build_request=_build_contradictions,
    ),
    McpToolSpec(
        name="scigraph_consensus",
        description=(
            "Compute topic consensus and per-claim evidence scores "
            "(GRADE-style weighting)."
        ),
        input_schema=_EMPTY_SCHEMA,
        build_request=_build_consensus,
    ),
    McpToolSpec(
        name="scigraph_prioritize",
        description="Rank falsifiable experiments for detected contradictions by ROI.",
        input_schema=_EMPTY_SCHEMA,
        build_request=_build_prioritize,
    ),
    McpToolSpec(
        name="scigraph_report",
        description=(
            "Render the full SciGraph report. format: json (default), markdown, "
            "html, or sarif."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "format": {
                    "type": "string",
                    "enum": ["json", "markdown", "html", "sarif"],
                    "default": "json",
                },
            },
        },
        build_request=_build_report,
    ),
    McpToolSpec(
        name="scigraph_adjudications",
        description="List adjudication records with lifecycle status for the bound workspace.",
        input_schema=_EMPTY_SCHEMA,
        build_request=_build_adjudications,
    ),
    McpToolSpec(
        name="scigraph_audit",
        description=(
            "Read workspace audit log events, optionally filtered by action "
            "and limited to the most recent entries."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "action": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1},
            },
        },
        build_request=_build_audit,
    ),
    McpToolSpec(
        name="scigraph_adjudicate",
        description=(
            "Adjudicate a detected contradiction by signature. verdict is one of "
            "uphold, dismiss, split; split requires 'splits' (per-condition "
            "uphold/dismiss verdicts). Requires the adjudicator role. Idempotent "
            "replays return the existing records."
        ),
        input_schema={
            "type": "object",
            "required": ["signature", "verdict"],
            "properties": {
                "signature": {"type": "string"},
                "verdict": {
                    "type": "string",
                    "enum": ["uphold", "dismiss", "split"],
                },
                "splits": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "required": ["condition", "verdict"],
                        "properties": {
                            "condition": {"type": "string"},
                            "verdict": {"type": "string", "enum": ["uphold", "dismiss"]},
                        },
                    },
                },
                "note": {"type": "string"},
            },
        },
        build_request=_build_adjudicate,
    ),
    McpToolSpec(
        name="scigraph_verify_papers",
        description=(
            "Extract and verify claims from submitted Paper objects against the "
            "verbatim-evidence gate. With persist=true (requires a bound "
            "workspace and the ingestor role) papers are ingested into the "
            "workspace graph."
        ),
        input_schema={
            "type": "object",
            "required": ["papers"],
            "properties": {
                "papers": {"type": "array", "items": {"type": "object"}},
                "persist": {"type": "boolean", "default": False},
            },
        },
        build_request=_build_verify_papers,
    ),
    McpToolSpec(
        name="scigraph_watches",
        description=(
            "List persisted consensus watches for the bound workspace, "
            "including quiet-mode hysteresis and digest-cap state."
        ),
        input_schema=_EMPTY_SCHEMA,
        build_request=_build_watches,
    ),
    McpToolSpec(
        name="scigraph_watch_add",
        description=(
            "Register a consensus watch on a topic (intervention + outcome). "
            "Fires a consensus_flip webhook when the topic's consensus "
            "direction or contested status flips. Requires the admin role. "
            "Hysteresis: min_consecutive_flips consecutive flip diffs OR "
            "min_score_delta score delta; daily_digest_cap bounds fires per "
            "UTC day."
        ),
        input_schema={
            "type": "object",
            "required": ["intervention", "outcome", "webhook_url"],
            "properties": {
                "intervention": {"type": "string"},
                "outcome": {"type": "string"},
                "webhook_url": {"type": "string"},
                "watch_id": {"type": "string"},
                "min_consecutive_flips": {"type": "integer", "minimum": 1},
                "min_score_delta": {"type": "number", "minimum": 0.0, "maximum": 1.0},
                "daily_digest_cap": {"type": "integer", "minimum": 1},
            },
        },
        build_request=_build_watch_add,
    ),
    McpToolSpec(
        name="scigraph_watch_remove",
        description=(
            "Unregister a consensus watch by watch_id. Requires the admin role."
        ),
        input_schema={
            "type": "object",
            "required": ["watch_id"],
            "properties": {"watch_id": {"type": "string"}},
        },
        build_request=_build_watch_remove,
    ),
)

_TOOL_REQUIRED_ROLES: dict[str, ApiRole] = {
    "scigraph_health": "reader",
    "scigraph_list_claims": "reader",
    "scigraph_list_papers": "reader",
    "scigraph_get_paper": "reader",
    "scigraph_contradictions": "reader",
    "scigraph_consensus": "reader",
    "scigraph_prioritize": "reader",
    "scigraph_report": "reader",
    "scigraph_adjudications": "reader",
    "scigraph_audit": "reader",
    "scigraph_adjudicate": "adjudicator",
    "scigraph_verify_papers": "ingestor",
    "scigraph_watches": "reader",
    "scigraph_watch_add": "admin",
    "scigraph_watch_remove": "admin",
}

_MCP_TOOLS_BY_NAME: dict[str, McpToolSpec] = {spec.name: spec for spec in MCP_TOOLS}


def list_tool_specs() -> tuple[McpToolSpec, ...]:
    """Return the registered MCP tool specs (stdlib-only, SDK not required)."""
    return MCP_TOOLS


def dispatch_tool_call(
    app: SciGraphApp,
    tool_name: str,
    arguments: Mapping[str, Any] | None,
    *,
    authorization_header: str | None = None,
    remote_addr: str = "mcp",
) -> ToolCallResult:
    """Dispatch one MCP tool call through ``SciGraphApp.handle_request``.

    The tool name selects a request builder; the resulting (method, target,
    body) triple is dispatched exactly like an HTTP request, so authz, rate
    limiting, workspace scoping, and validation are identical to REST.

    ``remote_addr`` feeds the rate limiter; callers on multi-tenant
    transports should pass a per-client key — the default ``"mcp"`` puts
    all clients in one bucket (documented limitation for stdio, which has
    a single client anyway).
    """
    spec = _MCP_TOOLS_BY_NAME.get(tool_name)
    if spec is None:
        available = ", ".join(sorted(_MCP_TOOLS_BY_NAME))
        raise McpToolError(f"unknown tool {tool_name!r}; available tools: {available}")
    args: Mapping[str, Any] = arguments if isinstance(arguments, Mapping) else {}
    method, target, body = spec.build_request(args)
    status, content_type, body_text = app.handle_request(
        method,
        target,
        body,
        incoming_header=authorization_header,
        remote_addr=remote_addr,
    )
    if "json" in content_type:
        try:
            data: Any = json.loads(body_text)
        except json.JSONDecodeError:
            data = body_text
    else:
        data = body_text
    return ToolCallResult(status=status, content_type=content_type, data=data)


def format_tool_result(result: ToolCallResult) -> str:
    """Serialize a ToolCallResult to the text payload returned to the MCP client."""
    if isinstance(result.data, str):
        return result.data
    return json.dumps(result.data, indent=2, sort_keys=True) + "\n"


# ---------------------------------------------------------------------------
# Auth helpers (stdlib-only; unit-testable without the SDK)
# ---------------------------------------------------------------------------


def resolve_stdio_bearer_token(
    *,
    bearer_token: str | None = None,
    bearer_token_file: str | None = None,
    environ: Mapping[str, str] | None = None,
) -> str | None:
    """Resolve the static stdio bearer token.

    Resolution order: explicit ``bearer_token`` argument,
    ``bearer_token_file`` (path to a file containing the raw token),
    ``SCIGRAPH_MCP_BEARER_TOKEN_FILE``, ``SCIGRAPH_MCP_BEARER_TOKEN``.
    File-based sources win over the raw-token env var so a token file
    deliberately provisioned by an operator is not shadowed by a stale
    env var. File contents are stripped of surrounding whitespace.
    Returns None when nothing is configured.
    """
    env = environ if environ is not None else os.environ
    if bearer_token is not None and bearer_token.strip():
        return bearer_token.strip()

    file_path = bearer_token_file
    if file_path is None:
        file_path = env.get(BEARER_TOKEN_FILE_ENV)
    if file_path:
        try:
            token = Path(file_path).read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise McpToolError(
                f"Cannot read MCP bearer token file {file_path!r}: {exc}"
            ) from exc
        if token:
            return token

    env_token = env.get(BEARER_TOKEN_ENV, "").strip()
    return env_token or None


def stdio_authorization_header(token: str | None) -> str | None:
    """Wrap a raw bearer token as an Authorization header value for stdio dispatch."""
    if token is None:
        return None
    return f"Bearer {token}"


def client_addr_from_context(ctx: object) -> str | None:
    """Extract the client host from an MCP request context.

    Streamable HTTP transports attach the Starlette request to the handler
    context (``ctx.request.client.host``). Returns None on stdio or when the
    transport does not expose a client — callers then keep the shared
    ``"mcp"`` rate-limit bucket. Behind a reverse proxy this is the proxy
    address; ``X-Forwarded-For`` is intentionally not trusted.
    """
    request = getattr(ctx, "request", None)
    client = getattr(request, "client", None)
    host = getattr(client, "host", None)
    if isinstance(host, str) and host.strip():
        return host.strip()
    return None


def authorization_header_from_context(ctx: object) -> str | None:
    """Extract the per-request ``Authorization`` header from an MCP request context.

    Streamable HTTP transports attach the Starlette request to the handler
    context (``ctx.request``); alternate shapes expose ``ctx.headers`` or
    ``ctx.transport.headers``. Returns None on stdio or when absent —
    ``SciGraphApp`` then applies the same 401 the REST layer would.
    """
    candidates: list[object] = [getattr(ctx, "request", None)]
    headers_obj = getattr(ctx, "headers", None)
    if headers_obj is not None:
        candidates.append(headers_obj)
    transport = getattr(ctx, "transport", None)
    if transport is not None:
        candidates.append(getattr(transport, "headers", None))

    for candidate in candidates:
        if candidate is None:
            continue
        headers = getattr(candidate, "headers", candidate)
        if not isinstance(headers, Mapping):
            continue
        for key in ("authorization", "Authorization"):
            value = headers.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return None


# ---------------------------------------------------------------------------
# Token verifier for Streamable HTTP transport (reuses TokenPolicy digests)
# ---------------------------------------------------------------------------


class SciGraphTokenVerifier:
    """MCP SDK ``TokenVerifier`` backed by SciGraph ``TokenPolicy`` digests.

    Only the SHA-256 digests configured in the token policy file are held;
    raw tokens are hashed with :func:`hash_bearer_token` and compared in
    constant time, exactly like :class:`scigraph.security.AuthGate`.
    """

    def __init__(self, policies: Sequence[TokenPolicy]) -> None:
        self._policies: tuple[TokenPolicy, ...] = tuple(policies)

    async def verify_token(self, token: str) -> Any | None:
        """Return an SDK AccessToken for a configured bearer token, else None."""
        candidate_digest = hash_bearer_token(token)
        matched: TokenPolicy | None = None
        for policy in self._policies:
            if hmac.compare_digest(candidate_digest, policy.token_sha256):
                matched = policy
        if matched is None:
            return None
        # Imported lazily: mcp is an optional extra.
        provider = _import_mcp_module("mcp.server.auth.provider")
        return provider.AccessToken(
            token=token,
            client_id=matched.label or matched.org_id,
            scopes=[matched.role],
            expires_at=None,
        )


# ---------------------------------------------------------------------------
# SDK-bound server construction and transport runners (require the extra)
# ---------------------------------------------------------------------------


def build_mcp_server(
    app: SciGraphApp,
    *,
    bearer_token: str | None = None,
) -> Any:
    """Build the lowlevel MCP ``Server`` exposing the SciGraph tool surface.

    ``bearer_token`` pins a static ``Authorization: Bearer`` header for every
    dispatch (stdio mode). When None, the per-request header is extracted
    from the transport context (streamable HTTP mode); stdio then dispatches
    unauthenticated and the app's AuthGate decides (401 when policies are
    configured, open local mode otherwise).
    """
    require_mcp_sdk()
    server_mod = _import_mcp_module("mcp.server")
    types = _import_mcp_module("mcp.types")
    Server = server_mod.Server

    static_header = stdio_authorization_header(bearer_token)

    async def on_list_tools(ctx: Any, params: Any) -> Any:
        del ctx, params
        return types.ListToolsResult(
            tools=[
                types.Tool(
                    name=spec.name,
                    description=spec.description,
                    input_schema=dict(spec.input_schema),
                )
                for spec in MCP_TOOLS
            ]
        )

    async def on_call_tool(ctx: Any, params: Any) -> Any:
        request = getattr(params, "name", None)
        arguments = getattr(params, "arguments", None)
        tool_name = request if isinstance(request, str) else ""
        header = (
            static_header
            if static_header is not None
            else authorization_header_from_context(ctx)
        )
        try:
            result = dispatch_tool_call(
                app,
                tool_name,
                arguments if isinstance(arguments, Mapping) else None,
                authorization_header=header,
                remote_addr=client_addr_from_context(ctx) or "mcp",
            )
        except McpToolError as exc:
            return types.CallToolResult(
                content=[types.TextContent(type="text", text=str(exc))],
                is_error=True,
            )
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=format_tool_result(result))],
            is_error=result.is_error,
        )

    return Server(
        "scigraph",
        version="0.1.0",
        title="SciGraph",
        description=(
            "SciGraph neuro-symbolic claim verification, contradiction "
            "detection, consensus, and adjudication tools."
        ),
        on_list_tools=on_list_tools,
        on_call_tool=on_call_tool,
    )


def run_mcp_stdio(app: SciGraphApp, *, bearer_token: str | None = None) -> int:
    """Serve the MCP tool surface over stdio until the client disconnects."""
    require_mcp_sdk()
    stdio_mod = _import_mcp_module("mcp.server.stdio")
    server = build_mcp_server(app, bearer_token=bearer_token)

    async def _serve() -> None:
        async with stdio_mod.stdio_server() as (read_stream, write_stream):
            await server.run(
                read_stream,
                write_stream,
                server.create_initialization_options(),
            )

    try:
        asyncio.run(_serve())
    except KeyboardInterrupt:
        pass
    return 0


def run_mcp_http(
    app: SciGraphApp,
    *,
    host: str,
    port: int,
    token_policies: Sequence[TokenPolicy] = (),
) -> int:
    """Serve the MCP tool surface over Streamable HTTP.

    When ``token_policies`` is non-empty the SDK bearer middleware rejects
    requests without a configured token, and each tool call additionally
    forwards the ``Authorization`` header into ``SciGraphApp`` for role
    checks. With no policies the transport is open — this function refuses
    non-loopback binds itself, same invariant as ``create_http_server``.
    """
    if token_policies and not (
        app.auth_gate is not None and app.auth_gate.enabled
    ):
        raise ValueError(
            "run_mcp_http: token_policies requires app.auth_gate to be "
            "enabled; otherwise transport auth is on while SciGraph RBAC "
            "(reader/ingestor/adjudicator) is bypassed"
        )
    if not token_policies and not _is_loopback_host(host):
        raise ValueError(
            f"Refusing to bind MCP HTTP transport on non-loopback host "
            f"{host!r} without token policies; configure --tokens or bind "
            "a loopback address"
        )
    require_mcp_sdk()
    uvicorn = _import_mcp_module("uvicorn")

    server = build_mcp_server(app)
    verifier = SciGraphTokenVerifier(token_policies) if token_policies else None
    asgi_app = server.streamable_http_app(
        host=host,
        token_verifier=verifier,
    )
    config = uvicorn.Config(asgi_app, host=host, port=port, log_level="warning")
    uvicorn.Server(config).run()
    return 0
