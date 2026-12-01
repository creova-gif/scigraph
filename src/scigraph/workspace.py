from __future__ import annotations

import fcntl
import os
import re
import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from graph.claim_graph import ClaimGraph
from graph.store import GraphSQLiteStore, save_graph_json
from ingest.extractor import extract_claims_from_paper
from ingest.verifier import verify_paper_claims
from scigraph.adjudication import (
    AdjudicationLog,
    AdjudicationReadModel,
    AdjudicationRecord,
    AdjudicationVerdict,
    adjudication_submission_key,
    build_read_model,
)
from scigraph.diff import live_contradiction_signatures
from scigraph.io_utils import atomic_write_text, safe_warn
from scigraph.models import Paper, PaperVerificationReport
from scigraph.signatures import (
    contradiction_signature_for_pair,
    pair_condition_keys,
)
from scigraph.watch import (
    ConsensusFlip,
    run_watch_diff,
    snapshot_topic_consensus,
    touched_topics_for_batch,
    touched_topics_for_paper,
)
from solver.symbolic import detect_contradictions

if TYPE_CHECKING:
    from scigraph.provenance import ProvenanceManifest

# Note: adding literals is a schema evolution — rows carrying a new literal are
# unreadable by older binaries; deployments must roll code before emitters land.
WorkspaceAction = Literal[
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
]
AuditStatus = Literal["ok", "rejected", "error"]

_SLUG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{1,63}$")


def _validate_slug(value: str, field_name: str) -> str:
    """Validate an org_id or workspace_id slug against traversal and invalid characters."""
    if (
        ".." in value
        or "/" in value
        or "\\" in value
        or any(ch.isspace() for ch in value)
        or not _SLUG_PATTERN.match(value)
    ):
        raise ValueError(
            f"Invalid {field_name} '{value}': must match ^[a-z0-9][a-z0-9._-]{{1,63}}$ "
            "and must not contain '..', '/', '\\\\', or whitespace"
        )
    return value


