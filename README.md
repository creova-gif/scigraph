> **Field survey** — an exploration, not a shipping product.
> The instruments that came out of this practice: [`keelway-verify`](https://github.com/creova-gif/keelway/tree/main/pkgs/keelway-evidence) · [`attestline`](https://github.com/creova-gif/attestline)

<p align="center">
  <img src="docs/design/brand/lockup-horizontal.svg" alt="SciGraph — scigraph[I×C×O]" width="360">
</p>

<h1 align="center">SciGraph — the reasoning memory layer for R&D labs</h1>

<p align="center">
  <a href="https://pypi.org/project/axiom-scigraph/"><img src="https://img.shields.io/pypi/v/axiom-scigraph.svg" alt="PyPI"></a>
</p>

[![CI](https://github.com/creova-gif/scigraph/actions/workflows/ci.yml/badge.svg)](https://github.com/creova-gif/scigraph/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB.svg)](pyproject.toml)
[![Type Checked: mypy --strict](https://img.shields.io/badge/Type%20Checked-mypy%20--strict-blueviolet.svg)](pyproject.toml)

SciGraph ingests multi-column scientific PDFs, structured JSON, CSV/TSV screening tables, and PubMed XML corpora, extracts typed `(Intervention, Condition, Outcome)` claim tuples with verbatim evidence spans, verifies that every quote, p-value, and sample size exists verbatim in the source text (and that a parsed-text DOI appears verbatim, where the DOI came from the text rather than connector metadata), and resolves cross-paper contradictions into falsifiable experiments through a symbolic constraint solver.

- **Spec:** [PROJECT_SPEC.md](PROJECT_SPEC.md)
- **Architecture and threat model:** See `AGENTS.md`, `docs/adr/001-typed-claim-tuples-and-verbatim-evidence-verification.md`, and `docs/THREAT_MODEL.md`.

![scigraph demo — install, demo corpus, status dashboard, HTML report, and the AXIOM claim-graph UI](docs/assets/demo.gif)

---

## Architecture

```mermaid
flowchart LR
    Sources["Sources: PDF / JSON / CSV / TSV / PubMed XML / arXiv / EuropePMC"] --> Ingest["Layout-Aware Ingestion & Verbatim Verifier"]
    Ingest -->|"Verified Claims Only"| Graph["ClaimGraph & EntityCanonicalizer"]
    Graph -->|"SQLite / JSON"| Store["Persistent Store & Multi-Tenant Workspaces"]
    Graph --> Solver["Symbolic Contradiction, Regime & Power Solver"]
    Solver --> Outputs["Reports (MD / HTML / SARIF / JSON), Mermaid / DOT Diagrams & Lab Protocols"]
    Store --> API["SciGraphApp HTTP / OpenAPI 3.1.0 Server (RBAC + Rate Limit)"]
    Store --> Prov["SHA-256 / HMAC-SHA256 Provenance & Webhook Alerts"]
```

- **Domain Models (`src/scigraph/models.py`)**: Strict, frozen Pydantic v2 models (`ConfigDict(strict=True, frozen=True, extra="forbid")`) for `Paper`, `PaperSection`, `LayoutBlock`, `EvidenceSpan`, `ClaimTuple`, `StatisticalEvidence`, `ScientificClaim`, `EvidenceEdge`, `ContradictionPair`, and `FalsifiableExperiment`.
- **Threat Model & ADRs**: See [`docs/THREAT_MODEL.md`](docs/THREAT_MODEL.md), [`AGENTS.md`](AGENTS.md), and [`docs/adr/`](docs/adr/).

---

## Key Capabilities

### 1. Ingestion & Verbatim Verification
- **Multi-format corpus loading (`src/ingest/`)**: Orders two-column PDF layout blocks in reading order (`order_layout_blocks`, `extract_paper_from_pdf_bytes` with `/FlateDecode` stream support), alongside `.json`, `.csv`/`.tsv` (`load_papers_from_csv`), and PubMed EFetch `<PubmedArticleSet>` `.xml` (`parse_pubmed_efetch_xml`).
- **SSRF-guarded literature connectors (`src/ingest/connectors.py`)**: Fetches arXiv Atom XML (`fetch_arxiv_papers`), EuropePMC JSON (`fetch_europepmc_papers`), and OpenAlex works JSON (`fetch_openalex_papers`, including `abstract_inverted_index` reconstruction and `cited_by_count`) over `https://` with non-public IP SSRF guards and a `10 MiB` response cap (`MAX_RESPONSE_BYTES`).
- **Deterministic verbatim verifier**: Rejects any extracted claim whose verbatim quote slice, p-value string, or sample size `n` does not match the source text verbatim; DOI verbatim presence is checked only when `Paper.doi_provenance` is `parsed` — connector-supplied and synthesized fallback DOIs are declared `connector_metadata`/`fabricated` and never treated as verbatim-verified (`verify_claim_verbatim`).
- **Optional LLM claim extraction (`src/ingest/providers.py`, `src/scigraph/llm_config.py`)**: An injectable `ClaimExtractor` seam lets an OpenAI-compatible provider (hosted API or local Ollama/LM Studio) *propose* claims upstream of the same deterministic verbatim gate — the regex extractor remains the default and every proposal must still resolve to verbatim spans. External endpoints are fail-closed behind a per-workspace egress opt-in (`workspace egress-opt-in`, audited); loopback endpoints need neither a key nor opt-in.

### 2. Claim Graph & Canonicalization
- **Verified graph boundary (`src/graph/claim_graph.py`)**: Stores verified papers and claims, rejects unverified claims at the boundary, and builds `SUPPORTS`, `REPLICATES`, `CONTRADICTS`, and `QUALIFIES` edges across papers sharing normalized `(intervention, outcome)` pairs.
- **Evidence scoring & consensus (`src/graph/scoring.py`)**: Scores claims into `HIGH` / `MODERATE` / `PRELIMINARY` evidence tiers (`score_claim_evidence`) and aggregates directional consensus per `(intervention, outcome)` topic (`compute_topic_consensus`).
- **Non-destructive canonicalization (`src/graph/canonicalizer.py`)**: Normalizes `ClaimTuple` intervention, condition, and outcome aliases via `EntityCanonicalizer` (`DEFAULT_SCIENTIFIC_ALIASES`) while preserving verbatim `EvidenceSpan` offsets and surfacing multi-surface-form clusters (`find_canonical_clusters`).

### 3. Symbolic Contradiction & Regime/Power Solver
- **Unsatisfiable core isolation (`src/solver/symbolic.py`)**: Maps claim effect directions into discrete constraints (`{-1, 0, +1}`) and isolates unsatisfiable cores (`check_claim_set_satisfiability`, `detect_contradictions`).
- **Regime & power calibration (`src/solver/regime.py`)**: Computes quantitative physical/chemical regime deltas (`compute_regime_delta`) and proposes effect-size-calibrated `FalsifiableExperiment` designs (`propose_falsifiable_experiments`).
- **Experiment ROI & lab protocols (`src/solver/prioritizer.py`, `src/solver/protocols.py`)**: Ranks proposals via `prioritize_experiments` (`LOW` / `MEDIUM` / `HIGH` participant cost tiers) and generates 4-phase (`PRE_REGISTRATION`, `RANDOMIZATION`, `MEASUREMENT`, `STATISTICAL_ANALYSIS`) `ExperimentProtocol` sheets (`generate_experiment_protocols`, `render_protocols_markdown`).

### 4. Reporting & Diagrams
- **Multi-format reports (`src/scigraph/exporters.py`, `src/scigraph/explorer.py`)**: Emits Markdown, JSON, OASIS SARIF v2.1.0 CI diagnostics, and an XSS-safe interactive HTML Claim-Graph Explorer with atomic `--output` writes.
- **Graph diagrams & references (`src/scigraph/diagrams.py`, `src/scigraph/diff.py`)**: Exports `ClaimGraph` conflicts to Mermaid (`export_mermaid_flowchart`) or Graphviz DOT (`export_graphviz_dot`), diffs baseline vs. current snapshots (`diff_claim_graphs`), and exports deterministic BibTeX (`export_bibtex`) or RIS (`export_ris`) bibliographies.

### 5. Multi-Tenant Workspaces
- **Isolated tenant stores (`src/scigraph/workspace.py`)**: `WorkspaceManager` isolates `(org_id, workspace_id)` tenants with slug and `is_relative_to` path-traversal guards, per-workspace `graph.db` SQLite stores, and append-only `audit.jsonl` logs.
- **Batch orchestration & webhooks (`src/scigraph/pipeline.py`, `src/scigraph/alerts.py`)**: Declarative `run_pipeline` orchestrator (`PipelineConfig` -> `PipelineSummary`) and SSRF-guarded Slack-compatible webhook notifications (`build_alert_payload`, `dispatch_webhook_alert`).

### 6. Provenance & REST/OpenAPI Server
- **Cryptographic provenance (`src/scigraph/provenance.py`)**: Builds (`build_provenance_manifest`) and verifies (`verify_provenance_manifest`) canonical SHA-256 and optional HMAC-SHA256 manifests over `ClaimGraph` papers, claims, and chained `audit.jsonl` logs.
- **Zero-dependency HTTP/OpenAPI server (`src/scigraph/server.py`, `src/scigraph/security.py`)**: `SciGraphApp` (`ThreadingHTTPServer`) with OpenAPI 3.1.0 schema (`/openapi.json`), constant-time Bearer-token RBAC (`AuthGate`, `load_token_policies`), thread-safe `SlidingWindowRateLimiter`, `2 MiB` body cap, `nosniff`/`no-store` headers, and workspace persistence (`POST /api/v1/verify?persist=true`).

---

## Installation & Configuration

SciGraph requires **Python 3.12+** and **Pydantic v2** (`>=2.9`).

```bash
# Install with uv (recommended)
uv sync --extra dev

# Or install with pip in a virtual environment
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

# Or install standalone with pipx (exposes the `scigraph` console script)
pipx install axiom-scigraph
```

### Configuration (`scigraph.toml`)

SciGraph loads optional project configuration from `scigraph.toml` in the working directory (or via `--path`). Both `[scigraph]`-table and top-level keys are supported and validated strictly by `SciGraphConfig`:

```toml
[scigraph]
default_store = "scigraph.db"
workspace_root = ".scigraph/workspaces"
default_org = "research-lab"
server_host = "127.0.0.1"
server_port = 8765
rate_limit = 120
rate_window_seconds = 60.0
# Optional ORCID sign-in (requires `scigraph serve --accounts`):
# orcid_client_id = "APP-…"          # from orcid.org/developer-tools
# orcid_client_secret = "…"          # only for confidential clients
# orcid_redirect_uri = "https://host/api/v1/auth/orcid/callback"
# orcid_member_base_url = "https://sandbox.orcid.org"   # sandbox only
# orcid_public_api_url = "https://pub.sandbox.orcid.org" # sandbox only
# Optional self-serve password reset (requires `scigraph serve --accounts`):
# password_reset_webhook_url = "https://hooks.example.com/scigraph-reset"
#   POSTs {"text": ..., "scigraph": {"kind": "password_reset",
#   "email": ..., "reset_token": "sgreset_…", "expires_in_seconds": 3600}}
#   to that HTTPS endpoint; point it at a mail gateway, chatops bridge, or
#   ticketing hook that forwards the token to the user. SSRF-guarded like
#   pipeline alert webhooks (public HTTPS + connect-time DNS pinning).
#   Reference bridge: `python scripts/password_reset_bridge.py` relays the
#   webhook to SMTP — see docs/ops/password-reset-bridge.md.
# Optional LLM claim extraction (`workspace ingest --extractor llm`,
# `watch --extractor llm`; needs `pip install 'axiom-scigraph[llm]'`):
# llm_model = "gpt-4o-mini"
# llm_base_url = "http://localhost:11434/v1"   # Ollama/LM Studio; loopback = local egress
# llm_api_key_env = "OPENAI_API_KEY"          # env var NAME holding the key, never the key
# llm_timeout_seconds = 60.0
```

Inspect the active configuration at any time:

```bash
scigraph config
scigraph config --path scigraph.toml --json
```

---

## CLI Quickstart

Run with `scigraph <subcommand>` (or `PYTHONPATH=src .venv/bin/python -m scigraph.cli <subcommand>`).

```bash
# Version & system diagnostics
scigraph --version
scigraph doctor --json

# Configuration inspection
scigraph config --json

# 30-paper benchmark & verification
scigraph benchmark --json
scigraph verify --input path/to/corpus/

# Reporting (markdown, html, sarif, json)
scigraph report --input path/to/corpus/ --format html --output scigraph-studio.html
scigraph report --input path/to/corpus/ --format sarif --output scigraph.sarif --fail-on-contradictions
scigraph report --input path/to/corpus/ --format html --open   # render + open in browser

# Guided demo & live directory watching (stdlib polling, not inotify)
scigraph demo --workspace .scigraph-demo
scigraph watch ./inbox --root .workspaces --org acme --workspace cardio
scigraph watch ./inbox --root .workspaces --org acme --workspace cardio --once

# Store/workspace health dashboard (read-only)
scigraph status --root .workspaces --json
scigraph status --store scigraph.db

# Persistent ingestion, querying & graph diffing
scigraph ingest path/to/corpus/ --store scigraph.db
scigraph query --store scigraph.db --intervention "metformin" --direction increases --json
scigraph diff --baseline baseline.db --current scigraph.db --json

# Consensus scoring, canonicalization, prioritization & lab protocols
scigraph consensus --store scigraph.db --json
scigraph canonicalize --store scigraph.db --json
scigraph prioritize --store scigraph.db --json
scigraph protocols --store scigraph.db --output protocols.md

# Diagrams & reference export
scigraph diagram --store scigraph.db --format mermaid --output graph.mmd
scigraph diagram --store scigraph.db --format graphml --output graph.graphml
scigraph export-refs --store scigraph.db --format bibtex --output refs.bib

# Multi-tenant workspaces
scigraph workspace init --root .workspaces --org acme --workspace cardio --name "Cardio Workspace"
scigraph workspace ingest --root .workspaces --org acme --workspace cardio --input path/to/corpus/
scigraph workspace audit --root .workspaces --org acme --workspace cardio
scigraph workspace export-bundle --root .workspaces --org acme --workspace cardio --output bundle/
scigraph workspace remove-paper --root .workspaces --org acme --workspace cardio --paper-id paper-001 --json
scigraph workspace adjudicate --root .workspaces --org acme --workspace cardio --signature "drugx|fatigue|reaction time|decreases+increases|direct_direction_conflict" --verdict dismiss --actor reviewer-1
scigraph workspace adjudications --root .workspaces --org acme --workspace cardio

# LLM claim extraction (optional; see "LLM claim extraction" below)
scigraph workspace ingest --root .workspaces --org acme --workspace cardio --input path/to/corpus/ --extractor llm
scigraph workspace egress-opt-in --root .workspaces --org acme --workspace cardio   # required once for external providers
scigraph watch ./inbox --root .workspaces --org acme --workspace cardio --extractor llm

# Literature connectors, provenance, batch pipeline & webhook alerts
scigraph fetch --source arxiv --query "metformin longevity" --output arxiv.json
scigraph provenance build --store scigraph.db --output manifest.json
scigraph provenance verify --store scigraph.db --manifest manifest.json
scigraph pipeline --input path/to/corpus/ --store scigraph.db --report-dir reports/
scigraph alert --store scigraph.db --json

# Local HTTP / OpenAPI 3.1.0 server
scigraph serve --store scigraph.db --host 127.0.0.1 --port 8765
```

### LLM claim extraction (optional)

The default extractor is deterministic regex — zero egress, fully reproducible, but it only finds claims phrased in the patterns it knows. Real-world corpora (arXiv/EuropePMC abstracts, internal PDFs) often need a language model to surface claims at all.

`--extractor llm` on `workspace ingest` and `watch` swaps in an OpenAI-compatible provider configured in `scigraph.toml`:

```toml
[scigraph]
llm_model = "gpt-4o-mini"                    # or any OpenAI-compatible model id
llm_base_url = "http://localhost:11434/v1"   # optional: Ollama, LM Studio, gateways
llm_api_key_env = "OPENAI_API_KEY"           # env var NAME holding the key
llm_timeout_seconds = 60.0
```

Safety properties are unchanged: the provider only *proposes* claims, and every proposal must still resolve to a verbatim span in the source text and pass the deterministic verifier — fabricated quotes are rejected exactly as before. Install the optional SDK with `pip install 'axiom-scigraph[llm]'`.

Extraction quality is model-dependent. The verifier is deliberately strict — every tuple field must appear verbatim inside the evidence span and direction must be supported by a closed cue lexicon — so small or weak local models (e.g. `medgemma:4b`) frequently produce proposals that are correctly rejected. Hosted frontier models and capable mid-size instruct models (`gpt-4o-mini`, `qwen2.5-7b-instruct`, `llama-3.1-8b-instruct` via Ollama) give substantially better yield. Provider failures are isolated per paper: one bad response never aborts the batch, and failures are reported in the ingest summary (`provider_failures` in `--json` output).

Egress is fail-closed (D12): a loopback `llm_base_url` (Ollama, LM Studio) is `local` and needs no opt-in; any other endpoint is `external` and ingest refuses it until the workspace records an opt-in:

```bash
scigraph workspace egress-opt-in --root .workspaces --org acme --workspace cardio
```

The opt-in is per-workspace, audited (`egress_opt_in` events in `workspace audit`), and revocable with `--disable`. The single-store `ingest`/`pipeline`/`serve` paths intentionally stay on the regex extractor — there is no workspace scope to attach an egress decision to.

### HTTP / OpenAPI Server Endpoints

| Method & Path | Description |
| --- | --- |
| `GET /` | Interactive HTML Claim-Graph Explorer (WCAG 2.1 AA) |
| `GET /health`, `HEAD /health` | Liveness and store status check |
| `GET /metrics` | Server and graph operational metrics |
| `GET /openapi.json` | OpenAPI 3.1.0 specification |
| `GET /api/v1/papers` | List papers in the graph (`?paper_id=`, `?include_full_text=`) |
| `GET /api/v1/claims` | Query verified `ScientificClaim` records |
| `GET /api/v1/contradictions` | List detected `ContradictionPair` conflicts |
| `GET /api/v1/consensus` | Compute topic-level directional consensus and claim scores |
| `GET /api/v1/prioritize` | Rank falsifiable experiment proposals by ROI |
| `GET /api/v1/audit` | Read workspace audit events |
| `GET /api/v1/adjudications` | List contradiction adjudication records (reader+) |
| `POST /api/v1/adjudications` | Create an adjudication (`uphold`/`dismiss`/`split`; adjudicator+ role) |
| `GET /api/v1/report` | Generate structured contradiction & experiment report |
| `POST /api/v1/verify` | Verify submitted papers/claims (`?persist=true` with workspace binding) |
| `DELETE /api/v1/papers/{paper_id}` | Remove a paper and its claims from the bound workspace |

### MCP Server (optional extra)

SciGraph exposes an [MCP](https://modelcontextprotocol.io) tool surface so agents can call verify/query/report/adjudicate natively. It adapts the same `SciGraphApp` dispatch as the REST server — identical authz and validation — and requires the optional extra:

```bash
pip install 'axiom-scigraph[mcp]'   # core install stays stdlib + pydantic only
```

```bash
# stdio transport (local agent launch; see auth note below)
scigraph mcp --store scigraph.db

# streamable-http transport (per-call Bearer token required with --tokens)
scigraph mcp --transport streamable-http --tokens policies.json --host 127.0.0.1 --port 8766 \
    --workspace-root ./workspaces --org acme --workspace main
```

Tools: `scigraph_health`, `scigraph_list_claims`, `scigraph_list_papers`, `scigraph_get_paper`, `scigraph_contradictions`, `scigraph_consensus`, `scigraph_prioritize`, `scigraph_report`, `scigraph_adjudications`, `scigraph_audit`, `scigraph_adjudicate` (adjudicator+ role), `scigraph_verify_papers` (ingestor+ role for `persist=true`).

**Auth boundary:** stdio carries no per-call `Authorization` — it is a local trust boundary; supply a static token via `--bearer-token`/`--bearer-token-file` or `SCIGRAPH_MCP_BEARER_TOKEN(_FILE)` when `--tokens` policies are configured (otherwise calls fail closed with 401). Streamable HTTP requires a per-call `Authorization: Bearer` header validated against the same token policies; non-loopback binds require `--tokens`. Full threat model: [`docs/adr/011-mcp-surface.md`](docs/adr/011-mcp-surface.md).

### Deployment & Security

- **Containerization**: Build and run with [`Dockerfile`](Dockerfile) and configure environment variables using [`.env.example`](.env.example).
- **Security Policy**: See [`SECURITY.md`](SECURITY.md) for vulnerability reporting and hardening guidance.

---

## Reproducible Benchmark Metrics

Measured on Python 3.12 across the 30-paper benchmark corpus (`src/evals/benchmark.py`), including 5 open-access arXiv and PubMed two-column PDF streams (`src/ingest/open_access_corpus.py`) and 150 adversarial decoy claims containing fabricated DOIs, p-values, sample sizes, and quote spans:

| Metric | Target Threshold | Measured Result | Verification |
| --- | --- | --- | --- |
| Structured claim-tuple extraction F1 | >= 0.85 | **1.0000** (60 TP, 0 FP, 0 FN) | `test_30_paper_benchmark_exceeds_acceptance_thresholds` |
| Fabricated DOIs accepted | 0 | **0** (30 / 30 fabricated DOI decoys rejected) | `test_deterministic_verifier_rejects_fabricated_doi_p_value_and_sample_size` |
| Fabricated p-values accepted | 0 | **0** (120 / 120 fabricated p-value, sample-size, and span decoys rejected) | `test_30_paper_benchmark_exceeds_acceptance_thresholds` |
| End-to-end 30-paper pipeline latency (median) | Deterministic local run | **3.415 ms** (range 2.793 to 4.120 ms across 7 runs) | Bound by regex tokenization and Pydantic v2 validation on 1 core |

Fabricated-DOI rejection works by provenance, not by checking synthesized text against itself: papers carry `doi_provenance` (`parsed` / `connector_metadata` / `fabricated`), the verbatim DOI check runs only on genuinely parsed text, and any DOI in the reserved `10.0000/*` fallback namespace is force-marked `fabricated`. Decoy claims are rejected on claim-vs-paper DOI mismatch regardless of the paper-level check.

Regenerate locally and run the full quality gate:

```bash
.venv/bin/ruff check src tests
.venv/bin/mypy --strict src tests
.venv/bin/pytest -v
PYTHONPATH=src .venv/bin/python -m scigraph.cli benchmark
```

---

## Contributing & License

- **Contributing**: See [`CONTRIBUTING.md`](CONTRIBUTING.md) for development setup, coding standards (`ruff`, `mypy --strict`, `pytest`), and PR guidelines.
- **Changelog**: See [`CHANGELOG.md`](CHANGELOG.md) for release history.
- **Architecture Decision Records**: See [`docs/adr/`](docs/adr/) for design rationale (`001` through `007`).
- **License**: Released under the [MIT License](LICENSE).
