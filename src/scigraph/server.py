from __future__ import annotations

import html
import ipaddress
import json
import re
import secrets
import signal
import sqlite3
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable
from contextvars import ContextVar
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import FrameType
from typing import Any, cast, get_args
from urllib.parse import parse_qs, unquote, urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from evals.benchmark import run_benchmark_audit
from graph.claim_graph import ClaimGraph
from graph.entities import derive_citation_edges, resolve_authors
from graph.scoring import compute_topic_consensus, score_claim_evidence
from graph.store import GraphSQLiteStore, load_graph_json
from ingest.extractor import extract_claims_from_paper
from ingest.verifier import verify_paper_claims
from scigraph.accounts import _KEEP_WORKSPACE, AccountStore, _KeepWorkspace
from scigraph.adjudication import (
    AdjudicationReadModel,
    AdjudicationRequest,
    pair_adjudication_status,
    visible_contradiction_pairs,
)
from scigraph.explorer import render_claim_graph_html
from scigraph.exporters import (
    export_json_bundle,
    export_sarif_v210,
    render_markdown_report,
)
from scigraph.io_utils import safe_warn
from scigraph.models import (
    ContradictionPair,
    EffectDirection,
    ExperimentReplication,
    ExperimentReplicationStatus,
    ExperimentRunRequest,
    FalsifiableExperiment,
    Paper,
    ReviewResolutionRequest,
    rederive_untrusted_doi_provenance,
)
from scigraph.orcid import OrcidClient, OrcidError, generate_pkce_pair
from scigraph.password_reset import deliver_reset_token
from scigraph.security import (
    ApiRole,
    AuthDecision,
    AuthGate,
    SlidingWindowRateLimiter,
    TokenPolicy,
)
from scigraph.signatures import (
    contradiction_signature_for_pair,
    pair_condition_keys,
)
from scigraph.workspace import WorkspaceAction, WorkspaceManager
from solver.prioritizer import prioritize_experiments
from solver.symbolic import detect_contradictions, propose_falsifiable_experiments

# Per-request tenant scope for routed (multi-org) serving, ADR-018.
# Set by _route_request after the auth guard resolves the caller's
# (org_id, workspace_id) claims; read by the graph/org_id/workspace_id
# properties. None in bound and standalone modes.
_REQUEST_SCOPE: ContextVar[tuple[str, str] | None] = ContextVar(
    "scigraph_request_scope", default=None
)

# Browser-facing ORCID OAuth endpoints (GET only, auth-exempt).
_ORCID_AUTH_PATHS = frozenset(
    {"/api/v1/auth/orcid/start", "/api/v1/auth/orcid/callback"}
)
# Self-serve password reset (POST only, auth-exempt, rate-limited in-handler).
# The reset token is the credential — no Bearer token exists yet.
_PASSWORD_RESET_PATHS = frozenset(
    {
        "/api/v1/auth/password-reset/request",
        "/api/v1/auth/password-reset/confirm",
    }
)
_ORCID_STATE_TTL_SECONDS = 600.0
_ORCID_STATE_MAX = 1024
# The AuthGate decision for the in-flight request, stashed by
# _evaluate_pre_body_guards so _route_request can derive scope even when
# guards ran earlier in the handler thread (skip_pre_body_guards path).
_REQUEST_DECISION: ContextVar[AuthDecision | None] = ContextVar(
    "scigraph_request_decision", default=None
)

_GRAPH_CACHE_LIMIT = 32

MAX_REQUEST_BYTES = 2 * 1024 * 1024
# Overall deadline for reading one request body. The socket timeout is
# per-read, so a client dripping bytes just under it could pin a handler
# thread indefinitely; this bounds the whole body read instead.
BODY_READ_DEADLINE_SECONDS = 30.0
_API_VERSION = "0.1.0"
_SQLITE_SUFFIXES = frozenset({".db", ".sqlite", ".sqlite3"})
_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_WORKSPACE_ACTIONS: tuple[WorkspaceAction, ...] = get_args(WorkspaceAction)

# HTML surfaces that render workspace data and therefore require the same
# Bearer-token gate as /api/*. The AXIOM app shell is also served ungated at
# /app so a token can be entered before any API call is made.
_AUTH_GATED_PAGES = frozenset({"/", "/classic", "/explorer"})

_UI_DIR = Path(__file__).resolve().parent / "ui"
_UI_ASSET_TYPES: dict[str, str] = {
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".txt": "text/plain; charset=utf-8",
    ".json": "application/json",
    # index.html is intentionally absent: the shell is served only through
    # _handle_app_shell so __SG_CTX__ is always substituted.
}


def _sanitize_request_id(raw: str | None) -> str:
    """Return stripped raw request ID if valid, otherwise generate a fresh UUID hex."""
    if raw is not None:
        stripped = raw.strip()
        if _REQUEST_ID_PATTERN.fullmatch(stripped):
            return stripped
    return uuid.uuid4().hex


class WatchCreateRequest(BaseModel):
    """Validated consensus-watch registration body (REST / MCP)."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    intervention: str = Field(min_length=1)
    outcome: str = Field(min_length=1)
    webhook_url: str = Field(min_length=1)
    watch_id: str | None = None
    min_consecutive_flips: int = Field(default=1, ge=1)
    min_score_delta: float = Field(default=0.0, ge=0.0, le=1.0)
    daily_digest_cap: int = Field(default=10, ge=1)


class ServerResponse(BaseModel):
    """Structured HTTP response returned by SciGraphApp."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    status: int
    content_type: str
    body: str
    allow: str | None = None
    content_length: int | None = None
    location: str | None = None


def _json_response(
    status: int,
    payload: object,
    *,
    allow: str | None = None,
) -> ServerResponse:
    return ServerResponse(
        status=status,
        content_type="application/json",
        body=json.dumps(payload, indent=2) + "\n",
        allow=allow,
    )


def _error_response(
    status: int,
    message: str,
    *,
    allow: str | None = None,
) -> ServerResponse:
    return _json_response(status, {"error": message}, allow=allow)


def _orcid_success_page(
    token: str, *, email: str, role: str, orcid_id: str
) -> ServerResponse:
    """Interheight that stores the session token and enters the app shell."""
    token_js = json.dumps(token)
    email_html = html.escape(email)
    role_html = html.escape(role)
    orcid_html = html.escape(orcid_id)
    body = (
        "<!doctype html><html><head><meta charset=\"utf-8\">"
        "<title>Signed in — SciGraph</title></head><body>"
        "<p>Signed in as "
        f"<strong>{email_html}</strong> ({role_html}) via ORCID "
        f"<code>{orcid_html}</code>. Redirecting…</p>"
        "<script>"
        f"try{{window.localStorage.setItem('scigraph.bearer_token',{token_js});}}"
        "catch(e){}"
        "window.location.replace('/');"
        "</script>"
        "</body></html>"
    )
    return ServerResponse(
        status=HTTPStatus.OK,
        content_type="text/html; charset=utf-8",
        body=body,
    )


def load_token_policies(path: Path) -> tuple[TokenPolicy, ...]:
    """Load and validate TokenPolicy entries from a JSON list or {'policies': [...]} file."""
    if not path.exists() or not path.is_file():
        raise ValueError(f"Token policies path does not exist or is not a file: {path}")

    try:
        raw_text = path.read_text(encoding="utf-8")
        decoded = json.loads(raw_text)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid token policies JSON in {path}: {exc}") from exc

    raw_policies: object
    if isinstance(decoded, list):
        raw_policies = decoded
    elif isinstance(decoded, dict):
        raw_policies = decoded.get("policies")
    else:
        raw_policies = None

    if not isinstance(raw_policies, list):
        raise ValueError(
            f"Token policies JSON in {path} must be a list or an object with a 'policies' list"
        )
    policies: list[TokenPolicy] = []
    for item in raw_policies:
        try:
            policies.append(TokenPolicy.model_validate(item))
        except ValidationError as exc:
            raise ValueError(f"Invalid token policy schema in {path}: {exc}") from exc
    return tuple(policies)


