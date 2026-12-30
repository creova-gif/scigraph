"""Extracted Wave 4-7 CLI subcommand handlers and shared I/O helpers."""

import argparse
import getpass
import http.client
import json
import os
import sqlite3
import sys
import tempfile
import time
import webbrowser
from collections.abc import Sequence
from pathlib import Path
from typing import cast

from evals.benchmark import BENCHMARK_30_PAPERS, evaluate_benchmark, run_benchmark_audit
from graph.canonicalizer import EntityCanonicalizer
from graph.claim_graph import ClaimGraph
from graph.scoring import compute_topic_consensus, score_claim_evidence
from graph.store import GraphSQLiteStore, load_graph_json, save_graph_json
from ingest.connectors import (
    enrich_reference_dois,
    fetch_arxiv_papers,
    fetch_europepmc_papers,
    fetch_openalex_papers,
)
from ingest.corpus_loader import load_papers_from_path
from ingest.extractor import (
    extract_claims_from_paper,
    extract_paper_from_layout,
    extract_paper_from_pdf_bytes,
    render_blocks_to_pdf_bytes,
)
from ingest.providers import ClaimExtractor, ExtractionBudget
from ingest.quality import deterministic_quality_signals, merge_study_quality
from ingest.verifier import verify_paper_claims
from scigraph.accounts import _KEEP_WORKSPACE, AccountStore, _KeepWorkspace
from scigraph.adjudication import AdjudicationVerdict
from scigraph.alerts import build_alert_payload, dispatch_webhook_alert
from scigraph.config import load_scigraph_config
from scigraph.demo import demo_papers
from scigraph.diagrams import export_graphml, export_graphviz_dot, export_mermaid_flowchart
from scigraph.diff import diff_claim_graphs, export_bibtex, export_ris
from scigraph.dirwatch import DirWatcher
from scigraph.doctor import run_doctor
from scigraph.explorer import render_claim_graph_html
from scigraph.exporters import export_json_bundle, export_sarif_v210, render_markdown_report
from scigraph.io_utils import atomic_write_text
from scigraph.llm_config import build_claim_extractor
from scigraph.mcp_server import (
    McpExtraMissingError,
    McpToolError,
    require_mcp_sdk,
    resolve_stdio_bearer_token,
    run_mcp_http,
    run_mcp_stdio,
)
from scigraph.models import (
    BenchmarkMetrics,
    ContradictionPair,
    EffectDirection,
    FalsifiableExperiment,
    Paper,
    PaperVerificationReport,
)
from scigraph.orcid import OrcidClient, OrcidConfig
from scigraph.pipeline import OutputFormat, PipelineConfig, run_pipeline
from scigraph.provenance import (
    ProvenanceManifest,
    build_provenance_manifest,
    verify_provenance_manifest,
)
from scigraph.security import AuthGate, SlidingWindowRateLimiter, TokenPolicy
from scigraph.server import (
    SciGraphApp,
    _is_loopback_host,
    create_http_server,
    load_token_policies,
    run_server,
)
from scigraph.status import collect_status, collect_store_status
from scigraph.workspace import AuditEvent, WorkspaceAction, WorkspaceManager
from solver.prioritizer import prioritize_experiments
from solver.protocols import generate_experiment_protocols, render_protocols_markdown
from solver.symbolic import detect_contradictions, propose_falsifiable_experiments

_SQLITE_SUFFIXES = frozenset({".db", ".sqlite", ".sqlite3"})


def _resolve_cli_attr[T](name: str, default: T) -> T:
    """Resolve an attribute from ``scigraph.cli`` when loaded so monkeypatches apply."""
    cli_mod = sys.modules.get("scigraph.cli")
    if cli_mod is not None and hasattr(cli_mod, name):
        return cast(T, getattr(cli_mod, name))
    return default


def _atomic_write_text(output_path: Path, content: str) -> None:
    """Atomically write UTF-8 text to ``output_path`` via shared helper."""
    atomic_write_text(output_path, content)


def _save_graph_to_store(graph: ClaimGraph, store_path: Path) -> None:
    suffix = store_path.suffix.lower()
    if suffix == ".json":
        save_graph_json(graph, store_path)
        return
    if suffix in _SQLITE_SUFFIXES:
        GraphSQLiteStore(store_path).save_graph(graph)
        return
    raise ValueError(
        f"Unsupported store extension {store_path.suffix!r} for {store_path}; "
        "expected .json, .db, .sqlite, or .sqlite3"
    )


def _load_graph_from_store(store_path: Path) -> ClaimGraph:
    if not store_path.exists():
        raise ValueError(f"Store path does not exist: {store_path}")
    if not store_path.is_file():
        raise ValueError(f"Store path is not a file: {store_path}")
    suffix = store_path.suffix.lower()
    if suffix == ".json":
        return load_graph_json(store_path)
    if suffix in _SQLITE_SUFFIXES:
        return GraphSQLiteStore(store_path).load_graph()
    raise ValueError(
        f"Unsupported store extension {store_path.suffix!r} for {store_path}; "
        "expected .json, .db, .sqlite, or .sqlite3"
    )


def _resolve_secret_spec(spec: str, *, kind: str) -> str:
    """Resolve ``env:VAR`` / ``file:PATH`` indirection for CLI secret args.

    Keeps credential-bearing values (webhook URLs with embedded tokens, HMAC
    keys) out of argv, shell history, and ``ps`` output. Plain values pass
    through unchanged for args that are not inherently secret.
    """
    if spec.startswith("env:"):
        var = spec[4:]
        value = os.environ.get(var, "")
        if not value:
            raise ValueError(f"{kind}: environment variable {var!r} is unset or empty")
        return value
    if spec.startswith("file:"):
        file_path = Path(spec[5:])
        try:
            value = file_path.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise ValueError(f"{kind}: cannot read {file_path}: {exc}") from exc
        if not value:
            raise ValueError(f"{kind}: file {file_path} is empty")
        return value
    return spec


def _resolve_hmac_key(spec: str | None) -> bytes | None:
    """Resolve a ``--hmac-key`` spec to key bytes; literals are rejected."""
    if spec is None:
        return None
    if not spec.startswith(("env:", "file:")):
        raise ValueError(
            "--hmac-key requires env:VAR or file:PATH so the key stays out of argv"
        )
    return _resolve_secret_spec(spec, kind="--hmac-key").encode("utf-8")


def _load_audit_events(audit_log: str | None) -> list[AuditEvent]:
    if audit_log is None:
        return []
    audit_path = Path(audit_log)
    events: list[AuditEvent] = []
    for line in audit_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped:
            events.append(AuditEvent.model_validate_json(stripped))
    return events


def _write_or_stdout(rendered: str, output: str | None) -> int:
    if output is not None:
        try:
            _atomic_write_text(Path(output), rendered)
        except OSError as exc:
            sys.stderr.write(f"Failed to write output file '{output}': {exc}\n")
            return 2
    else:
        sys.stdout.write(rendered)
    return 0


def _format_reject_reasons(histogram: dict[str, int]) -> str:
    if not histogram:
        return ""
    joined = ", ".join(f"{reason}×{count}" for reason, count in histogram.items())
    return f", reject reasons: {joined}"


def _cmd_benchmark(as_json: bool) -> int:
    try:
        metrics = evaluate_benchmark()
    except (ValueError, RuntimeError) as exc:
        sys.stderr.write(f"Benchmark evaluation failed: {exc}\n")
        return 2
    if as_json:
        payload = json.dumps(metrics.model_dump(mode="json"), sort_keys=True, indent=2)
        sys.stdout.write(payload + "\n")
    else:
        sys.stdout.write(
            f"SciGraph Benchmark: papers={metrics.total_papers} "
            f"F1={metrics.f1_score:.4f} precision={metrics.precision:.4f} "
            f"recall={metrics.recall:.4f} fabricated_dois={metrics.fabricated_dois_accepted} "
            f"fabricated_p={metrics.fabricated_p_values_accepted} "
            f"decoys_rejected={metrics.adversarial_decoys_rejected} "
            f"contradictions={metrics.contradictions_detected} "
            f"elapsed_ms={metrics.elapsed_ms:.3f}\n"
        )
    passed = (
        metrics.f1_score >= 0.85
        and metrics.fabricated_dois_accepted == 0
        and metrics.fabricated_p_values_accepted == 0
    )
    return 0 if passed else 1


