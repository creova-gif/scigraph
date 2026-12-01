"""One-shot store/workspace health dashboard for ``scigraph status``.

Read-only: counts rows, reads ``PRAGMA user_version``, scans audit.jsonl for
torn (unparseable) lines and the last ingest timestamp, and summarizes the
persisted consensus-watch registry. Never writes and never migrates — a
workspace whose ``graph.db`` is absent reports zeroed counts.
"""

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from graph.store import GraphSQLiteStore, load_graph_json
from scigraph.watch import WATCHES_STATE_NAME, load_watch_registry
from scigraph.workspace import AuditEvent, WorkspaceConfig, WorkspaceManager


class WorkspaceHealth(BaseModel):
    """Health snapshot for one tenant workspace."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    org_id: str
    workspace_id: str
    name: str
    papers: int = Field(ge=0)
    claims: int = Field(ge=0)
    edges: int = Field(ge=0)
    schema_version: int | None
    watches: int = Field(ge=0)
    audit_events: int = Field(ge=0)
    torn_audit_lines: int = Field(ge=0)
    last_ingest_at_utc: str | None


class StatusReport(BaseModel):
    """Aggregate dashboard across a workspace root."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    root: str
    workspaces: tuple[WorkspaceHealth, ...]
    total_papers: int = Field(ge=0)
    total_claims: int = Field(ge=0)
    total_edges: int = Field(ge=0)


class StoreHealth(BaseModel):
    """Health snapshot for a standalone graph store (.json/.db/.sqlite)."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    path: str
    format: str
    papers: int = Field(ge=0)
    claims: int = Field(ge=0)
    edges: int = Field(ge=0)
    schema_version: int | None


def _workspace_dir(manager: WorkspaceManager, config: WorkspaceConfig) -> Path:
    """Resolve a workspace dir from an already-validated config (slugs only)."""
    return manager.root_dir / config.org_id / config.workspace_id


def _graph_counts_and_schema(ws_dir: Path) -> tuple[int, int, int, int | None]:
    """(papers, claims, edges, schema_version); zeros when graph.db is absent.

    ``GraphSQLiteStore`` creates/migrates on construction, so it is only
    instantiated when the file already exists — status must stay read-only.
    """
    db_path = ws_dir / "graph.db"
    if not db_path.is_file():
        return 0, 0, 0, None
    store = GraphSQLiteStore(db_path)
    papers, claims, edges = store.counts()
    return papers, claims, edges, store.schema_version()


def _audit_health(ws_dir: Path) -> tuple[int, int, str | None]:
    """(event_count, torn_line_count, last_ingest_timestamp_utc).

    A torn line is any non-empty line that fails ``AuditEvent`` validation —
    typically a crash mid-append (see TODOS TODO-5).
    """
    audit_path = ws_dir / "audit.jsonl"
    if not audit_path.is_file():
        return 0, 0, None
    events = 0
    torn = 0
    last_ingest: str | None = None
    for line in audit_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        try:
            event = AuditEvent.model_validate_json(stripped)
        except ValidationError:
            torn += 1
            continue
        events += 1
        if event.action == "ingest" and event.status == "ok":
            last_ingest = event.timestamp_utc
    return events, torn, last_ingest


def collect_workspace_status(
    manager: WorkspaceManager, config: WorkspaceConfig
) -> WorkspaceHealth:
    """Build a read-only health snapshot for one workspace."""
    ws_dir = _workspace_dir(manager, config)
    papers, claims, edges, schema_version = _graph_counts_and_schema(ws_dir)
    audit_events, torn, last_ingest = _audit_health(ws_dir)
    watch_path = ws_dir / WATCHES_STATE_NAME
    watches = 0
    if watch_path.is_file():
        try:
            watches = len(load_watch_registry(ws_dir))
        except ValueError:
            # Corrupt registry is itself a health signal; report 0 watches.
            watches = 0
    return WorkspaceHealth(
        org_id=config.org_id,
        workspace_id=config.workspace_id,
        name=config.name,
        papers=papers,
        claims=claims,
        edges=edges,
        schema_version=schema_version,
        watches=watches,
        audit_events=audit_events,
        torn_audit_lines=torn,
        last_ingest_at_utc=last_ingest,
    )


def collect_status(root: Path) -> StatusReport:
    """Dashboard over every workspace under ``root`` (empty root → empty report)."""
    manager = WorkspaceManager(root)
    healths = tuple(
        collect_workspace_status(manager, config)
        for config in manager.list_workspaces()
    )
    return StatusReport(
        root=str(root),
        workspaces=healths,
        total_papers=sum(h.papers for h in healths),
        total_claims=sum(h.claims for h in healths),
        total_edges=sum(h.edges for h in healths),
    )


def collect_store_status(store_path: Path) -> StoreHealth:
    """Health snapshot for a standalone store file."""
    suffix = store_path.suffix.lower()
    if suffix == ".json":
        graph = load_graph_json(store_path)
        return StoreHealth(
            path=str(store_path),
            format="json",
            papers=len(graph.papers),
            claims=len(graph.claims),
            edges=len(graph.edges),
            schema_version=None,
        )
    if suffix in {".db", ".sqlite", ".sqlite3"}:
        store = GraphSQLiteStore(store_path)
        papers, claims, edges = store.counts()
        return StoreHealth(
            path=str(store_path),
            format="sqlite",
            papers=papers,
            claims=claims,
            edges=edges,
            schema_version=store.schema_version(),
        )
    raise ValueError(
        f"Unsupported store extension {store_path.suffix!r} for {store_path}; "
        "expected .json, .db, .sqlite, or .sqlite3"
    )