@contextmanager
def _workspace_lock(ws_dir: Path) -> Iterator[None]:
    """Acquire an exclusive advisory file lock for a workspace directory."""
    lock_path = ws_dir / ".workspace.lock"
    with lock_path.open("a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


class WorkspaceConfig(BaseModel):
    """Configuration metadata for an isolated tenant workspace."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    org_id: str
    workspace_id: str
    name: str = Field(min_length=1)
    created_at_utc: str = Field(min_length=1)

    @field_validator("org_id")
    @classmethod
    def _validate_org_id(cls, value: str) -> str:
        return _validate_slug(value, "org_id")

    @field_validator("workspace_id")
    @classmethod
    def _validate_workspace_id(cls, value: str) -> str:
        return _validate_slug(value, "workspace_id")


class AuditEvent(BaseModel):
    """Immutable audit log entry persisted to a workspace's audit.jsonl."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    event_id: str = Field(min_length=1)
    timestamp_utc: str = Field(min_length=1)
    org_id: str
    workspace_id: str
    action: WorkspaceAction
    paper_count: int = Field(ge=0)
    claim_count: int = Field(ge=0)
    status: AuditStatus
    detail: str
    actor: str | None = None
    idempotency_key: str | None = None

    @field_validator("org_id")
    @classmethod
    def _validate_org_id(cls, value: str) -> str:
        return _validate_slug(value, "org_id")

    @field_validator("workspace_id")
    @classmethod
    def _validate_workspace_id(cls, value: str) -> str:
        return _validate_slug(value, "workspace_id")


class IngestSummary(BaseModel):
    """Result of an ingest batch: per-paper verification reports plus
    workspace totals and the consensus flips the batch produced.

    Deliberately not a ``ClaimGraph`` — the ingest contract must not force
    O(corpus) graph hydration on callers that only need the batch outcome.
    Callers that need the mutated graph load it explicitly via ``load_graph``.
    """

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    papers_submitted: int = Field(ge=0)
    verified_claim_count: int = Field(ge=0)
    rejected_claim_count: int = Field(ge=0)
    total_papers: int = Field(ge=0)
    total_claims: int = Field(ge=0)
    total_edges: int = Field(ge=0)
    consensus_flips: tuple[ConsensusFlip, ...] = ()
    reports: tuple[PaperVerificationReport, ...]


class WorkspaceManager:
    """Manages multi-tenant workspaces, per-workspace SQLite graphs, and JSONL audit logs."""

    def __init__(self, root_dir: Path) -> None:
        self.root_dir = root_dir

    def _resolve_workspace_dir(self, org_id: str, workspace_id: str) -> Path:
        _validate_slug(org_id, "org_id")
        _validate_slug(workspace_id, "workspace_id")
        base = self.root_dir.resolve()
        resolved = (base / org_id / workspace_id).resolve()
        if not resolved.is_relative_to(base):
            raise ValueError(
                f"Workspace path {resolved} escapes root directory {base}"
            )
        return resolved

    def init_workspace(
        self,
        org_id: str,
        workspace_id: str,
        name: str,
    ) -> WorkspaceConfig:
        """Initialize a new tenant workspace with config, SQLite store, and audit log."""
        ws_dir = self._resolve_workspace_dir(org_id, workspace_id)
        config_path = ws_dir / "workspace.json"
        if config_path.exists():
            raise FileExistsError(f"Workspace already exists: {org_id}/{workspace_id}")

        config = WorkspaceConfig(
            org_id=org_id,
            workspace_id=workspace_id,
            name=name,
            created_at_utc=datetime.now(UTC).isoformat(),
        )
        ws_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_text(
            config_path,
            config.model_dump_json(indent=2) + "\n",
            prefix=f".{config_path.name}.",
            create_parents=True,
        )
        GraphSQLiteStore(ws_dir / "graph.db")
        self.record_event(
            org_id=org_id,
            workspace_id=workspace_id,
            action="init",
            paper_count=0,
            claim_count=0,
            status="ok",
            detail=f"Initialized workspace '{name}'",
        )
        return config

    def get_workspace(self, org_id: str, workspace_id: str) -> WorkspaceConfig:
        """Load and validate an existing workspace configuration."""
        ws_dir = self._resolve_workspace_dir(org_id, workspace_id)
        config_path = ws_dir / "workspace.json"
        if not config_path.exists():
            raise FileNotFoundError(f"Workspace not found: {org_id}/{workspace_id}")
        return WorkspaceConfig.model_validate_json(
            config_path.read_text(encoding="utf-8")
        )

    def list_workspaces(self, org_id: str | None = None) -> list[WorkspaceConfig]:
        """List workspaces, optionally filtered to a single organization."""
        base = self.root_dir.resolve()
        if not base.exists():
            return []

        org_dirs: list[Path]
        if org_id is not None:
            _validate_slug(org_id, "org_id")
            candidate = (base / org_id).resolve()
            if not candidate.is_relative_to(base):
                raise ValueError(f"Organization path {candidate} escapes root directory {base}")
            if not candidate.is_dir():
                return []
            org_dirs = [candidate]
        else:
            org_dirs = sorted(p for p in base.iterdir() if p.is_dir())

        configs: list[WorkspaceConfig] = []
        for org_dir in org_dirs:
            for ws_dir in sorted(p for p in org_dir.iterdir() if p.is_dir()):
                config_path = ws_dir / "workspace.json"
                if config_path.is_file():
                    configs.append(
                        WorkspaceConfig.model_validate_json(
                            config_path.read_text(encoding="utf-8")
                        )
                    )
        return configs

    def ingest_papers(
        self,
        org_id: str,
        workspace_id: str,
        papers: Sequence[Paper],
        *,
        on_consensus_flips: Callable[[tuple[ConsensusFlip, ...]], None] | None = None,
    ) -> IngestSummary:
        """Extract, verify, and persist papers and claims into the workspace graph.

        ``on_consensus_flips`` is the post-lock dispatch seam: consensus flips on
        topics touched by this batch are computed inside the workspace lock but
        only dispatched after it is released (never inside ``_workspace_lock``).
        """
        self.get_workspace(org_id, workspace_id)
        ws_dir = self._resolve_workspace_dir(org_id, workspace_id)

        verified_entries: list[tuple[Paper, PaperVerificationReport]] = []
        reports: list[PaperVerificationReport] = []
        verified_count = 0
        rejected_count = 0

        for paper in papers:
            extracted = extract_claims_from_paper(paper)
            report = verify_paper_claims(paper, extracted)
            reports.append(report)
            verified_entries.append((paper, report))
            verified_count += len(report.verified_claims)
            rejected_count += len(report.rejected_claim_ids)

        flips: tuple[ConsensusFlip, ...] = ()
        with _workspace_lock(ws_dir):
            store = GraphSQLiteStore(ws_dir / "graph.db")
            graph = store.load_graph()
            read_model = self._scoring_read_model(ws_dir)

            touched = touched_topics_for_batch(graph, verified_entries)
            before = snapshot_topic_consensus(graph, touched, dismissed=read_model)

            for paper, report in verified_entries:
                if report.admitted:
                    try:
                        graph.replace_paper_claims(paper, report.verified_claims)
                    except ValueError as exc:
                        try:
                            self.record_event(
                                org_id=org_id,
                                workspace_id=workspace_id,
                                action="ingest",
                                paper_count=len(papers),
                                claim_count=verified_count,
                                status="error",
                                detail=f"Ingest rejected: {exc}",
                            )
                        except Exception as audit_exc:
                            safe_warn(
                                f"audit event write failed: {audit_exc}"
                            )
                        raise

            graph.build_edges()
            store.save_graph(graph)
            flips = run_watch_diff(graph, before, touched, dismissed=read_model)
            summary = IngestSummary(
                papers_submitted=len(papers),
                verified_claim_count=verified_count,
                rejected_claim_count=rejected_count,
                total_papers=len(graph.papers),
                total_claims=len(graph.claims),
                total_edges=len(graph.edges),
                consensus_flips=flips,
                reports=tuple(reports),
            )

            status: AuditStatus = (
                "rejected" if (rejected_count > 0 and verified_count == 0) else "ok"
            )
            self.record_event(
                org_id=org_id,
                workspace_id=workspace_id,
                action="ingest",
                paper_count=len(papers),
                claim_count=verified_count,
                status=status,
                detail=(
                    f"Ingested {len(papers)} paper(s): "
                    f"{verified_count} verified claim(s), {rejected_count} rejected claim(s)"
                ),
            )
        self._dispatch_consensus_flips(
            org_id,
            workspace_id,
            flips,
            on_consensus_flips,
            paper_count=len(papers),
            claim_count=verified_count,
        )
        return summary

    def load_graph(self, org_id: str, workspace_id: str) -> ClaimGraph:
        """Load the ClaimGraph persisted in the workspace's SQLite store."""
        self.get_workspace(org_id, workspace_id)
        ws_dir = self._resolve_workspace_dir(org_id, workspace_id)
        store = GraphSQLiteStore(ws_dir / "graph.db")
        return store.load_graph()

    def remove_paper(
        self,
        org_id: str,
        workspace_id: str,
        paper_id: str,
        *,
        on_consensus_flips: Callable[[tuple[ConsensusFlip, ...]], None] | None = None,
    ) -> int:
        """Remove a paper and its claims from the workspace graph and record an audit event."""
        self.get_workspace(org_id, workspace_id)
        ws_dir = self._resolve_workspace_dir(org_id, workspace_id)

        flips: tuple[ConsensusFlip, ...] = ()
        with _workspace_lock(ws_dir):
            store = GraphSQLiteStore(ws_dir / "graph.db")
            graph = store.load_graph()
            read_model = self._scoring_read_model(ws_dir)
            touched = touched_topics_for_paper(graph, paper_id)
            before = snapshot_topic_consensus(graph, touched, dismissed=read_model)
            removed_claims = graph.remove_paper(paper_id)
            store.save_graph(graph)
            flips = run_watch_diff(graph, before, touched, dismissed=read_model)
            self.record_event(
                org_id=org_id,
                workspace_id=workspace_id,
                action="remove",
                paper_count=1,
                claim_count=removed_claims,
                status="ok",
                detail=f"Removed paper '{paper_id}' ({removed_claims} claim(s))",
            )
        self._dispatch_consensus_flips(
            org_id,
            workspace_id,
            flips,
            on_consensus_flips,
            paper_count=1,
            claim_count=removed_claims,
        )
        return removed_claims

    def _adjudication_log(self, ws_dir: Path) -> AdjudicationLog:
        return AdjudicationLog(ws_dir / "adjudications.jsonl")

    def _scoring_read_model(self, ws_dir: Path) -> AdjudicationReadModel:
        """Read model for consensus math on the mutation path.

        Orphan flagging needs the live signature set and is only computed on
        the listing surface (``adjudication_read_model``); for scoring it is
        unnecessary — an orphaned signature cannot match any live edge.
        """
        return build_read_model(self._adjudication_log(ws_dir).load_all())

    def adjudication_read_model(
        self, org_id: str, workspace_id: str
    ) -> AdjudicationReadModel:
        """Full adjudication read model incl. orphan flags vs the live graph."""
        self.get_workspace(org_id, workspace_id)
        ws_dir = self._resolve_workspace_dir(org_id, workspace_id)
        with _workspace_lock(ws_dir):
            records = self._adjudication_log(ws_dir).load_all()
            graph = GraphSQLiteStore(ws_dir / "graph.db").load_graph()
            return build_read_model(
                records, live_signatures=live_contradiction_signatures(graph)
            )

    def adjudicate_contradiction(
        self,
        org_id: str,
        workspace_id: str,
        *,
        signature: str,
        verdict: AdjudicationVerdict,
        actor: str,
        splits: Sequence[tuple[str, AdjudicationVerdict]] = (),
        note: str = "",
        on_consensus_flips: Callable[[tuple[ConsensusFlip, ...]], None] | None = None,
    ) -> tuple[tuple[AdjudicationRecord, ...], bool]:
        """Record an adjudication against a live contradiction signature.

        Returns ``(effective records, created)``. Idempotent: resubmitting the
        current effective decision is a no-op (``created=False``). Unknown
        signatures raise ``KeyError``; invalid split scopes raise
        ``ValueError``. The write runs inside ``_workspace_lock`` and fires
        the same consensus-diff path as ingest/removal (uniform invariant).
        """
        self.get_workspace(org_id, workspace_id)
        if not actor.strip():
            raise ValueError("actor must be a non-empty token label")
        if verdict == AdjudicationVerdict.SPLIT:
            if not splits:
                raise ValueError("split verdict requires at least one condition verdict")
            for _, child_verdict in splits:
                if child_verdict == AdjudicationVerdict.SPLIT:
                    raise ValueError("split children cannot themselves be split")
        elif splits:
            raise ValueError("splits are only valid with the split verdict")
        ws_dir = self._resolve_workspace_dir(org_id, workspace_id)
        log = self._adjudication_log(ws_dir)

        flips: tuple[ConsensusFlip, ...] = ()
        records_out: tuple[AdjudicationRecord, ...] = ()
        created = False
        paper_count = 0
        claim_count = 0
        with _workspace_lock(ws_dir):
            store = GraphSQLiteStore(ws_dir / "graph.db")
            graph = store.load_graph()
            paper_count = len(graph.papers)
            claim_count = len(graph.claims)

            pairs = detect_contradictions(graph)
            matching = [
                pair
                for pair in pairs
                if contradiction_signature_for_pair(graph, pair) == signature
            ]
            if not matching:
                raise KeyError(f"Unknown contradiction signature: {signature}")

            if verdict == AdjudicationVerdict.SPLIT and any(
                not key
                for pair in matching
                for key in pair_condition_keys(graph, pair)
            ):
                raise ValueError(
                    "Cannot split a contradiction with an unkeyable "
                    "(empty-canonical) condition; use uphold or dismiss "
                    "for the whole signature"
                )

            allowed_conditions = {
                key
                for pair in matching
                for key in pair_condition_keys(graph, pair)
                if key
            }
            canonical_splits: list[tuple[str, AdjudicationVerdict]] = []
            seen_conditions: set[str] = set()
            for raw_condition, child_verdict in splits:
                condition_key = graph.canonical_topic_key(raw_condition, "condition")
                if not condition_key:
                    raise ValueError(
                        f"Split condition {raw_condition!r} canonicalizes to empty"
                    )
                if condition_key not in allowed_conditions:
                    raise ValueError(
                        f"Split condition {raw_condition!r} does not match a "
                        "condition of the contradiction"
                    )
                if condition_key in seen_conditions:
                    raise ValueError(f"Duplicate split condition {raw_condition!r}")
                seen_conditions.add(condition_key)
                canonical_splits.append((condition_key, child_verdict))

            touched: set[tuple[str, str]] = set()
            for pair in matching:
                for claim in (pair.claim_a, pair.claim_b):
                    ct = claim.claim_tuple
                    key = (
                        graph.canonical_topic_key(ct.intervention, "intervention"),
                        graph.canonical_topic_key(ct.outcome, "outcome"),
                    )
                    if all(key):
                        touched.add(key)

            before_model = build_read_model(log.load_all())
            before = snapshot_topic_consensus(graph, touched, dismissed=before_model)

            existing_records = tuple(
                sorted(
                    (
                        view.record
                        for view in before_model.views
                        if view.effective and view.record.signature == signature
                    ),
                    key=lambda r: (r.condition is not None, r.condition or ""),
                )
            )

            timestamp = datetime.now(UTC).isoformat()
            if verdict == AdjudicationVerdict.SPLIT:
                parent = AdjudicationRecord(
                    record_id=f"adj-{uuid.uuid4().hex[:12]}",
                    org_id=org_id,
                    workspace_id=workspace_id,
                    signature=signature,
                    verdict=verdict,
                    note=note,
                    actor=actor,
                    created_at_utc=timestamp,
                )
                candidates: list[AdjudicationRecord] = [parent]
                for condition_key, child_verdict in sorted(canonical_splits):
                    candidates.append(
                        AdjudicationRecord(
                            record_id=f"adj-{uuid.uuid4().hex[:12]}",
                            org_id=org_id,
                            workspace_id=workspace_id,
                            signature=signature,
                            verdict=child_verdict,
                            condition=condition_key,
                            parent_record_id=parent.record_id,
                            note=note,
                            actor=actor,
                            created_at_utc=timestamp,
                        )
                    )
            else:
                candidates = [
                    AdjudicationRecord(
                        record_id=f"adj-{uuid.uuid4().hex[:12]}",
                        org_id=org_id,
                        workspace_id=workspace_id,
                        signature=signature,
                        verdict=verdict,
                        note=note,
                        actor=actor,
                        created_at_utc=timestamp,
                    )
                ]

            candidate_tuple = tuple(candidates)
            if adjudication_submission_key(
                candidate_tuple
            ) == adjudication_submission_key(existing_records):
                records_out = existing_records
            else:
                log.append_many(candidate_tuple)
                created = True
                records_out = candidate_tuple
                detail = f"Adjudicated contradiction signature '{signature}': {verdict.value}"
                if verdict == AdjudicationVerdict.SPLIT:
                    detail += f" ({len(canonical_splits)} condition verdict(s))"
                if note:
                    detail += f" — {note}"
                self.record_event(
                    org_id=org_id,
                    workspace_id=workspace_id,
                    action="adjudicate",
                    paper_count=paper_count,
                    claim_count=claim_count,
                    status="ok",
                    detail=detail,
                    actor=actor,
                )
                after_model = build_read_model(log.load_all())
                flips = run_watch_diff(graph, before, touched, dismissed=after_model)
        self._dispatch_consensus_flips(
            org_id,
            workspace_id,
            flips,
            on_consensus_flips,
            paper_count=paper_count,
            claim_count=claim_count,
        )
        return records_out, created

    def _dispatch_consensus_flips(
        self,
        org_id: str,
        workspace_id: str,
        flips: tuple[ConsensusFlip, ...],
        dispatcher: Callable[[tuple[ConsensusFlip, ...]], None] | None,
        *,
        paper_count: int,
        claim_count: int,
    ) -> None:
        """Post-lock dispatch seam: runs only after the workspace lock is
        released and never raises across the commit boundary — dispatch
        failures are recorded as ``dispatch_failed`` audit events."""
        if not flips or dispatcher is None:
            return
        try:
            dispatcher(flips)
        except Exception as exc:
            try:
                self.record_event(
                    org_id=org_id,
                    workspace_id=workspace_id,
                    action="dispatch_failed",
                    paper_count=paper_count,
                    claim_count=claim_count,
                    status="error",
                    detail=f"Consensus-flip dispatch failed: {exc}",
                )
            except Exception as audit_exc:
                safe_warn(
                    f"Could not record dispatch_failed audit event: {audit_exc}",
                    stacklevel=4,
                )

    def record_event(
        self,
        org_id: str,
        workspace_id: str,
        action: WorkspaceAction,
        paper_count: int,
        claim_count: int,
        status: AuditStatus,
        detail: str,
        *,
        actor: str | None = None,
    ) -> AuditEvent:
        """Append a validated AuditEvent to the workspace's audit.jsonl file."""
        ws_dir = self._resolve_workspace_dir(org_id, workspace_id)
        if not (ws_dir / "workspace.json").exists():
            raise FileNotFoundError(f"Workspace not found: {org_id}/{workspace_id}")

        event = AuditEvent(
            event_id=f"evt-{uuid.uuid4().hex[:12]}",
            timestamp_utc=datetime.now(UTC).isoformat(),
            org_id=org_id,
            workspace_id=workspace_id,
            action=action,
            paper_count=paper_count,
            claim_count=claim_count,
            status=status,
            detail=detail,
            actor=actor,
        )
        audit_path = ws_dir / "audit.jsonl"
        with audit_path.open("a", encoding="utf-8") as handle:
            handle.write(event.model_dump_json() + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        return event

    def read_audit_log(
        self,
        org_id: str,
        workspace_id: str,
        *,
        action: WorkspaceAction | None = None,
        limit: int | None = None,
    ) -> list[AuditEvent]:
        """Read AuditEvent entries from the workspace's audit.jsonl file."""
        if limit is not None and limit < 1:
            raise ValueError("limit must be >= 1")
        self.get_workspace(org_id, workspace_id)
        ws_dir = self._resolve_workspace_dir(org_id, workspace_id)
        audit_path = ws_dir / "audit.jsonl"
        if not audit_path.exists():
            return []

        events: list[AuditEvent] = []
        for line in audit_path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped:
                events.append(AuditEvent.model_validate_json(stripped))
        if action is not None:
            events = [event for event in events if event.action == action]
        if limit is not None:
            events = events[-limit:]
        return events

    def export_workspace_bundle(
        self,
        org_id: str,
        workspace_id: str,
        output_dir: Path,
        *,
        hmac_key: bytes | None = None,
    ) -> ProvenanceManifest:
        """Export an atomic compliance bundle (graph, provenance, workspace config, audit log)."""
        # Inline import avoids circular dependency: scigraph.provenance imports AuditEvent here.
        from scigraph.provenance import build_provenance_manifest

        self.get_workspace(org_id, workspace_id)
        ws_dir = self._resolve_workspace_dir(org_id, workspace_id)
        resolved_out = Path(os.path.realpath(output_dir))
        resolved_ws = Path(os.path.realpath(ws_dir))
        if resolved_out.is_relative_to(resolved_ws):
            raise ValueError("Export output_dir must not be inside the source workspace directory")
        resolved_root = Path(os.path.realpath(self.root_dir))
        # Reject the whole workspace root, not just tenant dirs: anything
        # under root is shared tenant space (org dirs, other workspaces).
        # Casefold comparison closes case-insensitive-FS bypasses (APFS,
        # Windows); on case-sensitive filesystems it errs toward refusing.
        root_cf = str(resolved_root).casefold().rstrip("/")
        out_cf = str(resolved_out).casefold()
        if out_cf == root_cf or out_cf.startswith(root_cf + os.sep):
            raise ValueError(
                "Export output_dir must be outside the workspace root directory"
            )

        with _workspace_lock(ws_dir):
            config = self.get_workspace(org_id, workspace_id)
            graph = self.load_graph(org_id, workspace_id)
            events = self.read_audit_log(org_id, workspace_id)

            manifest = build_provenance_manifest(
                graph,
                audit_events=events,
                hmac_key=hmac_key,
            )

            output_dir.mkdir(parents=True, exist_ok=True)
            save_graph_json(graph, output_dir / "graph.json")
            atomic_write_text(
                output_dir / "provenance.json",
                manifest.model_dump_json(indent=2) + "\n",
                prefix=".provenance.json.",
                create_parents=True,
            )
            atomic_write_text(
                output_dir / "workspace.json",
                config.model_dump_json(indent=2) + "\n",
                prefix=".workspace.json.",
                create_parents=True,
            )
            audit_content = "".join(event.model_dump_json() + "\n" for event in events)
            atomic_write_text(
                output_dir / "audit.jsonl",
                audit_content,
                prefix=".audit.jsonl.",
                create_parents=True,
            )
            # The adjudication log is authoritative for read-model decisions
            # (audit events cannot reconstruct split children); bundle it so
            # recovery preserves dismissals/upholds.
            adj_log = ws_dir / "adjudications.jsonl"
            if adj_log.exists():
                atomic_write_text(
                    output_dir / "adjudications.jsonl",
                    adj_log.read_text(encoding="utf-8"),
                    prefix=".adjudications.jsonl.",
                    create_parents=True,
                )

            self.record_event(
                org_id=org_id,
                workspace_id=workspace_id,
                action="export",
                paper_count=len(graph.papers),
                claim_count=len(graph.claims),
                status="ok",
                detail=f"Exported compliance bundle to {output_dir}",
            )

        return manifest