def _ingest_papers_into_graph(
    papers: Sequence[Paper],
) -> tuple[ClaimGraph, list[PaperVerificationReport]]:
    graph = ClaimGraph()
    reports: list[PaperVerificationReport] = []
    for paper in papers:
        # EXP-E: the single-store CLI path is regex-only (no provider), so
        # deterministic design-phrase detection + any corpus-supplied
        # signals are the only quality sources; consensus merge applies.
        stored_paper = paper.model_copy(
            update={
                "quality_signals": merge_study_quality(
                    deterministic_quality_signals(paper.full_text),
                    paper.quality_signals,
                )
            }
        )
        claims = extract_claims_from_paper(paper)
        report = verify_paper_claims(paper, claims)
        reports.append(report)
        if report.admitted:
            graph.add_paper(stored_paper)
            for verified_claim in report.verified_claims:
                graph.add_verified_claim(stored_paper, verified_claim)
    graph.build_edges()
    return graph, reports


def _render_report(
    fmt: str,
    graph: ClaimGraph,
    contradictions: Sequence[ContradictionPair],
    experiments: Sequence[FalsifiableExperiment],
    reports: Sequence[PaperVerificationReport],
    metrics: BenchmarkMetrics | None,
) -> str:
    if fmt == "markdown":
        return render_markdown_report(graph, contradictions, experiments, metrics)
    if fmt == "html":
        return render_claim_graph_html(graph, contradictions, experiments, metrics)
    if fmt == "sarif":
        return export_sarif_v210(contradictions, reports)
    return export_json_bundle(graph, contradictions, experiments, metrics)


def _cmd_verify(paper_id: str | None, input_path: str | None = None) -> int:
    if input_path is not None:
        try:
            papers = load_papers_from_path(Path(input_path))
        except (ValueError, OSError) as exc:
            sys.stderr.write(f"Failed to load corpus '{input_path}': {exc}\n")
            return 2
        all_ok = True
        for paper in papers:
            try:
                claims = extract_claims_from_paper(paper)
                report = verify_paper_claims(paper, claims)
            except (ValueError, OSError) as exc:
                sys.stderr.write(f"Failed to verify paper '{paper.paper_id}': {exc}\n")
                return 2
            if not report.provenance_verified or report.rejected_claim_ids:
                all_ok = False
            sys.stdout.write(
                f"{report.paper_id}: provenance_verified={report.provenance_verified} "
                f"verified={len(report.verified_claims)} "
                f"rejected={len(report.rejected_claim_ids)}\n"
            )
        return 0 if all_ok else 1

    specs_by_id = {spec.paper_id: spec for spec in BENCHMARK_30_PAPERS}
    if paper_id is not None and paper_id not in specs_by_id:
        sys.stderr.write(f"Unknown paper_id: {paper_id}\n")
        return 2

    target_specs = [specs_by_id[paper_id]] if paper_id is not None else list(BENCHMARK_30_PAPERS)
    all_ok = True
    for idx, spec in enumerate(target_specs):
        try:
            if paper_id is None and idx < 5:
                pdf_bytes = render_blocks_to_pdf_bytes(spec.blocks)
                paper = extract_paper_from_pdf_bytes(spec.paper_id, pdf_bytes)
            else:
                paper = extract_paper_from_layout(spec.paper_id, spec.blocks)
            claims = extract_claims_from_paper(paper)
            report = verify_paper_claims(paper, claims)
        except (ValueError, OSError) as exc:
            sys.stderr.write(f"Failed to verify paper '{spec.paper_id}': {exc}\n")
            return 2
        if not report.provenance_verified or report.rejected_claim_ids:
            all_ok = False
        sys.stdout.write(
            f"{report.paper_id}: provenance_verified={report.provenance_verified} "
            f"verified={len(report.verified_claims)} rejected={len(report.rejected_claim_ids)}\n"
        )
    return 0 if all_ok else 1


def open_report_in_browser(path: str) -> bool:
    """Best-effort ``file://`` open in the system browser.

    Returns ``False`` when no browser is available (headless CI, missing
    ``BROWSER``/desktop) or the open call fails — callers degrade to printing
    the report path instead of erroring.
    """
    try:
        return bool(webbrowser.open(Path(path).resolve().as_uri()))
    except webbrowser.Error:
        return False


def _cmd_report(
    fmt: str,
    output: str | None,
    fail_on_contradictions: bool,
    input_path: str | None = None,
    open_browser: bool = False,
) -> int:
    if open_browser and fmt != "html":
        sys.stderr.write("--open requires --format html.\n")
        return 2
    if input_path is not None:
        try:
            papers = load_papers_from_path(Path(input_path))
            graph, reports = _ingest_papers_into_graph(papers)
        except (ValueError, OSError) as exc:
            sys.stderr.write(f"Failed to load corpus '{input_path}': {exc}\n")
            return 2
        contradictions = detect_contradictions(graph)
        experiments = propose_falsifiable_experiments(contradictions)
        rendered = _render_report(
            fmt=fmt,
            graph=graph,
            contradictions=contradictions,
            experiments=experiments,
            reports=reports,
            metrics=None,
        )
    else:
        try:
            bundle = run_benchmark_audit()
        except (ValueError, RuntimeError) as exc:
            sys.stderr.write(f"Benchmark audit failed: {exc}\n")
            return 2
        reports = list(bundle.reports)
        contradictions = bundle.contradictions
        rendered = _render_report(
            fmt=fmt,
            graph=bundle.graph,
            contradictions=bundle.contradictions,
            experiments=bundle.experiments,
            reports=bundle.reports,
            metrics=bundle.metrics,
        )

    open_target: Path | None = None
    if open_browser:
        # --open always materializes a file: --output when given, else a
        # tempfile that survives process exit so the browser can read it.
        if output is not None:
            open_target = Path(output)
        else:
            fd, tmp_name = tempfile.mkstemp(
                prefix="scigraph-report-", suffix=".html"
            )
            with open(fd, "w", encoding="utf-8") as handle:
                handle.write(rendered)
            open_target = Path(tmp_name)
            sys.stdout.write(f"Report written to {open_target}\n")
    elif output is not None:
        try:
            _atomic_write_text(Path(output), rendered)
        except OSError as exc:
            sys.stderr.write(f"Failed to write output file '{output}': {exc}\n")
            return 2
    else:
        sys.stdout.write(rendered)

    if open_browser and open_target is not None:
        # When --output was given the elif branch was skipped, so write it now.
        if output is not None:
            try:
                _atomic_write_text(open_target, rendered)
            except OSError as exc:
                sys.stderr.write(
                    f"Failed to write output file '{output}': {exc}\n"
                )
                return 2
        opened = _resolve_cli_attr("open_report_in_browser", open_report_in_browser)(
            str(open_target)
        )
        if opened:
            sys.stdout.write(f"Opened report in browser: {open_target}\n")
        else:
            sys.stderr.write(
                f"Could not open a browser; report available at {open_target}\n"
            )

    has_verify_failure = any(
        (not r.provenance_verified) or bool(r.rejected_claim_ids) for r in reports
    )
    if has_verify_failure or (fail_on_contradictions and len(contradictions) > 0):
        return 1
    return 0


def _cmd_ingest(
    input_path: str,
    store: str,
    as_json: bool,
    trust_connector_provenance: bool = False,
) -> int:
    store_path = Path(store)
    try:
        papers = load_papers_from_path(
            Path(input_path),
            trust_connector_provenance=trust_connector_provenance,
        )
        graph, _ = _ingest_papers_into_graph(papers)
        _save_graph_to_store(graph, store_path)
    except (ValueError, OSError, sqlite3.Error) as exc:
        sys.stderr.write(f"Failed to ingest '{input_path}' to '{store}': {exc}\n")
        return 2

    if as_json:
        summary = {
            "papers": len(graph.papers),
            "verified_claims": len(graph.claims),
            "edges": len(graph.edges),
            "store": str(store_path),
        }
        sys.stdout.write(json.dumps(summary, sort_keys=True, indent=2) + "\n")
    else:
        sys.stdout.write(
            f"Ingested papers={len(graph.papers)} "
            f"verified_claims={len(graph.claims)} "
            f"edges={len(graph.edges)} store={store_path}\n"
        )
    return 0


