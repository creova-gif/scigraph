import argparse
import importlib.metadata
import tomllib
from collections.abc import Sequence
from pathlib import Path
from typing import get_args

from ingest.connectors import (  # noqa: F401 - re-exported for test monkeypatching
    fetch_arxiv_papers,
    fetch_europepmc_papers,
    fetch_openalex_papers,
)
from scigraph.alerts import (  # noqa: F401 - re-exported for test monkeypatching
    dispatch_webhook_alert,
)
from scigraph.cli_handlers import (
    _SQLITE_SUFFIXES,  # noqa: F401 - re-exported for compatibility
    _atomic_write_text,  # noqa: F401 - re-exported for compatibility
    _cmd_account,
    _cmd_alert,
    _cmd_benchmark,
    _cmd_canonicalize,
    _cmd_config,
    _cmd_consensus,
    _cmd_demo,
    _cmd_diagram,
    _cmd_diff,
    _cmd_doctor,
    _cmd_export_refs,
    _cmd_fetch,
    _cmd_ingest,
    _cmd_mcp,
    _cmd_pipeline,
    _cmd_prioritize,
    _cmd_protocols,
    _cmd_provenance,
    _cmd_query,
    _cmd_report,
    _cmd_serve,
    _cmd_status,
    _cmd_verify,
    _cmd_watch,
    _cmd_workspace,
    _ingest_papers_into_graph,  # noqa: F401 - re-exported for compatibility
    _load_audit_events,  # noqa: F401 - re-exported for compatibility
    _load_graph_from_store,  # noqa: F401 - re-exported for compatibility
    _render_report,  # noqa: F401 - re-exported for compatibility
    _save_graph_to_store,  # noqa: F401 - re-exported for compatibility
    _write_or_stdout,  # noqa: F401 - re-exported for compatibility
    open_report_in_browser,  # noqa: F401 - re-exported for test monkeypatching
)
from scigraph.models import EffectDirection
from scigraph.pipeline import OutputFormat
from scigraph.server import (  # noqa: F401 - re-exported for test monkeypatching
    create_http_server,
    run_server,
)
from scigraph.workspace import WorkspaceAction

_PIPELINE_FORMATS: tuple[OutputFormat, ...] = (
    "markdown",
    "html",
    "sarif",
    "json",
    "bibtex",
    "ris",
)


