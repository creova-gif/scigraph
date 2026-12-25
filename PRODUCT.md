# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

All audiences share the surfaces: research teams and labs evaluating LLM extraction trustworthiness, individual researchers checking claims in papers, infrastructure/admin operators running `scigraph serve` for their institution, and prospective customers assessing the product for an eval license.

## Product Purpose

SciGraph is the reasoning memory layer for R&D labs: a local-first scientific knowledge graph that captures why experiments failed and pivoted. It builds a research graph from papers, extracts claims with verbatim span binding, detects contradictions, proposes falsifiable experiments, and tracks replication runs with their outcomes — so the record shows not just what was published but what the lab tried, what failed, and why it moved on. Success means a visitor understands the verification mechanism and an operator can run a trusted multi-tenant workspace.

## Positioning

Reasoning memory for R&D labs, with receipts: every extracted claim binds to a verbatim source span with DOI provenance tiers, contradictions surface UNSAT cores, experiment runs keep outcomes and evidence so failures and pivots stay in the record, and ambiguous cases go to a review queue rather than being silently resolved. A neighboring product cannot truthfully copy the verbatim-binding + audit-trail mechanism without rebuilding the verification pipeline.

## Operating Context

Local-first Python CLI (`scigraph fetch/verify/serve/account`) plus a served web app and a static marketing site deployed to GitHub Pages. Operators run `scigraph serve` (bound or routed multi-tenant mode per ADR-018) and authenticate via tokens or password accounts with optional ORCID sign-in.

## Capabilities and Constraints

Confirmed functionality: paper fetch (arXiv, EuropePMC with `--references` JATS DOI enrichment), claim extraction with verbatim binding, contradiction detection, experiment proposals + replication-run tracking, author/citation entity resolution (ADR-017), needs-review queue, watches, audit log, benchmark corpus, accounts + sessions + ORCID auth, routed multi-org workspaces.

Durable constraints (confirmed equally weighted): **trust & receipts** — the brand is rigorous and auditable; and **local & private** — local-first, self-contained, no cloud dependency.

## Brand Commitments

Name: SciGraph (`axiom-scigraph` on PyPI). Existing outlined-vector brand assets in `docs/design/collateral/` and `site/` establish the visual identity; design tokens documented in `docs/design/SCIGRAPH_DESIGN_TOKENS.json` and `docs/design/SCIGRAPH_ACCESSIBILITY.md`.

## Evidence on Hand

30-paper benchmark corpus bundled in `src/evals/benchmark.py`; real connector data paths (arXiv, EuropePMC); shipped collateral SVGs under `docs/design/collateral/`; site pages under `site/` (index, docs, pricing, changelog, security, research-log, careers, contact, legal, signin, 404).

## Product Principles

- Show the receipt, not the promise — surfaces should expose verification mechanics.
- Local-first ownership — nothing requires a cloud account or external service to work.
- Fail closed — ambiguity surfaces for review rather than being silently resolved.
- Rigor over decoration — the design should feel auditable, precise, and trustworthy.