def _cmd_query(
    store: str,
    intervention: str | None,
    condition: str | None,
    outcome: str | None,
    direction: str | None,
    paper_id: str | None,
    as_json: bool,
) -> int:
    try:
        parsed_direction = EffectDirection(direction) if direction is not None else None
        store_path = Path(store)
        if not store_path.exists():
            raise ValueError(f"Store path does not exist: {store_path}")
        if not store_path.is_file():
            raise ValueError(f"Store path is not a file: {store_path}")
        suffix = store_path.suffix.lower()
        if suffix == ".json":
            matched = load_graph_json(store_path).query_claims(
                intervention=intervention,
                condition=condition,
                outcome=outcome,
                effect_direction=parsed_direction,
                paper_id=paper_id,
            )
        elif suffix in _SQLITE_SUFFIXES:
            matched = GraphSQLiteStore(store_path).query_claims(
                intervention=intervention,
                condition=condition,
                outcome=outcome,
                effect_direction=parsed_direction,
                paper_id=paper_id,
            )
        else:
            raise ValueError(
                f"Unsupported store extension {store_path.suffix!r} for {store_path}; "
                "expected .json, .db, .sqlite, or .sqlite3"
            )
    except (ValueError, OSError, sqlite3.Error) as exc:
        sys.stderr.write(f"Failed to query store '{store}': {exc}\n")
        return 2
    if as_json:
        payload = [claim.model_dump(mode="json") for claim in matched]
        sys.stdout.write(json.dumps(payload, sort_keys=True, indent=2) + "\n")
    elif not matched:
        sys.stdout.write("No matching claims found.\n")
    else:
        for claim in matched:
            ct = claim.claim_tuple
            sys.stdout.write(
                f"{claim.claim_id} [{claim.paper_id}]: "
                f"{ct.intervention} ({ct.condition}) -> {ct.outcome} "
                f"[{ct.direction.value}] (n={claim.statistics.sample_size}, "
                f"{claim.statistics.p_value_raw})\n"
            )
    return 0


def _cmd_serve(
    host: str | None,
    port: int | None,
    store: str | None,
    tokens: str | None = None,
    accounts: str | None = None,
    rate_limit: int | None = None,
    rate_window: float | None = None,
    workspace_root: str | None = None,
    org: str | None = None,
    workspace: str | None = None,
) -> int:
    try:
        cfg = load_scigraph_config()
        resolved_host = cfg.server_host if host is None else host
        resolved_port = cfg.server_port if port is None else port
        if not 1 <= resolved_port <= 65535:
            sys.stderr.write(
                f"Failed to start server: port {resolved_port} out of range (1-65535).\n"
            )
            return 2
        if tokens is None and accounts is None and not _is_loopback_host(resolved_host):
            sys.stderr.write(
                "Failed to start server: refusing to bind non-loopback host "
                f"'{resolved_host}' without --tokens or --accounts (all "
                "routes would be unauthenticated; see SECURITY.md).\n"
            )
            return 2
        if store is not None and workspace_root is not None:
            sys.stderr.write(
                "Failed to start server: --store and --workspace-root cannot be used together.\n"
            )
            return 2

        resolved_workspace_root = (
            None
            if store is not None
            else (workspace_root if workspace_root is not None else cfg.workspace_root)
        )
        if workspace is not None and resolved_workspace_root is None:
            sys.stderr.write(
                "Failed to start server: --workspace requires --workspace-root "
                "(or workspace_root in config). --org may be used alone to "
                "scope auth org matching on a standalone store.\n"
            )
            return 2
        resolved_store = (
            store
            if store is not None
            else (None if resolved_workspace_root is not None else cfg.default_store)
        )
        resolved_rate_limit = rate_limit if rate_limit is not None else cfg.rate_limit
        resolved_rate_window = cfg.rate_window_seconds if rate_window is None else rate_window
        resolved_org = org if org is not None else cfg.default_org

        if (
            resolved_workspace_root is not None
            and resolved_org is None
            and workspace is None
            and tokens is None
            and accounts is None
        ):
            sys.stderr.write(
                "Failed to start server: routed multi-org mode "
                "(--workspace-root without --org/--workspace) requires "
                "--tokens or --accounts; there is no scope to resolve "
                "for unauthenticated requests (ADR-018).\n"
            )
            return 2

        account_store: AccountStore | None = None
        if accounts is not None:
            account_store = AccountStore(Path(accounts))
            if not account_store.list_accounts():
                sys.stderr.write(
                    f"warning: accounts file '{accounts}' has no accounts — "
                    "add users with 'scigraph account add' before serving.\n"
                )

        orcid_client: OrcidClient | None = None
        if cfg.orcid_client_id is not None:
            if account_store is None:
                sys.stderr.write(
                    "warning: orcid_client_id configured but --accounts not "
                    "given — ORCID sign-in disabled.\n"
                )
            else:
                orcid_client = OrcidClient(
                    OrcidConfig(
                        client_id=cfg.orcid_client_id,
                        client_secret=cfg.orcid_client_secret,
                        redirect_uri=(
                            cfg.orcid_redirect_uri
                            or (
                                f"http://{resolved_host}:{resolved_port}"
                                "/api/v1/auth/orcid/callback"
                            )
                        ),
                        member_base_url=cfg.orcid_member_base_url,
                        public_api_url=cfg.orcid_public_api_url,
                    )
                )
        if cfg.password_reset_webhook_url is not None and account_store is None:
            sys.stderr.write(
                "warning: password_reset_webhook_url configured but "
                "--accounts not given — self-serve password reset disabled.\n"
            )

        if (
            tokens is None
            and accounts is None
            and resolved_rate_limit is None
            and resolved_workspace_root is None
        ):
            _resolve_cli_attr("run_server", run_server)(
                host=resolved_host,
                port=resolved_port,
                store_path=Path(resolved_store) if resolved_store else None,
            )
            return 0

        auth_gate: AuthGate | None = None
        session_resolver = (
            account_store.resolve_session_policy
            if account_store is not None
            else None
        )
        if tokens is not None or session_resolver is not None:
            policies = (
                load_token_policies(Path(tokens)) if tokens is not None else ()
            )
            if tokens is not None and not policies:
                sys.stderr.write(
                    f"Failed to start server: token policy file '{tokens}' "
                    "contains no policies.\n"
                )
                return 2
            auth_gate = AuthGate(policies, session_resolver=session_resolver)
        rate_limiter = (
            SlidingWindowRateLimiter(
                max_requests=resolved_rate_limit,
                window_seconds=resolved_rate_window,
            )
            if resolved_rate_limit is not None
            else None
        )
        workspace_manager = (
            WorkspaceManager(Path(resolved_workspace_root))
            if resolved_workspace_root is not None
            else None
        )
        graph = _load_graph_from_store(Path(resolved_store)) if resolved_store is not None else None
        app = SciGraphApp(
            graph=graph,
            auth_gate=auth_gate,
            rate_limiter=rate_limiter,
            workspace_manager=workspace_manager,
            org_id=resolved_org,
            workspace_id=workspace,
            account_store=account_store,
            orcid_client=orcid_client,
            password_reset_webhook_url=cfg.password_reset_webhook_url,
        )
        server = _resolve_cli_attr("create_http_server", create_http_server)(
            resolved_host, resolved_port, app
        )
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
    except (ValueError, OSError, sqlite3.Error) as exc:
        sys.stderr.write(f"Failed to start server: {exc}\n")
        return 2
    return 0


def _cmd_consensus(store: str, as_json: bool) -> int:
    try:
        graph = _load_graph_from_store(Path(store))
    except (ValueError, OSError, sqlite3.Error) as exc:
        sys.stderr.write(f"Failed to load store '{store}': {exc}\n")
        return 2

    topics = compute_topic_consensus(graph)
    scores = score_claim_evidence(graph)
    if as_json:
        payload = {
            "consensus": [topic.model_dump(mode="json") for topic in topics],
            "claim_scores": {
                claim_id: score.model_dump(mode="json")
                for claim_id, score in scores.items()
            },
        }
        sys.stdout.write(json.dumps(payload, sort_keys=True, indent=2) + "\n")
    elif not topics and not scores:
        sys.stdout.write("No verified claims in store.\n")
    else:
        for topic in topics:
            direction = (
                topic.consensus_direction.value
                if topic.consensus_direction is not None
                else "mixed"
            )
            sys.stdout.write(
                f"Topic: {topic.intervention} -> {topic.outcome} | "
                f"direction={direction} score={topic.consensus_score:.4f} "
                f"supporting={topic.supporting_claims} "
                f"contradicting={topic.contradicting_claims} "
                f"neutral={topic.neutral_claims} contested={topic.contested}\n"
            )
        sys.stdout.write(f"Scored claims: {len(scores)}\n")
    return 0