def _build_openapi_spec() -> dict[str, Any]:
    return {
        "openapi": "3.1.0",
        "info": {
            "title": "SciGraph Local API",
            "version": _API_VERSION,
            "description": (
                "Zero-dependency HTTP/REST API for SciGraph claim verification, "
                "contradiction detection, and report generation."
            ),
        },
        "paths": {
            "/health": {
                "get": {
                    "summary": "Health and corpus counts",
                    "responses": {
                        "200": {
                            "description": "Service health status",
                            "content": {"application/json": {"schema": {"type": "object"}}},
                        }
                    },
                }
            },
            "/metrics": {
                "get": {
                    "summary": "Prometheus-format operational metrics",
                    "responses": {
                        "200": {
                            "description": "Prometheus text exposition metrics",
                            "content": {
                                "text/plain; version=0.0.4; charset=utf-8": {
                                    "schema": {"type": "string"}
                                }
                            },
                        }
                    },
                }
            },
            "/api/v1/papers": {
                "get": {
                    "summary": "List papers in the graph (full_text omitted by default)",
                    "parameters": [
                        {"name": "paper_id", "in": "query", "schema": {"type": "string"}},
                        {
                            "name": "include_full_text",
                            "in": "query",
                            "schema": {"type": "boolean", "default": False},
                        },
                    ],
                    "responses": {
                        "200": {"description": "Matching papers"},
                        "400": {"description": "Invalid include_full_text parameter"},
                    },
                }
            },
            "/api/v1/claims": {
                "get": {
                    "summary": "Query verified claims in the graph",
                    "parameters": [
                        {"name": "intervention", "in": "query", "schema": {"type": "string"}},
                        {"name": "condition", "in": "query", "schema": {"type": "string"}},
                        {"name": "outcome", "in": "query", "schema": {"type": "string"}},
                        {
                            "name": "direction",
                            "in": "query",
                            "schema": {
                                "type": "string",
                                "enum": [d.value for d in EffectDirection],
                            },
                        },
                        {"name": "paper_id", "in": "query", "schema": {"type": "string"}},
                    ],
                    "responses": {
                        "200": {"description": "Matching claims"},
                        "400": {"description": "Invalid direction parameter"},
                    },
                }
            },
            "/api/v1/contradictions": {
                "get": {
                    "summary": "Detect contradictions and propose falsifiable experiments",
                    "responses": {
                        "200": {"description": "Detected contradictions and experiments"}
                    },
                }
            },
            "/api/v1/edges": {
                "get": {
                    "summary": "List evidence edges in the claim graph",
                    "responses": {
                        "200": {"description": "Evidence edges"}
                    },
                }
            },
            "/api/v1/authors": {
                "get": {
                    "summary": (
                        "List resolved author entities derived from paper "
                        "author strings (ADR-017; deterministic, "
                        "ambiguous candidates flagged)"
                    ),
                    "responses": {
                        "200": {"description": "Resolved authors"}
                    },
                }
            },
            "/api/v1/citations": {
                "get": {
                    "summary": (
                        "List paper→paper citation edges derived from "
                        "structured reference DOIs (ADR-017; empty when no "
                        "connector supplies reference data)"
                    ),
                    "responses": {
                        "200": {"description": "Citation edges"}
                    },
                }
            },
            "/api/v1/benchmark": {
                "get": {
                    "summary": "Run the deterministic 30-paper benchmark corpus audit",
                    "responses": {
                        "200": {"description": "BenchmarkMetrics payload"}
                    },
                }
            },
            "/api/v1/benchmark/audit": {
                "get": {
                    "summary": (
                        "Benchmark audit bundle: aggregate metrics plus "
                        "per-paper outcomes, per-paper verification reports, "
                        "and per-decoy adversarial results"
                    ),
                    "responses": {
                        "200": {
                            "description": (
                                "Benchmark audit payload (metrics, papers, "
                                "decoys, reports, contradictions, experiments)"
                            )
                        }
                    },
                }
            },
            "/api/v1/needs-review": {
                "get": {
                    "summary": (
                        "List claim proposals staged in needs_review.jsonl "
                        "for this workspace (EXP-A review queue, read-only)"
                    ),
                    "parameters": [
                        {
                            "name": "limit",
                            "in": "query",
                            "schema": {"type": "integer", "minimum": 1},
                        },
                    ],
                    "responses": {
                        "200": {"description": "Staged review items"},
                        "400": {"description": "Unbound workspace or invalid query parameter"},
                        "404": {"description": "Workspace not found"},
                    },
                }
            },
            "/api/v1/needs-review/resolve": {
                "post": {
                    "summary": (
                        "Record an operator triage decision (accepted/dismissed) "
                        "for a staged needs_review item; adjudicator role required "
                        "when auth is enabled"
                    ),
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["paper_id", "claim_id", "status"],
                                    "properties": {
                                        "paper_id": {"type": "string"},
                                        "claim_id": {"type": "string"},
                                        "status": {
                                            "type": "string",
                                            "enum": ["accepted", "dismissed"],
                                        },
                                        "note": {"type": "string"},
                                    },
                                }
                            }
                        },
                    },
                    "responses": {
                        "200": {"description": "Resolution recorded"},
                        "400": {"description": "Invalid payload or unbound workspace"},
                        "401": {"description": "Missing or invalid credentials"},
                        "403": {"description": "Insufficient role"},
                        "404": {"description": "No staged item matches"},
                    },
                }
            },
            "/api/v1/experiments/runs": {
                "get": {
                    "summary": (
                        "List recorded executions of proposed falsifiable "
                        "experiments (reproducibility log, read-only)"
                    ),
                    "parameters": [
                        {
                            "name": "experiment_id",
                            "in": "query",
                            "schema": {"type": "string"},
                        },
                    ],
                    "responses": {
                        "200": {"description": "Recorded experiment runs"},
                        "400": {"description": "Unbound workspace"},
                        "404": {"description": "Workspace not found"},
                    },
                },
                "post": {
                    "summary": (
                        "Record the outcome of executing a proposed "
                        "falsifiable experiment; adjudicator role required "
                        "when auth is enabled. experiment_id must match a "
                        "currently proposed experiment."
                    ),
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["experiment_id", "outcome"],
                                    "properties": {
                                        "experiment_id": {"type": "string"},
                                        "outcome": {
                                            "type": "string",
                                            "enum": [
                                                "supported",
                                                "refuted",
                                                "inconclusive",
                                            ],
                                        },
                                        "note": {"type": "string"},
                                        "evidence_ref": {
                                            "type": "string",
                                            "description": (
                                                "DOI or URL of the "
                                                "replication report"
                                            ),
                                        },
                                    },
                                }
                            }
                        },
                    },
                    "responses": {
                        "200": {"description": "Run recorded"},
                        "400": {
                            "description": (
                                "Invalid payload, unbound workspace, or "
                                "unknown experiment_id"
                            )
                        },
                        "401": {"description": "Missing or invalid credentials"},
                        "403": {"description": "Insufficient role"},
                        "404": {"description": "Workspace not found"},
                    },
                },
            },
            "/api/v1/consensus": {
                "get": {
                    "summary": "Compute topic consensus and claim evidence scores",
                    "responses": {
                        "200": {"description": "Topic consensus and claim evidence scores"}
                    },
                }
            },
            "/api/v1/prioritize": {
                "get": {
                    "summary": "Prioritize falsifiable experiments by ROI and cost tier",
                    "responses": {
                        "200": {"description": "Prioritized falsifiable experiments"}
                    },
                }
            },
            "/api/v1/report": {
                "get": {
                    "summary": "Render full SciGraph report",
                    "parameters": [
                        {
                            "name": "format",
                            "in": "query",
                            "schema": {
                                "type": "string",
                                "enum": ["json", "markdown", "html", "sarif"],
                                "default": "json",
                            },
                        }
                    ],
                    "responses": {
                        "200": {"description": "Rendered report"},
                        "400": {"description": "Unsupported report format"},
                    },
                }
            },
            "/api/v1/adjudications": {
                "get": {
                    "summary": "List adjudication records with lifecycle status",
                    "responses": {
                        "200": {"description": "Adjudication records and read-model views"},
                        "400": {"description": "Unbound workspace"},
                    },
                },
                "post": {
                    "summary": "Create an adjudication for a contradiction signature",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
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
                                                    "verdict": {
                                                        "type": "string",
                                                        "enum": ["uphold", "dismiss"],
                                                    },
                                                },
                                            },
                                        },
                                        "note": {"type": "string"},
                                    },
                                }
                            }
                        },
                    },
                    "responses": {
                        "200": {"description": "Adjudication record(s) written"},
                        "400": {"description": "Invalid request or unbound workspace"},
                        "403": {"description": "Requires adjudicator role"},
                        "404": {"description": "Unknown contradiction signature"},
                    },
                },
            },
            "/api/v1/watches": {
                "get": {
                    "summary": "List persisted consensus watches for the workspace",
                    "responses": {
                        "200": {"description": "Registered topic watches"},
                        "400": {"description": "Unbound workspace"},
                    },
                },
                "post": {
                    "summary": "Register a consensus watch on a topic",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["intervention", "outcome", "webhook_url"],
                                    "properties": {
                                        "intervention": {"type": "string"},
                                        "outcome": {"type": "string"},
                                        "webhook_url": {"type": "string"},
                                        "watch_id": {"type": "string"},
                                        "min_consecutive_flips": {
                                            "type": "integer",
                                            "minimum": 1,
                                            "default": 1,
                                        },
                                        "min_score_delta": {
                                            "type": "number",
                                            "minimum": 0.0,
                                            "maximum": 1.0,
                                            "default": 0.0,
                                        },
                                        "daily_digest_cap": {
                                            "type": "integer",
                                            "minimum": 1,
                                            "default": 10,
                                        },
                                    },
                                }
                            }
                        },
                    },
                    "responses": {
                        "200": {"description": "Watch registered"},
                        "400": {"description": "Invalid request or unbound workspace"},
                        "403": {"description": "Requires admin role"},
                    },
                },
            },
            "/api/v1/watches/{watch_id}": {
                "delete": {
                    "summary": "Unregister a consensus watch by id",
                    "parameters": [
                        {
                            "name": "watch_id",
                            "in": "path",
                            "required": True,
                            "schema": {"type": "string"},
                        }
                    ],
                    "responses": {
                        "200": {"description": "Watch removed"},
                        "400": {"description": "Invalid watch_id or unbound workspace"},
                        "403": {"description": "Requires admin role"},
                        "404": {"description": "Unknown watch id"},
                    },
                },
            },
            "/api/v1/audit": {
                "get": {
                    "summary": "Read workspace audit log events",
                    "parameters": [
                        {
                            "name": "action",
                            "in": "query",
                            "schema": {
                                "type": "string",
                                "enum": list(_WORKSPACE_ACTIONS),
                            },
                        },
                        {
                            "name": "limit",
                            "in": "query",
                            "schema": {"type": "integer", "minimum": 1},
                        },
                    ],
                    "responses": {
                        "200": {"description": "Workspace audit events"},
                        "400": {"description": "Unbound workspace or invalid query parameter"},
                        "404": {"description": "Workspace not found"},
                    },
                }
            },
            "/api/v1/verify": {
                "post": {
                    "summary": "Extract and verify claims from submitted papers",
                    "parameters": [
                        {
                            "name": "persist",
                            "in": "query",
                            "schema": {"type": "boolean", "default": False},
                        }
                    ],
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["papers"],
                                    "properties": {
                                        "papers": {"type": "array", "items": {"type": "object"}}
                                    },
                                }
                            }
                        },
                    },
                    "responses": {
                        "200": {"description": "Paper verification reports"},
                        "400": {"description": "Invalid JSON or Paper validation error"},
                        "413": {"description": "Request payload exceeds MAX_REQUEST_BYTES"},
                    },
                }
            },
            "/api/v1/papers/{paper_id}": {
                "delete": {
                    "summary": "Remove a paper and its claims from the workspace graph",
                    "parameters": [
                        {
                            "name": "paper_id",
                            "in": "path",
                            "required": True,
                            "schema": {"type": "string"},
                        }
                    ],
                    "responses": {
                        "200": {"description": "Paper removed from workspace"},
                        "400": {"description": "Invalid paper_id or unbound workspace"},
                        "404": {"description": "Paper or workspace not found"},
                    },
                }
            },
        },
    }


def _first_param(params: dict[str, list[str]], key: str) -> str | None:
    values = params.get(key)
    if not values:
        return None
    return values[0]


