from __future__ import annotations

import fcntl
import json
import os
import re
import uuid
from collections import Counter
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from graph.claim_graph import (
    ClaimGraph,
    TopicKeyer,
    paper_dedup_key,
    paper_text_fingerprint,
    topic_edges_for_claims,
)
from graph.scoring import TopicConsensus
from graph.store import GraphSQLiteStore, save_graph_json
from ingest.connectors import Fetcher, SourcePullConfig, iter_source_pages
from ingest.extractor import extract_claims_from_paper
from ingest.providers import (
    ClaimExtractor,
    ExtractionBudget,
    ExtractionBudgetError,
    ProviderResponseError,
    ProviderTimeoutError,
    ProviderTransportError,
    extract_claims,
)
from ingest.quality import deterministic_quality_signals, merge_study_quality
from ingest.verifier import verify_paper_claims
from scigraph.adjudication import (
    AdjudicationLog,
    AdjudicationReadModel,
    AdjudicationRecord,
    AdjudicationVerdict,
    adjudication_submission_key,
    build_read_model,
)
from scigraph.alerts import (
    WebhookSender,
    build_consensus_flip_payload,
    dispatch_webhook_alert,
)
from scigraph.diff import live_contradiction_signatures
from scigraph.io_utils import append_jsonl, atomic_write_text, safe_warn
from scigraph.models import (
    EvidenceEdge,
    ExperimentReplication,
    ExperimentReplicationStatus,
    ExperimentRun,
    ExperimentRunOutcome,
    Paper,
    PaperVerificationReport,
    ReviewResolution,
    ReviewResolutionStatus,
    ReviewStagingItem,
    ScientificClaim,
    StudyQualitySignals,
)
from scigraph.net_guard import validate_public_https_url
from scigraph.signatures import (
    contradiction_signature_for_pair,
    pair_condition_keys,
)
from scigraph.watch import (
    ConsensusFlip,
    TopicKey,
    TopicWatch,
    canonicalize_watch_topic,
    consensus_flip_explorer_path,
    evaluate_watches,
    load_watch_registry,
    run_watch_diff,
    save_watch_registry,
    snapshot_topic_consensus,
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
    "watch_register",
    "watch_unregister",
    "dispatch_failed",
    "adjudicate",
    "needs_review",
    "needs_review_resolve",
    "experiment_run",
    "egress_opt_in",
]
AuditStatus = Literal["ok", "rejected", "error"]

_SLUG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{1,63}$")

_ModelT = TypeVar("_ModelT", bound=BaseModel)

# Retention bound for the EXP-A staging queue and its resolution log —
# operational state, trimmed to the newest lines past the cap.
_REVIEW_QUEUE_MAX_LINES = 10_000
_REVIEW_QUEUE_KEEP_LINES = 5_000

# Backward-seek chunk size for ``read_audit_log`` tail reads.
_AUDIT_TAIL_CHUNK_SIZE = 65_536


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


class PaperExtractionFailure(BaseModel):
    """A paper skipped because its provider extraction raised.

    Provider errors (timeout, transport, unparseable output, budget
    violation) are per-paper conditions, not batch-fatal: the rest of the
    corpus still commits atomically and the failure stays visible here and
    in the audit detail.
    """

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    paper_id: str
    error: str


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
    # EXP-A moat telemetry (S8): per-batch gate reject-rate-by-reason.
    reject_reason_histogram: dict[str, int] = Field(default_factory=dict)
    # Papers skipped because the configured provider raised (timeout,
    # transport, unparseable output, budget violation). Empty on the regex
    # path, which cannot fail this way.
    provider_failures: tuple[PaperExtractionFailure, ...] = ()


class ConnectorIngestSummary(BaseModel):
    """Aggregate outcome of a resumable connector pull into a workspace.

    One ``ingest_source`` call walks source pages; each page is ingested as
    its own atomic batch with the resume cursor committed in the same SQLite
    transaction, so an interrupted pull resumes where it stopped.
    """

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    source: str = Field(min_length=1)
    query: str = Field(min_length=1)
    pages_fetched: int = Field(ge=0)
    papers_submitted: int = Field(ge=0)
    verified_claim_count: int = Field(ge=0)
    rejected_claim_count: int = Field(ge=0)
    completed: bool
    cursor: str | None
    reject_reason_histogram: dict[str, int] = Field(default_factory=dict)