def _cmd_diff(baseline: str, current: str, as_json: bool) -> int:
    try:
        baseline_graph = _load_graph_from_store(Path(baseline))
        current_graph = _load_graph_from_store(Path(current))
    except (ValueError, OSError, sqlite3.Error) as exc:
        sys.stderr.write(f"Failed to diff stores '{baseline}' and '{current}': {exc}\n")
        return 2

    diff_result = diff_claim_graphs(baseline_graph, current_graph)
    if as_json:
        sys.stdout.write(
            json.dumps(diff_result.model_dump(mode="json"), sort_keys=True, indent=2) + "\n"
        )
    else:
        sys.stdout.write(
            f"Diff: added_papers={len(diff_result.added_papers)} "
            f"removed_papers={len(diff_result.removed_papers)} "
            f"added_claims={len(diff_result.added_claims)} "
            f"removed_claims={len(diff_result.removed_claims)} "
            f"new_contradictions={len(diff_result.new_contradictions)} "
            f"resolved_contradictions={len(diff_result.resolved_contradictions)}\n"
        )
    return 0


def _cmd_export_refs(store: str, fmt: str, output: str | None) -> int:
    try:
        graph = _load_graph_from_store(Path(store))
    except (ValueError, OSError, sqlite3.Error) as exc:
        sys.stderr.write(f"Failed to load store '{store}': {exc}\n")
        return 2

    papers = list(graph.papers)
    rendered = export_bibtex(papers) if fmt == "bibtex" else export_ris(papers)
    content = f"{rendered}\n" if rendered and not rendered.endswith("\n") else rendered

    if output is not None:
        try:
            _atomic_write_text(Path(output), content)
        except OSError as exc:
            sys.stderr.write(f"Failed to write output file '{output}': {exc}\n")
            return 2
    else:
        sys.stdout.write(content)
    return 0


def _resolve_claim_extractor(
    extractor_name: str,
) -> tuple[ClaimExtractor | None, ExtractionBudget]:
    """Map a ``--extractor`` CLI choice to a provider instance + budget.

    ``"regex"`` returns ``(None, default budget)`` — ``ingest_papers`` then
    uses the deterministic extractor and ignores the budget. ``"llm"``
    builds the provider configured by the ``llm_*`` keys in
    ``scigraph.toml``; the budget's wall-clock cap is sized at twice
    ``llm_timeout_seconds`` because ``JsonChatExtractor`` may spend one
    provider timeout on the initial call plus one on its repair retry.
    """
    if extractor_name == "regex":
        return None, ExtractionBudget()
    if extractor_name == "llm":
        config = load_scigraph_config()
        extractor = build_claim_extractor(config)
        if extractor is None:
            raise ValueError(
                "--extractor llm requires llm_model (and optionally "
                "llm_base_url / llm_api_key_env / llm_timeout_seconds) in "
                "scigraph.toml."
            )
        return extractor, ExtractionBudget(
            timeout_seconds=config.llm_timeout_seconds * 2
        )
    raise ValueError(f"Unknown extractor backend: {extractor_name!r}")