class SciGraphApp:
    """In-process HTTP request dispatcher for SciGraph."""

    def __init__(
        self,
        graph: ClaimGraph | None = None,
        *,
        auth_gate: AuthGate | None = None,
        rate_limiter: SlidingWindowRateLimiter | None = None,
        workspace_manager: WorkspaceManager | None = None,
        org_id: str | None = None,
        workspace_id: str | None = None,
        account_store: AccountStore | None = None,
        orcid_client: OrcidClient | None = None,
        password_reset_webhook_url: str | None = None,
        password_reset_sender: Callable[[str, bytes], int] | None = None,
    ) -> None:
        if graph is not None and workspace_manager is not None:
            raise ValueError("Cannot configure both an explicit graph and a workspace_manager")
        if orcid_client is not None and account_store is None:
            raise ValueError("orcid_client requires account_store")
        if password_reset_webhook_url is not None and account_store is None:
            raise ValueError("password_reset_webhook_url requires account_store")
        if password_reset_sender is not None and password_reset_webhook_url is None:
            raise ValueError("password_reset_sender requires password_reset_webhook_url")
        self.auth_gate: AuthGate | None = auth_gate
        self.rate_limiter: SlidingWindowRateLimiter | None = rate_limiter
        self.workspace_manager: WorkspaceManager | None = workspace_manager
        self._bound_org_id: str | None = org_id
        self._bound_workspace_id: str | None = workspace_id
        self.account_store: AccountStore | None = account_store
        self._orcid_client: OrcidClient | None = orcid_client
        self._password_reset_webhook_url: str | None = password_reset_webhook_url
        self._password_reset_sender = password_reset_sender
        # Single-use OAuth state nonces → (expiry epoch seconds, PKCE verifier).
        self._orcid_states: dict[str, tuple[float, str]] = {}
        self._auth_login_limiter = (
            SlidingWindowRateLimiter(max_requests=10, window_seconds=60.0)
            if account_store is not None
            else None
        )
        self._auth_reset_limiter = (
            SlidingWindowRateLimiter(max_requests=10, window_seconds=60.0)
            if account_store is not None
            else None
        )
        # Routed mode resolves (org_id, workspace_id) per request from
        # token claims (ADR-018); bound/standalone modes use _local_graph.
        self._graph_cache: OrderedDict[tuple[str, str], ClaimGraph] = OrderedDict()
        self._graph_cache_lock = threading.Lock()
        self._workspace_known: set[tuple[str, str]] = set()
        if graph is not None:
            self._local_graph: ClaimGraph = graph
        elif (
            workspace_manager is not None
            and org_id is not None
            and workspace_id is not None
        ):
            self._local_graph = workspace_manager.load_graph(org_id, workspace_id)
        else:
            self._local_graph = ClaimGraph()
        self._lock = threading.Lock()
        self._started_at: float = time.monotonic()
        self._requests_total: int = 0
        self._errors_total: int = 0
        self._rate_limited_total: int = 0
        self._benchmark_audit_payload: dict[str, Any] | None = None

    # ---------- tenant scope (ADR-018) ----------

    @property
    def routed_mode(self) -> bool:
        """True when the server resolves (org, workspace) per request."""
        return (
            self.workspace_manager is not None
            and self._bound_org_id is None
            and self._bound_workspace_id is None
        )

    @property
    def org_id(self) -> str | None:
        scope = _REQUEST_SCOPE.get()
        if scope is not None:
            return scope[0]
        return self._bound_org_id

    @org_id.setter
    def org_id(self, value: str | None) -> None:
        self._bound_org_id = value

    @property
    def workspace_id(self) -> str | None:
        scope = _REQUEST_SCOPE.get()
        if scope is not None:
            return scope[1]
        return self._bound_workspace_id

    @workspace_id.setter
    def workspace_id(self, value: str | None) -> None:
        self._bound_workspace_id = value

    @property
    def graph(self) -> ClaimGraph:
        if self.routed_mode:
            scope = _REQUEST_SCOPE.get()
            if scope is not None:
                return self._graph_for(scope[0], scope[1])
        return self._local_graph

    @graph.setter
    def graph(self, value: ClaimGraph) -> None:
        scope = _REQUEST_SCOPE.get()
        if self.routed_mode and scope is not None:
            with self._graph_cache_lock:
                self._graph_cache[scope] = value
                self._graph_cache.move_to_end(scope)
                while len(self._graph_cache) > _GRAPH_CACHE_LIMIT:
                    self._graph_cache.popitem(last=False)
        else:
            self._local_graph = value

    def _graph_for(self, org_id: str, workspace_id: str) -> ClaimGraph:
        """Load (or reuse) the graph for a routed-mode tenant scope."""
        key = (org_id, workspace_id)
        with self._graph_cache_lock:
            cached = self._graph_cache.get(key)
            if cached is not None:
                self._graph_cache.move_to_end(key)
                return cached
        assert self.workspace_manager is not None
        graph = self.workspace_manager.load_graph(org_id, workspace_id)
        with self._graph_cache_lock:
            self._graph_cache[key] = graph
            self._graph_cache.move_to_end(key)
            while len(self._graph_cache) > _GRAPH_CACHE_LIMIT:
                self._graph_cache.popitem(last=False)
        return graph

    def _workspace_exists(self, org_id: str, workspace_id: str) -> bool:
        """Cached existence check for routed-mode scope validation."""
        key = (org_id, workspace_id)
        if key in self._workspace_known:
            return True
        assert self.workspace_manager is not None
        try:
            self.workspace_manager.get_workspace(org_id, workspace_id)
        except (FileNotFoundError, ValueError):
            return False
        self._workspace_known.add(key)
        return True

    def handle_request(
        self,
        method: str,
        target: str,
        body: bytes = b"",
        *,
        incoming_header: str | None = None,
        remote_addr: str = "local",
    ) -> tuple[int, str, str]:
        resp = self._dispatch(
            method.upper(),
            target,
            body,
            incoming_header,
            remote_addr,
        )
        return (resp.status, resp.content_type, resp.body)

    def _record_metrics(self, status: int) -> None:
        with self._lock:
            self._requests_total += 1
            if status == HTTPStatus.TOO_MANY_REQUESTS:
                self._rate_limited_total += 1
            if status >= 400:
                self._errors_total += 1

    def record_transport_error(self, status: int) -> None:
        """Record an HTTP-layer error (400/408/413) in request metrics before dispatch."""
        self._record_metrics(status)

    def check_pre_body_guards(
        self,
        method: str,
        target: str,
        *,
        incoming_header: str | None = None,
        remote_addr: str = "local",
    ) -> ServerResponse | None:
        """Check rate limiter and auth gate before reading a request body."""
        resp = self._evaluate_pre_body_guards(
            method.upper(),
            target,
            incoming_header=incoming_header,
            remote_addr=remote_addr,
        )
        if resp is not None:
            self._record_metrics(resp.status)
        return resp

    def _evaluate_pre_body_guards(
        self,
        method: str,
        target: str,
        *,
        incoming_header: str | None,
        remote_addr: str,
    ) -> ServerResponse | None:
        # Fresh decision slot per evaluation; the skip_pre_body_guards
        # dispatch path relies on the value stashed by the earlier call.
        _REQUEST_DECISION.set(None)
        if self.rate_limiter is not None:
            allowed, retry_after = self.rate_limiter.check(remote_addr)
            if not allowed:
                return _json_response(
                    HTTPStatus.TOO_MANY_REQUESTS,
                    {
                        "error": "rate_limit_exceeded",
                        "retry_after_seconds": round(retry_after, 3),
                    },
                )

        try:
            parsed = urlsplit(target)
        except ValueError as exc:
            return _error_response(HTTPStatus.BAD_REQUEST, f"Malformed request target: {exc}")
        path = parsed.path or "/"

        # /api/v1/auth/login is the credential exchange itself — it must
        # stay reachable without a Bearer token (rate-limited separately
        # inside the handler). The ORCID start/callback GETs are the
        # browser-facing leg of the same flow.
        auth_exempt = (
            (path == "/api/v1/auth/login" and method == "POST")
            or (
                path in _PASSWORD_RESET_PATHS
                and method == "POST"
            )
            or (
                path in _ORCID_AUTH_PATHS
                and method == "GET"
                and self._orcid_client is not None
            )
        )
        # With account sessions enabled, "/" must serve the shell ungated so
        # a browser can reach the sign-in screen (same rationale as "/app").
        gated_page = path in _AUTH_GATED_PAGES and not (
            path == "/" and self.account_store is not None
        )
        # /metrics exposes operational internals (request/error counts) —
        # gate it like an API route when auth is configured. /openapi.json
        # stays public: it is the published API contract, not telemetry.
        auth_gated_path = (
            path.startswith("/api/") or gated_page or path == "/metrics"
        )
        if (
            self.auth_gate is not None
            and self.auth_gate.enabled
            and not auth_exempt
            and auth_gated_path
        ):
            requires_ingestor = (
                (path == "/api/v1/verify" and method == "POST")
                or (path.startswith("/api/v1/papers/") and method == "DELETE")
            )
            requires_adjudicator = (
                (path == "/api/v1/adjudications" and method == "POST")
                or (path == "/api/v1/needs-review/resolve" and method == "POST")
                or (path == "/api/v1/experiments/runs" and method == "POST")
                or path == "/api/v1/audit"
            )
            requires_admin = (
                (path == "/api/v1/watches" and method == "POST")
                or (path.startswith("/api/v1/watches/") and method == "DELETE")
                or path == "/api/v1/auth/sessions"
                or path == "/api/v1/auth/sessions/revoke"
                or path == "/api/v1/auth/accounts"
                or path == "/api/v1/auth/accounts/update"
            )
            required_role: ApiRole = (
                "admin"
                if requires_admin
                else (
                    "adjudicator"
                    if requires_adjudicator
                    else ("ingestor" if requires_ingestor else "reader")
                )
            )
            decision = self.auth_gate.authorize(incoming_header, required_role)
            _REQUEST_DECISION.set(decision)
            if not decision.allowed:
                return _error_response(decision.status_code, decision.reason)
            if (
                self._bound_org_id is not None
                and decision.org_id != self._bound_org_id
            ):
                return _error_response(
                    HTTPStatus.FORBIDDEN,
                    "Token org_id does not match workspace org_id",
                )
            if self.routed_mode:
                # ADR-018: scope comes from token claims only. Org-scoped
                # tokens (no workspace_id) and unknown workspaces fail closed.
                if not decision.org_id or not decision.workspace_id:
                    return _error_response(
                        HTTPStatus.FORBIDDEN,
                        "workspace_scope_required: token lacks a workspace_id claim",
                    )
                if not self._workspace_exists(
                    decision.org_id, decision.workspace_id
                ):
                    return _error_response(
                        HTTPStatus.NOT_FOUND,
                        f"Workspace not found: {decision.org_id}/{decision.workspace_id}",
                    )

        return None

    def _dispatch(
        self,
        method: str,
        target: str,
        body: bytes,
        incoming_header: str | None,
        remote_addr: str,
        *,
        skip_pre_body_guards: bool = False,
    ) -> ServerResponse:
        previous_scope = _REQUEST_SCOPE.get()
        try:
            resp = self._route_request(
                method,
                target,
                body,
                incoming_header,
                remote_addr,
                skip_pre_body_guards=skip_pre_body_guards,
            )
        finally:
            _REQUEST_SCOPE.set(previous_scope)
        self._record_metrics(resp.status)
        return resp

    def _route_request(
        self,
        method: str,
        target: str,
        body: bytes,
        incoming_header: str | None,
        remote_addr: str,
        *,
        skip_pre_body_guards: bool = False,
    ) -> ServerResponse:
        if not skip_pre_body_guards:
            guard_resp = self._evaluate_pre_body_guards(
                method,
                target,
                incoming_header=incoming_header,
                remote_addr=remote_addr,
            )
            if guard_resp is not None:
                return guard_resp

        if self.routed_mode:
            # ADR-018: derive tenant scope from the authenticated claims
            # stashed by the guard. Ungated paths (health, shell) get no
            # scope and see the empty local graph.
            decision = _REQUEST_DECISION.get()
            if (
                decision is not None
                and decision.allowed
                and decision.org_id
                and decision.workspace_id
            ):
                _REQUEST_SCOPE.set((decision.org_id, decision.workspace_id))

        try:
            parsed = urlsplit(target)
        except ValueError as exc:
            return _error_response(HTTPStatus.BAD_REQUEST, f"Malformed request target: {exc}")
        path = parsed.path or "/"
        params = parse_qs(parsed.query, keep_blank_values=False)

        if path == "/":
            return self._require_get(method, lambda: self._handle_app_shell())
        if path == "/app":
            # Ungated shell: lets a browser session enter a Bearer token
            # before any gated API call (the shell itself carries no data).
            return self._require_get(method, lambda: self._handle_app_shell())
        if path in {"/classic", "/explorer"}:
            return self._require_get(method, lambda: self._handle_explorer(params))
        if path == "/ui" or path.startswith("/ui/"):
            return self._require_get(
                method, lambda: self._handle_ui_asset(path[len("/ui"):])
            )
        if path == "/health":
            if method == "HEAD":
                health_resp = self._handle_health()
                return ServerResponse(
                    status=health_resp.status,
                    content_type=health_resp.content_type,
                    body="",
                    content_length=len(health_resp.body.encode("utf-8")),
                )
            if method == "GET":
                return self._handle_health()
            return _error_response(
                HTTPStatus.METHOD_NOT_ALLOWED,
                f"Method {method} not allowed",
                allow="GET, HEAD",
            )
        if path == "/metrics":
            return self._require_get(method, lambda: self._handle_metrics())
        if path == "/openapi.json":
            return self._require_get(method, lambda: _json_response(200, _build_openapi_spec()))
        if path == "/api/v1/auth/login":
            if method != "POST":
                return _error_response(
                    HTTPStatus.METHOD_NOT_ALLOWED,
                    f"Method {method} not allowed",
                    allow="POST",
                )
            return self._handle_auth_login(body, remote_addr)
        if path == "/api/v1/auth/logout":
            if method != "POST":
                return _error_response(
                    HTTPStatus.METHOD_NOT_ALLOWED,
                    f"Method {method} not allowed",
                    allow="POST",
                )
            return self._handle_auth_logout(incoming_header)
        if path == "/api/v1/auth/me":
            return self._require_get(
                method, lambda: self._handle_auth_me(incoming_header)
            )
        if path == "/api/v1/auth/sessions":
            return self._require_get(
                method, lambda: self._handle_auth_sessions()
            )
        if path == "/api/v1/auth/sessions/revoke":
            if method != "POST":
                return _error_response(
                    HTTPStatus.METHOD_NOT_ALLOWED,
                    f"Method {method} not allowed",
                    allow="POST",
                )
            return self._handle_auth_sessions_revoke(body)
        if path == "/api/v1/auth/accounts":
            return self._require_get(
                method, lambda: self._handle_auth_accounts()
            )
        if path == "/api/v1/auth/accounts/update":
            if method != "POST":
                return _error_response(
                    HTTPStatus.METHOD_NOT_ALLOWED,
                    f"Method {method} not allowed",
                    allow="POST",
                )
            return self._handle_auth_accounts_update(body)
        if path == "/api/v1/auth/orcid/start":
            if method != "GET":
                return _error_response(
                    HTTPStatus.METHOD_NOT_ALLOWED,
                    f"Method {method} not allowed",
                    allow="GET",
                )
            return self._handle_auth_orcid_start(remote_addr)
        if path == "/api/v1/auth/orcid/callback":
            if method != "GET":
                return _error_response(
                    HTTPStatus.METHOD_NOT_ALLOWED,
                    f"Method {method} not allowed",
                    allow="GET",
                )
            return self._handle_auth_orcid_callback(params, remote_addr)
        if path == "/api/v1/auth/password-reset/request":
            if method != "POST":
                return _error_response(
                    HTTPStatus.METHOD_NOT_ALLOWED,
                    f"Method {method} not allowed",
                    allow="POST",
                )
            return self._handle_password_reset_request(body, remote_addr)
        if path == "/api/v1/auth/password-reset/confirm":
            if method != "POST":
                return _error_response(
                    HTTPStatus.METHOD_NOT_ALLOWED,
                    f"Method {method} not allowed",
                    allow="POST",
                )
            return self._handle_password_reset_confirm(body, remote_addr)
        if path == "/api/v1/papers":
            return self._require_get(method, lambda: self._handle_papers(params))
        if path == "/api/v1/claims":
            return self._require_get(method, lambda: self._handle_claims(params))
        if path == "/api/v1/edges":
            return self._require_get(method, lambda: self._handle_edges())
        if path == "/api/v1/authors":
            return self._require_get(method, lambda: self._handle_authors())
        if path == "/api/v1/citations":
            return self._require_get(method, lambda: self._handle_citations())
        if path == "/api/v1/benchmark":
            return self._require_get(method, lambda: self._handle_benchmark())
        if path == "/api/v1/benchmark/audit":
            return self._require_get(method, lambda: self._handle_benchmark_audit())
        if path == "/api/v1/needs-review":
            return self._require_get(
                method, lambda: self._handle_needs_review(params)
            )
        if path == "/api/v1/needs-review/resolve":
            if method != "POST":
                return _error_response(
                    HTTPStatus.METHOD_NOT_ALLOWED,
                    f"Method {method} not allowed",
                    allow="POST",
                )
            return self._handle_needs_review_resolve(body, incoming_header)
        if path == "/api/v1/experiments/runs":
            if method == "POST":
                return self._handle_experiment_run_create(body, incoming_header)
            return self._require_get(
                method, lambda: self._handle_experiment_runs(params)
            )
        if path == "/api/v1/contradictions":
            return self._require_get(method, lambda: self._handle_contradictions())
        if path == "/api/v1/consensus":
            return self._require_get(method, lambda: self._handle_consensus())
        if path == "/api/v1/prioritize":
            return self._require_get(method, lambda: self._handle_prioritize())
        if path == "/api/v1/report":
            return self._require_get(method, lambda: self._handle_report(params))
        if path == "/api/v1/adjudications":
            if method == "GET":
                return self._require_get(
                    method, lambda: self._handle_adjudications_list()
                )
            if method == "POST":
                return self._handle_adjudications_create(body, incoming_header)
            return _error_response(
                HTTPStatus.METHOD_NOT_ALLOWED,
                f"Method {method} not allowed",
                allow="GET, POST",
            )
        if path == "/api/v1/watches":
            if method == "GET":
                return self._require_get(
                    method, lambda: self._handle_watches_list()
                )
            if method == "POST":
                return self._handle_watch_create(body, incoming_header)
            return _error_response(
                HTTPStatus.METHOD_NOT_ALLOWED,
                f"Method {method} not allowed",
                allow="GET, POST",
            )
        if path.startswith("/api/v1/watches/"):
            watch_id = unquote(path[len("/api/v1/watches/") :]).strip()
            if not watch_id or "/" in watch_id:
                return _error_response(HTTPStatus.BAD_REQUEST, "Invalid watch_id in path")
            if method != "DELETE":
                return _error_response(
                    HTTPStatus.METHOD_NOT_ALLOWED,
                    f"Method {method} not allowed",
                    allow="DELETE",
                )
            return self._handle_watch_remove(watch_id, incoming_header)
        if path == "/api/v1/audit":
            return self._require_get(method, lambda: self._handle_audit(params))
        if path == "/api/v1/verify":
            if method != "POST":
                return _error_response(
                    HTTPStatus.METHOD_NOT_ALLOWED,
                    f"Method {method} not allowed",
                    allow="POST",
                )
            return self._handle_verify(body, params)
        if path.startswith("/api/v1/papers/"):
            paper_id = unquote(path[len("/api/v1/papers/") :]).strip()
            if not paper_id or "/" in paper_id:
                return _error_response(HTTPStatus.BAD_REQUEST, "Invalid paper_id in path")
            if method != "DELETE":
                return _error_response(
                    HTTPStatus.METHOD_NOT_ALLOWED,
                    f"Method {method} not allowed",
                    allow="DELETE",
                )
            return self._handle_remove_paper(paper_id)

        return _error_response(HTTPStatus.NOT_FOUND, f"Unknown route: {path}")

    @staticmethod
    def _require_get(method: str, handler: Callable[[], ServerResponse]) -> ServerResponse:
        if method != "GET":
            return _error_response(
                HTTPStatus.METHOD_NOT_ALLOWED,
                f"Method {method} not allowed",
                allow="GET",
            )
        return handler()

    def _adjudication_read_model(self) -> AdjudicationReadModel | None:
        """Workspace adjudication read model, or None when unbound."""
        if (
            self.workspace_manager is None
            or self.org_id is None
            or self.workspace_id is None
        ):
            return None
        return self.workspace_manager.adjudication_read_model(
            self.org_id, self.workspace_id
        )

    def _graph_snapshot(self) -> ClaimGraph:
        """Take a consistent graph snapshot under the lock, then release.

        Read handlers snapshot once and run O(claims²) compute outside the
        lock so a slow report/consensus request cannot pin ``/health`` or
        serialize writers (TODO-6).
        """
        with self._lock:
            return self.graph.snapshot()

    def _detect_visible_contradictions(
        self, graph: ClaimGraph
    ) -> tuple[tuple[ContradictionPair, ...], AdjudicationReadModel | None]:
        """Detected contradictions minus adjudication-dismissed pairs."""
        contradictions = detect_contradictions(graph)
        read_model = self._adjudication_read_model()
        if read_model is None:
            return contradictions, None
        return (
            visible_contradiction_pairs(graph, contradictions, read_model),
            read_model,
        )

    def _handle_explorer(self, params: dict[str, list[str]]) -> ServerResponse:
        # EXP-B deep link: ?intervention=&outcome= focuses the topic
        # consensus row a consensus_flip alert points at. Keys are
        # canonicalized with the graph's own TopicKeyer so alias surface
        # forms resolve to the same row the alert named.
        graph = self._graph_snapshot()
        focus_topic: tuple[str, str] | None = None
        raw_intervention = _first_param(params, "intervention")
        raw_outcome = _first_param(params, "outcome")
        if raw_intervention is not None and raw_outcome is not None:
            intervention_key = graph.canonical_topic_key(
                raw_intervention, "intervention"
            )
            outcome_key = graph.canonical_topic_key(raw_outcome, "outcome")
            if intervention_key and outcome_key:
                focus_topic = (intervention_key, outcome_key)
        contradictions, read_model = self._detect_visible_contradictions(graph)
        experiments = propose_falsifiable_experiments(contradictions)
        rendered = render_claim_graph_html(
            graph,
            contradictions,
            experiments,
            adjudications=read_model,
            focus_topic=focus_topic,
        )
        return ServerResponse(
            status=HTTPStatus.OK,
            content_type="text/html; charset=utf-8",
            body=rendered,
        )

    def _ui_context(self) -> dict[str, Any]:
        """Workspace/auth context injected into the AXIOM app shell."""
        workspace_bound = (
            self.workspace_manager is not None
            and self.org_id is not None
            and self.workspace_id is not None
        )
        return {
            "org_id": self.org_id,
            "workspace_id": self.workspace_id,
            "api_version": _API_VERSION,
            "mode": (
                "routed"
                if self.routed_mode
                else ("workspace" if workspace_bound else "local")
            ),
            "auth_required": bool(
                self.auth_gate is not None and self.auth_gate.enabled
            ),
            "accounts_enabled": self.account_store is not None,
            "orcid_enabled": (
                self._orcid_client is not None and self.account_store is not None
            ),
            "password_reset_enabled": (
                self._password_reset_webhook_url is not None
                and self.account_store is not None
            ),
        }

    def _handle_app_shell(self) -> ServerResponse:
        """Serve the AXIOM branded app shell with per-instance context."""
        template_path = _UI_DIR / "index.html"
        try:
            template = template_path.read_text(encoding="utf-8")
        except OSError as exc:
            return _error_response(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                f"UI shell unavailable: {exc}",
            )
        ctx_json = json.dumps(self._ui_context(), separators=(",", ":"))
        # Escape "<" so the injected JSON can never terminate the script tag.
        ctx_json = ctx_json.replace("<", "\\u003c")
        body = template.replace("__SG_CTX__", ctx_json)
        return ServerResponse(
            status=HTTPStatus.OK,
            content_type="text/html; charset=utf-8",
            body=body,
        )

    def _handle_ui_asset(self, asset_path: str) -> ServerResponse:
        """Serve a static AXIOM asset from src/scigraph/ui (traversal-safe)."""
        rel = asset_path.lstrip("/")
        if not rel:
            return _error_response(HTTPStatus.NOT_FOUND, "Unknown UI asset")
        try:
            resolved = (_UI_DIR / rel).resolve()
            resolved.relative_to(_UI_DIR.resolve())
        except (OSError, ValueError):
            return _error_response(HTTPStatus.NOT_FOUND, "Unknown UI asset")
        if not resolved.is_file() or resolved.suffix.lower() not in _UI_ASSET_TYPES:
            return _error_response(HTTPStatus.NOT_FOUND, "Unknown UI asset")
        try:
            body = resolved.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            return _error_response(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                f"UI asset unreadable: {exc}",
            )
        return ServerResponse(
            status=HTTPStatus.OK,
            content_type=_UI_ASSET_TYPES[resolved.suffix.lower()],
            body=body,
        )

    def _handle_edges(self) -> ServerResponse:
        with self._lock:
            edges = [edge.model_dump(mode="json") for edge in self.graph.edges]
        return _json_response(
            HTTPStatus.OK,
            {"count": len(edges), "edges": edges},
        )

    def _handle_authors(self) -> ServerResponse:
        """Resolved author entities (ADR-017) — derived from paper author
        strings at read time; deterministic and regenerable."""
        with self._lock:
            authors = resolve_authors(self.graph.papers)
        return _json_response(
            HTTPStatus.OK,
            {
                "count": len(authors),
                "authors": [a.model_dump(mode="json") for a in authors],
            },
        )

    def _handle_citations(self) -> ServerResponse:
        """Paper→paper citation edges derived from structured reference
        DOIs (ADR-017). Empty when no connector supplies reference data —
        "no edges" is distinct from "zero citations"."""
        with self._lock:
            edges = derive_citation_edges(self.graph.papers)
        return _json_response(
            HTTPStatus.OK,
            {
                "count": len(edges),
                "citations": [e.model_dump(mode="json") for e in edges],
            },
        )

    # ---------- account auth (S26 — operator-provisioned sessions) ----------

    @staticmethod
    def _bearer_token(incoming_header: str | None) -> str | None:
        """Extract the raw Bearer token, mirroring AuthGate's parsing."""
        if incoming_header is None:
            return None
        parts = incoming_header.strip().split(None, 1)
        if len(parts) != 2 or parts[0].lower() != "bearer":
            return None
        value = parts[1].strip()
        if not value or any(ch.isspace() for ch in value):
            return None
        return value

    def _handle_auth_login(self, body: bytes, remote_addr: str) -> ServerResponse:
        store = self.account_store
        if store is None:
            return _error_response(
                HTTPStatus.NOT_FOUND, "Account auth is not enabled on this server"
            )
        if self._auth_login_limiter is not None:
            allowed, retry_after = self._auth_login_limiter.check(remote_addr)
            if not allowed:
                return _json_response(
                    HTTPStatus.TOO_MANY_REQUESTS,
                    {
                        "error": "rate_limit_exceeded",
                        "retry_after_seconds": round(retry_after, 3),
                    },
                )
        if len(body) > MAX_REQUEST_BYTES:
            return _error_response(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                f"Request body exceeds {MAX_REQUEST_BYTES} bytes",
            )
        try:
            decoded = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            return _error_response(HTTPStatus.BAD_REQUEST, f"Invalid JSON payload: {exc}")
        if not isinstance(decoded, dict):
            return _error_response(
                HTTPStatus.BAD_REQUEST, "Request body must be a JSON object"
            )
        email = decoded.get("email")
        password = decoded.get("password")
        if (
            not isinstance(email, str)
            or not isinstance(password, str)
            or not email
            or not password
            or len(email) > 254
            or len(password) > 1024
        ):
            return _error_response(
                HTTPStatus.BAD_REQUEST,
                "Request body must contain 'email' and 'password' strings",
            )
        token = store.authenticate(email, password)
        if token is None:
            # Generic failure — never reveal whether the email exists.
            return _error_response(HTTPStatus.UNAUTHORIZED, "invalid credentials")
        info = store.session_info(token)
        return _json_response(
            HTTPStatus.OK,
            {
                "token": token,
                "token_type": "Bearer",
                "kind": "account",
                "email": info["email"] if info else email,
                "role": info["role"] if info else None,
                "org_id": info["org_id"] if info else None,
                "workspace_id": info.get("workspace_id") if info else None,
                "label": info["label"] if info else None,
                "expires_at": info["expires_at"] if info else None,
            },
        )

    def _handle_auth_logout(self, incoming_header: str | None) -> ServerResponse:
        store = self.account_store
        if store is None:
            return _error_response(
                HTTPStatus.NOT_FOUND, "Account auth is not enabled on this server"
            )
        raw = self._bearer_token(incoming_header)
        if raw is None:
            return _error_response(
                HTTPStatus.UNAUTHORIZED, "missing Authorization header"
            )
        if not store.revoke_session(raw):
            return _error_response(
                HTTPStatus.BAD_REQUEST, "not a session token"
            )
        return _json_response(HTTPStatus.OK, {"revoked": True})

    def _handle_auth_me(self, incoming_header: str | None) -> ServerResponse:
        store = self.account_store
        if store is None:
            return _error_response(
                HTTPStatus.NOT_FOUND, "Account auth is not enabled on this server"
            )
        raw = self._bearer_token(incoming_header)
        if raw is None:
            return _error_response(
                HTTPStatus.UNAUTHORIZED, "missing Authorization header"
            )
        info = store.session_info(raw)
        if info is not None:
            return _json_response(HTTPStatus.OK, info)
        # Static policy token — report its policy identity instead.
        decision = (
            self.auth_gate.authorize(incoming_header, "reader")
            if self.auth_gate is not None
            else None
        )
        if decision is not None and decision.allowed:
            return _json_response(
                HTTPStatus.OK,
                {
                    "kind": "token",
                    "role": decision.role,
                    "org_id": decision.org_id,
                    "workspace_id": decision.workspace_id,
                    "label": decision.label,
                },
            )
        return _error_response(HTTPStatus.UNAUTHORIZED, "invalid Bearer token")

    # ---------- ORCID OAuth sign-in ----------

    def _orcid_rate_limited(self, remote_addr: str) -> ServerResponse | None:
        if self._auth_login_limiter is None:
            return None
        allowed, retry_after = self._auth_login_limiter.check(remote_addr)
        if allowed:
            return None
        return _json_response(
            HTTPStatus.TOO_MANY_REQUESTS,
            {
                "error": "rate_limit_exceeded",
                "retry_after_seconds": round(retry_after, 3),
            },
        )

    def _handle_auth_orcid_start(self, remote_addr: str) -> ServerResponse:
        client = self._orcid_client
        store = self.account_store
        if client is None or store is None:
            return _error_response(
                HTTPStatus.NOT_FOUND, "ORCID sign-in is not enabled on this server"
            )
        limited = self._orcid_rate_limited(remote_addr)
        if limited is not None:
            return limited
        now = time.monotonic()
        with self._lock:
            expired = [s for s, (exp, _) in self._orcid_states.items() if exp <= now]
            for state in expired:
                del self._orcid_states[state]
            if len(self._orcid_states) >= _ORCID_STATE_MAX:
                return _error_response(
                    HTTPStatus.TOO_MANY_REQUESTS, "too many pending sign-ins"
                )
            state = secrets.token_urlsafe(24)
            verifier, challenge = generate_pkce_pair()
            self._orcid_states[state] = (now + _ORCID_STATE_TTL_SECONDS, verifier)
        return ServerResponse(
            status=HTTPStatus.FOUND,
            content_type="text/plain; charset=utf-8",
            body="",
            location=client.authorize_url(state, challenge),
        )

    def _handle_auth_orcid_callback(
        self, params: dict[str, list[str]], remote_addr: str
    ) -> ServerResponse:
        client = self._orcid_client
        store = self.account_store
        if client is None or store is None:
            return _error_response(
                HTTPStatus.NOT_FOUND, "ORCID sign-in is not enabled on this server"
            )
        limited = self._orcid_rate_limited(remote_addr)
        if limited is not None:
            return limited

        def _first(key: str) -> str | None:
            values = params.get(key)
            return values[0] if values else None

        # ORCID redirects back with ?error=... when the member denies consent.
        if _first("error") is not None:
            return self._orcid_error_page("sign-in was cancelled at ORCID")
        code = _first("code")
        state = _first("state")
        if not code or not state or len(code) > 4096 or len(state) > 256:
            return self._orcid_error_page("missing or malformed callback parameters")
        now = time.monotonic()
        with self._lock:
            pending = self._orcid_states.pop(state, None)
        if pending is None or pending[0] <= now:
            return self._orcid_error_page("sign-in state expired or unknown — try again")

        try:
            access_token, orcid_id = client.exchange_code(code, pending[1])
        except OrcidError as exc:
            return self._orcid_error_page(f"ORCID verification failed: {exc}")

        # Primary match: the account provisioned with this ORCID iD. The iD
        # comes from ORCID's token response, so it is verified upstream and
        # works even when the member's emails are not publicly visible.
        token = store.issue_session_for_orcid_id(orcid_id)
        if token is not None:
            info = store.session_info(token)
            return _orcid_success_page(
                token,
                email=str(info["email"]) if info else "",
                role=str(info["role"]) if info else "",
                orcid_id=orcid_id,
            )

        # Fallback: match ORCID-verified emails against provisioned accounts,
        # then record the iD link for future sign-ins.
        try:
            emails = client.fetch_verified_emails(access_token, orcid_id)
        except OrcidError as exc:
            return self._orcid_error_page(f"ORCID verification failed: {exc}")

        for email in emails:
            token = store.issue_session_for_email(email)
            if token is not None:
                store.link_orcid_id(email, orcid_id)
                info = store.session_info(token)
                return _orcid_success_page(
                    token,
                    email=str(info["email"]) if info else email,
                    role=str(info["role"]) if info else "",
                    orcid_id=orcid_id,
                )
        return self._orcid_error_page(
            "no SciGraph account matches your verified ORCID email — "
            "ask your operator to provision one"
        )

    @staticmethod
    def _orcid_error_page(message: str) -> ServerResponse:
        safe = html.escape(message)
        body = (
            "<!doctype html><html><head><meta charset=\"utf-8\">"
            "<title>ORCID sign-in — SciGraph</title></head><body>"
            f"<p>{safe}</p>"
            "<p><a href=\"/\">Back to SciGraph</a></p>"
            "</body></html>"
        )
        return ServerResponse(
            status=HTTPStatus.FORBIDDEN,
            content_type="text/html; charset=utf-8",
            body=body,
        )

    def _handle_auth_sessions(self) -> ServerResponse:
        store = self.account_store
        if store is None:
            return _error_response(
                HTTPStatus.NOT_FOUND, "Account auth is not enabled on this server"
            )
        return _json_response(
            HTTPStatus.OK, {"sessions": store.list_sessions()}
        )

    def _handle_auth_sessions_revoke(self, body: bytes) -> ServerResponse:
        store = self.account_store
        if store is None:
            return _error_response(
                HTTPStatus.NOT_FOUND, "Account auth is not enabled on this server"
            )
        if len(body) > MAX_REQUEST_BYTES:
            return _error_response(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                f"Request body exceeds {MAX_REQUEST_BYTES} bytes",
            )
        try:
            decoded = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            return _error_response(HTTPStatus.BAD_REQUEST, f"Invalid JSON payload: {exc}")
        if not isinstance(decoded, dict):
            return _error_response(
                HTTPStatus.BAD_REQUEST, "Request body must be a JSON object"
            )
        session_id = decoded.get("session_id")
        if not isinstance(session_id, str) or not session_id:
            return _error_response(
                HTTPStatus.BAD_REQUEST, "Request body must contain 'session_id' string"
            )
        if not store.revoke_session_by_id(session_id):
            return _error_response(
                HTTPStatus.BAD_REQUEST, "unknown or already-revoked session"
            )
        return _json_response(HTTPStatus.OK, {"revoked": True})

    # ---------- account administration ----------

    def _handle_auth_accounts(self) -> ServerResponse:
        store = self.account_store
        if store is None:
            return _error_response(
                HTTPStatus.NOT_FOUND, "Account auth is not enabled on this server"
            )
        # password_hash never leaves the store boundary.
        accounts = [
            account.model_dump(exclude={"password_hash"})
            for account in store.list_accounts()
        ]
        return _json_response(HTTPStatus.OK, {"accounts": accounts})

    def _handle_auth_accounts_update(self, body: bytes) -> ServerResponse:
        store = self.account_store
        if store is None:
            return _error_response(
                HTTPStatus.NOT_FOUND, "Account auth is not enabled on this server"
            )
        if len(body) > MAX_REQUEST_BYTES:
            return _error_response(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                f"Request body exceeds {MAX_REQUEST_BYTES} bytes",
            )
        try:
            decoded = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            return _error_response(HTTPStatus.BAD_REQUEST, f"Invalid JSON payload: {exc}")
        if not isinstance(decoded, dict):
            return _error_response(
                HTTPStatus.BAD_REQUEST, "Request body must be a JSON object"
            )
        email = decoded.get("email")
        if not isinstance(email, str) or not email:
            return _error_response(
                HTTPStatus.BAD_REQUEST, "Request body must contain 'email' string"
            )
        role = decoded.get("role")
        if role is not None and not isinstance(role, str):
            return _error_response(
                HTTPStatus.BAD_REQUEST, "'role' must be a string"
            )
        org_id = decoded.get("org_id")
        if org_id is not None and not isinstance(org_id, str):
            return _error_response(
                HTTPStatus.BAD_REQUEST, "'org_id' must be a string"
            )
        label = decoded.get("label")
        if label is not None and not isinstance(label, str):
            return _error_response(
                HTTPStatus.BAD_REQUEST, "'label' must be a string"
            )
        # workspace_id is tri-state: absent keeps, null clears, string sets.
        workspace_id: str | None | _KeepWorkspace = _KEEP_WORKSPACE
        if "workspace_id" in decoded:
            raw_workspace = decoded["workspace_id"]
            if raw_workspace is not None and not isinstance(raw_workspace, str):
                return _error_response(
                    HTTPStatus.BAD_REQUEST,
                    "'workspace_id' must be a string or null",
                )
            workspace_id = raw_workspace
        try:
            account = store.update_account(
                email,
                role=cast(ApiRole, role) if role is not None else None,
                org_id=org_id,
                label=label,
                workspace_id=workspace_id,
            )
        except ValueError as exc:
            return _error_response(HTTPStatus.BAD_REQUEST, str(exc))
        return _json_response(
            HTTPStatus.OK,
            {"account": account.model_dump(exclude={"password_hash"})},
        )

    # ---------- password reset ----------

    def _password_reset_rate_limited(
        self, remote_addr: str
    ) -> ServerResponse | None:
        if self._auth_reset_limiter is None:
            return None
        allowed, retry_after = self._auth_reset_limiter.check(remote_addr)
        if allowed:
            return None
        return _json_response(
            HTTPStatus.TOO_MANY_REQUESTS,
            {
                "error": "rate_limit_exceeded",
                "retry_after_seconds": round(retry_after, 3),
            },
        )

    def _handle_password_reset_request(
        self, body: bytes, remote_addr: str
    ) -> ServerResponse:
        store = self.account_store
        if store is None:
            return _error_response(
                HTTPStatus.NOT_FOUND, "Account auth is not enabled on this server"
            )
        limited = self._password_reset_rate_limited(remote_addr)
        if limited is not None:
            return limited
        if len(body) > MAX_REQUEST_BYTES:
            return _error_response(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                f"Request body exceeds {MAX_REQUEST_BYTES} bytes",
            )
        try:
            decoded = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            return _error_response(HTTPStatus.BAD_REQUEST, f"Invalid JSON payload: {exc}")
        if not isinstance(decoded, dict):
            return _error_response(
                HTTPStatus.BAD_REQUEST, "Request body must be a JSON object"
            )
        email = decoded.get("email")
        if (
            not isinstance(email, str)
            or not email
            or len(email) > 254
        ):
            return _error_response(
                HTTPStatus.BAD_REQUEST,
                "Request body must contain an 'email' string",
            )
        # Always answer generically — never reveal whether the email exists.
        accepted = {
            "accepted": True,
            "message": (
                "If an account exists for that email, a reset link has been "
                "sent. The token expires in one hour."
            ),
        }
        webhook_url = self._password_reset_webhook_url
        if webhook_url is None:
            # Auth is enabled but no delivery channel configured — the
            # operator still sees the request only via this generic reply.
            return _json_response(HTTPStatus.OK, accepted)
        token = store.request_password_reset(email)
        if token is None:
            return _json_response(HTTPStatus.OK, accepted)
        ok, status, detail = deliver_reset_token(
            webhook_url,
            email=email,
            token=token,
            sender=self._password_reset_sender,
        )
        if not ok:
            # Do not surface webhook internals to the client. The token
            # stays valid for its TTL either way; the operator sees the
            # failure in the server log.
            safe_warn(
                f"password-reset delivery failed ({status}): {detail}",
                stacklevel=2,
            )
        return _json_response(HTTPStatus.OK, accepted)

    def _handle_password_reset_confirm(
        self, body: bytes, remote_addr: str
    ) -> ServerResponse:
        store = self.account_store
        if store is None:
            return _error_response(
                HTTPStatus.NOT_FOUND, "Account auth is not enabled on this server"
            )
        limited = self._password_reset_rate_limited(remote_addr)
        if limited is not None:
            return limited
        if len(body) > MAX_REQUEST_BYTES:
            return _error_response(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                f"Request body exceeds {MAX_REQUEST_BYTES} bytes",
            )
        try:
            decoded = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            return _error_response(HTTPStatus.BAD_REQUEST, f"Invalid JSON payload: {exc}")
        if not isinstance(decoded, dict):
            return _error_response(
                HTTPStatus.BAD_REQUEST, "Request body must be a JSON object"
            )
        token = decoded.get("token")
        password = decoded.get("password")
        if (
            not isinstance(token, str)
            or not isinstance(password, str)
            or not token
            or len(token) > 512
        ):
            return _error_response(
                HTTPStatus.BAD_REQUEST,
                "Request body must contain 'token' and 'password' strings",
            )
        if not store.confirm_password_reset(token, password):
            # Covers unknown/used/expired tokens, unknown accounts, and
            # policy violations (password length) without distinguishing.
            return _error_response(
                HTTPStatus.BAD_REQUEST,
                "reset token is invalid or expired, or the password does "
                "not meet policy",
            )
        return _json_response(HTTPStatus.OK, {"reset": True})

    def _benchmark_audit(self) -> dict[str, Any]:
        """Run the deterministic 30-paper audit once; cache the JSON payload.

        Both ``/api/v1/benchmark`` (metrics slice) and
        ``/api/v1/benchmark/audit`` (full bundle) share this single run —
        the audit is deterministic but not free (PDF render + 30-paper
        verify), so per-instance caching mirrors the pre-existing
        ``/api/v1/benchmark`` behavior. Only Pydantic ``model_dump`` output
        is serialized; the bundle's ``graph`` never leaves the process.
        """
        payload = self._benchmark_audit_payload
        if payload is None:
            bundle = run_benchmark_audit()
            payload = {
                "metrics": bundle.metrics.model_dump(mode="json"),
                "papers": [
                    outcome.model_dump(mode="json")
                    for outcome in bundle.paper_outcomes
                ],
                "decoys": [
                    outcome.model_dump(mode="json")
                    for outcome in bundle.decoy_outcomes
                ],
                "reports": [
                    report.model_dump(mode="json") for report in bundle.reports
                ],
                "contradictions": [
                    pair.model_dump(mode="json") for pair in bundle.contradictions
                ],
                "experiments": [
                    exp.model_dump(mode="json") for exp in bundle.experiments
                ],
            }
            with self._lock:
                if self._benchmark_audit_payload is None:
                    self._benchmark_audit_payload = payload
        return payload

    def _handle_benchmark(self) -> ServerResponse:
        """Deterministic 30-paper benchmark; payload cached after first run."""
        try:
            return _json_response(HTTPStatus.OK, self._benchmark_audit()["metrics"])
        except (ValueError, RuntimeError) as exc:
            return _error_response(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                f"Benchmark audit failed: {exc}",
            )

    def _handle_benchmark_audit(self) -> ServerResponse:
        """Full audit bundle: per-paper outcomes, reports, and decoy results."""
        try:
            return _json_response(HTTPStatus.OK, self._benchmark_audit())
        except (ValueError, RuntimeError) as exc:
            return _error_response(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                f"Benchmark audit failed: {exc}",
            )

    def _handle_needs_review(self, params: dict[str, list[str]]) -> ServerResponse:
        """Read-only view of the workspace's staged needs_review.jsonl queue."""
        if (
            self.workspace_manager is None
            or self.org_id is None
            or self.workspace_id is None
        ):
            return _error_response(
                HTTPStatus.BAD_REQUEST,
                "Cannot read needs-review queue without a configured workspace",
            )

        limit: int | None = None
        limit_raw = _first_param(params, "limit")
        if limit_raw is not None:
            try:
                limit = int(limit_raw)
            except ValueError:
                return _error_response(
                    HTTPStatus.BAD_REQUEST,
                    f"Invalid limit {limit_raw!r}; expected an integer >= 1",
                )
            if limit < 1:
                return _error_response(
                    HTTPStatus.BAD_REQUEST,
                    f"Invalid limit {limit_raw!r}; expected an integer >= 1",
                )

        include_resolved = _first_param(params, "include_resolved") == "true"

        try:
            items = self.workspace_manager.read_needs_review(
                self.org_id,
                self.workspace_id,
                limit=limit,
                include_resolved=include_resolved,
            )
        except FileNotFoundError as exc:
            return _error_response(HTTPStatus.NOT_FOUND, str(exc))
        except ValueError as exc:
            return _error_response(HTTPStatus.BAD_REQUEST, str(exc))
        except OSError as exc:
            return _error_response(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                f"Workspace needs-review read error: {exc}",
            )

        return _json_response(
            HTTPStatus.OK,
            {"items": [item.model_dump(mode="json") for item in items]},
        )

    def _handle_needs_review_resolve(
        self, body: bytes, incoming_header: str | None
    ) -> ServerResponse:
        """Record an operator triage decision for a staged review item."""
        if (
            self.workspace_manager is None
            or self.org_id is None
            or self.workspace_id is None
        ):
            return _error_response(
                HTTPStatus.BAD_REQUEST,
                "Cannot resolve review items without a configured workspace",
            )
        if len(body) > MAX_REQUEST_BYTES:
            return _error_response(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                f"Request body exceeds {MAX_REQUEST_BYTES} bytes",
            )
        try:
            decoded = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            return _error_response(HTTPStatus.BAD_REQUEST, f"Invalid JSON payload: {exc}")
        try:
            request = ReviewResolutionRequest.model_validate(decoded, strict=False)
        except ValidationError as exc:
            return _error_response(HTTPStatus.BAD_REQUEST, f"Review resolution error: {exc}")

        # The pre-body guard already enforced the adjudicator role; re-check
        # here to recover the token label for audit attribution.
        actor = "local"
        if self.auth_gate is not None and self.auth_gate.enabled:
            decision = self.auth_gate.authorize(incoming_header, "adjudicator")
            if not decision.allowed:
                return _error_response(decision.status_code, decision.reason)
            if decision.label:
                actor = decision.label

        with self._lock:
            try:
                resolution, created = self.workspace_manager.resolve_needs_review(
                    self.org_id,
                    self.workspace_id,
                    paper_id=request.paper_id,
                    claim_id=request.claim_id,
                    status=request.status,
                    note=request.note,
                    actor=actor,
                )
            except KeyError as exc:
                return _error_response(HTTPStatus.NOT_FOUND, str(exc))
            except FileNotFoundError as exc:
                return _error_response(HTTPStatus.NOT_FOUND, str(exc))
            except (OSError, sqlite3.Error) as exc:
                return _error_response(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    f"Workspace persistence error: {exc}",
                )

        return _json_response(
            HTTPStatus.OK,
            {
                "created": created,
                "resolution": resolution.model_dump(mode="json"),
            },
        )

    def _proposed_experiment_map(self) -> dict[str, FalsifiableExperiment]:
        """Currently proposed experiments keyed by id (for run validation)."""
        graph = self._graph_snapshot()
        contradictions, _ = self._detect_visible_contradictions(graph)
        return {
            exp.experiment_id: exp
            for exp in propose_falsifiable_experiments(contradictions)
        }

    def _experiment_replication_map(
        self,
    ) -> dict[str, ExperimentReplication] | None:
        """Workspace experiment-run rollup, or None when unbound."""
        if (
            self.workspace_manager is None
            or self.org_id is None
            or self.workspace_id is None
        ):
            return None
        runs = self.workspace_manager.read_experiment_runs(
            self.org_id, self.workspace_id
        )
        return self.workspace_manager.experiment_replication_summary(runs)

    def _handle_experiment_runs(
        self, params: dict[str, list[str]]
    ) -> ServerResponse:
        """Read-only view of the workspace's experiment_runs.jsonl log."""
        if (
            self.workspace_manager is None
            or self.org_id is None
            or self.workspace_id is None
        ):
            return _error_response(
                HTTPStatus.BAD_REQUEST,
                "Cannot read experiment runs without a configured workspace",
            )
        experiment_id = _first_param(params, "experiment_id") or None
        try:
            runs = self.workspace_manager.read_experiment_runs(
                self.org_id,
                self.workspace_id,
                experiment_id=experiment_id,
            )
        except FileNotFoundError as exc:
            return _error_response(HTTPStatus.NOT_FOUND, str(exc))
        except (OSError, sqlite3.Error) as exc:
            return _error_response(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                f"Workspace read error: {exc}",
            )
        return _json_response(
            HTTPStatus.OK,
            {
                "count": len(runs),
                "runs": [run.model_dump(mode="json") for run in runs],
            },
        )

    def _handle_experiment_run_create(
        self, body: bytes, incoming_header: str | None
    ) -> ServerResponse:
        """Record the outcome of a proposed falsifiable experiment."""
        if (
            self.workspace_manager is None
            or self.org_id is None
            or self.workspace_id is None
        ):
            return _error_response(
                HTTPStatus.BAD_REQUEST,
                "Cannot record experiment runs without a configured workspace",
            )
        if len(body) > MAX_REQUEST_BYTES:
            return _error_response(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                f"Request body exceeds {MAX_REQUEST_BYTES} bytes",
            )
        try:
            decoded = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            return _error_response(HTTPStatus.BAD_REQUEST, f"Invalid JSON payload: {exc}")
        try:
            request = ExperimentRunRequest.model_validate(decoded, strict=False)
        except ValidationError as exc:
            return _error_response(HTTPStatus.BAD_REQUEST, f"Experiment run error: {exc}")

        actor = "local"
        if self.auth_gate is not None and self.auth_gate.enabled:
            decision = self.auth_gate.authorize(incoming_header, "adjudicator")
            if not decision.allowed:
                return _error_response(decision.status_code, decision.reason)
            if decision.label:
                actor = decision.label

        proposed = self._proposed_experiment_map()
        experiment = proposed.get(request.experiment_id)
        if experiment is None:
            return _error_response(
                HTTPStatus.BAD_REQUEST,
                f"Unknown experiment_id {request.experiment_id!r} — "
                "ids are derived from current contradictions and may change",
            )

        with self._lock:
            try:
                run = self.workspace_manager.record_experiment_run(
                    self.org_id,
                    self.workspace_id,
                    experiment_id=experiment.experiment_id,
                    contradiction_id=experiment.contradiction_id,
                    outcome=request.outcome,
                    note=request.note,
                    evidence_ref=request.evidence_ref,
                    actor=actor,
                )
            except FileNotFoundError as exc:
                return _error_response(HTTPStatus.NOT_FOUND, str(exc))
            except (OSError, sqlite3.Error) as exc:
                return _error_response(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    f"Workspace persistence error: {exc}",
                )

        return _json_response(
            HTTPStatus.OK,
            {"run": run.model_dump(mode="json")},
        )

    def _handle_health(self) -> ServerResponse:
        with self._lock:
            paper_count = len(self.graph.papers)
            claim_count = len(self.graph.claims)
        return _json_response(
            HTTPStatus.OK,
            {
                "status": "ok",
                "version": _API_VERSION,
                "papers": paper_count,
                "claims": claim_count,
            },
        )

    def _handle_metrics(self) -> ServerResponse:
        with self._lock:
            requests_total = self._requests_total
            errors_total = self._errors_total
            rate_limited_total = self._rate_limited_total
            paper_count = len(self.graph.papers)
            claim_count = len(self.graph.claims)
        uptime_seconds = max(0.0, time.monotonic() - self._started_at)
        lines = [
            "# HELP scigraph_requests_total Total number of HTTP requests processed",
            "# TYPE scigraph_requests_total counter",
            f"scigraph_requests_total {requests_total}",
            "# HELP scigraph_errors_total Total number of HTTP responses with status >= 400",
            "# TYPE scigraph_errors_total counter",
            f"scigraph_errors_total {errors_total}",
            "# HELP scigraph_rate_limited_total Total number of HTTP 429 rate-limited responses",
            "# TYPE scigraph_rate_limited_total counter",
            f"scigraph_rate_limited_total {rate_limited_total}",
            "# HELP scigraph_papers_total Total number of papers in the claim graph",
            "# TYPE scigraph_papers_total gauge",
            f"scigraph_papers_total {paper_count}",
            "# HELP scigraph_claims_total Total number of claims in the claim graph",
            "# TYPE scigraph_claims_total gauge",
            f"scigraph_claims_total {claim_count}",
            "# HELP scigraph_uptime_seconds Seconds since SciGraphApp initialization",
            "# TYPE scigraph_uptime_seconds gauge",
            f"scigraph_uptime_seconds {uptime_seconds:.6f}",
        ]
        return ServerResponse(
            status=HTTPStatus.OK,
            content_type="text/plain; version=0.0.4; charset=utf-8",
            body="\n".join(lines) + "\n",
        )

    def _handle_papers(self, params: dict[str, list[str]]) -> ServerResponse:
        paper_id = _first_param(params, "paper_id")
        include_full_text = self._parse_bool_param(params, "include_full_text")
        if include_full_text is None:
            raw = _first_param(params, "include_full_text")
            return _error_response(
                HTTPStatus.BAD_REQUEST,
                f"Invalid include_full_text parameter {raw!r}; expected true or false",
            )
        limit: int | None = None
        limit_raw = _first_param(params, "limit")
        if limit_raw is not None:
            try:
                limit = int(limit_raw)
            except ValueError:
                return _error_response(
                    HTTPStatus.BAD_REQUEST,
                    f"Invalid limit {limit_raw!r}; expected an integer >= 1",
                )
            if limit < 1:
                return _error_response(
                    HTTPStatus.BAD_REQUEST,
                    f"Invalid limit {limit_raw!r}; expected an integer >= 1",
                )
        with self._lock:
            papers = sorted(self.graph.papers, key=lambda p: p.paper_id)
            if paper_id is not None:
                papers = [p for p in papers if p.paper_id == paper_id]
            if limit is not None:
                papers = papers[:limit]
            # ADR-017: resolved author ids per paper for graph linkage.
            author_ids_by_paper: dict[str, list[str]] = {}
            for author in resolve_authors(self.graph.papers):
                for pid in author.paper_ids:
                    author_ids_by_paper.setdefault(pid, []).append(author.author_id)
            payloads: list[dict[str, object]] = []
            for paper in papers:
                dumped = paper.model_dump(mode="json")
                dumped["author_ids"] = sorted(
                    author_ids_by_paper.get(paper.paper_id, [])
                )
                if not include_full_text:
                    dumped.pop("full_text", None)
                payloads.append(dumped)
        return _json_response(
            HTTPStatus.OK,
            {"count": len(payloads), "papers": payloads},
        )

    def _handle_claims(self, params: dict[str, list[str]]) -> ServerResponse:
        direction_raw = _first_param(params, "direction")
        effect_direction: EffectDirection | None = None
        if direction_raw is not None:
            try:
                effect_direction = EffectDirection(direction_raw)
            except ValueError:
                valid = ", ".join(d.value for d in EffectDirection)
                return _error_response(
                    HTTPStatus.BAD_REQUEST,
                    f"Invalid direction {direction_raw!r}; expected one of: {valid}",
                )

        with self._lock:
            matched = self.graph.query_claims(
                intervention=_first_param(params, "intervention"),
                condition=_first_param(params, "condition"),
                outcome=_first_param(params, "outcome"),
                effect_direction=effect_direction,
                paper_id=_first_param(params, "paper_id"),
            )
            # TODO-9(a): surface the paper's DOI provenance tier on each
            # claim so consumers can distinguish connector-trusted identity
            # from record-declared/fabricated without a second lookup.
            provenance = {
                paper.paper_id: paper.doi_provenance
                for paper in self.graph.papers
            }
        payloads = []
        for claim in matched:
            dumped = claim.model_dump(mode="json")
            dumped["doi_provenance"] = provenance.get(claim.paper_id)
            payloads.append(dumped)
        return _json_response(
            HTTPStatus.OK,
            {
                "count": len(payloads),
                "claims": payloads,
            },
        )

    def _handle_contradictions(self) -> ServerResponse:
        graph = self._graph_snapshot()
        contradictions, read_model = self._detect_visible_contradictions(graph)
        experiments = propose_falsifiable_experiments(contradictions)
        payloads: list[dict[str, object]] = []
        for pair in contradictions:
            payload = pair.model_dump(mode="json")
            # Content signature is always exposed so clients (AXIOM UI,
            # adjudication forms) can target POST /api/v1/adjudications.
            payload["signature"] = contradiction_signature_for_pair(
                graph, pair
            )
            if read_model is not None:
                payload["adjudication_status"] = pair_adjudication_status(
                    read_model, payload["signature"], pair_condition_keys(graph, pair)
                )
            payloads.append(payload)
        experiment_payloads = [
            exp.model_dump(mode="json") for exp in experiments
        ]
        replication = self._experiment_replication_map()
        if replication is not None:
            for payload in experiment_payloads:
                exp_id = str(payload["experiment_id"])
                summary = replication.get(exp_id)
                payload["replication"] = (
                    summary.model_dump(mode="json")
                    if summary is not None
                    else ExperimentReplication(
                        experiment_id=exp_id,
                        runs=0,
                        supported=0,
                        refuted=0,
                        inconclusive=0,
                        status=ExperimentReplicationStatus.UNTESTED,
                    ).model_dump(mode="json")
                )
        return _json_response(
            HTTPStatus.OK,
            {
                "contradictions": payloads,
                "experiments": experiment_payloads,
            },
        )

    def _handle_consensus(self) -> ServerResponse:
        graph = self._graph_snapshot()
        read_model = self._adjudication_read_model()
        consensus = compute_topic_consensus(graph, dismissed=read_model)
        claim_scores = score_claim_evidence(graph, dismissed=read_model)
        return _json_response(
            HTTPStatus.OK,
            {
                "consensus": [item.model_dump(mode="json") for item in consensus],
                "claim_scores": {
                    claim_id: score.model_dump(mode="json")
                    for claim_id, score in claim_scores.items()
                },
            },
        )

    def _handle_prioritize(self) -> ServerResponse:
        graph = self._graph_snapshot()
        contradictions, _ = self._detect_visible_contradictions(graph)
        experiments = propose_falsifiable_experiments(contradictions)
        prioritized = prioritize_experiments(graph, contradictions, experiments)
        return _json_response(
            HTTPStatus.OK,
            {
                "prioritized": [item.model_dump(mode="json") for item in prioritized],
            },
        )

    def _handle_report(self, params: dict[str, list[str]]) -> ServerResponse:
        fmt = (_first_param(params, "format") or "json").lower()
        graph = self._graph_snapshot()
        contradictions, read_model = self._detect_visible_contradictions(graph)
        experiments = propose_falsifiable_experiments(contradictions)
        renderers: dict[str, tuple[str, Callable[[], str]]] = {
            "json": (
                "application/json",
                lambda: export_json_bundle(graph, contradictions, experiments),
            ),
            "markdown": (
                "text/markdown; charset=utf-8",
                lambda: render_markdown_report(graph, contradictions, experiments),
            ),
            "html": (
                "text/html; charset=utf-8",
                lambda: render_claim_graph_html(
                    graph,
                    contradictions,
                    experiments,
                    adjudications=read_model,
                ),
            ),
            "sarif": (
                "application/sarif+json",
                lambda: export_sarif_v210(contradictions),
            ),
        }
        entry = renderers.get(fmt)
        if entry is None:
            return _error_response(
                HTTPStatus.BAD_REQUEST,
                f"Unsupported report format {fmt!r}; expected json, markdown, html, or sarif",
            )
        content_type, render_fn = entry
        rendered = render_fn()

        return ServerResponse(status=HTTPStatus.OK, content_type=content_type, body=rendered)

    @staticmethod
    def _parse_bool_param(params: dict[str, list[str]], key: str) -> bool | None:
        raw = _first_param(params, key)
        if raw is None:
            return False
        normalized = raw.strip().lower()
        if normalized in {"true", "1", "yes"}:
            return True
        if normalized in {"false", "0", "no"}:
            return False
        return None

    def _handle_adjudications_list(self) -> ServerResponse:
        if (
            self.workspace_manager is None
            or self.org_id is None
            or self.workspace_id is None
        ):
            return _error_response(
                HTTPStatus.BAD_REQUEST,
                "Cannot list adjudications without a configured workspace",
            )
        try:
            read_model = self.workspace_manager.adjudication_read_model(
                self.org_id, self.workspace_id
            )
        except FileNotFoundError as exc:
            return _error_response(HTTPStatus.NOT_FOUND, str(exc))
        except ValueError as exc:
            return _error_response(HTTPStatus.BAD_REQUEST, str(exc))
        except (OSError, sqlite3.Error) as exc:
            return _error_response(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                f"Workspace adjudication read error: {exc}",
            )
        return _json_response(
            HTTPStatus.OK,
            {
                "adjudications": [
                    view.model_dump(mode="json") for view in read_model.views
                ]
            },
        )

    def _handle_adjudications_create(
        self, body: bytes, incoming_header: str | None
    ) -> ServerResponse:
        if (
            self.workspace_manager is None
            or self.org_id is None
            or self.workspace_id is None
        ):
            return _error_response(
                HTTPStatus.BAD_REQUEST,
                "Cannot adjudicate without a configured workspace",
            )
        if len(body) > MAX_REQUEST_BYTES:
            return _error_response(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                f"Request body exceeds {MAX_REQUEST_BYTES} bytes",
            )
        try:
            decoded = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            return _error_response(HTTPStatus.BAD_REQUEST, f"Invalid JSON payload: {exc}")
        try:
            request = AdjudicationRequest.model_validate(decoded, strict=False)
        except ValidationError as exc:
            return _error_response(HTTPStatus.BAD_REQUEST, f"Adjudication error: {exc}")

        # The pre-body guard already enforced the adjudicator role; re-check
        # here to recover the token label for audit attribution.
        actor = "local"
        if self.auth_gate is not None and self.auth_gate.enabled:
            decision = self.auth_gate.authorize(incoming_header, "adjudicator")
            if not decision.allowed:
                return _error_response(decision.status_code, decision.reason)
            if decision.label:
                actor = decision.label

        with self._lock:
            try:
                records, created = self.workspace_manager.adjudicate_contradiction(
                    self.org_id,
                    self.workspace_id,
                    signature=request.signature,
                    verdict=request.verdict,
                    actor=actor,
                    splits=tuple(
                        (split.condition, split.verdict) for split in request.splits
                    ),
                    note=request.note,
                )
            except KeyError as exc:
                return _error_response(HTTPStatus.NOT_FOUND, str(exc))
            except ValueError as exc:
                return _error_response(HTTPStatus.BAD_REQUEST, str(exc))
            except FileNotFoundError as exc:
                return _error_response(HTTPStatus.NOT_FOUND, str(exc))
            except (OSError, sqlite3.Error) as exc:
                return _error_response(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    f"Workspace persistence error: {exc}",
                )

        return _json_response(
            HTTPStatus.OK,
            {
                "created": created,
                "adjudications": [
                    record.model_dump(mode="json") for record in records
                ],
            },
        )

    def _handle_watches_list(self) -> ServerResponse:
        if (
            self.workspace_manager is None
            or self.org_id is None
            or self.workspace_id is None
        ):
            return _error_response(
                HTTPStatus.BAD_REQUEST,
                "Cannot list watches without a configured workspace",
            )
        try:
            watches = self.workspace_manager.list_watches(
                self.org_id, self.workspace_id
            )
        except FileNotFoundError as exc:
            return _error_response(HTTPStatus.NOT_FOUND, str(exc))
        except ValueError as exc:
            return _error_response(HTTPStatus.BAD_REQUEST, str(exc))
        except (OSError, sqlite3.Error) as exc:
            return _error_response(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                f"Workspace watch read error: {exc}",
            )
        return _json_response(
            HTTPStatus.OK,
            {"watches": [watch.model_dump(mode="json") for watch in watches]},
        )

    @staticmethod
    def _recover_admin_actor(
        auth_gate: AuthGate | None, incoming_header: str | None
    ) -> str:
        """Recover the token label for watch audit attribution (admin role)."""
        if auth_gate is not None and auth_gate.enabled:
            decision = auth_gate.authorize(incoming_header, "admin")
            if decision.allowed and decision.label:
                return decision.label
        return "local"

    def _handle_watch_create(
        self, body: bytes, incoming_header: str | None
    ) -> ServerResponse:
        if (
            self.workspace_manager is None
            or self.org_id is None
            or self.workspace_id is None
        ):
            return _error_response(
                HTTPStatus.BAD_REQUEST,
                "Cannot register a watch without a configured workspace",
            )
        if len(body) > MAX_REQUEST_BYTES:
            return _error_response(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                f"Request body exceeds {MAX_REQUEST_BYTES} bytes",
            )
        try:
            decoded = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            return _error_response(HTTPStatus.BAD_REQUEST, f"Invalid JSON payload: {exc}")
        try:
            request = WatchCreateRequest.model_validate(decoded, strict=False)
        except ValidationError as exc:
            return _error_response(HTTPStatus.BAD_REQUEST, f"Watch error: {exc}")

        actor = self._recover_admin_actor(self.auth_gate, incoming_header)
        try:
            watch = self.workspace_manager.register_watch(
                self.org_id,
                self.workspace_id,
                intervention=request.intervention,
                outcome=request.outcome,
                webhook_url=request.webhook_url,
                watch_id=request.watch_id,
                min_consecutive_flips=request.min_consecutive_flips,
                min_score_delta=request.min_score_delta,
                daily_digest_cap=request.daily_digest_cap,
                actor=actor,
            )
        except (KeyError, ValueError, FileNotFoundError) as exc:
            return _error_response(HTTPStatus.BAD_REQUEST, str(exc))
        except (OSError, sqlite3.Error) as exc:
            return _error_response(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                f"Workspace persistence error: {exc}",
            )
        return _json_response(
            HTTPStatus.OK,
            {"watch": watch.model_dump(mode="json")},
        )

    def _handle_watch_remove(
        self, watch_id: str, incoming_header: str | None
    ) -> ServerResponse:
        if (
            self.workspace_manager is None
            or self.org_id is None
            or self.workspace_id is None
        ):
            return _error_response(
                HTTPStatus.BAD_REQUEST,
                "Cannot unregister a watch without a configured workspace",
            )
        actor = self._recover_admin_actor(self.auth_gate, incoming_header)
        try:
            removed = self.workspace_manager.unregister_watch(
                self.org_id,
                self.workspace_id,
                watch_id,
                actor=actor,
            )
        except KeyError as exc:
            return _error_response(HTTPStatus.NOT_FOUND, str(exc))
        except (ValueError, FileNotFoundError) as exc:
            return _error_response(HTTPStatus.BAD_REQUEST, str(exc))
        except (OSError, sqlite3.Error) as exc:
            return _error_response(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                f"Workspace persistence error: {exc}",
            )
        return _json_response(
            HTTPStatus.OK,
            {"removed": removed.model_dump(mode="json")},
        )

    def _handle_audit(self, params: dict[str, list[str]]) -> ServerResponse:
        if (
            self.workspace_manager is None
            or self.org_id is None
            or self.workspace_id is None
        ):
            return _error_response(
                HTTPStatus.BAD_REQUEST,
                "Cannot read audit log without a configured workspace",
            )

        action: WorkspaceAction | None = None
        action_raw = _first_param(params, "action")
        if action_raw is not None:
            matched_action = next((a for a in _WORKSPACE_ACTIONS if a == action_raw), None)
            if matched_action is None:
                valid = ", ".join(_WORKSPACE_ACTIONS)
                return _error_response(
                    HTTPStatus.BAD_REQUEST,
                    f"Invalid action {action_raw!r}; expected one of: {valid}",
                )
            action = matched_action

        limit: int | None = None
        limit_raw = _first_param(params, "limit")
        if limit_raw is not None:
            try:
                limit = int(limit_raw)
            except ValueError:
                return _error_response(
                    HTTPStatus.BAD_REQUEST,
                    f"Invalid limit {limit_raw!r}; expected an integer >= 1",
                )
            if limit < 1:
                return _error_response(
                    HTTPStatus.BAD_REQUEST,
                    f"Invalid limit {limit_raw!r}; expected an integer >= 1",
                )

        try:
            events = self.workspace_manager.read_audit_log(
                self.org_id,
                self.workspace_id,
                action=action,
                limit=limit,
            )
        except FileNotFoundError as exc:
            return _error_response(HTTPStatus.NOT_FOUND, str(exc))
        except ValueError as exc:
            return _error_response(HTTPStatus.BAD_REQUEST, str(exc))
        except OSError as exc:
            return _error_response(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                f"Workspace audit read error: {exc}",
            )

        return _json_response(
            HTTPStatus.OK,
            {"events": [event.model_dump(mode="json") for event in events]},
        )

    def _handle_verify(self, body: bytes, params: dict[str, list[str]]) -> ServerResponse:
        if len(body) > MAX_REQUEST_BYTES:
            return _error_response(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                f"Request body exceeds {MAX_REQUEST_BYTES} bytes",
            )

        persist = self._parse_bool_param(params, "persist")
        if persist is None:
            raw_persist = _first_param(params, "persist")
            return _error_response(
                HTTPStatus.BAD_REQUEST,
                f"Invalid persist parameter {raw_persist!r}; expected true or false",
            )

        if persist and (
            self.workspace_manager is None
            or self.org_id is None
            or self.workspace_id is None
        ):
            return _error_response(
                HTTPStatus.BAD_REQUEST,
                "Cannot persist verification results without a configured workspace",
            )

        try:
            decoded = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            return _error_response(HTTPStatus.BAD_REQUEST, f"Invalid JSON payload: {exc}")

        if not isinstance(decoded, dict) or "papers" not in decoded:
            return _error_response(
                HTTPStatus.BAD_REQUEST,
                "Request body must be a JSON object with a 'papers' list",
            )

        raw_papers = decoded["papers"]
        if not isinstance(raw_papers, list):
            return _error_response(HTTPStatus.BAD_REQUEST, "'papers' must be a JSON array")

        papers: list[Paper] = []
        for raw_paper in raw_papers:
            try:
                papers.append(
                    rederive_untrusted_doi_provenance(
                        Paper.model_validate(raw_paper, strict=False)
                    )
                )
            except ValidationError as exc:
                return _error_response(HTTPStatus.BAD_REQUEST, f"Paper validation error: {exc}")

        if persist:
            if (
                self.workspace_manager is None
                or self.org_id is None
                or self.workspace_id is None
            ):
                return _error_response(
                    HTTPStatus.BAD_REQUEST,
                    "Cannot persist verification results without a configured workspace",
                )
            with self._lock:
                try:
                    summary = self.workspace_manager.ingest_papers(
                        self.org_id,
                        self.workspace_id,
                        papers,
                    )
                    self.graph = self.workspace_manager.load_graph(
                        self.org_id,
                        self.workspace_id,
                    )
                except FileNotFoundError as exc:
                    return _error_response(HTTPStatus.NOT_FOUND, str(exc))
                except ValueError as exc:
                    return _error_response(HTTPStatus.BAD_REQUEST, str(exc))
                except (OSError, sqlite3.Error) as exc:
                    return _error_response(
                        HTTPStatus.INTERNAL_SERVER_ERROR,
                        f"Workspace persistence error: {exc}",
                    )
            reports = [report.model_dump(mode="json") for report in summary.reports]
            return _json_response(HTTPStatus.OK, {"reports": reports})

        reports = []
        try:
            for paper in papers:
                claims = extract_claims_from_paper(paper)
                report = verify_paper_claims(paper, claims)
                reports.append(report.model_dump(mode="json"))
        except ValueError as exc:
            # Extraction can surface pydantic ValidationError (a ValueError)
            # for degenerate statistics (e.g. p = 0.0); return a structured
            # client error like the persistent path instead of dropping
            # the connection.
            return _error_response(HTTPStatus.BAD_REQUEST, str(exc))

        return _json_response(HTTPStatus.OK, {"reports": reports})

    def _handle_remove_paper(self, paper_id: str) -> ServerResponse:
        if (
            self.workspace_manager is None
            or self.org_id is None
            or self.workspace_id is None
        ):
            return _error_response(
                HTTPStatus.BAD_REQUEST,
                "Cannot remove paper without a configured workspace",
            )

        with self._lock:
            try:
                removed_claims = self.workspace_manager.remove_paper(
                    self.org_id,
                    self.workspace_id,
                    paper_id,
                )
                self.graph = self.workspace_manager.load_graph(
                    self.org_id,
                    self.workspace_id,
                )
            except (KeyError, FileNotFoundError) as exc:
                return _error_response(HTTPStatus.NOT_FOUND, str(exc))
            except ValueError as exc:
                return _error_response(HTTPStatus.BAD_REQUEST, str(exc))
            except (OSError, sqlite3.Error) as exc:
                return _error_response(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    f"Workspace persistence error: {exc}",
                )

        return _json_response(
            HTTPStatus.OK,
            {"removed_paper_id": paper_id, "removed_claims": removed_claims},
        )