class WorkspaceManager:
    """Manages multi-tenant workspaces, per-workspace SQLite graphs, and JSONL audit logs."""

    def __init__(
        self,
        root_dir: Path,
        *,
        webhook_sender: WebhookSender | None = None,
    ) -> None:
        self.root_dir = root_dir
        # EXP-B: injectable webhook transport for consensus_flip dispatch
        # (tests never touch the network); None → real HTTPS POST.
        self._webhook_sender = webhook_sender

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
        # Serialize init under the workspace flock: the existence check must
        # be re-done inside the lock or two racers both pass it (TOCTOU).
        ws_dir.mkdir(parents=True, exist_ok=True)
        with _workspace_lock(ws_dir):
            if config_path.exists():
                raise FileExistsError(
                    f"Workspace already exists: {org_id}/{workspace_id}"
                )

            config = WorkspaceConfig(
                org_id=org_id,
                workspace_id=workspace_id,
                name=name,
                created_at_utc=datetime.now(UTC).isoformat(),
            )
            atomic_write_text(
                config_path,
                config.model_dump_json(indent=2) + "\n",
                prefix=f".{config_path.name}.",
                create_parents=True,
            )
            GraphSQLiteStore(ws_dir / "graph.db")
            self._committed_event(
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
        ingest_cursors: Mapping[str, str] | None = None,
        ingest_seen_keys: Mapping[str, Sequence[str]] | None = None,
        claim_extractor: ClaimExtractor | None = None,
        extraction_budget: ExtractionBudget | None = None,
    ) -> IngestSummary:
        """Extract, verify, and persist papers and claims into the workspace graph.

        EXP-C incremental path: the batch commits papers, claims, the
        touched-topic edge diff, and any ``ingest_cursors`` resume state in
        ONE SQLite transaction — no ``load_graph``/``save_graph`` full-corpus
        rewrite and no ``full_text`` hydration outside the batch itself.
        Dedup keys on the canonical DOI (``paper_dedup_key``; fabricated
        ``10.0000/*`` DOIs fall back to ``paper_id``): a paper whose DOI is
        already stored under a different ``paper_id`` supersedes that row
        (cross-source re-ingest), while the identical-``full_text`` replay
        guard still rejects distinct papers carrying the same text.

        ``ingest_cursors`` maps connector source → resume cursor committed
        atomically with the batch (empty string clears the source's state);
        ``ingest_seen_keys`` optionally records last-seen dedup keys per
        source. ``on_consensus_flips`` is the post-lock dispatch seam:
        consensus flips on topics touched by this batch are computed inside
        the workspace lock but only dispatched after it is released.

        Re-ingest semantics (TODO-9b): a paper that fails the admit gate
        on re-ingestion mutates NOTHING — its previously stored row and
        verified claims remain untouched, still self-consistent against the
        old ``full_text``. The rejection is visible in
        ``IngestSummary.reports`` (``admitted=False``) and the audit
        ``rejected`` status; it is deliberately not silent cleanup, since
        evicting verified claims on a transient extraction failure would be
        worse. Callers wanting replacement must submit a version that
        passes verification or remove the paper explicitly.

        EXP-A: ``claim_extractor`` injects an LLM/provider proposer upstream
        of the mandatory verbatim gate. Providers with ``egress_class``
        ``"external"`` require the workspace's recorded D12 opt-in
        (``set_llm_egress_opt_in``); absent opt-in this raises
        ``PermissionError`` — fail-closed, use a local provider or ``None``
        (regex path). Proposals that fail deterministic span resolution are
        staged to ``needs_review.jsonl`` and audited as ``needs_review``.
        """
        self.get_workspace(org_id, workspace_id)
        ws_dir = self._resolve_workspace_dir(org_id, workspace_id)

        if (
            claim_extractor is not None
            and claim_extractor.egress_class == "external"
            and not self.llm_egress_opted_in(org_id, workspace_id)
        ):
            raise PermissionError(
                "Claim extractor declares external data egress but workspace "
                f"'{org_id}/{workspace_id}' has not opted in (D12 fail-closed). "
                "Call set_llm_egress_opt_in, or use a local provider / the "
                "default regex extractor."
            )

        verified_entries: list[tuple[Paper, PaperVerificationReport]] = []
        reports: list[PaperVerificationReport] = []
        staged_items: list[ReviewStagingItem] = []
        provider_failures: list[PaperExtractionFailure] = []
        verified_count = 0
        rejected_count = 0

        for paper in papers:
            provider_signals: StudyQualitySignals | None = None
            if claim_extractor is None:
                extracted = extract_claims_from_paper(paper)
                report = verify_paper_claims(paper, extracted)
            else:
                try:
                    outcome = extract_claims(
                        paper,
                        extractor=claim_extractor,
                        budget=extraction_budget,
                    )
                except (
                    ProviderTimeoutError,
                    ExtractionBudgetError,
                    ProviderTransportError,
                    ProviderResponseError,
                ) as exc:
                    provider_failures.append(
                        PaperExtractionFailure(
                            paper_id=paper.paper_id, error=str(exc)
                        )
                    )
                    continue
                provider_signals = outcome.quality_signals
                report = verify_paper_claims(
                    paper,
                    outcome.claims,
                    additional_results=outcome.rejections,
                    review_items=outcome.review_items,
                )
            # EXP-E study-quality signals: deterministic design-phrase
            # detection + provider proposals + any signals already on the
            # incoming paper, merged by per-field consensus. ``None``
            # clears stale signals a conflicting source neutralized.
            merged_signals = merge_study_quality(
                deterministic_quality_signals(paper.full_text),
                provider_signals,
                paper.quality_signals,
            )
            stored_paper = paper.model_copy(
                update={"quality_signals": merged_signals}
            )
            staged_items.extend(report.review_items)
            reports.append(report)
            verified_entries.append((stored_paper, report))
            verified_count += len(report.verified_claims)
            rejected_count += len(report.rejected_claim_ids)

        # EXP-A moat telemetry (S8): gate reject-rate-by-reason per batch.
        reject_hist = Counter(
            failure.value
            for report in reports
            for result in report.claim_results
            if not result.verified
            for failure in result.failures
        )

        # Batch-internal dedup, last writer wins: canonical DOI (fallback
        # paper_id for fabricated DOIs). A repeated paper_id across different
        # dedup keys also collapses — the papers table holds one row per id.
        winners: dict[str, tuple[Paper, PaperVerificationReport]] = {}
        winner_order: list[str] = []
        for paper, report in verified_entries:
            if not report.admitted:
                continue
            key = paper_dedup_key(paper)
            if key not in winners:
                winner_order.append(key)
            winners[key] = (paper, report)
        by_paper_id: dict[str, tuple[Paper, PaperVerificationReport]] = {}
        for key in winner_order:
            paper, report = winners[key]
            by_paper_id[paper.paper_id] = (paper, report)
        admitted_pairs = list(by_paper_id.values())

        flips: tuple[ConsensusFlip, ...] = ()
        with _workspace_lock(ws_dir):
            store = GraphSQLiteStore(ws_dir / "graph.db")
            read_model = self._scoring_read_model(ws_dir)
            keyer = TopicKeyer()

            try:
                # --- dedup resolution + replay/claim guards (reads only) ---
                doi_keys = sorted(
                    {
                        paper.doi.casefold()
                        for paper, _ in admitted_pairs
                        if not paper.doi.startswith("10.0000/")
                    }
                )
                stored_by_doi = store.paper_ids_by_doi_keys(doi_keys)

                mutated_paper_ids: set[str] = set()
                victim_paper_ids: set[str] = set()
                for paper, _ in admitted_pairs:
                    mutated_paper_ids.add(paper.paper_id)
                    if paper.doi.startswith("10.0000/"):
                        continue
                    stored_pid = stored_by_doi.get(paper.doi.casefold())
                    if stored_pid is not None and stored_pid != paper.paper_id:
                        victim_paper_ids.add(stored_pid)
                mutated_paper_ids |= victim_paper_ids

                # Identical-full-text replay guard (indexed text_key lookup).
                batch_text: dict[str, str] = {}
                for paper, _ in admitted_pairs:
                    digest = paper_text_fingerprint(paper.full_text)
                    prior_pid = batch_text.get(digest)
                    if prior_pid is not None and prior_pid != paper.paper_id:
                        raise ValueError(
                            f"Papers '{prior_pid}' and '{paper.paper_id}' "
                            f"carry identical full text"
                        )
                    batch_text[digest] = paper.paper_id
                stored_text = store.paper_ids_by_text_keys(list(batch_text))
                for digest, paper_id in batch_text.items():
                    stored_pid = stored_text.get(digest)
                    if (
                        stored_pid is not None
                        and stored_pid not in mutated_paper_ids
                    ):
                        raise ValueError(
                            f"Paper '{stored_pid}' already carries identical "
                            f"full text submitted as '{paper_id}'"
                        )

                # claim_id collision guard: a verified claim id may not be
                # held by a claim belonging to an unrelated stored paper.
                incoming_claim_ids = [
                    claim.claim_id
                    for _, report in admitted_pairs
                    for claim in report.verified_claims
                ]
                stored_claims = store.existing_claims_by_ids(incoming_claim_ids)
                for claim_id, stored_claim in stored_claims.items():
                    if stored_claim.paper_id not in mutated_paper_ids:
                        raise ValueError(
                            f"Claim id '{claim_id}' is already held by a "
                            f"different claim"
                        )

                # --- touched topics: incoming claims ∪ replaced claims' topics
                touched: set[tuple[str, str]] = set()
                for _, report in admitted_pairs:
                    for claim in report.verified_claims:
                        topic = keyer.claim_topic_key(claim.claim_tuple)
                        if all(topic):
                            touched.add(topic)
                if mutated_paper_ids:
                    touched |= store.topic_keys_for_papers(
                        sorted(mutated_paper_ids)
                    )

                # --- pre-mutation consensus snapshot (topic-scoped) ---
                before: dict[TopicKey, TopicConsensus] = {}
                sorted_topics = sorted(touched)
                pre_claims: tuple[ScientificClaim, ...] = ()
                if sorted_topics:
                    pre_claims = store.claims_for_topics(sorted_topics)
                    pre_edges = store.edges_for_topics(sorted_topics)
                    pre_paper_ids = sorted({c.paper_id for c in pre_claims})
                    pre_papers = store.papers_for_ids(pre_paper_ids)
                    pre_view = ClaimGraph.trusted_projection(
                        pre_papers, pre_claims, pre_edges
                    )
                    before = snapshot_topic_consensus(
                        pre_view,
                        touched,
                        dismissed=read_model,
                        as_of_year=store.max_publication_year(),
                    )

                # --- post-mutation topic claims → incremental edge diff ---
                # Members of a touched topic after the batch = stored claims
                # of untouched papers in that topic + this batch's verified
                # claims in that topic. ``topic_edges_for_claims`` is the same
                # builder ``build_edges`` uses, so incremental edges are
                # byte-identical to a full rebuild.
                pre_claims_by_topic: dict[TopicKey, list[ScientificClaim]] = {}
                for claim in pre_claims:
                    topic = keyer.claim_topic_key(claim.claim_tuple)
                    if topic in touched:
                        pre_claims_by_topic.setdefault(topic, []).append(claim)
                new_claims_by_topic: dict[TopicKey, list[ScientificClaim]] = {}
                for _, report in admitted_pairs:
                    for claim in report.verified_claims:
                        topic = keyer.claim_topic_key(claim.claim_tuple)
                        if topic in touched:
                            new_claims_by_topic.setdefault(topic, []).append(claim)

                edges_by_topic: dict[TopicKey, list[EvidenceEdge]] = {}
                for topic in sorted_topics:
                    members = [
                        claim
                        for claim in pre_claims_by_topic.get(topic, [])
                        if claim.paper_id not in mutated_paper_ids
                    ]
                    members.extend(new_claims_by_topic.get(topic, []))
                    edges_by_topic[topic] = topic_edges_for_claims(
                        members, topic, keyer
                    )

                # --- single-transaction commit: papers + claims + edges + cursors
                paper_claims: dict[str, Sequence[ScientificClaim]] = {
                    paper.paper_id: report.verified_claims
                    for paper, report in admitted_pairs
                }
                with store.batch_transaction() as batch:
                    batch.delete_papers(sorted(victim_paper_ids))
                    batch.upsert_papers([paper for paper, _ in admitted_pairs])
                    batch.replace_claims(paper_claims)
                    batch.replace_topic_edges(edges_by_topic)
                    timestamp = datetime.now(UTC).isoformat()
                    for source, cursor in (ingest_cursors or {}).items():
                        batch.set_ingest_state(
                            source,
                            cursor,
                            seen_keys=(ingest_seen_keys or {}).get(source, ()),
                            updated_at=timestamp,
                        )
            except Exception as exc:
                # Every pre-commit failure — validation rejections AND
                # store/edge-build/commit errors — leaves an audit trail;
                # the transaction rolls back so "error" is accurate. The
                # post-commit section below is deliberately outside: there
                # the mutation already persisted, so an "error" event would
                # misreport a committed ingest.
                kind = "rejected" if isinstance(exc, ValueError) else "failed"
                try:
                    self._committed_event(
                        org_id=org_id,
                        workspace_id=workspace_id,
                        action="ingest",
                        paper_count=len(papers),
                        claim_count=verified_count,
                        status="error",
                        detail=f"Ingest {kind}: {exc}",
                    )
                except Exception as audit_exc:
                    safe_warn(f"audit event write failed: {audit_exc}")
                raise

            # --- post-commit: scoped after-consensus + watch diff ---
            total_papers, total_claims, total_edges = store.counts()
            if sorted_topics:
                post_claims = store.claims_for_topics(sorted_topics)
                post_edges = store.edges_for_topics(sorted_topics)
                post_paper_ids = sorted({c.paper_id for c in post_claims})
                post_papers = store.papers_for_ids(post_paper_ids)
                post_view = ClaimGraph.trusted_projection(
                    post_papers, post_claims, post_edges
                )
                flips = run_watch_diff(
                    post_view,
                    before,
                    touched,
                    dismissed=read_model,
                    as_of_year=store.max_publication_year(),
                )
            summary = IngestSummary(
                papers_submitted=len(papers),
                verified_claim_count=verified_count,
                rejected_claim_count=rejected_count,
                total_papers=total_papers,
                total_claims=total_claims,
                total_edges=total_edges,
                consensus_flips=flips,
                reports=tuple(reports),
                reject_reason_histogram=dict(sorted(reject_hist.items())),
                provider_failures=tuple(provider_failures),
            )

            status: AuditStatus = (
                "rejected" if (rejected_count > 0 and verified_count == 0) else "ok"
            )
            detail = (
                f"Ingested {len(papers)} paper(s): "
                f"{verified_count} verified claim(s), {rejected_count} rejected claim(s)"
            )
            if provider_failures:
                detail += (
                    f"; provider extraction failed for "
                    f"{len(provider_failures)} paper(s): "
                    + ", ".join(f.paper_id for f in provider_failures)
                )
            if reject_hist:
                detail += "; gate rejects: " + ", ".join(
                    f"{reason}={count}"
                    for reason, count in sorted(reject_hist.items())
                )
            self._committed_event(
                org_id=org_id,
                workspace_id=workspace_id,
                action="ingest",
                paper_count=len(papers),
                claim_count=verified_count,
                status=status,
                detail=detail,
            )
            if staged_items:
                # EXP-A staging artifact: proposals the deterministic layer
                # could not place (absent/ambiguous verbatim span). Additive
                # surface — NOT part of EXP-D's signature-keyed adjudication.
                review_path = ws_dir / "needs_review.jsonl"
                append_jsonl(
                    review_path,
                    "".join(
                        item.model_dump_json() + "\n" for item in staged_items
                    ),
                )
                self._trim_jsonl_tail(review_path)
                self._committed_event(
                    org_id=org_id,
                    workspace_id=workspace_id,
                    action="needs_review",
                    paper_count=len(papers),
                    claim_count=verified_count,
                    status="ok",
                    detail=(
                        f"Staged {len(staged_items)} claim proposal(s) for "
                        "review: "
                        + ", ".join(
                            f"{reason}={count}"
                            for reason, count in sorted(
                                Counter(
                                    item.reason.value for item in staged_items
                                ).items()
                            )
                        )
                    ),
                )
        self._dispatch_consensus_flips(
            org_id,
            workspace_id,
            flips,
            on_consensus_flips,
            paper_count=len(papers),
            claim_count=verified_count,
            touched_topics=touched,
        )
        return summary

    def get_ingest_cursor(self, org_id: str, workspace_id: str, source: str) -> str | None:
        """Resume cursor for a connector source in this workspace (None = none)."""
        self.get_workspace(org_id, workspace_id)
        ws_dir = self._resolve_workspace_dir(org_id, workspace_id)
        return GraphSQLiteStore(ws_dir / "graph.db").get_ingest_cursor(source)

    _EGRESS_STATE_NAME = "egress.json"

    def llm_egress_opted_in(self, org_id: str, workspace_id: str) -> bool:
        """D12 fail-closed read: True only when ``egress.json`` records an
        explicit opt-in. Missing or corrupt state reads as NOT opted in."""
        self.get_workspace(org_id, workspace_id)
        ws_dir = self._resolve_workspace_dir(org_id, workspace_id)
        state_path = ws_dir / self._EGRESS_STATE_NAME
        if not state_path.exists():
            return False
        try:
            data = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return False
        if not isinstance(data, dict):
            return False
        return bool(data.get("llm_egress_opt_in"))

    def set_llm_egress_opt_in(
        self,
        org_id: str,
        workspace_id: str,
        *,
        enabled: bool,
        actor: str,
    ) -> None:
        """Record the per-workspace LLM data-egress opt-in (D12).

        Writes ``egress.json`` atomically and appends an ``egress_opt_in``
        audit event naming the actor. Disabling is immediate: the next
        ingest with an external provider fails closed again.
        """
        if not actor.strip():
            raise ValueError("actor must be a non-empty token label")
        self.get_workspace(org_id, workspace_id)
        ws_dir = self._resolve_workspace_dir(org_id, workspace_id)
        payload = {
            "llm_egress_opt_in": enabled,
            "actor": actor,
            "updated_at_utc": datetime.now(UTC).isoformat(),
        }
        atomic_write_text(
            ws_dir / self._EGRESS_STATE_NAME,
            json.dumps(payload, sort_keys=True) + "\n",
            prefix=f".{self._EGRESS_STATE_NAME}.",
            create_parents=True,
        )
        paper_count, claim_count, _ = GraphSQLiteStore(
            ws_dir / "graph.db"
        ).counts()
        self._committed_event(
            org_id=org_id,
            workspace_id=workspace_id,
            action="egress_opt_in",
            paper_count=paper_count,
            claim_count=claim_count,
            status="ok",
            detail=(
                f"LLM data-egress opt-in {'enabled' if enabled else 'disabled'} "
                f"by actor '{actor}'"
            ),
            actor=actor,
        )

    # --- EXP-B persisted consensus watches ---------------------------------

    def register_watch(
        self,
        org_id: str,
        workspace_id: str,
        *,
        intervention: str,
        outcome: str,
        webhook_url: str,
        watch_id: str | None = None,
        min_consecutive_flips: int = 1,
        min_score_delta: float = 0.0,
        daily_digest_cap: int = 10,
        actor: str = "system",
    ) -> TopicWatch:
        """Register a persisted consensus watch on one topic.

        The topic strings are canonicalized with the same ``TopicKeyer`` the
        graph uses, so watches key on canonical ``(intervention, outcome)``
        pairs — never positional claim/contradiction IDs. The webhook URL is
        validated against the net_guard SSRF policy at registration (S3);
        dispatch re-validates and resolves DNS at send time. Registration
        establishes the baseline: only flips produced by *subsequent*
        mutations can fire — there is no retroactive diff.
        """
        self.get_workspace(org_id, workspace_id)
        intervention_key, outcome_key = canonicalize_watch_topic(
            intervention, outcome
        )
        if not intervention_key or not outcome_key:
            raise ValueError(
                "Watch topic must canonicalize to non-empty intervention "
                "and outcome keys"
            )
        validate_public_https_url(webhook_url, label="watch webhook URL")
        ws_dir = self._resolve_workspace_dir(org_id, workspace_id)
        wid = watch_id or f"watch-{uuid.uuid4().hex[:12]}"
        watch = TopicWatch.new(
            watch_id=wid,
            intervention_key=intervention_key,
            outcome_key=outcome_key,
            webhook_url=webhook_url,
            min_consecutive_flips=min_consecutive_flips,
            min_score_delta=min_score_delta,
            daily_digest_cap=daily_digest_cap,
            actor=actor,
            created_at_utc=datetime.now(UTC).isoformat(),
        )
        with _workspace_lock(ws_dir):
            watches = load_watch_registry(ws_dir)
            if any(existing.watch_id == watch.watch_id for existing in watches):
                raise ValueError(f"Watch id already registered: {watch.watch_id}")
            watches.append(watch)
            save_watch_registry(ws_dir, watches)
        paper_count, claim_count, _ = GraphSQLiteStore(
            ws_dir / "graph.db"
        ).counts()
        self._committed_event(
            org_id=org_id,
            workspace_id=workspace_id,
            action="watch_register",
            paper_count=paper_count,
            claim_count=claim_count,
            status="ok",
            detail=(
                f"Registered watch '{watch.watch_id}' on topic "
                f"'{intervention_key}' → '{outcome_key}'"
            ),
            actor=actor,
        )
        return watch

    def unregister_watch(
        self,
        org_id: str,
        workspace_id: str,
        watch_id: str,
        *,
        actor: str = "system",
    ) -> TopicWatch:
        """Remove a watch by id; raises ``KeyError`` when unknown."""
        self.get_workspace(org_id, workspace_id)
        ws_dir = self._resolve_workspace_dir(org_id, workspace_id)
        with _workspace_lock(ws_dir):
            watches = load_watch_registry(ws_dir)
            remaining = [w for w in watches if w.watch_id != watch_id]
            if len(remaining) == len(watches):
                raise KeyError(f"Unknown watch id: {watch_id}")
            removed = next(w for w in watches if w.watch_id == watch_id)
            save_watch_registry(ws_dir, remaining)
        paper_count, claim_count, _ = GraphSQLiteStore(
            ws_dir / "graph.db"
        ).counts()
        self._committed_event(
            org_id=org_id,
            workspace_id=workspace_id,
            action="watch_unregister",
            paper_count=paper_count,
            claim_count=claim_count,
            status="ok",
            detail=(
                f"Unregistered watch '{watch_id}' on topic "
                f"'{removed.intervention_key}' → '{removed.outcome_key}'"
            ),
            actor=actor,
        )
        return removed

    def list_watches(
        self, org_id: str, workspace_id: str
    ) -> tuple[TopicWatch, ...]:
        """List persisted consensus watches for a workspace."""
        self.get_workspace(org_id, workspace_id)
        ws_dir = self._resolve_workspace_dir(org_id, workspace_id)
        with _workspace_lock(ws_dir):
            return tuple(load_watch_registry(ws_dir))

    def ingest_source(
        self,
        org_id: str,
        workspace_id: str,
        *,
        source: str,
        query: str,
        page_size: int = 50,
        max_pages: int | None = None,
        delay_seconds: float = 1.0,
        fetcher: Fetcher | None = None,
        sleeper: Callable[[float], None] | None = None,
        on_consensus_flips: Callable[[tuple[ConsensusFlip, ...]], None] | None = None,
        claim_extractor: ClaimExtractor | None = None,
        extraction_budget: ExtractionBudget | None = None,
    ) -> ConnectorIngestSummary:
        """Pull a connector source page-by-page and ingest each page as an
        atomic batch with its resume cursor (EXP-C resumable ingest).

        The cursor commits only after the page's batch transaction succeeds;
        a crash mid-pull leaves the cursor at the last committed page and
        dedup makes any re-fetched page idempotent. ``fetcher``/``sleeper``
        are injectable seams (tests never touch the network).
        """
        self.get_workspace(org_id, workspace_id)
        ws_dir = self._resolve_workspace_dir(org_id, workspace_id)
        store = GraphSQLiteStore(ws_dir / "graph.db")
        resume_cursor = store.get_ingest_cursor(source)

        config = SourcePullConfig(
            page_size=page_size,
            max_pages=max_pages,
            min_interval_seconds=delay_seconds,
            fetcher=fetcher,
            sleeper=sleeper,
        )

        pages_fetched = 0
        papers_submitted = 0
        verified_claim_count = 0
        rejected_claim_count = 0
        completed = False
        last_cursor: str | None = resume_cursor
        reject_hist: Counter[str] = Counter()

        for page in iter_source_pages(
            source, query, resume_cursor=resume_cursor, config=config
        ):
            pages_fetched += 1
            next_cursor = page.next_cursor or ""
            seen_keys = [paper_dedup_key(paper) for paper in page.papers]
            summary = self.ingest_papers(
                org_id,
                workspace_id,
                list(page.papers),
                ingest_cursors={source: next_cursor},
                ingest_seen_keys={source: seen_keys},
                on_consensus_flips=on_consensus_flips,
                claim_extractor=claim_extractor,
                extraction_budget=extraction_budget,
            )
            papers_submitted += summary.papers_submitted
            verified_claim_count += summary.verified_claim_count
            rejected_claim_count += summary.rejected_claim_count
            reject_hist.update(summary.reject_reason_histogram)
            last_cursor = page.next_cursor
            if page.next_cursor is None:
                completed = True
                break

        return ConnectorIngestSummary(
            source=source,
            query=query,
            pages_fetched=pages_fetched,
            papers_submitted=papers_submitted,
            verified_claim_count=verified_claim_count,
            rejected_claim_count=rejected_claim_count,
            completed=completed,
            cursor=last_cursor,
            reject_reason_histogram=dict(sorted(reject_hist.items())),
        )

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
            self._committed_event(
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
            touched_topics=touched,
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
                self._committed_event(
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
            touched_topics=touched,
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
        touched_topics: Collection[TopicKey] | None = None,
    ) -> None:
        """Post-lock dispatch seam: runs only after the workspace lock is
        released and never raises across the commit boundary — dispatch
        failures are recorded as ``dispatch_failed`` audit events.

        EXP-B uniform invariant: every consensus-affecting mutation (ingest,
        removal, adjudication commit) evaluates the persisted watch registry
        here — the caller never needs to know watches exist. Registry
        quiet-mode state is updated under a brief re-acquired workspace lock;
        webhook I/O happens only after it is released again.
        """
        touched = set(touched_topics or ())
        if not flips and not touched:
            return

        fired: list[tuple[TopicWatch, ConsensusFlip]] = []
        suppressed: list[tuple[TopicWatch, ConsensusFlip]] = []
        try:
            ws_dir = self._resolve_workspace_dir(org_id, workspace_id)
            with _workspace_lock(ws_dir):
                watches = load_watch_registry(ws_dir)
                if watches and (flips or touched):
                    evaluation = evaluate_watches(
                        watches,
                        flips,
                        touched,
                        today=datetime.now(UTC).date(),
                        fired_at=datetime.now(UTC),
                    )
                    if evaluation.changed:
                        save_watch_registry(ws_dir, evaluation.watches)
                    fired = [
                        (item.watch, item.flip) for item in evaluation.fired
                    ]
                    suppressed = [
                        (item.watch, item.flip)
                        for item in evaluation.suppressed
                    ]
        except Exception as exc:
            self._audit_watch_failure(
                org_id,
                workspace_id,
                f"Watch evaluation failed: {exc}",
                paper_count=paper_count,
                claim_count=claim_count,
            )
            fired = []
            suppressed = []

        for watch, flip in fired:
            self._dispatch_watch_fire(
                org_id,
                workspace_id,
                watch,
                flip,
                paper_count=paper_count,
                claim_count=claim_count,
            )
        for watch, flip in suppressed:
            self._audit_watch_event(
                org_id,
                workspace_id,
                action="watch_suppress",
                detail=(
                    f"Watch '{watch.watch_id}' suppressed on topic "
                    f"'{flip.intervention_key}' → '{flip.outcome_key}': "
                    "daily digest cap reached"
                ),
                paper_count=paper_count,
                claim_count=claim_count,
                status="ok",
            )

        if not flips or dispatcher is None:
            return
        try:
            dispatcher(flips)
        except Exception as exc:
            self._audit_watch_failure(
                org_id,
                workspace_id,
                f"Consensus-flip dispatch failed: {exc}",
                paper_count=paper_count,
                claim_count=claim_count,
            )

    def _audit_watch_event(
        self,
        org_id: str,
        workspace_id: str,
        *,
        action: WorkspaceAction,
        detail: str,
        paper_count: int,
        claim_count: int,
        status: AuditStatus,
    ) -> None:
        self._committed_event(
            org_id=org_id,
            workspace_id=workspace_id,
            action=action,
            paper_count=paper_count,
            claim_count=claim_count,
            status=status,
            detail=detail,
        )

    def _audit_watch_failure(
        self,
        org_id: str,
        workspace_id: str,
        detail: str,
        *,
        paper_count: int,
        claim_count: int,
    ) -> None:
        self._audit_watch_event(
            org_id,
            workspace_id,
            action="dispatch_failed",
            detail=detail,
            paper_count=paper_count,
            claim_count=claim_count,
            status="error",
        )

    def _dispatch_watch_fire(
        self,
        org_id: str,
        workspace_id: str,
        watch: TopicWatch,
        flip: ConsensusFlip,
        *,
        paper_count: int,
        claim_count: int,
    ) -> None:
        """POST one fired watch's ``consensus_flip`` alert; never raises."""
        topic_label = (
            f"'{flip.intervention_key}' → '{flip.outcome_key}'"
        )
        try:
            payload = build_consensus_flip_payload(
                watch,
                flip,
                explorer_path=consensus_flip_explorer_path(
                    flip.intervention_key, flip.outcome_key
                ),
                timestamp_utc=datetime.now(UTC).isoformat(),
            )
            ok, status, message = dispatch_webhook_alert(
                watch.webhook_url,
                payload,
                sender=self._webhook_sender,
            )
        except Exception as exc:
            self._audit_watch_failure(
                org_id,
                workspace_id,
                f"Watch '{watch.watch_id}' webhook dispatch failed: {exc}",
                paper_count=paper_count,
                claim_count=claim_count,
            )
            return
        if ok:
            self._audit_watch_event(
                org_id,
                workspace_id,
                action="watch_fire",
                detail=(
                    f"Watch '{watch.watch_id}' fired on topic {topic_label} "
                    f"(HTTP {status})"
                ),
                paper_count=paper_count,
                claim_count=claim_count,
                status="ok",
            )
        else:
            self._audit_watch_failure(
                org_id,
                workspace_id,
                f"Watch '{watch.watch_id}' webhook dispatch failed on "
                f"topic {topic_label}: {message}",
                paper_count=paper_count,
                claim_count=claim_count,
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
        append_jsonl(audit_path, event.model_dump_json())
        return event

    def _committed_event(
        self,
        org_id: str,
        workspace_id: str,
        *,
        action: WorkspaceAction,
        paper_count: int,
        claim_count: int,
        status: AuditStatus,
        detail: str,
        actor: str | None = None,
    ) -> None:
        """Audit write for an already-committed mutation.

        The mutation has landed; an audit-append failure must not propagate
        and report the committed op as failed (retries would hit
        inconsistent state). Warn instead — same contract as the watch
        audit helpers.
        """
        try:
            self.record_event(
                org_id=org_id,
                workspace_id=workspace_id,
                action=action,
                paper_count=paper_count,
                claim_count=claim_count,
                status=status,
                detail=detail,
                actor=actor,
            )
        except Exception as audit_exc:
            safe_warn(
                f"Could not record {action} audit event: {audit_exc}",
                stacklevel=4,
            )

    @staticmethod
    def _parse_jsonl(
        lines: Iterator[bytes], model: type[_ModelT]
    ) -> tuple[list[_ModelT], int]:
        """Validate raw JSONL lines into ``model``; skip+count malformed.

        Malformed lines (torn appends, corrupt bytes) are skipped and
        counted rather than failing the whole read — ``scigraph status``
        surfaces the same count via ``torn_audit_lines``.
        """
        items: list[_ModelT] = []
        malformed = 0
        for raw in lines:
            stripped = raw.strip()
            if not stripped:
                continue
            try:
                items.append(
                    model.model_validate_json(stripped.decode("utf-8"))
                )
            except (UnicodeDecodeError, ValidationError):
                malformed += 1
        return items, malformed

    @staticmethod
    def _trim_jsonl_tail(path: Path) -> None:
        """Bound an append-only staging/resolution JSONL to newest lines.

        Queue files are operational state, not the audit trail (audit
        events live in ``audit.jsonl`` and are never trimmed). When the
        file exceeds ``_REVIEW_QUEUE_MAX_LINES`` it is atomically rewritten
        keeping the newest ``_REVIEW_QUEUE_KEEP_LINES``.
        """
        try:
            lines = path.read_bytes().splitlines(keepends=True)
        except OSError:
            return
        if len(lines) <= _REVIEW_QUEUE_MAX_LINES:
            return
        kept = b"".join(lines[-_REVIEW_QUEUE_KEEP_LINES:])
        atomic_write_text(path, kept.decode("utf-8", errors="replace"))

    @staticmethod
    def _read_audit_log_tail(
        audit_path: Path, limit: int
    ) -> tuple[list[AuditEvent], int]:
        """Last ``limit`` valid AuditEvents via backward chunked seeks.

        Reads only the file tail (newest-first validation) instead of the
        whole log. Events are returned oldest→newest. Only used when no
        action filter is set — filtered reads must scan every line anyway.
        """
        chunk_size = _AUDIT_TAIL_CHUNK_SIZE
        size = audit_path.stat().st_size
        pos = size
        buf = b""
        events: list[AuditEvent] = []
        malformed = 0
        with audit_path.open("rb") as handle:
            while pos > 0 and len(events) < limit:
                read_size = min(chunk_size, pos)
                pos -= read_size
                handle.seek(pos)
                buf = handle.read(read_size) + buf
                parts = buf.split(b"\n")
                # parts[0] may be a mid-line fragment unless we reached BOF;
                # carry it for the next (earlier) chunk. The last element is
                # the file's unterminated tail line — a valid candidate.
                buf = parts.pop(0) if pos > 0 else b""
                for raw in reversed(parts):
                    stripped = raw.strip()
                    if not stripped:
                        continue
                    try:
                        events.append(
                            AuditEvent.model_validate_json(
                                stripped.decode("utf-8")
                            )
                        )
                    except (UnicodeDecodeError, ValidationError):
                        malformed += 1
                    if len(events) >= limit:
                        break
        events.reverse()
        return events, malformed

    def read_audit_log(
        self,
        org_id: str,
        workspace_id: str,
        *,
        action: WorkspaceAction | None = None,
        limit: int | None = None,
    ) -> list[AuditEvent]:
        """Read AuditEvent entries from the workspace's audit.jsonl file.

        With ``limit`` and no ``action`` filter this reads only the file
        tail via backward seeks. Malformed lines are skipped and surfaced
        via ``safe_warn`` (and counted by ``scigraph status``) rather than
        failing the read — a torn append must not wedge the audit trail.
        """
        if limit is not None and limit < 1:
            raise ValueError("limit must be >= 1")
        self.get_workspace(org_id, workspace_id)
        ws_dir = self._resolve_workspace_dir(org_id, workspace_id)
        audit_path = ws_dir / "audit.jsonl"
        if not audit_path.exists():
            return []

        if action is None and limit is not None:
            events, malformed = self._read_audit_log_tail(audit_path, limit)
        else:
            with audit_path.open("rb") as handle:
                events, malformed = self._parse_jsonl(handle, AuditEvent)
        if malformed:
            safe_warn(
                f"audit log {audit_path}: skipped {malformed} malformed line(s)"
            )
        if action is not None:
            events = [event for event in events if event.action == action]
        if limit is not None:
            events = events[-limit:]
        return events

    def read_needs_review(
        self,
        org_id: str,
        workspace_id: str,
        *,
        limit: int | None = None,
        include_resolved: bool = False,
    ) -> list[ReviewStagingItem]:
        """Read staged ReviewStagingItems from ``needs_review.jsonl``.

        The file is append-only and written by ``ingest_papers`` when a
        provider proposal fails deterministic span resolution (EXP-A).
        Items with a matching ``ReviewResolution`` in
        ``needs_review_resolutions.jsonl`` are excluded unless
        ``include_resolved`` is set — the default view is the pending
        queue. A missing file reads as an empty queue; malformed lines are
        skipped and surfaced via ``safe_warn`` like the audit reader.
        """
        if limit is not None and limit < 1:
            raise ValueError("limit must be >= 1")
        self.get_workspace(org_id, workspace_id)
        ws_dir = self._resolve_workspace_dir(org_id, workspace_id)
        review_path = ws_dir / "needs_review.jsonl"
        if not review_path.exists():
            return []

        with review_path.open("rb") as handle:
            items, malformed = self._parse_jsonl(handle, ReviewStagingItem)
        if malformed:
            safe_warn(
                f"needs-review queue {review_path}: skipped "
                f"{malformed} malformed line(s)"
            )
        if not include_resolved:
            resolved = self._review_resolutions(ws_dir)
            if resolved:
                items = [
                    item
                    for item in items
                    if (item.paper_id, item.claim_id) not in resolved
                ]
        if limit is not None:
            items = items[-limit:]
        return items

    @staticmethod
    def _review_resolutions(ws_dir: Path) -> dict[tuple[str, str], ReviewResolution]:
        """Latest resolution per (paper_id, claim_id) from the resolution log."""
        resolutions_path = ws_dir / "needs_review_resolutions.jsonl"
        if not resolutions_path.exists():
            return {}
        with resolutions_path.open("rb") as handle:
            records, _ = WorkspaceManager._parse_jsonl(handle, ReviewResolution)
        resolved: dict[tuple[str, str], ReviewResolution] = {}
        for record in records:
            resolved[(record.paper_id, record.claim_id)] = record
        return resolved

    def resolve_needs_review(
        self,
        org_id: str,
        workspace_id: str,
        *,
        paper_id: str,
        claim_id: str,
        status: ReviewResolutionStatus,
        note: str = "",
        actor: str | None = None,
    ) -> tuple[ReviewResolution, bool]:
        """Record an operator triage decision for a staged review item.

        Appends to ``needs_review_resolutions.jsonl`` (the staging file
        itself stays append-only). Returns ``(resolution, created)`` —
        ``created=False`` when the item already carries the same status.
        Raises ``KeyError`` when no staged item matches the key.
        """
        ws_dir = self._resolve_workspace_dir(org_id, workspace_id)
        if not (ws_dir / "workspace.json").exists():
            raise FileNotFoundError(
                f"Workspace not found: {org_id}/{workspace_id}"
            )
        review_path = ws_dir / "needs_review.jsonl"
        staged_keys: set[tuple[str, str]] = set()
        if review_path.exists():
            with review_path.open("rb") as handle:
                staged, _ = self._parse_jsonl(handle, ReviewStagingItem)
            staged_keys = {(item.paper_id, item.claim_id) for item in staged}
        key = (paper_id, claim_id)
        if key not in staged_keys:
            raise KeyError(
                f"No staged review item for paper {paper_id!r} "
                f"claim {claim_id!r}"
            )
        resolved = self._review_resolutions(ws_dir)
        existing = resolved.get(key)
        if existing is not None and existing.status == status:
            return existing, False

        resolution = ReviewResolution(
            resolution_id=f"res-{uuid.uuid4().hex[:12]}",
            timestamp_utc=datetime.now(UTC).isoformat(),
            org_id=org_id,
            workspace_id=workspace_id,
            paper_id=paper_id,
            claim_id=claim_id,
            status=status,
            note=note,
            actor=actor,
        )
        resolutions_path = ws_dir / "needs_review_resolutions.jsonl"
        append_jsonl(resolutions_path, resolution.model_dump_json())
        self._trim_jsonl_tail(resolutions_path)
        self._committed_event(
            org_id=org_id,
            workspace_id=workspace_id,
            action="needs_review_resolve",
            paper_count=0,
            claim_count=0,
            status="ok",
            detail=f"{paper_id}/{claim_id} -> {status.value}",
            actor=actor,
        )
        return resolution, True

    # ------------------------------------------------------------------
    # Experiment run log (reproducibility tracking)
    # ------------------------------------------------------------------

    def read_experiment_runs(
        self,
        org_id: str,
        workspace_id: str,
        *,
        experiment_id: str | None = None,
    ) -> list[ExperimentRun]:
        """Read recorded experiment executions from ``experiment_runs.jsonl``.

        Missing file reads as empty; malformed lines are skipped and
        surfaced via ``safe_warn`` like the other JSONL readers.
        """
        self.get_workspace(org_id, workspace_id)
        ws_dir = self._resolve_workspace_dir(org_id, workspace_id)
        runs_path = ws_dir / "experiment_runs.jsonl"
        if not runs_path.exists():
            return []
        with runs_path.open("rb") as handle:
            runs, malformed = self._parse_jsonl(handle, ExperimentRun)
        if malformed:
            safe_warn(
                f"experiment-run log {runs_path}: skipped "
                f"{malformed} malformed line(s)"
            )
        if experiment_id is not None:
            runs = [run for run in runs if run.experiment_id == experiment_id]
        return runs

    @staticmethod
    def experiment_replication_summary(
        runs: list[ExperimentRun],
    ) -> dict[str, ExperimentReplication]:
        """Roll recorded runs up into per-experiment replication state.

        Status derivation (fail-closed): any supported+refuted mix is
        ``contested``; a lone outcome class maps to ``replicated`` /
        ``refuted``; only inconclusive runs map to ``inconclusive``;
        experiments with no runs are simply absent (callers render
        ``untested``).
        """
        by_exp: dict[str, list[ExperimentRun]] = {}
        for run in runs:
            by_exp.setdefault(run.experiment_id, []).append(run)
        summaries: dict[str, ExperimentReplication] = {}
        for exp_id, exp_runs in by_exp.items():
            supported = sum(1 for r in exp_runs if r.outcome == ExperimentRunOutcome.SUPPORTED)
            refuted = sum(1 for r in exp_runs if r.outcome == ExperimentRunOutcome.REFUTED)
            inconclusive = sum(
                1 for r in exp_runs if r.outcome == ExperimentRunOutcome.INCONCLUSIVE
            )
            if supported and refuted:
                status = ExperimentReplicationStatus.CONTESTED
            elif refuted:
                status = ExperimentReplicationStatus.REFUTED
            elif supported:
                status = ExperimentReplicationStatus.REPLICATED
            else:
                status = ExperimentReplicationStatus.INCONCLUSIVE
            summaries[exp_id] = ExperimentReplication(
                experiment_id=exp_id,
                runs=len(exp_runs),
                supported=supported,
                refuted=refuted,
                inconclusive=inconclusive,
                status=status,
            )
        return summaries

    def record_experiment_run(
        self,
        org_id: str,
        workspace_id: str,
        *,
        experiment_id: str,
        contradiction_id: str,
        outcome: ExperimentRunOutcome,
        note: str = "",
        evidence_ref: str = "",
        actor: str | None = None,
    ) -> ExperimentRun:
        """Append an experiment execution record to ``experiment_runs.jsonl``.

        The server validates ``experiment_id`` against the currently
        proposed experiment set before calling this — workspace storage
        itself does not know the graph. Raises ``FileNotFoundError`` when
        the workspace does not exist.
        """
        ws_dir = self._resolve_workspace_dir(org_id, workspace_id)
        if not (ws_dir / "workspace.json").exists():
            raise FileNotFoundError(
                f"Workspace not found: {org_id}/{workspace_id}"
            )
        run = ExperimentRun(
            run_id=f"run-{uuid.uuid4().hex[:12]}",
            timestamp_utc=datetime.now(UTC).isoformat(),
            org_id=org_id,
            workspace_id=workspace_id,
            experiment_id=experiment_id,
            contradiction_id=contradiction_id,
            outcome=outcome,
            note=note,
            evidence_ref=evidence_ref,
            actor=actor,
        )
        runs_path = ws_dir / "experiment_runs.jsonl"
        append_jsonl(runs_path, run.model_dump_json())
        self._trim_jsonl_tail(runs_path)
        self._committed_event(
            org_id=org_id,
            workspace_id=workspace_id,
            action="experiment_run",
            paper_count=0,
            claim_count=0,
            status="ok",
            detail=f"{experiment_id} -> {outcome.value}",
            actor=actor,
        )
        return run

    def export_workspace_bundle(
        self,
        org_id: str,
        workspace_id: str,
        output_dir: Path,
        *,
        hmac_key: bytes | None = None,
    ) -> ProvenanceManifest:
        """Export an atomic compliance bundle (graph, provenance, workspace config, audit log).

        ``audit_chain_head_sha256`` covers the audit log as of bundle
        creation: the ``export`` event is recorded after the manifest is
        built, so it is intentionally excluded. Verify bundles against the
        bundled ``audit.jsonl`` snapshot — replaying the live workspace log
        reports ``audit_chain_head_mismatch`` once that event lands.
        """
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
        # TODO-10c: degenerate roots ("/", drive roots) make the prefix
        # check match everything or nothing; unreachable on the supported
        # POSIX-only platform where root_dir is a real directory.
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

            self._committed_event(
                org_id=org_id,
                workspace_id=workspace_id,
                action="export",
                paper_count=len(graph.papers),
                claim_count=len(graph.claims),
                status="ok",
                detail=f"Exported compliance bundle to {output_dir}",
            )

        return manifest