def _cmd_workspace(args: argparse.Namespace) -> int:
    manager = WorkspaceManager(Path(str(args.root)))
    org_id = str(args.org)
    workspace_id = str(args.workspace)
    as_json = bool(args.json)
    action = str(args.ws_action)

    try:
        if action == "init":
            config = manager.init_workspace(
                org_id=org_id,
                workspace_id=workspace_id,
                name=str(args.name),
            )
            if as_json:
                sys.stdout.write(
                    json.dumps(config.model_dump(mode="json"), sort_keys=True, indent=2) + "\n"
                )
            else:
                sys.stdout.write(
                    f"Initialized workspace {config.org_id}/{config.workspace_id} "
                    f"({config.name})\n"
                )
            return 0

        if action == "ingest":
            claim_extractor, extraction_budget = _resolve_claim_extractor(
                str(getattr(args, "extractor", "regex"))
            )
            papers = load_papers_from_path(
                Path(str(args.input)),
                trust_connector_provenance=bool(
                    getattr(args, "trust_connector_provenance", False)
                ),
            )
            ingest = manager.ingest_papers(
                org_id=org_id,
                workspace_id=workspace_id,
                papers=papers,
                claim_extractor=claim_extractor,
                extraction_budget=extraction_budget,
            )
            for failure in ingest.provider_failures:
                sys.stderr.write(
                    f"workspace ingest: provider extraction failed for "
                    f"'{failure.paper_id}': {failure.error}\n"
                )
            if ingest.provider_failures and not ingest.reports:
                sys.stderr.write(
                    "workspace ingest: every paper failed provider "
                    "extraction; nothing was committed.\n"
                )
                return 2
            if as_json:
                summary = {
                    "org_id": org_id,
                    "workspace_id": workspace_id,
                    "papers": ingest.papers_submitted,
                    "total_graph_papers": ingest.total_papers,
                    "verified_claims": ingest.verified_claim_count,
                    "rejected_claims": ingest.rejected_claim_count,
                    "total_graph_claims": ingest.total_claims,
                    "provider_failures": [
                        failure.model_dump(mode="json")
                        for failure in ingest.provider_failures
                    ],
                    "reject_reasons": ingest.reject_reason_histogram,
                }
                sys.stdout.write(json.dumps(summary, sort_keys=True, indent=2) + "\n")
            else:
                sys.stdout.write(
                    f"Workspace {org_id}/{workspace_id}: ingested papers={ingest.papers_submitted} "
                    f"verified_claims={ingest.verified_claim_count} "
                    f"rejected_claims={ingest.rejected_claim_count}"
                    f"{_format_reject_reasons(ingest.reject_reason_histogram)}\n"
                )
            return 0

        if action == "audit":
            action_filter = cast(WorkspaceAction | None, getattr(args, "action", None))
            limit_arg = getattr(args, "limit", None)
            limit = int(limit_arg) if limit_arg is not None else None
            events = manager.read_audit_log(
                org_id=org_id,
                workspace_id=workspace_id,
                action=action_filter,
                limit=limit,
            )
            if as_json:
                payload = [event.model_dump(mode="json") for event in events]
                sys.stdout.write(json.dumps(payload, sort_keys=True, indent=2) + "\n")
            elif not events:
                sys.stdout.write(f"No audit events for {org_id}/{workspace_id}.\n")
            else:
                for event in events:
                    sys.stdout.write(
                        f"{event.timestamp_utc} [{event.action}] status={event.status} "
                        f"papers={event.paper_count} claims={event.claim_count} {event.detail}\n"
                    )
            return 0

        if action == "export-bundle":
            output_dir = Path(str(args.output))
            manifest = manager.export_workspace_bundle(
                org_id=org_id,
                workspace_id=workspace_id,
                output_dir=output_dir,
                hmac_key=_resolve_hmac_key(getattr(args, "hmac_key", None)),
            )
            if as_json:
                sys.stdout.write(
                    json.dumps(manifest.model_dump(mode="json"), sort_keys=True, indent=2) + "\n"
                )
            else:
                sys.stdout.write(
                    f"Exported workspace {org_id}/{workspace_id} bundle to {output_dir} "
                    f"(papers={len(manifest.paper_hashes)} claims={len(manifest.claim_hashes)} "
                    f"graph_sha256={manifest.graph_sha256})\n"
                )
            return 0

        if action == "adjudicate":
            raw_splits = getattr(args, "splits", None) or []
            splits: list[tuple[str, AdjudicationVerdict]] = []
            for raw in raw_splits:
                condition, sep, verdict_raw = str(raw).rpartition(":")
                if not sep or not condition.strip():
                    sys.stderr.write(
                        f"Invalid --split value {raw!r}; expected CONDITION:VERDICT\n"
                    )
                    return 2
                try:
                    child_verdict = AdjudicationVerdict(verdict_raw.strip())
                except ValueError:
                    sys.stderr.write(
                        f"Invalid --split verdict {verdict_raw!r}; "
                        "expected uphold or dismiss\n"
                    )
                    return 2
                if child_verdict == AdjudicationVerdict.SPLIT:
                    sys.stderr.write(
                        f"Invalid --split verdict {verdict_raw!r}; "
                        "expected uphold or dismiss\n"
                    )
                    return 2
                splits.append((condition.strip(), child_verdict))
            verdict = AdjudicationVerdict(str(args.verdict))
            records, created = manager.adjudicate_contradiction(
                org_id=org_id,
                workspace_id=workspace_id,
                signature=str(args.signature),
                verdict=verdict,
                actor=str(args.actor),
                splits=tuple(splits),
                note=str(args.note),
            )
            if as_json:
                adj_payload = {
                    "org_id": org_id,
                    "workspace_id": workspace_id,
                    "created": created,
                    "adjudications": [
                        record.model_dump(mode="json") for record in records
                    ],
                }
                sys.stdout.write(
                    json.dumps(adj_payload, sort_keys=True, indent=2) + "\n"
                )
            else:
                state = "recorded" if created else "unchanged (idempotent)"
                sys.stdout.write(
                    f"Adjudication {state} for {org_id}/{workspace_id}: "
                    f"verdict={verdict.value} signature={args.signature}\n"
                )
                for record in records:
                    scope = (
                        f" condition={record.condition}" if record.condition else ""
                    )
                    sys.stdout.write(
                        f"  {record.record_id}: {record.verdict.value}{scope} "
                        f"actor={record.actor}\n"
                    )
            return 0

        if action == "adjudications":
            read_model = manager.adjudication_read_model(org_id, workspace_id)
            if as_json:
                payload = [
                    view.model_dump(mode="json") for view in read_model.views
                ]
                sys.stdout.write(json.dumps(payload, sort_keys=True, indent=2) + "\n")
            elif not read_model.views:
                sys.stdout.write(f"No adjudication records for {org_id}/{workspace_id}.\n")
            else:
                for view in read_model.views:
                    record = view.record
                    flags = []
                    if view.current:
                        flags.append("current")
                    if view.superseded:
                        flags.append("superseded")
                    if view.orphaned:
                        flags.append("orphaned")
                    sys.stdout.write(
                        f"{record.created_at_utc} [{record.verdict.value}] "
                        f"signature={record.signature} actor={record.actor} "
                        f"({'/'.join(flags)})\n"
                    )
            return 0

        if action == "watch":
            watch_action = str(getattr(args, "watch_action", ""))
            if watch_action == "add":
                watch = manager.register_watch(
                    org_id=org_id,
                    workspace_id=workspace_id,
                    intervention=str(args.intervention),
                    outcome=str(args.outcome),
                    webhook_url=_resolve_secret_spec(
                        str(args.webhook_url), kind="--webhook-url"
                    ),
                    watch_id=(
                        str(args.watch_id) if getattr(args, "watch_id", None) else None
                    ),
                    min_consecutive_flips=int(args.min_consecutive),
                    min_score_delta=float(args.min_score_delta),
                    daily_digest_cap=int(args.daily_cap),
                    actor=str(args.actor),
                )
                if as_json:
                    sys.stdout.write(
                        json.dumps(watch.model_dump(mode="json"), sort_keys=True, indent=2)
                        + "\n"
                    )
                else:
                    sys.stdout.write(
                        f"Registered watch '{watch.watch_id}' on "
                        f"{watch.intervention_key} → {watch.outcome_key} "
                        f"({org_id}/{workspace_id})\n"
                    )
                return 0

            if watch_action == "remove":
                removed = manager.unregister_watch(
                    org_id=org_id,
                    workspace_id=workspace_id,
                    watch_id=str(args.watch_id),
                    actor=str(args.actor),
                )
                if as_json:
                    sys.stdout.write(
                        json.dumps(
                            removed.model_dump(mode="json"), sort_keys=True, indent=2
                        )
                        + "\n"
                    )
                else:
                    sys.stdout.write(
                        f"Removed watch '{removed.watch_id}' from "
                        f"{org_id}/{workspace_id}\n"
                    )
                return 0

            if watch_action == "list":
                watches = manager.list_watches(org_id, workspace_id)
                if as_json:
                    payload = [watch.model_dump(mode="json") for watch in watches]
                    sys.stdout.write(
                        json.dumps(payload, sort_keys=True, indent=2) + "\n"
                    )
                elif not watches:
                    sys.stdout.write(
                        f"No consensus watches for {org_id}/{workspace_id}.\n"
                    )
                else:
                    for watch in watches:
                        sys.stdout.write(
                            f"{watch.watch_id} [{watch.intervention_key} → "
                            f"{watch.outcome_key}] streak={watch.consecutive_flips} "
                            f"cap={watch.daily_digest_cap} {watch.webhook_url}\n"
                        )
                return 0

            sys.stderr.write(f"Unknown watch action '{watch_action}'.\n")
            return 2

        if action == "egress-opt-in":
            enabled = not bool(getattr(args, "disable", False))
            manager.set_llm_egress_opt_in(
                org_id,
                workspace_id,
                enabled=enabled,
                actor=str(args.actor),
            )
            opted_in = manager.llm_egress_opted_in(org_id, workspace_id)
            if as_json:
                sys.stdout.write(
                    json.dumps(
                        {
                            "org_id": org_id,
                            "workspace_id": workspace_id,
                            "llm_egress_opt_in": opted_in,
                        },
                        sort_keys=True,
                        indent=2,
                    )
                    + "\n"
                )
            else:
                sys.stdout.write(
                    f"Workspace {org_id}/{workspace_id}: LLM data-egress opt-in "
                    f"{'enabled' if opted_in else 'disabled'}\n"
                )
            return 0

        if action == "remove-paper":
            paper_id = str(args.paper_id)
            removed_claims = manager.remove_paper(
                org_id=org_id,
                workspace_id=workspace_id,
                paper_id=paper_id,
            )
            if as_json:
                summary = {
                    "org_id": org_id,
                    "workspace_id": workspace_id,
                    "paper_id": paper_id,
                    "removed_claims": removed_claims,
                }
                sys.stdout.write(json.dumps(summary, sort_keys=True, indent=2) + "\n")
            else:
                sys.stdout.write(
                    f"Removed paper '{paper_id}' from {org_id}/{workspace_id} "
                    f"({removed_claims} claim(s))\n"
                )
            return 0
    except PermissionError as exc:
        sys.stderr.write(f"Workspace command '{action}' failed: {exc}\n")
        sys.stderr.write(
            "External LLM extraction is fail-closed (D12). To permit it for "
            "this workspace run:\n"
            f"  scigraph workspace egress-opt-in --root {args.root} "
            f"--org {args.org} --workspace {args.workspace}\n"
        )
        return 2
    except (
        KeyError,
        ValueError,
        FileNotFoundError,
        OSError,
        sqlite3.Error,
        ImportError,
    ) as exc:
        sys.stderr.write(f"Workspace command '{action}' failed: {exc}\n")
        return 2

    return 2


def _cmd_fetch(
    source: str,
    query: str,
    output: str,
    max_results: int,
    include_references: bool = False,
) -> int:
    try:
        if source == "arxiv":
            papers = _resolve_cli_attr("fetch_arxiv_papers", fetch_arxiv_papers)(
                query, max_results=max_results
            )
        elif source == "europepmc":
            papers = _resolve_cli_attr("fetch_europepmc_papers", fetch_europepmc_papers)(
                query, max_results=max_results
            )
            if include_references:
                papers = enrich_reference_dois(papers)
        elif source == "openalex":
            papers = _resolve_cli_attr("fetch_openalex_papers", fetch_openalex_papers)(
                query, max_results=max_results
            )
        else:
            raise ValueError(f"Unsupported fetch source: {source!r}")
        payload = {"papers": [paper.model_dump(mode="json") for paper in papers]}
        output_path = Path(output)
        _atomic_write_text(
            output_path,
            json.dumps(payload, sort_keys=True, indent=2) + "\n",
        )
    except (ValueError, OSError) as exc:
        sys.stderr.write(f"Failed to fetch from '{source}': {exc}\n")
        return 2

    sys.stdout.write(f"Fetched {len(papers)} papers from {source} -> {output_path}\n")
    return 0