class _SciGraphHTTPServer(ThreadingHTTPServer):
    """Hardened ThreadingHTTPServer with bounded queue, daemon threads, and address reuse."""

    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64


def _is_loopback_host(host: str) -> bool:
    normalized = host.strip().lower().strip("[]")
    if normalized in {"localhost", "localhost."}:
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


def create_http_server(
    host: str,
    port: int,
    app: SciGraphApp,
) -> ThreadingHTTPServer:
    """Create a ThreadingHTTPServer wired to a SciGraphApp instance.

    Invariant: a server with no AuthGate may only bind a loopback host —
    the invariant lives here, not in the CLI, so programmatic callers
    (``run_server``, library use) cannot bypass it.
    """
    auth_enabled = app.auth_gate is not None and app.auth_gate.enabled
    if not auth_enabled and not _is_loopback_host(host):
        raise ValueError(
            f"Refusing to bind non-loopback host {host!r} without an "
            "AuthGate (all routes would be unauthenticated; see SECURITY.md)."
        )

    class _Handler(BaseHTTPRequestHandler):
        _current_request_id: str = ""

        def setup(self) -> None:
            self.request.settimeout(30.0)
            self._current_request_id = ""
            super().setup()

        def log_message(self, format: str, *args: object) -> None:
            # Suppress default stderr request logging for clean CLI/test output.
            return

        def _handle_no_body_method(self, method: str, *, include_body: bool) -> None:
            self._current_request_id = _sanitize_request_id(self.headers.get("X-Request-Id"))
            hdr_value = self.headers.get("Authorization")
            resp = app._dispatch(
                method,
                self.path,
                b"",
                hdr_value,
                self.client_address[0],
            )
            self._write_response(
                resp.status,
                resp.content_type,
                resp.body,
                include_body=include_body,
                allow=resp.allow,
                content_length=resp.content_length,
                location=resp.location,
            )

        def do_GET(self) -> None:
            self._handle_no_body_method("GET", include_body=True)

        def do_HEAD(self) -> None:
            self._handle_no_body_method("HEAD", include_body=False)

        def do_DELETE(self) -> None:
            self._handle_no_body_method("DELETE", include_body=True)

        def _send_transport_error(self, status: HTTPStatus, message: str) -> None:
            app.record_transport_error(status)
            self._write_response(
                status,
                "application/json",
                json.dumps({"error": message}) + "\n",
            )

        def do_POST(self) -> None:
            self._current_request_id = _sanitize_request_id(self.headers.get("X-Request-Id"))
            hdr_value = self.headers.get("Authorization")
            remote_addr = self.client_address[0]
            guard_resp = app.check_pre_body_guards(
                "POST",
                self.path,
                incoming_header=hdr_value,
                remote_addr=remote_addr,
            )
            if guard_resp is not None:
                self._write_response(
                    guard_resp.status,
                    guard_resp.content_type,
                    guard_resp.body,
                    allow=guard_resp.allow,
                    content_length=guard_resp.content_length,
                    location=guard_resp.location,
                )
                return

            raw_len = self.headers.get("Content-Length", "0")
            try:
                content_length = int(raw_len)
            except ValueError:
                self._send_transport_error(HTTPStatus.BAD_REQUEST, "Invalid Content-Length header")
                return

            if content_length < 0:
                self._send_transport_error(
                    HTTPStatus.BAD_REQUEST,
                    "Negative Content-Length header",
                )
                return

            if content_length > MAX_REQUEST_BYTES:
                if content_length <= MAX_REQUEST_BYTES * 2:
                    # Drain the announced body so keep-alive framing stays
                    # intact; bounded by the same overall deadline.
                    if not self._read_body_bounded(content_length):
                        self._send_transport_error(
                            HTTPStatus.REQUEST_TIMEOUT,
                            "Request body read timed out",
                        )
                        return
                self._send_transport_error(
                    HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                    f"Request body exceeds {MAX_REQUEST_BYTES} bytes",
                )
                return

            body = self._read_body_bounded(content_length) if content_length > 0 else b""
            if body is None:
                self._send_transport_error(
                    HTTPStatus.REQUEST_TIMEOUT,
                    "Request body read timed out",
                )
                return
            resp = app._dispatch(
                "POST",
                self.path,
                body,
                hdr_value,
                remote_addr,
                skip_pre_body_guards=True,
            )
            self._write_response(
                resp.status,
                resp.content_type,
                resp.body,
                allow=resp.allow,
                content_length=resp.content_length,
                location=resp.location,
            )

        def _read_body_bounded(self, content_length: int) -> bytes | None:
            """Read up to ``content_length`` bytes under an overall deadline.

            Returns the bytes read (possibly fewer on EOF) or ``None`` when
            the deadline or socket timeout expires first. Drained bytes are
            discarded — callers only need the framing consumed.
            """
            deadline = time.monotonic() + BODY_READ_DEADLINE_SECONDS
            chunks: list[bytes] = []
            remaining = content_length
            while remaining > 0:
                if time.monotonic() >= deadline:
                    return None
                try:
                    chunk = self.rfile.read(min(remaining, 65536))
                except TimeoutError:
                    return None
                if not chunk:
                    break
                chunks.append(chunk)
                remaining -= len(chunk)
            return b"".join(chunks)

        def _write_response(
            self,
            status: int,
            content_type: str,
            body_text: str,
            *,
            include_body: bool = True,
            allow: str | None = None,
            content_length: int | None = None,
            location: str | None = None,
        ) -> None:
            payload = body_text.encode("utf-8")
            wire_length = len(payload) if content_length is None else content_length
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(wire_length))
            if allow is not None:
                self.send_header("Allow", allow)
            if location is not None:
                self.send_header("Location", location)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Request-Id", self._current_request_id)
            self.end_headers()
            if include_body:
                self.wfile.write(payload)

    return _SciGraphHTTPServer((host, port), _Handler)