def _resolve_version() -> str:
    """Return the distribution version.

    Installed packages resolve via importlib.metadata; a source checkout
    (tests run with pythonpath=src, no dist-info) falls back to reading
    pyproject.toml so `scigraph --version` never drifts from the release
    version by hand.
    """
    try:
        return importlib.metadata.version("axiom-scigraph")
    except importlib.metadata.PackageNotFoundError:
        pass
    pyproject = Path(__file__).resolve().parents[2] / "pyproject.toml"
    try:
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        return str(data["project"]["version"])
    except (OSError, KeyError, tomllib.TOMLDecodeError):
        return "0.0.0+unknown"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="scigraph",
        description="SciGraph — the reasoning memory layer for R&D labs",
    )
    parser.add_argument("--version", action="version", version=f"scigraph {_resolve_version()}")
    sub = parser.add_subparsers(dest="command", required=True)

    bench_p = sub.add_parser("benchmark", help="Run the 30-paper benchmark evaluation.")
    bench_p.add_argument("--json", action="store_true", help="Emit BenchmarkMetrics as JSON.")

    verify_p = sub.add_parser("verify", help="Verify paper DOIs and verbatim claim spans.")
    verify_group = verify_p.add_mutually_exclusive_group()
    verify_group.add_argument(
        "--paper-id", type=str, default=None, help="Verify one benchmark paper."
    )
    verify_group.add_argument(
        "--input",
        type=str,
        default=None,
        help="Verify papers from a .json, .pdf, or corpus directory path.",
    )

    rep_p = sub.add_parser("report", help="Generate contradiction and experiment reports.")
    rep_p.add_argument(
        "--format",
        choices=("markdown", "html", "sarif", "json"),
        required=True,
        help="Output report format.",
    )
    rep_p.add_argument("--output", type=str, default=None, help="Optional output file path.")
    rep_p.add_argument(
        "--fail-on-contradictions",
        action="store_true",
        help="Return exit code 1 when contradictions are detected.",
    )
    rep_p.add_argument(
        "--input",
        type=str,
        default=None,
        help="Optional corpus path (.json, .pdf, or directory) instead of benchmark.",
    )
    rep_p.add_argument(
        "--open",
        action="store_true",
        help="Write the HTML report to a file and open it in the browser "
        "(requires --format html; uses --output or a temp file).",
    )

    ingest_p = sub.add_parser(
        "ingest",
        help="Ingest a corpus (.json, .pdf, or directory) and persist a ClaimGraph.",
    )
    ingest_p.add_argument(
        "input_path",
        type=str,
        help="Path to .json, .pdf, or corpus directory.",
    )
    ingest_p.add_argument(
        "--store",
        type=str,
        required=True,
        help="Destination store path (.json, .db, .sqlite, or .sqlite3).",
    )
    ingest_p.add_argument("--json", action="store_true", help="Emit ingestion summary as JSON.")
    ingest_p.add_argument(
        "--trust-connector-provenance",
        action="store_true",
        help="Honor declared connector_metadata DOI provenance in JSON corpora "
        "(only for corpora produced by trusted connectors, e.g. scigraph fetch).",
    )

    query_p = sub.add_parser(
        "query",
        help="Query verified claims from a persisted ClaimGraph store.",
    )
    query_p.add_argument(
        "--store",
        type=str,
        required=True,
        help="Source store path (.json, .db, .sqlite, or .sqlite3).",
    )
    query_p.add_argument(
        "--intervention", type=str, default=None, help="Filter by intervention."
    )
    query_p.add_argument("--condition", type=str, default=None, help="Filter by condition.")
    query_p.add_argument("--outcome", type=str, default=None, help="Filter by outcome.")
    query_p.add_argument(
        "--direction",
        type=str,
        choices=tuple(d.value for d in EffectDirection),
        default=None,
        help="Filter by effect direction.",
    )
    query_p.add_argument("--paper-id", type=str, default=None, help="Filter by paper ID.")
    query_p.add_argument("--json", action="store_true", help="Emit matching claims as JSON.")

    serve_p = sub.add_parser("serve", help="Start the local SciGraph HTTP/REST API server.")
    serve_p.add_argument(
        "--host",
        type=str,
        default=None,
        help="Bind host address (default: server_host in config, else 127.0.0.1). "
        "Non-loopback binds require --tokens.",
    )
    serve_p.add_argument(
        "--port",
        type=int,
        default=None,
        help="Bind port number (default: server_port in config, else 8765).",
    )
    serve_p.add_argument(
        "--store",
        type=str,
        default=None,
        help="Optional store path (.json, .db, .sqlite, or .sqlite3) to preload.",
    )
    serve_p.add_argument(
        "--tokens",
        type=str,
        default=None,
        help="Optional JSON file of Bearer TokenPolicy entries.",
    )
    serve_p.add_argument(
        "--accounts",
        type=str,
        default=None,
        help="Optional JSON file of operator-provisioned accounts "
        "(scigraph account add). Enables email+password sign-in sessions.",
    )
    serve_p.add_argument(
        "--rate-limit",
        type=int,
        default=None,
        help="Optional max requests per client within --rate-window seconds.",
    )
    serve_p.add_argument(
        "--rate-window",
        type=float,
        default=None,
        help="Sliding rate-limit window duration in seconds (default: config or 60.0).",
    )
    serve_p.add_argument(
        "--workspace-root",
        type=str,
        default=None,
        help="Optional multi-tenant workspace root directory.",
    )
    serve_p.add_argument(
        "--org",
        type=str,
        default=None,
        help="Optional organization ID slug for workspace-backed serving.",
    )
    serve_p.add_argument(
        "--workspace",
        type=str,
        default=None,
        help="Optional workspace ID slug for workspace-backed serving.",
    )

    account_p = sub.add_parser(
        "account",
        help="Manage operator-provisioned accounts for 'scigraph serve --accounts'.",
    )
    account_sub = account_p.add_subparsers(dest="account_action", required=True)
    for name, helptext in (
        ("add", "Create an account (prompts for password unless --password-stdin)."),
        ("list", "List accounts in the store."),
        ("disable", "Disable an account and revoke its sessions."),
        ("enable", "Re-enable a disabled account."),
        ("passwd", "Rotate an account password (revokes its sessions)."),
        ("remove", "Delete an account and revoke its sessions."),
        ("update", "Change role/org/workspace/label (sessions pick it up live)."),
    ):
        sp = account_sub.add_parser(name, help=helptext)
        sp.add_argument(
            "--file",
            type=str,
            required=True,
            help="Accounts JSON file (same path passed to serve --accounts).",
        )
        if name != "list":
            sp.add_argument(
                "--email", type=str, required=True, help="Account email address."
            )
        if name == "add":
            sp.add_argument("--role", type=str, required=True,
                            choices=["reader", "ingestor", "adjudicator", "admin"])
            sp.add_argument("--org", type=str, required=True,
                            help="Organization ID the account belongs to.")
            sp.add_argument("--workspace", type=str, default=None,
                            help="Workspace ID slug the account is scoped to "
                            "(routed multi-org serving, ADR-018; omit for "
                            "org-level accounts).")
            sp.add_argument("--label", type=str, default=None,
                            help="Display label (default: email).")
            sp.add_argument("--orcid", type=str, default=None,
                            help="ORCID iD (0000-0000-0000-0000) to pre-link "
                            "for ORCID sign-in matching.")
            sp.add_argument("--password-stdin", action="store_true",
                            help="Read the password from stdin (one line) instead of prompting.")
        if name == "passwd":
            sp.add_argument("--password-stdin", action="store_true",
                            help="Read the new password from stdin (one line) "
                            "instead of prompting.")
        if name == "update":
            sp.add_argument("--role", type=str, default=None,
                            choices=["reader", "ingestor", "adjudicator", "admin"])
            sp.add_argument("--org", type=str, default=None,
                            help="New organization ID.")
            sp.add_argument("--workspace", type=str, default=None,
                            help="New workspace ID slug (ADR-018 routed mode).")
            sp.add_argument("--clear-workspace", action="store_true",
                            help="Clear the workspace scope (org-level account).")
            sp.add_argument("--label", type=str, default=None,
                            help="New display label.")

    consensus_p = sub.add_parser(
        "consensus",
        help="Compute topic consensus and claim evidence scores for a persisted store.",
    )
    consensus_p.add_argument(
        "--store",
        type=str,
        required=True,
        help="Source store path (.json, .db, .sqlite, or .sqlite3).",
    )
    consensus_p.add_argument(
        "--json", action="store_true", help="Emit consensus and claim scores as JSON."
    )

    diff_p = sub.add_parser(
        "diff",
        help="Compare baseline and current ClaimGraph stores.",
    )
    diff_p.add_argument(
        "--baseline",
        type=str,
        required=True,
        help="Baseline store path (.json, .db, .sqlite, or .sqlite3).",
    )
    diff_p.add_argument(
        "--current",
        type=str,
        required=True,
        help="Current store path (.json, .db, .sqlite, or .sqlite3).",
    )
    diff_p.add_argument("--json", action="store_true", help="Emit GraphDiff as JSON.")

    export_refs_p = sub.add_parser(
        "export-refs",
        help="Export papers from a persisted store as BibTeX or RIS.",
    )
    export_refs_p.add_argument(
        "--store",
        type=str,
        required=True,
        help="Source store path (.json, .db, .sqlite, or .sqlite3).",
    )
    export_refs_p.add_argument(
        "--format",
        choices=("bibtex", "ris"),
        required=True,
        help="Reference export format.",
    )
    export_refs_p.add_argument("--output", type=str, default=None, help="Optional output file.")

    ws_p = sub.add_parser(
        "workspace",
        help="Manage multi-tenant isolated workspaces and audit logs.",
    )
    ws_sub = ws_p.add_subparsers(dest="ws_action", required=True)

    ws_init = ws_sub.add_parser("init", help="Initialize a new tenant workspace.")
    ws_init.add_argument("--root", type=str, required=True, help="Workspace root directory.")
    ws_init.add_argument("--org", type=str, required=True, help="Organization ID slug.")
    ws_init.add_argument("--workspace", type=str, required=True, help="Workspace ID slug.")
    ws_init.add_argument("--name", type=str, required=True, help="Human-readable workspace name.")
    ws_init.add_argument("--json", action="store_true", help="Emit WorkspaceConfig as JSON.")

    ws_ingest = ws_sub.add_parser("ingest", help="Ingest a corpus into a tenant workspace.")
    ws_ingest.add_argument("--root", type=str, required=True, help="Workspace root directory.")
    ws_ingest.add_argument("--org", type=str, required=True, help="Organization ID slug.")
    ws_ingest.add_argument("--workspace", type=str, required=True, help="Workspace ID slug.")
    ws_ingest.add_argument(
        "--input",
        type=str,
        required=True,
        help="Path to .json, .pdf, or corpus directory.",
    )
    ws_ingest.add_argument("--json", action="store_true", help="Emit ingestion summary as JSON.")
    ws_ingest.add_argument(
        "--trust-connector-provenance",
        action="store_true",
        help="Honor declared connector_metadata DOI provenance in JSON corpora "
        "(only for corpora produced by trusted connectors, e.g. scigraph fetch).",
    )
    ws_ingest.add_argument(
        "--extractor",
        choices=("regex", "llm"),
        default="regex",
        help="Claim extractor backend: 'regex' (deterministic, default) or "
        "'llm' (provider from scigraph.toml llm_* keys; requires the "
        "axiom-scigraph[llm] extra and, for external endpoints, a recorded "
        "workspace egress opt-in).",
    )

    ws_egress = ws_sub.add_parser(
        "egress-opt-in",
        help="Record per-workspace opt-in for external LLM claim extraction (D12).",
    )
    ws_egress.add_argument("--root", type=str, required=True, help="Workspace root directory.")
    ws_egress.add_argument("--org", type=str, required=True, help="Organization ID slug.")
    ws_egress.add_argument("--workspace", type=str, required=True, help="Workspace ID slug.")
    ws_egress.add_argument(
        "--disable",
        action="store_true",
        help="Revoke the opt-in instead of granting it.",
    )
    ws_egress.add_argument(
        "--actor",
        type=str,
        default="cli",
        help="Actor label recorded on the audit event (default: cli).",
    )
    ws_egress.add_argument("--json", action="store_true", help="Emit result as JSON.")

    ws_audit = ws_sub.add_parser("audit", help="Read a tenant workspace audit log.")
    ws_audit.add_argument("--root", type=str, required=True, help="Workspace root directory.")
    ws_audit.add_argument("--org", type=str, required=True, help="Organization ID slug.")
    ws_audit.add_argument("--workspace", type=str, required=True, help="Workspace ID slug.")
    ws_audit.add_argument(
        "--action",
        choices=get_args(WorkspaceAction),
        default=None,
        help="Filter audit events by action.",
    )
    ws_audit.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Maximum number of most-recent audit events to return (>= 1).",
    )
    ws_audit.add_argument("--json", action="store_true", help="Emit audit events as JSON.")

    ws_export = ws_sub.add_parser(
        "export-bundle",
        help="Export an atomic compliance bundle for a tenant workspace.",
    )
    ws_export.add_argument("--root", type=str, required=True, help="Workspace root directory.")
    ws_export.add_argument("--org", type=str, required=True, help="Organization ID slug.")
    ws_export.add_argument("--workspace", type=str, required=True, help="Workspace ID slug.")
    ws_export.add_argument(
        "--output",
        type=str,
        required=True,
        help="Output directory for the compliance bundle.",
    )
    ws_export.add_argument(
        "--json",
        action="store_true",
        help="Emit ProvenanceManifest as JSON.",
    )
    ws_export.add_argument(
        "--hmac-key",
        type=str,
        default=None,
        metavar="SPEC",
        help="HMAC-SHA256 key spec (env:VAR or file:PATH) to sign the manifest.",
    )

    ws_remove = ws_sub.add_parser(
        "remove-paper",
        help="Remove a paper and its claims from a tenant workspace.",
    )
    ws_remove.add_argument("--root", type=str, required=True, help="Workspace root directory.")
    ws_remove.add_argument("--org", type=str, required=True, help="Organization ID slug.")
    ws_remove.add_argument("--workspace", type=str, required=True, help="Workspace ID slug.")
    ws_remove.add_argument("--paper-id", type=str, required=True, help="Paper ID to remove.")
    ws_remove.add_argument(
        "--json",
        action="store_true",
        help="Emit removal summary as JSON.",
    )

    ws_adjudicate = ws_sub.add_parser(
        "adjudicate",
        help="Adjudicate a detected contradiction in a tenant workspace.",
    )
    ws_adjudicate.add_argument("--root", type=str, required=True, help="Workspace root directory.")
    ws_adjudicate.add_argument("--org", type=str, required=True, help="Organization ID slug.")
    ws_adjudicate.add_argument("--workspace", type=str, required=True, help="Workspace ID slug.")
    ws_adjudicate.add_argument(
        "--signature",
        type=str,
        required=True,
        help="Contradiction signature (see 'workspace adjudications' or the API).",
    )
    ws_adjudicate.add_argument(
        "--verdict",
        choices=("uphold", "dismiss", "split"),
        required=True,
        help="Adjudication verdict.",
    )
    ws_adjudicate.add_argument(
        "--split",
        action="append",
        default=[],
        metavar="CONDITION:VERDICT",
        help="Per-condition verdict for split adjudications (repeatable; "
        "VERDICT is uphold or dismiss).",
    )
    ws_adjudicate.add_argument(
        "--actor",
        type=str,
        default="cli",
        help="Actor label recorded on the audit event (default: cli).",
    )
    ws_adjudicate.add_argument("--note", type=str, default="", help="Optional adjudication note.")
    ws_adjudicate.add_argument(
        "--json", action="store_true", help="Emit adjudication records as JSON."
    )

    ws_adjudications = ws_sub.add_parser(
        "adjudications",
        help="List adjudication records for a tenant workspace.",
    )
    ws_adjudications.add_argument(
        "--root", type=str, required=True, help="Workspace root directory."
    )
    ws_adjudications.add_argument("--org", type=str, required=True, help="Organization ID slug.")
    ws_adjudications.add_argument("--workspace", type=str, required=True, help="Workspace ID slug.")
    ws_adjudications.add_argument(
        "--json", action="store_true", help="Emit adjudication views as JSON."
    )

    ws_watch = ws_sub.add_parser(
        "watch",
        help="Manage persisted consensus watches (EXP-B standing surveillance).",
    )
    ws_watch_sub = ws_watch.add_subparsers(dest="watch_action", required=True)

    ws_watch_add = ws_watch_sub.add_parser(
        "add", help="Register a consensus watch on a topic."
    )
    ws_watch_add.add_argument("--root", type=str, required=True, help="Workspace root directory.")
    ws_watch_add.add_argument("--org", type=str, required=True, help="Organization ID slug.")
    ws_watch_add.add_argument("--workspace", type=str, required=True, help="Workspace ID slug.")
    ws_watch_add.add_argument("--intervention", type=str, required=True, help="Intervention text.")
    ws_watch_add.add_argument("--outcome", type=str, required=True, help="Outcome text.")
    ws_watch_add.add_argument(
        "--webhook-url",
        type=str,
        required=True,
        help="Public HTTPS webhook URL (accepts env:VAR or file:PATH).",
    )
    ws_watch_add.add_argument(
        "--watch-id", type=str, default=None, help="Optional watch id (auto-generated)."
    )
    ws_watch_add.add_argument(
        "--min-consecutive",
        type=int,
        default=1,
        help="Hysteresis: consecutive flip diffs required before firing (default 1).",
    )
    ws_watch_add.add_argument(
        "--min-score-delta",
        type=float,
        default=0.0,
        help="Hysteresis: fire early when |score delta| reaches this (0 disables).",
    )
    ws_watch_add.add_argument(
        "--daily-cap",
        type=int,
        default=10,
        help="Per-watch per-day digest cap (default 10).",
    )
    ws_watch_add.add_argument(
        "--actor", type=str, default="cli", help="Actor label recorded on the audit event."
    )
    ws_watch_add.add_argument("--json", action="store_true", help="Emit watch as JSON.")

    ws_watch_rm = ws_watch_sub.add_parser(
        "remove", help="Unregister a consensus watch by id."
    )
    ws_watch_rm.add_argument("--root", type=str, required=True, help="Workspace root directory.")
    ws_watch_rm.add_argument("--org", type=str, required=True, help="Organization ID slug.")
    ws_watch_rm.add_argument("--workspace", type=str, required=True, help="Workspace ID slug.")
    ws_watch_rm.add_argument("--watch-id", type=str, required=True, help="Watch id to remove.")
    ws_watch_rm.add_argument(
        "--actor", type=str, default="cli", help="Actor label recorded on the audit event."
    )
    ws_watch_rm.add_argument("--json", action="store_true", help="Emit removed watch as JSON.")

    ws_watch_ls = ws_watch_sub.add_parser(
        "list", help="List persisted consensus watches."
    )
    ws_watch_ls.add_argument("--root", type=str, required=True, help="Workspace root directory.")
    ws_watch_ls.add_argument("--org", type=str, required=True, help="Organization ID slug.")
    ws_watch_ls.add_argument("--workspace", type=str, required=True, help="Workspace ID slug.")
    ws_watch_ls.add_argument("--json", action="store_true", help="Emit watches as JSON.")

    fetch_p = sub.add_parser("fetch", help="Fetch papers from external scientific APIs.")
    fetch_p.add_argument(
        "--source",
        choices=("arxiv", "europepmc", "openalex"),
        required=True,
        help="External paper source API.",
    )
    fetch_p.add_argument("--query", type=str, required=True, help="Search query string.")
    fetch_p.add_argument("--output", type=str, required=True, help="Output JSON corpus path.")
    fetch_p.add_argument(
        "--max-results",
        type=int,
        default=10,
        help="Maximum number of papers to fetch (1-100).",
    )
    fetch_p.add_argument(
        "--references",
        action="store_true",
        help="Enrich EuropePMC papers with structured reference DOIs "
        "(one fullTextXML fetch per PMCID paper; enables citation edges "
        "per ADR-017).",
    )

    prov_p = sub.add_parser(
        "provenance",
        help="Build and verify cryptographic provenance manifests.",
    )
    prov_sub = prov_p.add_subparsers(dest="prov_action", required=True)

    prov_build = prov_sub.add_parser("build", help="Build a provenance manifest for a store.")
    prov_build.add_argument(
        "--store",
        type=str,
        required=True,
        help="Source store path (.json, .db, .sqlite, or .sqlite3).",
    )
    prov_build.add_argument(
        "--output",
        type=str,
        required=True,
        help="Output manifest JSON path.",
    )
    prov_build.add_argument(
        "--audit-log",
        type=str,
        default=None,
        help="Optional audit.jsonl path to chain into the manifest.",
    )
    prov_build.add_argument(
        "--hmac-key",
        type=str,
        default=None,
        metavar="SPEC",
        help="HMAC-SHA256 key spec (env:VAR or file:PATH) to sign the manifest.",
    )

    prov_verify = prov_sub.add_parser(
        "verify",
        help="Verify a store against a provenance manifest.",
    )
    prov_verify.add_argument(
        "--store",
        type=str,
        required=True,
        help="Source store path (.json, .db, .sqlite, or .sqlite3).",
    )
    prov_verify.add_argument(
        "--manifest",
        type=str,
        required=True,
        help="Manifest JSON path.",
    )
    prov_verify.add_argument(
        "--audit-log",
        type=str,
        default=None,
        help="Optional audit.jsonl path to verify against the manifest.",
    )
    prov_verify.add_argument(
        "--json",
        action="store_true",
        help="Emit verification result as JSON.",
    )
    prov_verify.add_argument(
        "--hmac-key",
        type=str,
        default=None,
        metavar="SPEC",
        help="HMAC-SHA256 key spec (env:VAR or file:PATH) to verify the signature.",
    )

    pipe_p = sub.add_parser(
        "pipeline",
        help="Run the end-to-end SciGraph batch pipeline.",
    )
    pipe_p.add_argument(
        "--input",
        type=str,
        required=True,
        help="Path to .json, .pdf, or corpus directory.",
    )
    pipe_p.add_argument(
        "--store",
        type=str,
        required=True,
        help="Destination store path (.json, .db, .sqlite, or .sqlite3).",
    )
    pipe_p.add_argument(
        "--report-dir",
        type=str,
        required=True,
        help="Output directory for generated reports and summary.json.",
    )
    pipe_p.add_argument(
        "--format",
        nargs="+",
        choices=_PIPELINE_FORMATS,
        default=["markdown", "sarif", "json"],
        help="Report output formats.",
    )
    pipe_p.add_argument(
        "--fail-on-contradictions",
        action="store_true",
        help="Return exit code 1 when contradictions are detected.",
    )
    pipe_p.add_argument(
        "--min-verified-papers",
        type=int,
        default=1,
        help="Minimum number of verified papers required to pass.",
    )
    pipe_p.add_argument("--json", action="store_true", help="Emit PipelineSummary as JSON.")

    prioritize_p = sub.add_parser(
        "prioritize",
        help="Rank falsifiable experiments for detected contradictions.",
    )
    prioritize_p.add_argument(
        "--store",
        type=str,
        required=True,
        help="Source store path (.json, .db, .sqlite, or .sqlite3).",
    )
    prioritize_p.add_argument(
        "--json",
        action="store_true",
        help="Emit prioritized experiments as JSON.",
    )

    canonicalize_p = sub.add_parser(
        "canonicalize",
        help="Find canonical entity clusters across surface-form aliases.",
    )
    canonicalize_p.add_argument(
        "--store",
        type=str,
        required=True,
        help="Source store path (.json, .db, .sqlite, or .sqlite3).",
    )
    canonicalize_p.add_argument(
        "--json",
        action="store_true",
        help="Emit canonical clusters as JSON.",
    )

    alert_p = sub.add_parser(
        "alert",
        help="Build or dispatch a structured webhook alert from a ClaimGraph store.",
    )
    alert_p.add_argument(
        "--store",
        type=str,
        required=True,
        help="Source store path (.json, .db, .sqlite, or .sqlite3).",
    )
    alert_p.add_argument(
        "--webhook-url",
        type=str,
        default=None,
        help="Optional HTTPS webhook URL to POST the alert payload "
        "(accepts env:VAR or file:PATH to keep secrets out of argv).",
    )
    alert_p.add_argument(
        "--json",
        action="store_true",
        help="Emit AlertPayload or dispatch result as JSON.",
    )

    diagram_p = sub.add_parser(
        "diagram",
        help="Export a ClaimGraph as Mermaid, Graphviz DOT, or GraphML XML.",
    )
    diagram_p.add_argument(
        "--store",
        type=str,
        required=True,
        help="Source store path (.json, .db, .sqlite, or .sqlite3).",
    )
    diagram_p.add_argument(
        "--format",
        choices=("mermaid", "dot", "graphml"),
        required=True,
        help="Diagram output format.",
    )
    diagram_p.add_argument("--output", type=str, default=None, help="Optional output file.")

    protocols_p = sub.add_parser(
        "protocols",
        help="Generate lab-ready falsifiable experiment protocols for contradictions.",
    )
    protocols_p.add_argument(
        "--store",
        type=str,
        required=True,
        help="Source store path (.json, .db, .sqlite, or .sqlite3).",
    )
    protocols_p.add_argument(
        "--format",
        choices=("markdown", "json"),
        default="markdown",
        help="Protocol output format (default: markdown).",
    )
    protocols_p.add_argument("--output", type=str, default=None, help="Optional output file.")

    doctor_p = sub.add_parser(
        "doctor",
        help="Run system diagnostics and self-checks.",
    )
    doctor_p.add_argument(
        "--workspace-root",
        type=str,
        default=None,
        help="Optional workspace root directory to check writability.",
    )
    doctor_p.add_argument(
        "--json",
        action="store_true",
        help="Emit DoctorReport as JSON.",
    )

    mcp_p = sub.add_parser(
        "mcp",
        help="Serve the SciGraph MCP tool surface (requires the 'axiom-scigraph[mcp]' extra).",
    )
    mcp_p.add_argument(
        "--transport",
        choices=("stdio", "streamable-http"),
        default="stdio",
        help="MCP transport: stdio (default, local agent launch) or streamable-http.",
    )
    mcp_p.add_argument(
        "--store",
        type=str,
        default=None,
        help="Optional store path (.json, .db, .sqlite, or .sqlite3) to preload.",
    )
    mcp_p.add_argument(
        "--workspace-root",
        type=str,
        default=None,
        help="Optional multi-tenant workspace root directory.",
    )
    mcp_p.add_argument(
        "--org",
        type=str,
        default=None,
        help="Optional organization ID slug for workspace-backed serving.",
    )
    mcp_p.add_argument(
        "--workspace",
        type=str,
        default=None,
        help="Optional workspace ID slug for workspace-backed serving.",
    )
    mcp_p.add_argument(
        "--tokens",
        type=str,
        default=None,
        help="Optional JSON file of Bearer TokenPolicy entries.",
    )
    mcp_p.add_argument(
        "--rate-limit",
        type=int,
        default=None,
        help="Optional max requests per client within --rate-window seconds.",
    )
    mcp_p.add_argument(
        "--rate-window",
        type=float,
        default=None,
        help="Sliding rate-limit window duration in seconds (default: config or 60.0).",
    )
    mcp_p.add_argument(
        "--bearer-token",
        type=str,
        default=None,
        help="stdio only: static Bearer token applied to every tool call "
        "(or use SCIGRAPH_MCP_BEARER_TOKEN / *_FILE env vars).",
    )
    mcp_p.add_argument(
        "--bearer-token-file",
        type=str,
        default=None,
        help="stdio only: path to a file containing the static Bearer token.",
    )
    mcp_p.add_argument(
        "--host",
        type=str,
        default=None,
        help="streamable-http bind host (default: server_host in config, else 127.0.0.1). "
        "Non-loopback binds require --tokens.",
    )
    mcp_p.add_argument(
        "--port",
        type=int,
        default=None,
        help="streamable-http bind port (default: 8766).",
    )

    demo_p = sub.add_parser(
        "demo",
        help="Build the bundled 5-paper open-access showcase corpus and ingest "
        "it into a demo workspace (includes one curated contradiction).",
    )
    demo_p.add_argument(
        "--workspace",
        type=str,
        default=".scigraph-demo",
        help="Demo workspace root directory (created if missing; default: "
        ".scigraph-demo).",
    )
    demo_p.add_argument(
        "--org",
        type=str,
        default="demo",
        help="Organization ID slug for the demo workspace (default: demo).",
    )
    demo_p.add_argument(
        "--workspace-id",
        type=str,
        default="showcase",
        help="Workspace ID slug for the demo workspace (default: showcase).",
    )
    demo_p.add_argument("--json", action="store_true", help="Emit demo summary as JSON.")

    watch_p = sub.add_parser(
        "watch",
        help="Poll a directory and ingest dropped paper files into a workspace "
        "(stdlib polling on size/mtime — not inotify). Ctrl-C to stop.",
    )
    watch_p.add_argument(
        "directory",
        type=str,
        help="Directory to watch for .json/.pdf/.csv/.tsv/.xml paper files.",
    )
    watch_p.add_argument(
        "--root",
        type=str,
        required=True,
        help="Workspace root directory.",
    )
    watch_p.add_argument("--org", type=str, required=True, help="Organization ID slug.")
    watch_p.add_argument(
        "--workspace", type=str, required=True, help="Workspace ID slug."
    )
    watch_p.add_argument(
        "--interval",
        type=float,
        default=2.0,
        help="Poll interval in seconds (default: 2.0).",
    )
    watch_p.add_argument(
        "--once",
        action="store_true",
        help="Run a single stabilization pass and exit (no loop).",
    )
    watch_p.add_argument(
        "--extractor",
        choices=("regex", "llm"),
        default="regex",
        help="Claim extractor backend: 'regex' (deterministic, default) or "
        "'llm' (provider from scigraph.toml llm_* keys; same egress rules as "
        "'workspace ingest --extractor llm').",
    )
    watch_p.add_argument(
        "--json",
        action="store_true",
        help="Emit per-batch ingest summaries as JSON lines.",
    )

    status_p = sub.add_parser(
        "status",
        help="One-shot store/workspace health dashboard (read-only).",
    )
    status_group = status_p.add_mutually_exclusive_group()
    status_group.add_argument(
        "--root",
        type=str,
        default=None,
        help="Workspace root directory (default: workspace_root in config).",
    )
    status_group.add_argument(
        "--store",
        type=str,
        default=None,
        help="Standalone store path (.json, .db, .sqlite, or .sqlite3) instead "
        "of a workspace root.",
    )
    status_p.add_argument(
        "--json", action="store_true", help="Emit the health report as JSON."
    )

    config_p = sub.add_parser(
        "config",
        help="Load and inspect SciGraph TOML configuration.",
    )
    config_p.add_argument(
        "--path",
        type=str,
        default=None,
        help="Optional path to scigraph.toml.",
    )
    config_p.add_argument(
        "--json",
        action="store_true",
        help="Emit SciGraphConfig as JSON.",
    )

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 2
        return 0 if code == 0 else 2

    if args.command == "benchmark":
        return _cmd_benchmark(as_json=bool(args.json))
    if args.command == "verify":
        return _cmd_verify(paper_id=args.paper_id, input_path=args.input)
    if args.command == "report":
        return _cmd_report(
            fmt=str(args.format),
            output=args.output,
            fail_on_contradictions=bool(args.fail_on_contradictions),
            input_path=args.input,
            open_browser=bool(args.open),
        )
    if args.command == "ingest":
        return _cmd_ingest(
            input_path=str(args.input_path),
            store=str(args.store),
            as_json=bool(args.json),
            trust_connector_provenance=bool(args.trust_connector_provenance),
        )
    if args.command == "query":
        return _cmd_query(
            store=str(args.store),
            intervention=args.intervention,
            condition=args.condition,
            outcome=args.outcome,
            direction=args.direction,
            paper_id=args.paper_id,
            as_json=bool(args.json),
        )
    if args.command == "serve":
        return _cmd_serve(
            host=str(args.host) if args.host is not None else None,
            port=int(args.port) if args.port is not None else None,
            store=args.store,
            tokens=args.tokens,
            accounts=args.accounts,
            rate_limit=args.rate_limit,
            rate_window=float(args.rate_window) if args.rate_window is not None else None,
            workspace_root=args.workspace_root,
            org=args.org,
            workspace=args.workspace,
        )
    if args.command == "account":
        return _cmd_account(args)
    if args.command == "consensus":
        return _cmd_consensus(
            store=str(args.store),
            as_json=bool(args.json),
        )
    if args.command == "diff":
        return _cmd_diff(
            baseline=str(args.baseline),
            current=str(args.current),
            as_json=bool(args.json),
        )
    if args.command == "export-refs":
        return _cmd_export_refs(
            store=str(args.store),
            fmt=str(args.format),
            output=args.output,
        )
    if args.command == "workspace":
        return _cmd_workspace(args)
    if args.command == "fetch":
        return _cmd_fetch(
            source=str(args.source),
            query=str(args.query),
            output=str(args.output),
            max_results=int(args.max_results),
            include_references=bool(getattr(args, "references", False)),
        )
    if args.command == "provenance":
        return _cmd_provenance(args)
    if args.command == "pipeline":
        return _cmd_pipeline(args)
    if args.command == "prioritize":
        return _cmd_prioritize(store=str(args.store), as_json=bool(args.json))
    if args.command == "canonicalize":
        return _cmd_canonicalize(store=str(args.store), as_json=bool(args.json))
    if args.command == "alert":
        return _cmd_alert(
            store=str(args.store),
            webhook_url=args.webhook_url,
            as_json=bool(args.json),
        )
    if args.command == "diagram":
        return _cmd_diagram(
            store=str(args.store),
            fmt=str(args.format),
            output=args.output,
        )
    if args.command == "protocols":
        return _cmd_protocols(
            store=str(args.store),
            fmt=str(args.format),
            output=args.output,
        )
    if args.command == "doctor":
        return _cmd_doctor(
            workspace_root=args.workspace_root,
            as_json=bool(args.json),
        )
    if args.command == "mcp":
        return _cmd_mcp(args)
    if args.command == "config":
        return _cmd_config(
            path=args.path,
            as_json=bool(args.json),
        )
    if args.command == "demo":
        return _cmd_demo(
            workspace_dir=str(args.workspace),
            org=str(args.org),
            workspace_id=str(args.workspace_id),
            as_json=bool(args.json),
        )
    if args.command == "watch":
        return _cmd_watch(
            directory=str(args.directory),
            root=str(args.root),
            org=str(args.org),
            workspace_id=str(args.workspace),
            interval=float(args.interval),
            once=bool(args.once),
            extractor=str(args.extractor),
            as_json=bool(args.json),
        )
    if args.command == "status":
        return _cmd_status(
            root=args.root,
            store=args.store,
            as_json=bool(args.json),
        )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