def _cmd_provenance(args: argparse.Namespace) -> int:
    action = str(args.prov_action)
    try:
        graph = _load_graph_from_store(Path(str(args.store)))
        audit_events = _load_audit_events(args.audit_log)
        hmac_key = _resolve_hmac_key(getattr(args, "hmac_key", None))
        if action == "build":
            manifest = build_provenance_manifest(
                graph, audit_events=audit_events, hmac_key=hmac_key
            )
            output_path = Path(str(args.output))
            _atomic_write_text(
                output_path,
                json.dumps(manifest.model_dump(mode="json"), sort_keys=True, indent=2) + "\n",
            )
            sys.stdout.write(f"Built provenance manifest -> {output_path}\n")
            return 0
        if action == "verify":
            manifest_path = Path(str(args.manifest))
            manifest = ProvenanceManifest.model_validate_json(
                manifest_path.read_text(encoding="utf-8")
            )
            intact, reasons = verify_provenance_manifest(
                graph,
                manifest,
                audit_events=audit_events,
                hmac_key=hmac_key,
            )
            if bool(args.json):
                payload = {"intact": intact, "reasons": list(reasons)}
                sys.stdout.write(json.dumps(payload, sort_keys=True, indent=2) + "\n")
            else:
                status = "intact" if intact else f"tampered ({', '.join(reasons)})"
                sys.stdout.write(f"Provenance: {status}\n")
            return 0 if intact else 1
    except (ValueError, OSError, sqlite3.Error) as exc:
        sys.stderr.write(f"Provenance command '{action}' failed: {exc}\n")
        return 2
    return 2


def _cmd_pipeline(args: argparse.Namespace) -> int:
    try:
        formats = tuple(cast(list[OutputFormat], args.format))
        config = PipelineConfig(
            input_path=str(args.input),
            store_path=str(args.store),
            report_dir=str(args.report_dir),
            formats=formats,
            fail_on_contradictions=bool(args.fail_on_contradictions),
            min_verified_papers=int(args.min_verified_papers),
        )
        summary = run_pipeline(config)
    except (ValueError, OSError, sqlite3.Error) as exc:
        sys.stderr.write(f"Pipeline failed: {exc}\n")
        return 2

    if bool(args.json):
        sys.stdout.write(
            json.dumps(summary.model_dump(mode="json"), sort_keys=True, indent=2) + "\n"
        )
    else:
        sys.stdout.write(
            f"Pipeline passed={summary.passed} "
            f"papers_verified={summary.papers_verified}/{summary.papers_loaded} "
            f"claims_verified={summary.claims_verified} "
            f"claims_rejected={summary.claims_rejected} "
            f"contradictions={summary.contradictions_found}\n"
        )
    return 0 if summary.passed else 1


def _cmd_prioritize(store: str, as_json: bool) -> int:
    try:
        graph = _load_graph_from_store(Path(store))
    except (ValueError, OSError, sqlite3.Error) as exc:
        sys.stderr.write(f"Failed to load store '{store}': {exc}\n")
        return 2

    contradictions = detect_contradictions(graph)
    experiments = propose_falsifiable_experiments(contradictions)
    prioritized = prioritize_experiments(graph, contradictions, experiments)

    if as_json:
        payload = {
            "prioritized": [item.model_dump(mode="json") for item in prioritized],
        }
        sys.stdout.write(json.dumps(payload, sort_keys=True, indent=2) + "\n")
    elif not prioritized:
        sys.stdout.write("No contradictions or experiments to prioritize.\n")
    else:
        for item in prioritized:
            sys.stdout.write(
                f"#{item.rank} {item.experiment_id} "
                f"[contradiction={item.contradiction_id}] "
                f"score={item.priority_score:.4f} "
                f"cost={item.cost_tier} "
                f"n={item.estimated_participants} | {item.reason}\n"
            )
    return 0


def _cmd_canonicalize(store: str, as_json: bool) -> int:
    try:
        graph = _load_graph_from_store(Path(store))
    except (ValueError, OSError, sqlite3.Error) as exc:
        sys.stderr.write(f"Failed to load store '{store}': {exc}\n")
        return 2

    clusters = EntityCanonicalizer().find_canonical_clusters(graph)
    if as_json:
        payload = {
            "clusters": [
                {
                    "intervention": pair[0],
                    "outcome": pair[1],
                    "claim_ids": list(claim_ids),
                }
                for pair, claim_ids in sorted(clusters.items())
            ]
        }
        sys.stdout.write(json.dumps(payload, sort_keys=True, indent=2) + "\n")
    elif not clusters:
        sys.stdout.write("No canonical entity clusters found.\n")
    else:
        for (intervention, outcome), claim_ids in sorted(clusters.items()):
            sys.stdout.write(
                f"Cluster: {intervention} -> {outcome} "
                f"claims={len(claim_ids)} ({', '.join(claim_ids)})\n"
            )
    return 0


def _cmd_alert(store: str, webhook_url: str | None, as_json: bool) -> int:
    try:
        graph = _load_graph_from_store(Path(store))
    except (ValueError, OSError, sqlite3.Error) as exc:
        sys.stderr.write(f"Failed to load store '{store}': {exc}\n")
        return 2

    payload = build_alert_payload(detect_contradictions(graph))
    if webhook_url is not None:
        try:
            resolved_url = _resolve_secret_spec(webhook_url, kind="--webhook-url")
        except ValueError as exc:
            sys.stderr.write(f"{exc}\n")
            return 2
        try:
            ok, status, message = _resolve_cli_attr(
                "dispatch_webhook_alert", dispatch_webhook_alert
            )(resolved_url, payload)
        except ValueError as exc:
            sys.stderr.write(f"Alert webhook rejected: {exc}\n")
            return 2
        except (OSError, http.client.HTTPException) as exc:
            sys.stderr.write(f"Alert webhook failed: {exc}\n")
            return 2

        if status == 0:
            sys.stderr.write(f"Alert {message}\n")
            return 2

        if as_json:
            result = {
                "ok": ok,
                "status": status,
                "message": message,
                "payload": payload.model_dump(mode="json"),
            }
            sys.stdout.write(json.dumps(result, sort_keys=True, indent=2) + "\n")
        else:
            sys.stdout.write(f"Alert dispatch ok={ok} status={status}: {message}\n")
        return 0 if ok else 1

    if as_json:
        sys.stdout.write(
            json.dumps(payload.model_dump(mode="json"), sort_keys=True, indent=2) + "\n"
        )
    else:
        sys.stdout.write(
            f"[{payload.severity.upper()}] {payload.title}: {payload.summary} "
            f"(contradictions={len(payload.contradiction_ids)})\n"
        )
    return 0


def _cmd_diagram(store: str, fmt: str, output: str | None) -> int:
    try:
        graph = _load_graph_from_store(Path(store))
    except (ValueError, OSError, sqlite3.Error) as exc:
        sys.stderr.write(f"Failed to load store '{store}': {exc}\n")
        return 2

    contradictions = detect_contradictions(graph)
    if fmt == "mermaid":
        rendered = export_mermaid_flowchart(graph, contradictions)
    elif fmt == "graphml":
        rendered = export_graphml(graph)
    else:
        rendered = export_graphviz_dot(graph, contradictions)
    return _write_or_stdout(rendered, output)


def _cmd_protocols(store: str, fmt: str, output: str | None) -> int:
    try:
        graph = _load_graph_from_store(Path(store))
    except (ValueError, OSError, sqlite3.Error) as exc:
        sys.stderr.write(f"Failed to load store '{store}': {exc}\n")
        return 2

    contradictions = detect_contradictions(graph)
    experiments = propose_falsifiable_experiments(contradictions)
    protocols = generate_experiment_protocols(graph, contradictions, experiments)

    if fmt == "json":
        payload = {"protocols": [proto.model_dump(mode="json") for proto in protocols]}
        rendered = json.dumps(payload, sort_keys=True, indent=2) + "\n"
    else:
        rendered = render_protocols_markdown(protocols)
    return _write_or_stdout(rendered, output)


def _cmd_doctor(workspace_root: str | None, as_json: bool) -> int:
    report = run_doctor(
        workspace_root=Path(workspace_root) if workspace_root else None,
    )
    if as_json:
        sys.stdout.write(
            json.dumps(report.model_dump(mode="json"), sort_keys=True, indent=2) + "\n"
        )
    else:
        sys.stdout.write(f"SciGraph Doctor (Python {report.python_version})\n")
        for check in report.checks:
            status = "PASS" if check.passed else "FAIL"
            sys.stdout.write(f"[{status}] {check.name}: {check.detail}\n")
    return 0 if report.all_passed else 1


def _cmd_config(path: str | None, as_json: bool) -> int:
    config_path = Path(path) if path is not None else None
    try:
        cfg = load_scigraph_config(config_path)
    except (ValueError, OSError) as exc:
        sys.stderr.write(f"Failed to load config: {exc}\n")
        return 2
    if as_json:
        payload = json.dumps(cfg.model_dump(mode="json"), sort_keys=True, indent=2)
        sys.stdout.write(payload + "\n")
    else:
        sys.stdout.write(
            f"default_org={cfg.default_org} "
            f"server={cfg.server_host}:{cfg.server_port} "
            f"default_store={cfg.default_store} "
            f"workspace_root={cfg.workspace_root} "
            f"rate_limit={cfg.rate_limit} "
            f"rate_window_seconds={cfg.rate_window_seconds}\n"
        )
    return 0