def _load_graph_from_store(store_path: Path) -> ClaimGraph:
    if not store_path.exists() or not store_path.is_file():
        raise ValueError(f"Store path does not exist or is not a file: {store_path}")
    suffix = store_path.suffix.lower()
    if suffix == ".json":
        return load_graph_json(store_path)
    if suffix in _SQLITE_SUFFIXES:
        return GraphSQLiteStore(store_path).load_graph()
    raise ValueError(
        f"Unsupported store extension {store_path.suffix!r} for {store_path}; "
        "expected .json, .db, .sqlite, or .sqlite3"
    )


def run_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    store_path: Path | None = None,
) -> None:
    """Start a blocking ThreadingHTTPServer serving the SciGraph API."""
    graph = _load_graph_from_store(store_path) if store_path is not None else ClaimGraph()
    app = SciGraphApp(graph=graph)
    server = create_http_server(host, port, app)
    is_main_thread = threading.current_thread() is threading.main_thread()
    previous_sigterm: Any = None
    if is_main_thread:
        def _handle_sigterm(signum: int, frame: FrameType | None) -> None:
            del signum, frame
            threading.Thread(target=server.shutdown, daemon=True).start()

        previous_sigterm = signal.signal(signal.SIGTERM, _handle_sigterm)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if is_main_thread and previous_sigterm is not None:
            signal.signal(signal.SIGTERM, previous_sigterm)
        server.server_close()