def _cmd_mcp(args: argparse.Namespace) -> int:
    """Serve the SciGraph MCP tool surface (EXP-F; requires the mcp extra)."""
    try:
        require_mcp_sdk()
    except McpExtraMissingError as exc:
        sys.stderr.write(f"{exc}\n")
        return 2

    try:
        cfg = load_scigraph_config()
        transport = str(args.transport)
        resolved_host = cfg.server_host if args.host is None else str(args.host)
        resolved_port = 8766 if args.port is None else int(args.port)
        if not 1 <= resolved_port <= 65535:
            sys.stderr.write(
                f"Failed to start MCP server: port {resolved_port} out of range (1-65535).\n"
            )
            return 2

        store = args.store
        workspace_root = args.workspace_root
        if store is not None and workspace_root is not None:
            sys.stderr.write(
                "Failed to start MCP server: --store and --workspace-root "
                "cannot be used together.\n"
            )
            return 2
        resolved_workspace_root = (
            None
            if store is not None
            else (workspace_root if workspace_root is not None else cfg.workspace_root)
        )
        if (args.org is not None or args.workspace is not None) and resolved_workspace_root is None:
            sys.stderr.write(
                "Failed to start MCP server: --org and --workspace require --workspace-root "
                "(or workspace_root in config).\n"
            )
            return 2
        resolved_store = (
            store
            if store is not None
            else (None if resolved_workspace_root is not None else cfg.default_store)
        )
        resolved_rate_limit = (
            args.rate_limit if args.rate_limit is not None else cfg.rate_limit
        )
        resolved_rate_window = (
            cfg.rate_window_seconds if args.rate_window is None else float(args.rate_window)
        )
        resolved_org = args.org if args.org is not None else cfg.default_org

        policies: tuple[TokenPolicy, ...] = ()
        auth_gate: AuthGate | None = None
        if args.tokens is not None:
            policies = load_token_policies(Path(str(args.tokens)))
            if not policies:
                sys.stderr.write(
                    f"Failed to start MCP server: token policy file '{args.tokens}' "
                    "contains no policies.\n"
                )
                return 2
            auth_gate = AuthGate(policies)

        if (
            transport == "streamable-http"
            and not (auth_gate is not None and auth_gate.enabled)
            and not _is_loopback_host(resolved_host)
        ):
            sys.stderr.write(
                "Failed to start MCP server: refusing to bind non-loopback host "
                f"'{resolved_host}' without --tokens (all tools would be "
                "unauthenticated; see docs/adr/011-mcp-surface.md).\n"
            )
            return 2

        rate_limiter = (
            SlidingWindowRateLimiter(
                max_requests=int(resolved_rate_limit),
                window_seconds=resolved_rate_window,
            )
            if resolved_rate_limit is not None
            else None
        )
        workspace_manager = (
            WorkspaceManager(Path(resolved_workspace_root))
            if resolved_workspace_root is not None
            else None
        )
        graph = (
            _load_graph_from_store(Path(resolved_store))
            if resolved_store is not None
            else None
        )
        app = SciGraphApp(
            graph=graph,
            auth_gate=auth_gate,
            rate_limiter=rate_limiter,
            workspace_manager=workspace_manager,
            org_id=resolved_org,
            workspace_id=args.workspace,
        )

        if transport == "streamable-http" and (
            args.bearer_token is not None or args.bearer_token_file is not None
        ):
            sys.stderr.write(
                "Failed to start MCP server: --bearer-token/--bearer-token-file "
                "apply to stdio only; streamable-http authenticates via "
                "--tokens.\n"
            )
            return 2

        if transport == "stdio":
            bearer_token = resolve_stdio_bearer_token(
                bearer_token=args.bearer_token,
                bearer_token_file=args.bearer_token_file,
            )
            return run_mcp_stdio(app, bearer_token=bearer_token)
        return run_mcp_http(
            app,
            host=resolved_host,
            port=resolved_port,
            token_policies=policies,
        )
    except McpExtraMissingError as exc:
        sys.stderr.write(f"{exc}\n")
        return 2
    except McpToolError as exc:
        sys.stderr.write(f"{exc}\n")
        return 2
    except (ValueError, OSError, sqlite3.Error) as exc:
        sys.stderr.write(f"Failed to start MCP server: {exc}\n")
        return 2


def _cmd_demo(
    workspace_dir: str,
    org: str,
    workspace_id: str,
    as_json: bool,
) -> int:
    """Build the bundled showcase corpus and ingest it into a demo workspace."""
    root = Path(workspace_dir)
    try:
        papers = demo_papers()
        corpus_path = root / "demo-corpus.json"
        corpus_path.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write_text(
            corpus_path,
            json.dumps(
                {"papers": [paper.model_dump(mode="json") for paper in papers]},
                sort_keys=True,
                indent=2,
            )
            + "\n",
        )
        manager = WorkspaceManager(root)
        try:
            manager.init_workspace(
                org_id=org,
                workspace_id=workspace_id,
                name="SciGraph Demo Showcase",
            )
        except FileExistsError:
            pass  # idempotent re-run: reuse the existing demo workspace
        ingest = manager.ingest_papers(
            org_id=org,
            workspace_id=workspace_id,
            papers=list(papers),
        )
        contradictions = detect_contradictions(manager.load_graph(org, workspace_id))
    except (KeyError, ValueError, FileNotFoundError, OSError, sqlite3.Error) as exc:
        sys.stderr.write(f"Demo failed: {exc}\n")
        return 2

    next_steps = [
        f"scigraph report --input {corpus_path} --format html --open",
        f"scigraph status --root {root} --json",
        f"scigraph workspace audit --root {root} --org {org} "
        f"--workspace {workspace_id}",
        f"scigraph watch <drop-dir> --root {root} --org {org} "
        f"--workspace {workspace_id}",
    ]
    if as_json:
        payload = {
            "root": str(root),
            "corpus": str(corpus_path),
            "org_id": org,
            "workspace_id": workspace_id,
            "papers": ingest.total_papers,
            "verified_claims": ingest.total_claims,
            "edges": ingest.total_edges,
            "contradictions": len(contradictions),
            "next_steps": next_steps,
        }
        sys.stdout.write(json.dumps(payload, sort_keys=True, indent=2) + "\n")
    else:
        sys.stdout.write(
            f"SciGraph demo ready at {root}\n"
            f"  corpus: {corpus_path}\n"
            f"  workspace: {org}/{workspace_id} "
            f"papers={ingest.total_papers} "
            f"claims={ingest.total_claims} "
            f"edges={ingest.total_edges} "
            f"contradictions={len(contradictions)}\n"
            "Next steps:\n"
            + "".join(f"  {step}\n" for step in next_steps)
        )
    return 0


def _cmd_watch(
    directory: str,
    root: str,
    org: str,
    workspace_id: str,
    interval: float,
    once: bool,
    extractor: str,
    as_json: bool,
) -> int:
    """Poll ``directory`` and ingest stabilized paper files into a workspace.

    Polling watcher (os.scandir + stat), not inotify — see
    ``scigraph.dirwatch``. Ctrl-C stops cleanly with exit 0.
    """
    dir_path = Path(directory)
    if not dir_path.is_dir():
        sys.stderr.write(f"Watch directory does not exist: {directory}\n")
        return 2
    if interval < 0:
        sys.stderr.write("--interval must be >= 0.\n")
        return 2
    try:
        claim_extractor, extraction_budget = _resolve_claim_extractor(extractor)
    except (ValueError, ImportError) as exc:
        sys.stderr.write(f"watch: {exc}\n")
        return 2
    manager = WorkspaceManager(Path(root))
    watcher = DirWatcher(dir_path, stable_scans=2)

    def ingest_batch(paths: Sequence[Path]) -> None:
        papers: list[Paper] = []
        skipped: list[str] = []
        for path in paths:
            try:
                papers.extend(load_papers_from_path(path))
            except (ValueError, OSError) as exc:
                skipped.append(f"{path.name}: {exc}")
        for note in skipped:
            sys.stderr.write(f"watch: skipped {note}\n")
        if not papers:
            return
        try:
            summary = manager.ingest_papers(
                org_id=org,
                workspace_id=workspace_id,
                papers=papers,
                claim_extractor=claim_extractor,
                extraction_budget=extraction_budget,
            )
            for failure in summary.provider_failures:
                sys.stderr.write(
                    f"watch: provider extraction failed for "
                    f"'{failure.paper_id}': {failure.error}\n"
                )
        except PermissionError as exc:
            sys.stderr.write(f"watch: ingest failed: {exc}\n")
            sys.stderr.write(
                "External LLM extraction is fail-closed (D12). To permit it "
                "for this workspace run:\n"
                f"  scigraph workspace egress-opt-in --root {root} "
                f"--org {org} --workspace {workspace_id}\n"
            )
            return
        except (KeyError, ValueError, FileNotFoundError, OSError, sqlite3.Error) as exc:
            sys.stderr.write(f"watch: ingest failed: {exc}\n")
            return
        names = ", ".join(path.name for path in paths)
        if as_json:
            payload = {
                "files": [path.name for path in paths],
                "papers": summary.papers_submitted,
                "verified_claims": summary.verified_claim_count,
                "rejected_claims": summary.rejected_claim_count,
                "total_papers": summary.total_papers,
                "total_claims": summary.total_claims,
                "total_edges": summary.total_edges,
                "reject_reasons": summary.reject_reason_histogram,
                "provider_failures": [
                    failure.model_dump(mode="json")
                    for failure in summary.provider_failures
                ],
            }
            sys.stdout.write(json.dumps(payload, sort_keys=True) + "\n")
        else:
            sys.stdout.write(
                f"watch: ingested {summary.papers_submitted} paper(s) from "
                f"{names} -> {org}/{workspace_id} "
                f"(workspace totals: papers={summary.total_papers} "
                f"claims={summary.total_claims} edges={summary.total_edges})"
                f"{_format_reject_reasons(summary.reject_reason_histogram)}\n"
            )
            sys.stdout.flush()

    polls = 0
    try:
        while True:
            ready = watcher.poll()
            polls += 1
            if ready:
                ingest_batch([dir_path / name for name in ready])
            if once and polls >= watcher.stable_scans:
                break
            time.sleep(interval)
    except KeyboardInterrupt:
        sys.stderr.write("watch: stopped (Ctrl-C)\n")
        return 0
    if once:
        sys.stderr.write("watch: single pass complete\n")
    return 0


def _cmd_status(
    root: str | None,
    store: str | None,
    as_json: bool,
) -> int:
    """One-shot health dashboard over a workspace root or a store file."""
    try:
        if store is not None:
            store_health = collect_store_status(Path(store))
            if as_json:
                sys.stdout.write(
                    json.dumps(
                        store_health.model_dump(mode="json"), sort_keys=True, indent=2
                    )
                    + "\n"
                )
            else:
                sys.stdout.write(
                    f"store {store_health.path} ({store_health.format}): "
                    f"papers={store_health.papers} claims={store_health.claims} "
                    f"edges={store_health.edges}"
                    + (
                        f" schema=v{store_health.schema_version}\n"
                        if store_health.schema_version is not None
                        else "\n"
                    )
                )
            return 0

        if root is not None:
            root_path = Path(root)
            if not root_path.is_dir():
                sys.stderr.write(f"Workspace root does not exist: {root}\n")
                return 2
        else:
            configured = load_scigraph_config().workspace_root
            if not configured:
                sys.stderr.write(
                    "No workspace root configured; pass --root <dir>.\n"
                )
                return 2
            root_path = Path(configured)

        report = collect_status(root_path)
    except (ValueError, OSError, sqlite3.Error) as exc:
        sys.stderr.write(f"Status failed: {exc}\n")
        return 2

    if as_json:
        sys.stdout.write(
            json.dumps(report.model_dump(mode="json"), sort_keys=True, indent=2) + "\n"
        )
        return 0

    sys.stdout.write(
        f"SciGraph status — root {report.root} "
        f"({len(report.workspaces)} workspace(s))\n"
    )
    for health in report.workspaces:
        schema = (
            f"v{health.schema_version}" if health.schema_version is not None else "n/a"
        )
        sys.stdout.write(
            f"  {health.org_id}/{health.workspace_id} ({health.name}): "
            f"papers={health.papers} claims={health.claims} edges={health.edges} "
            f"schema={schema} watches={health.watches} "
            f"audit={health.audit_events} events "
            f"({health.torn_audit_lines} torn)"
            + (
                f" last_ingest={health.last_ingest_at_utc}\n"
                if health.last_ingest_at_utc
                else "\n"
            )
        )
    sys.stdout.write(
        f"totals: papers={report.total_papers} "
        f"claims={report.total_claims} edges={report.total_edges}\n"
    )
    return 0


def _read_password(args: argparse.Namespace, prompt: str) -> str | None:
    """Read a password from stdin (--password-stdin) or an interactive prompt."""
    if getattr(args, "password_stdin", False):
        line = sys.stdin.readline()
        if not line:
            sys.stderr.write("Failed to read password from stdin.\n")
            return None
        return line.rstrip("\n")
    try:
        first = getpass.getpass(prompt)
        second = getpass.getpass("Confirm password: ")
    except (EOFError, KeyboardInterrupt):
        sys.stderr.write("Password entry aborted.\n")
        return None
    if first != second:
        sys.stderr.write("Passwords do not match.\n")
        return None
    return first


def _cmd_account(args: argparse.Namespace) -> int:
    """Manage the operator-provisioned account store."""
    try:
        store = AccountStore(Path(args.file))
        action = args.account_action

        if action == "add":
            password = _read_password(args, "Password (min 12 chars): ")
            if password is None:
                return 2
            account = store.add_account(
                args.email,
                password,
                role=args.role,
                org_id=args.org,
                label=args.label,
                workspace_id=getattr(args, "workspace", None),
                orcid_id=getattr(args, "orcid", None),
            )
            sys.stdout.write(
                f"Created account {account.email} "
                f"(role={account.role}, org={account.org_id}"
                + (
                    f", workspace={account.workspace_id}"
                    if account.workspace_id
                    else ""
                )
                + ")\n"
            )
            return 0

        if action == "list":
            accounts = store.list_accounts()
            if not accounts:
                sys.stdout.write("No accounts.\n")
                return 0
            for account in accounts:
                state = "disabled" if account.disabled else "active"
                sys.stdout.write(
                    f"{account.email}  role={account.role}  "
                    f"org={account.org_id}"
                    + (
                        f"  ws={account.workspace_id}"
                        if account.workspace_id
                        else ""
                    )
                    + f"  {state}  "
                    f"created={account.created_at}\n"
                )
            return 0

        if action == "disable":
            account = store.set_disabled(args.email, True)
            sys.stdout.write(f"Disabled {account.email} (sessions revoked).\n")
            return 0

        if action == "enable":
            account = store.set_disabled(args.email, False)
            sys.stdout.write(f"Enabled {account.email}.\n")
            return 0

        if action == "passwd":
            password = _read_password(args, "New password (min 12 chars): ")
            if password is None:
                return 2
            store.change_password(args.email, password)
            sys.stdout.write(
                f"Password rotated for {args.email} (sessions revoked).\n"
            )
            return 0

        if action == "remove":
            store.remove_account(args.email)
            sys.stdout.write(f"Removed {args.email} (sessions revoked).\n")
            return 0

        if action == "update":
            if args.workspace is not None and args.clear_workspace:
                sys.stderr.write(
                    "account update: --workspace and --clear-workspace are "
                    "mutually exclusive\n"
                )
                return 2
            workspace_id: str | None | _KeepWorkspace = _KEEP_WORKSPACE
            if args.clear_workspace:
                workspace_id = None
            elif args.workspace is not None:
                workspace_id = args.workspace
            account = store.update_account(
                args.email,
                role=args.role,
                org_id=args.org,
                label=args.label,
                workspace_id=workspace_id,
            )
            sys.stdout.write(
                f"Updated {account.email} "
                f"(role={account.role}, org={account.org_id}"
                + (
                    f", workspace={account.workspace_id}"
                    if account.workspace_id
                    else ", workspace=—"
                )
                + ")\n"
            )
            return 0

        sys.stderr.write(f"Unknown account action: {action}\n")
        return 2
    except (ValueError, OSError) as exc:
        sys.stderr.write(f"Account command failed: {exc}\n")
        return 2
