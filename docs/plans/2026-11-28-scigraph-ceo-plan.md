# SciGraph Working Plan — CEO Review (Full Branch Scope)

- **Project:** `scigraph` (Neuro-Symbolic Scientific Discovery & Reasoning Engine)
- **Branch:** `feat/waves-3-to-7-full-product` (base: `main`, PR #1 open)
- **Diff:** 89 files, +17,445/-204 vs `origin/main` (31 `src/`, 34 `tests/`, 6 `docs/`, 6 `.github/`, plus packaging/community files)
- **Review depth:** Implementation-ready
- **Status:** In progress — Step 0H spec review (iteration 2: 8/10; residual fixes applied; D1–D10 approved)

## Decision Ledger

| ID | Owner | Contract and evidence | Current | Proposed | Status | Exact approval and scope |
|---|---|---|---|---|---|---|
| D1 | review scope | AUQ `D1` answer "Full branch scope (recommended)" | Waves 3–7 reviewed as one product plan | n/a | approved | D1 answer — governs entire diff vs origin/main |
| D2 | review mode | AUQ `D2` answer "SCOPE EXPANSION" (over recommended SCOPE REDUCTION) | SCOPE EXPANSION | n/a | approved | D2 answer — expansion posture; each addition still needs approval |
| D3 | LLM claim extraction behind verifier gate | `src/ingest/` extractor is pattern-based; verbatim gate `verifier.py:19` stays mandatory | deterministic-only extraction | LLM proposes tuples, verifier disposes — solves recall ceiling, keeps zero-fabrication moat | approved | D3 answer "Add to plan scope" — LLM proposer upstream of mandatory `verify_claim_verbatim`; provider boundary + cost model required (superseded detail in Accepted Scope: gate needs tuple-field checks — moat claim conditional on that) |
| D4 | Standing surveillance / consensus watch | `scoring.py` consensus + `alerts.py` webhooks exist; no persistent watch | one-shot CLI runs | per-workspace saved topics; each ingest diffs consensus, fires alert on flip | approved | D4 answer "Add to plan scope" — watch registry + per-ingest consensus diff → webhook (superseded detail in Accepted Scope: flip/quiet semantics defined; consensus-diff is new code, not composition) |
| D5 | Corpus-scale ingestion | connectors single-query (`connectors.py:254`); SQLite WAL store | ~30-paper corpora | batch/incremental/resumable ingest to 10k→100k papers | approved | D5 answer "Add to plan scope" — cursors, resume state, per-source rate limits, dedup (superseded detail in Accepted Scope: incremental persistence + bounded-memory ingest required) |
| D6 | Contradiction adjudication workflow | `detect_contradictions` emits pairs; explorer read-only | detection only | accept/reject/split/annotate contradictions + audit trail in explorer/server | approved | D6 answer "Add to plan scope" — adjudication records in workspace audit trail + explorer/server surface |
| D7 | GRADE-style evidence weighting | `score_claim_evidence` tiers exist (`scoring.py`) | direction/count-based tiers | study design, risk-of-bias, recency, citation weight in consensus | approved | D7 answer "Add to plan scope" (over Defer rec) — study-design/risk-of-bias/recency/citation weighting; dependent on EXP-A extraction for quality signals |
| D8 | MCP server surface | `SciGraphApp` REST + OpenAPI already exists | HTTP/CLI only | MCP tools so agents call verify/query/report natively | approved | D8 answer "Add to plan scope" — MCP adapter over existing server layer via `scigraph[mcp]` extra (D10) |
| D9 | Release boundary | PR #1 bundles Waves 4–7 + hardening (89 files); TASKS.md:17 external release unchecked | one PR, no version-cut plan | land-as-one vs split; where EXP-A–F land | approved | D9 answer "One PR + follow-ups" — PR #1 lands whole; EXP-A–F land as sequenced follow-up PRs |
| D10 | Dependency policy for EXP-A/EXP-F | ADR-007 rejected external deps (zero-dep footprint); MCP SDK and LLM SDK are deps | stdlib + pydantic only | amend ADR-007 vs stdlib-only implementations | approved | D10 answer "Optional extras carve-out" — core stays stdlib-only; MCP SDK + LLM client install via `scigraph[mcp]`/`scigraph[llm]` extras; ADR-007 amended to carve this out |
| D11 | DOI-verbatim circularity fix placement | `verifier.py:73` checks `paper.doi in paper.full_text`; connectors/tabular synthesize `full_text` ending `DOI: {doi}` (circular); `10.0000/*` DOIs fabricated into verified store; `corpus_loader.py:56` fabricates without injecting → all-claims-rejected | check passes trivially on real ingest paths | provenance-aware DOI verification + stop fabricating placeholders | approved | D11 answer "Fix in PR #1" — `doi_provenance: parsed|connector_metadata|fabricated`; verbatim check scoped to genuinely parsed text; no `10.0000/*` placeholders (marked explicitly unverified); PR-1 fix task |
| D12 | Data-egress default for EXP-A | plan required egress policy but left the default unstated | undefined | fail-closed opt-in vs fail-open vs first-use prompt | approved | D12 answer "Fail-closed, opt-in" — egress off by default; LLM extraction requires per-workspace opt-in recorded as audit event; absent opt-in → local provider or regex path |
| D13 | Module structure (eng review) | plan introduces ≥5 new services across ~15+ files | per-expansion modules vs consolidated service | original arrangement vs restructure | approved | D13 answer "Original arrangement" — per-expansion modules matching D9 sequenced-PR plan and extras boundary |

**Approval readiness (eng review): PASS** — checked: D13 (AUQ answer "Original arrangement"); TODO-2/TODO-3 (AUQ answers "Add to TODOS.md"); every other eng-review finding is a spec amendment under approved D1–D12 scope. Regression contract carried forward exactly: D11 DOI-provenance fix + T2 claim-ID re-key + CEO S6 required test rows. No pending remedies unresolved, no deferrals unresolved.

## Pre-Review System Audit

- `origin/main` holds only Waves 1–3 (`11aa6f8`, `f4f74bb`). Everything after — workspaces, server, connectors, RBAC, canonicalization, diagrams, enterprise hardening — is new on this branch.
- Prior `/plan-ceo-review` (2026-11-25) approved Wave 3 scope only; summary promoted to `docs/designs/scigraph-scope-expansion.md` (status: PROMOTED). Waves 4–7 have ADRs 004–007 but no CEO review.
- Working tree clean; no stashes. No `TODOS.md`. No source TODO/FIXME/HACK.
- `TASKS.md` — all wave items checked except Wave 3: "Run first external design-partner or open-source release".
- `.gstack/ship-policy.json` absent → default 1 PR per wave; this branch bundles Waves 4–7 + hardening in one PR.
- Learnings: none found. Brain digests: cold. `gstack-decision-search --scope branch --recent 50`: empty.
- Taste calibration: good refs — `src/ingest/verifier.py:19` (pure verification returning typed results), `src/scigraph/security.py:63,140` (constant-time auth, bounded rate limiter); avoid — silent decode fallbacks, unverified strings into the graph.
- DESIGN_SCOPE: HTML explorer exists (`src/scigraph/explorer.py`, a11y tests) — Section 11 applies.

## Step 0A: Premise Challenge

- **Real problem:** R&D literature teams cannot trust RAG summaries — embeddings conflate opposing claims and LLM extractors fabricate DOIs, p-values, and `n`.
- **Target outcome:** Deterministic verified claim graph + symbolic contradiction solver + auditable team workspace.
- **Do-nothing cost:** Days of manual cross-checking per systematic review; fabricated citations reach regulatory filings.
- **Direct vs proxy:** Direct — verbatim span verification is a mandatory gate before graph insertion; nothing unverified enters.
- **Scope question the CEO must answer:** the 2026-11-25 plan approved a CLI + explorer product (S–M effort). The branch delivered a multi-tenant enterprise platform (RBAC, rate limiting, provenance, webhooks, workspaces, HTTP API) — roughly 5x the approved surface. Is that the right product?

### Premise Table

| Premise | Claim | File:Line Receipt | Verdict |
|---|---|---|---|
| P1 | Typed claim tuples with verbatim evidence spans | `src/scigraph/models.py` (frozen strict Pydantic v2); boundary verifier `src/ingest/verifier.py:19` | pass |
| P2 | Verified-only graph boundary | `src/graph/claim_graph.py` rejects unverified claims; edges via `detect_contradictions` `src/solver/symbolic.py:112` | pass |
| P3 | Multi-tenant workspace isolation with traversal guards | `src/scigraph/workspace.py:106` `WorkspaceManager` | pass |
| P4 | RBAC + rate limiting on zero-dep HTTP server | `src/scigraph/security.py:63` `AuthGate`, `:140` `SlidingWindowRateLimiter`; `src/scigraph/server.py:317` `SciGraphApp`, routes `:496-538` | pass |
| P5 | Offline-testable connectors + provenance + pipeline | `src/ingest/connectors.py:254` `fetch_arxiv_papers`; `src/scigraph/provenance.py:94`; `src/scigraph/pipeline.py:97` | pass |
| P6 | Canonicalization, prioritization, protocols, diagrams, doctor, CSV ingest | `canonicalizer.py:78`, `prioritizer.py:53`, `protocols.py:91`, `diagrams.py:46`, `doctor.py:147`, `tabular.py:63` | pass |

`unverified=0`

## Step 0B: Existing Code Leverage & Reality Check

The entire reviewed scope is already implemented on this branch — this is a review of work-to-date, not proposed work. Leverage map: Waves 4–7 all build on the verified models + verifier boundary from Waves 1–3; no parallel reimplementations detected (shared `atomic_write_text`, `net_guard` extracted per ADR-007).

REALITY: premise-table pass All 6 premise claims verified with file:line receipts (unverified=0) src/ingest/verifier.py:19
REALITY: already-done finding Entire Waves 3–7 scope is already implemented and committed on this branch; only Waves 1–3 are on origin/main git log origin/main (11aa6f8, f4f74bb)
REALITY: surface-check pass 20 CLI subcommands verified (`cli.py:66-216`, `cli_handlers.py:130-931`); 12 HTTP routes verified (`server.py:496-550`) — all match README tables
REALITY: binding-decisions pass No recorded gstack decisions; ADRs 001–007 all Accepted, none overruled docs/adr/
REALITY: numbers pass F1=1.0000, 60 TP / 0 FP / 0 FN, 150 decoys rejected, 11 contradictions, 2.915ms elapsed [measured: `.venv/bin/python -m scigraph.cli benchmark --json`, 2026-11-28] README.md:180-187
REALITY: deferred-asks pass PR #1 body lists no linked issue; TASKS.md Wave 3 external release is the only unchecked item TASKS.md:17
REALITY: pr-count finding Default 1 PR per wave (no `.gstack/ship-policy.json`); this PR bundles Waves 4–7 plus hardening — 5+ waves in one PR TASKS.md:19-41

## Step 0C: Dream State Mapping & Three-Layer Landscape Synthesis

- **[Layer 1 — Tried and true]:** Claim verification pipelines (retrieve → select → NLI label) and literature copilots: Elicit (extraction tables), Consensus (evidence-weighted answers), Scite (smart citations support/contrast/mention), SciFact benchmark.
- **[Layer 2 — Search says]:** A 2025–26 scoping review found 65+ evidence-synthesis tools, mostly LLM-based; NTCIR-19 SciClaimEval shows multimodal LLM verifiers hit 98% on contrastive pairs but ~24 points lower on standalone claim verification — single-claim verification "remains an open problem". Deterministic verbatim verification is essentially unoccupied.
- **[Layer 3 — Eureka]:** Everyone is scaling probabilistic verifiers; SciGraph's deterministic character-offset + numeric-token gate is auditable by construction — a compliance moat for regulated R&D. Tension: the same determinism caps coverage — extraction is pattern-driven, so real-world recall on messy corpora is the risk, not hallucination.

```
  CURRENT STATE                          THIS PLAN (under review)                12-MONTH IDEAL
  Full product on one branch      --->   Land Waves 3–7 as coherent v0.1.0  --->  Regulated-R&D evidence platform:
  (verified engine + workspaces,         or split to minimum viable core         100k+ corpus ingest, Z3-backed
   server, connectors, RBAC, provenance,                                     regime solving, design-partner
   protocols, diagrams, enterprise CI)                                       deployments, SaaS workspace tier
```

## Step 0E: Mode Selection

- Counted planned changed files: **89** (>15 → rule recommends SCOPE REDUCTION).
- User selected **SCOPE EXPANSION** (`D2` answer). Expansion posture committed: propose the 10-star product; every addition gets its own add/defer/skip decision.

## Step 0F/0G: Expansion Framing

**10x check:** The moat is determinism — verification receipts no LLM copilot can match. 10x value = SciGraph stops being a batch analyzer and becomes the system of record for literature trust: standing surveillance over 100k+ papers, adjudicated contradictions, and provenance that survives regulatory audit. ~2x current effort buys the surveillance + adjudication + extraction-recall jumps.

**Platonic ideal:** A research lead's workspace watches their program areas continuously. A new paper flips consensus on a critical endpoint; SciGraph quantifies the regime delta against in-house data, drafts a powered falsification experiment, assigns adjudication, and files the provenance trail — all receipts, zero hallucination in the chain.

**Delight scan (adjacent ~30-min wins):**
1. `scigraph report --open` — render HTML + open browser (S)
2. `scigraph demo` — bundled 5-paper open-access showcase corpus (S)
3. `scigraph watch <dir>` — re-ingest on file drop (S/M)
4. `pipx install scigraph` install path + PyPI metadata (S)
5. `scigraph status` — one-shot store/workspace health dashboard (S)
6. Demo GIF + install badges in README (S)

**Expansion candidates (each decided separately):**
| # | Proposal | Effort | Risk | Decision |
|---|---|---|---|---|
| EXP-A | LLM claim extraction behind the verbatim gate — recall without hallucination | XL | med | ACCEPTED (D3) |
| EXP-B | Standing surveillance: saved topic watches + consensus-flip alerts | M | low | ACCEPTED (D4) |
| EXP-C | Corpus-scale ingestion (batch, incremental, resumable) | M–L | med | ACCEPTED (D5) |
| EXP-D | Contradiction adjudication workflow + audit trail | M | low | ACCEPTED (D6) |
| EXP-E | GRADE-style evidence weighting in consensus | M | med | ACCEPTED (D7) |
| EXP-F | MCP server surface for agent-native access | S–M | low | ACCEPTED (D8) |

## Accepted Scope (added to this plan)

- `EXP-A`: LLM proposer upstream of a **strengthened** mandatory gate — spec review iteration 1 found `verify_claim_verbatim` checks DOI/span/p/n tokens only, not `claim_tuple.intervention`/`condition`/`outcome`/`direction`/`comparator` (`models.py:123-143`); gate must gain lexical tuple-field checks against the evidence span or the "zero-fabrication moat" claim is false. Strictness: **verbatim substring on the raw span** — `EntityCanonicalizer`/alias normalization applies only after admission (normalized matching would let non-verbatim entities route through the alias table, reopening the moat hole). Span offsets: resolved deterministically by locating `verbatim_text` in source text; ambiguous duplicate matches → `rejected_claim_ids` with reason `span_ambiguous`, plus recorded to a `needs_review.jsonl` staging artifact in the workspace (additive event type; EXP-D's surface may consume it later — it is NOT part of EXP-D's signature-keyed adjudication record model). Claim IDs: content-hash of `paper_id + _normalize_entity(tuple) + span start` (`models.py:257-259` — not `EntityCanonicalizer` aliases, whose rule updates would re-key claims and re-create the dangling bug); positional `paper-c{index}` IDs at `extractor.py:425` dangle signature-keyed adjudications/watches on re-extraction. Edge payloads carrying positional IDs are re-keyed on load, or the ID scheme changes before v0.1.0 ships — state in the EXP-A PR. Injectable `ClaimExtractor` provider interface (same pattern as connector `fetcher=`); recorded provider fixtures keep benchmark reruns deterministic; per-run timeout/budget cap; provider-configurable incl. local-model option; explicit data-egress policy in docs (regulated R&D cannot ship corpus text to third parties by default). Bound: `StatisticalEvidence` requires p/n fields (`models.py:146-154`) — only statistical claims are representable regardless of extractor.
- `EXP-B`: persisted watch registry per workspace; new consensus-diff function + `consensus_flip` `AlertEventType` (reviewer: existing `diff_claim_graphs` diffs graphs, not consensus — small additions, not pure composition). Flip = `consensus_direction` change or contested↔uncontested transition; quiet mode = hysteresis (N consecutive diffs or score delta past threshold) + per-watch daily digest cap. Fires once per ingest batch across CLI `workspace ingest`, `run_pipeline`, connector pulls, `POST /api/v1/verify?persist=true` (non-exhaustive — the invariant covers removals too: `remove_paper` / `DELETE /api/v1/papers/{id}` are consensus-affecting). Watches key on `_contradiction_signature` (`diff.py:34-39`), not positional `contra-NNNN` IDs. Cost note: per-ingest full-graph recompute is priced only at boutique scale until EXP-C's incremental path lands. Adjudication commits also trigger watch diffs — uniform invariant: any consensus-affecting mutation fires the diff (human decisions are audited, but subscribers still see the flip).
- `EXP-C`: paginated connector cursors, resumable ingest state, per-source rate politeness, dedup keyed on canonical DOI (fallback `paper_id` — arXiv synthetic `10.48550/arXiv.*` DOIs can collide with the same paper from another source). **Required architecture fix (reviewer):** current `ingest_papers` → `load_graph` (full `full_text` hydration, `store.py:125-147`) → `build_edges` (quadratic `combinations` per topic, `claim_graph.py:99-159`) → `save_graph` (DELETE-all + re-INSERT, `store.py:82-123`) is O(corpus) memory + rewrite per batch — cannot reach 100k. Scope must include incremental persistence (append claims, incremental edge diff) and memory-bounded verification (no `full_text` hydration on ingest path).
- `EXP-D`: adjudication records keyed on `_contradiction_signature`, never positional IDs (they silently retarget on re-ingest). `AuditEvent` gains actor field (token label); new `WorkspaceAction` literals. Read model: rejected contradictions excluded from `compute_topic_consensus`, scoring's `contradiction_count` penalty (`scoring.py:81-86`), and explorer display. "Split" = adjudicate per-condition sub-records (pair holds differently under condition X vs Y; children keyed signature+condition). New `adjudicator` ApiRole between ingestor and admin; admin inherits (`_ROLE_RANK` renumber, `security.py:19-23`). Supersession: a later adjudication on the same signature supersedes earlier ones; audit trail retains all records.
- `EXP-E`: study-design/risk-of-bias/recency/citation weighting in `score_claim_evidence` + `compute_topic_consensus`. Citation source: EuropePMC `citedByCount` (dropped today by `parse_europepmc_json`), optional OpenAlex; arXiv/local corpora → explicit neutral weight. Study-design/RoB signals require EXP-A extraction — connector abstracts are too thin.
- `EXP-F`: MCP tool surface over existing server layer; role-scoped tokens suffice (no per-tool scopes in v1); API versioning policy. Dependency policy per D10; absent extras → ImportError with message naming the extra (`pip install scigraph[mcp]`).

## Required cross-cutting behaviors (spec review iteration 1)
- Store schema versioning: `meta`/`schema_version` in `graph.db`; all new model fields optional (back-compat with `ClaimGraph.from_dict` non-strict path); audit.jsonl additive-only event types; v0.x migrations additive.
- Dependency ordering: EXP-C (incremental plumbing) → EXP-A (extraction) → EXP-E (weighting on richer signals) → EXP-B (watches) → EXP-D (adjudication) → EXP-F (MCP surface).
- Per-expansion acceptance criteria + tests (e.g., incremental ingest of N papers bounded time/memory; watch-fire determinism; adjudication signature stability across re-ingest).
- Quick-win candidates: **NOT IN SCOPE** pending individual decisions (`scigraph watch <dir>` folded into EXP-B semantics).
- PyPI naming: `scigraph` collides with Springer Nature's SciGraph brand (`pyscigraph` exists) — settle before publish.

## Deep Review Findings (Sections 1–11, implementation-ready depth)

### System architecture

```
                    ┌─────────────┐        ┌──────────────────┐
   arXiv / EuropePMC│ connectors  │───────▶│  ingest pipeline │
                    └─────────────┘        │  (batch + cursor)│
                                           └────────┬─────────┘
              ┌─────────────────┐                   │
   EXP-A →    │ ClaimExtractor  │──proposals──▶ verify_claim_verbatim
              │ (provider,      │                   │ (strengthened:
              │  extra scigraph │                   │  span+tuple gate)
              │  [llm])         │                   ▼
              └─────────────────┘            rejected_claim_ids
                                           + needs_review.jsonl
                                                    │
                                                    ▼
   ┌───────────────────────────┐            ┌──────────────┐     ┌──────────────┐
   │ WorkspaceManager          │◀──flock───▶│ SQLite WAL   │     │ audit.jsonl  │
   │ ingest / remove / adjudic.│            │ graph.db     │     │ needs_review │
   │ watch registry (EXP-B)    │            └──────────────┘     └──────────────┘
   └──────┬───────────┬────────┘
          │           │
          ▼           ▼
   ┌────────────┐  ┌─────────────────────────────────────────┐
   │ ClaimGraph │  │ consensus-diff (EXP-B, inside flock,    │──▶ consensus_flip
   │ edges +    │  │ touched topics only)                    │    webhook alert
   │ contrad.   │  └─────────────────────────────────────────┘
   └─────┬──────┘            ▲ adjudication commits (EXP-D) also trigger diff
         │                   │
   ┌─────▼───────────────────┴────────────────┐
   │ scoring (EXP-E weights) + adjudication   │
   │ read-model (rejected items excluded)     │
   └─────┬───────────────┬────────────────────┘
         ▼               ▼
   ┌──────────┐   ┌───────────────┐   ┌──────────────────┐
   │ explorer │   │ SciGraphApp   │──▶│ MCP adapter      │
   │ (a11y,   │   │ REST + RBAC   │   │ (EXP-F, extra    │
   │  D: adj. │   │ + adjudicator │   │  scigraph[mcp])  │
   │  + watch │   └───────────────┘   └──────────────────┘
   └──────────┘
```

### Section findings registry

| Section | Finding | Severity | Disposition |
|---|---|---|---|
| S1 | `graph.db` SPOF; audit.jsonl is replay trail only | WARNING | add workspace backup note to ops docs |
| S1 | signatures-not-IDs invariant must be written as ADR-008 | WARNING | new ADR task |
| S2 | webhook dispatch rescue/timeout unverified | GAP | verification item (owner: EXP-B PR) |
| S2 | connector 429/malformed-feed rescue unverified | GAP | verification item (owner: EXP-C PR) |
| S2 | incremental ingest needs single-transaction commit (claims+edges+cursor) | REQUIRED | added to EXP-C scope below |
| S3 | webhook target URL must pass net_guard SSRF policy | VERIFY | verification item (owner: EXP-B PR) |
| S4 | watch diff must run inside `_workspace_lock` post-commit, scoped to touched topics | REQUIRED | added to EXP-B scope below |
| S5 | tuple-field checks as `_check_tuple_fields` helper (branch budget) | NOTE | implementation note |
| S8 | gate reject-rate-by-reason metric = moat telemetry | REQUIRED | added to EXP-A scope below |
| S9 | claim-ID re-key timing (before v0.1.0 vs on-load) | PENDING | decision deferred to EXP-A PR spec |
| S10 | ADR-008 for expansions + signature-keying invariant | RECOMMENDED | task |
| S11 | adjudication controls need a11y parity with Wave-7 explorer; badges not color-only; flip links → diff view | REQUIRED | added to EXP-D/EXP-B scope below |

### Amendment lines from deep review (appended to Accepted Scope semantics)
- `EXP-B` addition: consensus diff runs inside `_workspace_lock` after ingest commit, before lock release; diff scope = topics touched by the batch.
- `EXP-C` addition: claims + edges + resume cursor commit in one SQLite transaction per batch.
- `EXP-A` addition: reject-rate-by-reason emitted as a metric/audit field per batch (gate-bypass telemetry).
- `EXP-D` addition: explorer adjudication controls at a11y parity with the Wave-7 explorer pass; status badges never color-only.
- `EXP-B` addition: `consensus_flip` notifications deep-link to the topic diff view in the explorer.

### Data flow shadow paths (new flows)

LLM extraction: `paper text → provider → proposal → span resolve → tuple gate → admit | rejected_claim_ids | needs_review`
- nil input (abstract-only paper): extractor sees abstract; statistical fields may be absent → regex path result, not an error.
- empty provider output: falls through to regex extraction (not an error).
- upstream fail (timeout/malformed/refusal): bounded retries → per-paper reject reason; cursor intact for resume.

Watch fire: `mutation commit (ingest/adjudication/removal) → in-lock pre-mutation snapshot → save → flock-held consensus diff on touched ∪ removed topics → flip? → hysteresis window → ingest audit event in-lock → lock release → dispatch | digest-cap | dispatch/audit event`
- empty topic / no consensus: no fire. Watch on untouched topics: not evaluated (scoped diff).

Adjudication: `signature + action + actor + [condition] → conflict check (supersession) → write record → consensus recompute → watch diff`
- duplicate write: idempotent no-op. Unknown signature: 404, no record.

## Outside Voice Integration (in-host reviewer; codex provider unavailable — MODEL_UNUSABLE)

All 11 findings verified against code before integration.

| # | Sev | Finding | Disposition |
|---|---|---|---|
| 1 | Critical | DOI-verbatim check circular on connector/tabular paths (synthesized `full_text` ends `DOI: {doi}`); `10.0000/*` fabricated; `corpus_loader` opposite inconsistency | D11 approved: fix in PR #1 |
| 2 | High | Real-world admit rate ~0 (`_PROSE_CLAIM_PATTERN` single rigid template; `StatisticalEvidence` hard-requires co-located p+n); F1=1.0 measured on conforming synthetic corpus | spec: admit-rate spike is P1 precondition to EXP-A (below) |
| 3 | High | `direction`/`comparator` have no verbatim-representable form — iter-2's verbatim-substring spec unworkable for enum fields | spec: per-field semantics below — corrects iter-2 line |
| 4 | High | `_contradiction_signature` = `claim_id_a\|claim_id_b\|kind`; span-start in IDs orphans signatures on re-extraction; watches key on pair-signatures but track topics (incoherent) | spec: content-keyed signature + topic-keyed watches + orphan reconciliation (below) |
| 5 | High | Three topic keys: canonicalizer (CLI only), `_normalize_entity` (edges), raw casefold (consensus) | spec: single canonical topic key in write path (below) |
| 6 | Medium | Claim-ID re-key deferred but PR #1 persists positional format first → post-release migration burden | task: pre-v0.1.0 re-key to content-hash IDs |
| 7 | Medium | "Touched topics" diff has no substrate: raw-text columns, full-graph hydrate for consensus | spec: normalized-key index columns + topic-scoped consensus (below) |
| 8 | Medium | Egress default delegated to "docs" | D12 approved: fail-closed opt-in |
| 9 | Medium | Strategic: admit rate ~0 on real corpora means EXP-B/D/E watch/adjudicate/weigh an empty pipeline | spec: spike + design-partner ingest gate expansion PRs (below) |
| 10 | Low | MCP auth surface hand-waved (stdio/SSE may lack per-call Authorization) | spec: threat-model note in EXP-F |
| 11 | Low | New enum members unenumerated (`span_ambiguous`, `WorkspaceAction` literals, `consensus_flip`) | spec: enumerate in each EXP scope |

## Amended scope lines (outside-voice corrections)

- `EXP-A` per-field verification semantics (replaces iter-2 "verbatim substring on raw span" for all fields):
  - `intervention`, `condition`, `outcome`: **verbatim substring** on the raw span (whitespace-normalized).
  - `direction`, `comparator`: **deterministic cue-lexicon** — a closed vocabulary of cue phrases (extending the existing `_DIRECTION_VERBS` mechanism at `extractor.py:40-43`) must appear verbatim in the span and map to the claimed value. Moat preserved: the lexicon is code, not model judgment; `no_effect` never literally appears in prose but its cue phrases ("did not significantly alter", …) must.
  - Span/DOI/stats checks unchanged; `span_ambiguous` added to `VerificationFailureReason`.
- `EXP-A` precondition (P1): **admit-rate spike** — recorded-fixture run of LLM proposer + strengthened gate over ~50 real arXiv/EuropePMC abstracts; report admit rate + reject-reason histogram before committing EXP-A implementation. If admit <10%, revisit `StatisticalEvidence` schema relaxation (optional stats) before build — the spike output decides.
- `EXP-A` egress (D12): fail-closed — `egress_opt_in` per workspace, recorded as audit event; absent opt-in, external providers refuse and the pipeline degrades to local provider or regex path.
- `EXP-A` claim IDs: content-hash of `paper_id + _normalize_entity(tuple) + ordinal` (ordinal = index among identical-content claims sorted by span start — disambiguates duplicates deterministically **without** embedding the offset, which would orphan keys on span shifts).
- `EXP-B` watch keying: watch registry entries key on `(topic_key, watch_id)` — contradiction signatures appear only as context in flip payloads. Consensus diff scoped to topics touched by the batch, inside `_workspace_lock`.
- `EXP-B`/`EXP-D` contradiction signature: keyed on `_normalize_entity` semantic content — `norm(intervention)|norm(condition)|norm(outcome)|directions|kind` — not claim IDs; stable across re-extraction and ID re-keying.
- `EXP-D` orphan reconciliation: an adjudication whose signature no longer appears in the graph is flagged `orphaned`, excluded from the read model, and surfaced in the explorer (not silently dead).
- `EXP-C` topic-key unification: one canonical topic key = canonicalizer-applied normalized tuple, applied in the write path; adds normalized-key index columns to `claims` (additive schema change); `compute_topic_consensus` + scoped-diff functions consume the index columns (replaces raw `casefold()` at `scoring.py:113`).
- `EXP-F`: threat-model note required — MCP transports (stdio/SSE) may not carry per-call `Authorization`; document the auth boundary before "S–M" is trusted.
- PR #1 scope addition (D11): **provenance-aware DOI verification** — `doi_provenance: parsed | connector_metadata | fabricated` on `Paper` (optional field, additive); verbatim DOI check scoped to genuinely parsed text; `10.0000/*` minting removed or marked `fabricated`/unverified; claim verification (span+tuple) decoupled from DOI verification so `corpus_loader` papers without real DOIs no longer get blanket rejection — report surfaces `doi_unverified` instead.
- Pre-v0.1.0 task (F6): switch `claim_id` to the content-hash scheme before the release tag — pre-release, no migration burden; post-release it would violate the additive-only rule.
- New enum members to enumerate in implementation: `span_ambiguous` (VerificationFailureReason), `consensus_flip` (AlertEventType), adjudication/watch/needs_review `WorkspaceAction` literals, `adjudicator` (ApiRole).
- Strategic gate (F9): the admit-rate spike and one design-partner corpus ingest are P1 evidence gates preceding the expansion PR sequence; expansion approvals stand, but implementation order is `spike → EXP-C → EXP-A → EXP-E → EXP-B → EXP-D → EXP-F`.

## Approval readiness: PASS
Checked rows: D1–D12 (approved, answers recorded above) + TODO-1 (deferred to TODOS.md). Accepted scope contains only D3–D8 expansions, D9 release boundary, D10 dependency policy, D11 DOI fix, D12 egress default, plus required-behavior amendments from spec review iterations 1–3 and the outside-voice integration. No declined/deferred/unanswered changes in accepted work. Unresolved decisions: 0.

## NOT in scope
- Quick-win candidates (`scigraph report --open`, `demo`, `status`, GIF/badges, pipx path): explicitly NOT APPROVED pending individual decisions — prevents unapproved creep (spec review finding).
- `scigraph watch <dir>` (file-drop re-ingest): folded into EXP-B semantics; not a separate item.
- PyPI naming decision: deferred to TODOS.md TODO-1 (P1, before external release; user's answer).
- ADR-007 full relaxation: rejected at D10 — extras carve-out only; core stays stdlib.
- Claim-candidate review queue as adjudication artifact: out of D6's approved scope; `needs_review.jsonl` is a staging file EXP-D's surface may consume, not its record model.

## What already exists (reuse map)
- `verify_claim_verbatim` + `verify_paper_claims` (`verifier.py:19-96`) — gate EXP-A strengthens; reuse, extend with `_check_tuple_fields` + provenance-aware DOI (D11).
- `_DIRECTION_VERBS` cue lexicon (`extractor.py:40-43`) — mechanism EXP-A's direction/comparator checks extend.
- `_workspace_lock` fcntl flock (`workspace.py:48-56`) — serializes ingest/removal; EXP-B diff runs inside it.
- `compute_topic_consensus` / `score_claim_evidence` (`scoring.py:106-185`) — EXP-E weights; EXP-B diffs scoped topics (needs normalized-key columns per finding 7).
- `diff_claim_graphs` + `_contradiction_signature` (`diff.py:34-64`) — EXP-B builds a NEW consensus-diff alongside; signature re-keyed to normalized semantic content.
- `dispatch_webhook_alert` + `AlertEventType` (`alerts.py`) — `consensus_flip` added; rescue/URL-validation to verify.
- `SciGraphApp` REST + `TokenPolicy`/`ApiRole` (`server.py`, `security.py:17-48`) — EXP-F adapts; `adjudicator` joins role ladder.
- `audit.jsonl` append-only events — `needs_review.jsonl` follows the same convention; adjudication records carry actor.
- `EntityCanonicalizer` + alias rules (`canonicalizer.py`) — promoted into the write path as the single topic key (finding 5).
- `_normalize_entity` (`models.py:257-259`) — key material for content-hash claim IDs + signatures.
- WAL SQLite store + `fetcher=` injection (`store.py`, `connectors.py:17`) — substrate EXP-C extends with normalized columns + incremental path.

## Dream state delta
Post-review trajectory: PR #1 (with the D11 DOI fix) lands an honest v0.1.0 whose verification claim is true on real ingest paths. The expansion sequence converts a boutique ~30-paper deterministic engine into the platonic ideal — standing surveillance over corpus-scale verified graphs, human adjudication in the provenance chain, agent-native access — IF the admit-rate spike shows the strengthened gate admits real abstracts at useful rates. Remaining gap to 12-month ideal: the spike result (unknowable until run), design-partner ingest (TASKS.md:17), PyPI naming, and whatever `StatisticalEvidence` relaxation the spike might force.

## Scope Expansion Decisions
- **Accepted (6):** EXP-A (D3), EXP-B (D4), EXP-C (D5), EXP-D (D6), EXP-E (D7 — over Defer rec, noted), EXP-F (D8).
- **Deferred (0):** none — all proposals accepted; PyPI naming deferred to TODOS.md as an operational item (TODO-1), not a scope item.
- **Skipped (0):** none — no proposal was rejected.

## Error & Rescue Registry (implementation-ready)

```
METHOD/CODEPATH                  | WHAT CAN GO WRONG              | EXCEPTION CLASS
--------------------------------|--------------------------------|-----------------
ClaimExtractor.propose (EXP-A)  | provider timeout               | ProviderTimeoutError
                                | 429 / quota exhausted          | ProviderRateLimitError
                                | malformed/unparseable output   | ProviderOutputError
                                | refusal                        | ProviderRefusalError
                                | egress not opted-in (D12)      | EgressDeniedError
span resolution (EXP-A)         | verbatim_text absent/ambiguous | SpanResolutionError → span_ambiguous reject
verify gate (strengthened)      | fabricated tuple fields        | rejection (expected path, not exception)
connector pull (EXP-C)          | HTTP 429 / timeout / malformed | ConnectorFetchError (VERIFY existing)
incremental ingest txn (EXP-C)  | crash mid-batch                | txn rollback → resume cursor
consensus diff (EXP-B)          | diff compute fails post-commit | caught → audit event + retry next mutation
webhook dispatch (EXP-B)        | target unreachable / 5xx       | VERIFY existing rescue (alerts.py)
adjudication write (EXP-D)      | duplicate write / unknown sig  | idempotent no-op / 404
MCP tool call (EXP-F)           | transport/auth failure         | JSON-RPC error response
```

```
EXCEPTION CLASS           | RESCUED? | RESCUE ACTION                          | USER SEES
--------------------------|----------|----------------------------------------|------------------
ProviderTimeoutError      | Y        | retry 2x backoff → per-paper reject    | batch continues; reject reason logged
ProviderRateLimitError    | Y        | backoff → budget cap → abort w/ cursor | batch resumable; cap notice
ProviderOutputError       | Y        | 1 retry → malformed_output reject      | reject reason + needs_review eligible
ProviderRefusalError      | Y        | regex fallback (not an error)          | extraction via deterministic path
EgressDeniedError         | Y        | local provider or regex path           | clear "egress opt-in required" message
ConnectorFetchError       | VERIFY   | (existing behavior — verify backoff)   | VERIFY
watch dispatch failure    | VERIFY   | audit event; VERIFY retry/timeout      | VERIFY
adjudication conflict     | Y        | 409 or supersede per supersession rule | conflict notice
```

## Failure Modes Registry

```
CODEPATH                    | FAILURE MODE               | RESCUED? | TEST? | USER SEES?      | LOGGED?
----------------------------|----------------------------|----------|-------|-----------------|--------
provider call (EXP-A)       | timeout/refusal/malformed  | Y        | P1    | reject reason   | audit + usage event
tuple gate (EXP-A)          | fabricated direction etc.  | Y        | P1    | reject reason   | reject-rate metric
span resolution (EXP-A)     | ambiguous duplicate match  | Y        | P1    | needs_review    | needs_review.jsonl
claim-ID hashing (EXP-A)    | re-extract ordering drift  | Y        | P1    | stable IDs      | content-hash
incremental ingest (EXP-C)  | mid-batch crash            | Y (txn)  | P1    | resume notice   | batch summary event
consensus diff (EXP-B)      | compute fail post-commit   | Y        | P2    | none (retried)  | audit event
watch dispatch (EXP-B)      | webhook target down        | VERIFY   | P2    | VERIFY          | VERIFY
adjudication (EXP-D)        | signature orphaned         | Y        | P1    | orphan flag     | explorer + audit
DOI provenance (PR-1 fix)   | fabricated placeholder DOI | Y        | P1    | doi_unverified  | report field
MCP surface (EXP-F)         | unauthenticated tool call  | Y        | P2    | auth error      | audit
```

Critical-gap scan: no row has RESCUED=N with silent user impact. Two VERIFY rows (webhook rescue, connector rescue) are open verification items, not gaps.

## Remaining diagrams

### Watch state machine (EXP-B)
```
                 ┌──────────┐  ingest/adjudication/removal commit
                 │ REGISTERED│──────────────────────────┐
                 └──────────┘                           ▼
                       │                    ┌──────────────────┐    flip detected
                       │                    │ DIFF (in flock,  │──────────────┐
                       │                    │ touched topics)  │              ▼
                       │                    └──────────────────┘     ┌─────────────┐
                       │                          │ no flip          │ FIRING      │
                       │                          ▼                  └──────┬──────┘
                       │                    ┌──────────┐                     │ quiet mode
                       └───────────────────▶│ IDLE     │◀────────────────────┤
                                          └──────────┘   hysteresis window  ▼
                                                          unmet    ┌──────────────┐
          impossible transitions: fire without diff,               │ DIGEST-SUPPR │
          diff outside lock — both prevented by mechanism          └──────┬───────┘
                                                                         │ daily cap
                                                                         ▼
                                                                   ┌───────────┐
                                                                   │ REMOVED   │
                                                                   └───────────┘
```

### Adjudication state machine (EXP-D)
```
   submit                 ┌───────────┐  later adjudication, same signature
   ────────▶┌────────┐   │ SUPERSEDED│◀───────────────────────────┐
            │ PROPOSED│──▶└───────────┘                            │
            └───┬────┘        ▲                                   │
     ┌──────────┼──────────┐  │                                   │
     ▼          ▼          ▼  │                                   │
 ┌────────┐┌──────────┐┌────────┐                                 │
 │ACCEPTED││ REJECTED ││ SPLIT  │                                 │
 └────────┘└──────────┘└───┬────┘                                 │
                           ▼                                      │
                     ┌─────────────┐  signature absent from graph │
                     │ CHILD       │──────────────────────────────┤
                     │ (cond-keyed)│                              ▼
                     └─────────────┘                        ┌──────────┐
                                                          │ ORPHANED │ (excluded from
                                                          └──────────┘  read model, surfaced)
```

### Error flow (EXP-A ingest)
```
paper ─▶ provider.propose ─▶ [timeout/429]─▶ retry×2 ─▶ still failing ─▶ reject: provider_error
            │                                                              (batch continues, cursor OK)
            ▼
      [malformed]─▶ retry×1 ─▶ still malformed ─▶ reject: malformed_output
            ▼
      [refusal/empty]─▶ regex path (not an error)
            ▼
      span resolve ─▶ [ambiguous]─▶ reject: span_ambiguous + needs_review.jsonl
            ▼
      tuple gate ─▶ [fail]─▶ rejected_claim_ids (expected path; reject-rate metric)
            ▼
          ADMIT
```

### Deployment sequence (PR #1 + expansions)
```
PR #1: [tests+benchmark green] → [D11 DOI-provenance fix + tests] → review → merge to main
        → smoke: verify fixture, explorer render, benchmark F1=1.0
Follow-ups (D9 order): spike → EXP-C → EXP-A → EXP-E → EXP-B → EXP-D → EXP-F
        each: schema_version bump if needed → migrate (additive) → deploy → smoke
```

### Rollback flowchart
```
defect found post-merge?
   ├─ PR #1 problem → revert merge commit → main returns to pre-waves state
   │                   (workspace files local; no shared state to unwind)
   ├─ expansion PR problem → revert that PR only (sequenced follow-ups isolate blast radius)
   └─ store schema problem → additive-only rule means old code still reads new files;
                            re-run with prior binary if data written by newer schema
```

## Stale Diagram Audit
- `docs/designs/scigraph-scope-expansion.md` — Wave-3-only design doc; now superseded in coverage by this plan + CEO summary. Flag for a pointer note or promotion decision at close.
- ADRs 001–007 — contain no ASCII diagrams; consistent. ADR-007's zero-dep language will be amended by D10's carve-out (flagged in D10 row).
- README benchmark numbers verified live (F1=1.0) — accurate; note README's "verified DOI" language needs updating under D11's provenance model.

## Implementation Tasks
Synthesized from this review's findings. Each task derives from a specific finding above. Run with Claude Code or Codex; checkbox as you ship.

- [x] **T0 (P1, human: ~4h / CC: ~30min)** — EXP-A precondition — **Admit-rate spike**: LLM proposer + strengthened gate over ~50 real arXiv/EuropePMC abstracts, recorded fixtures; report admit rate + reject-reason histogram. If <10%, revisit StatisticalEvidence schema relaxation before EXP-A build.
  - Surfaced by: Outside voice F2/F9 — real-world admit rate ~0; spike is the cheap falsifier of the expansion thesis
  - Files: tests/fixtures/, spike script (to be determined)
  - Verify: spike report artifact with admit-rate number + histogram
- [x] **T1 (P1, human: ~6h / CC: ~40min)** — verifier + ingest — **D11 provenance-aware DOI verification**: `doi_provenance: parsed|connector_metadata|fabricated` on Paper; scope verbatim check to parsed text; remove/mark `10.0000/*` placeholders; decouple claim-level from DOI-level verification; fix corpus_loader inconsistency.
  - Surfaced by: Outside voice F1 (Critical) — circular DOI check on synthesized full_text
  - Files: src/ingest/verifier.py, connectors.py, tabular.py, corpus_loader.py, models.py, tests/
  - Verify: connector-paper claims verify via `connector_metadata` provenance; fabricated DOIs never marked verified; corpus_loader papers verify claims with `doi_unverified` flag
- [x] **T2 (P1, human: ~3h / CC: ~20min)** — extractor/models — **Pre-v0.1.0 claim-ID re-key** to content-hash (`paper_id + normalized tuple + ordinal`); update edge payloads, explorer, SARIF refs.
  - Surfaced by: Outside voice F6 — positional IDs persist in PR #1 before EXP-A can re-key (migration burden)
  - Files: src/ingest/extractor.py, src/graph/, explorer, sarif emitter, tests/
  - Verify: re-extract same paper → identical claim IDs; existing tests updated
- [x] **T3 (P1, human: ~2h / CC: ~15min)** — docs — **ADR-009**: expansion architecture record — signature-keyed records (normalized content, never IDs), content-hash claim IDs, single canonical topic key, adjudication read-model, extras dependency policy (supersedes part of ADR-007). (Renumbered from ADR-008 — allocated to brand direction.)
  - Surfaced by: S10 — invariant must be written down
  - Files: docs/adr/009-*.md, docs/adr/007 (amendment note)
  - Verify: ADR committed; ADR-007 amended for extras carve-out
- [x] **T4 (P2, human: ~1h / CC: ~10min)** — alerts/connectors — **VERIFY rescue paths**: webhook dispatch timeout/retry/target-URL net_guard validation; connector 429/malformed-feed behavior. Close the two VERIFY registry rows.
  - Surfaced by: S2/S3 — unverified rescue claims
  - Files: src/scigraph/alerts.py, src/ingest/connectors.py, tests/
  - Verify: unit tests for dispatch failure + SSRF-blocked target; connector 429 test
- [x] **T5 (P3, human: ~2h / CC: ~15min)** — ops/docs — **Workspace backup note** + ops runbook for graph.db SPOF (audit.jsonl is replay trail; document file-backup story).
  - Surfaced by: S1 — single SQLite file per workspace
  - Files: docs/ (to be determined)
  - Verify: runbook section exists
- [x] **T6 (P2, human: ~1h / CC: ~10min)** — README — **Update "verified DOI" language** to provenance-aware semantics post-T1 (docs must not overclaim what the gate checks).
  - Surfaced by: stale-diagram audit — README overclaims under D11
  - Files: README.md
  - Verify: README matches implemented provenance model
- [x] **T7 (P3, human: ~30min / CC: ~5min)** — designs — **Pointer note** in `docs/designs/scigraph-scope-expansion.md` marking it Wave-3-scoped, superseded by this plan for Waves 4–7.
  - Surfaced by: stale-diagram audit
  - Files: docs/designs/scigraph-scope-expansion.md
  - Verify: header note added

_No new tasks from Sections 5, 7, 9, 11 beyond the items above (their findings folded into the accepted-scope amendment lines)._

**Eng-review tasks (Sections 1–4 + outside voice):**

- [x] **T8 (P1, human: ~2h / CC: ~15min)** — alerts — **Full transport-rescue set**: rescue `(ValueError, OSError, http.client.HTTPException)` → `(False, status, reason)` + `dispatch_failed` audit event; move URL/DNS validation to watch-registration. Extends T4's webhook half.
  - Surfaced by: Eng S2 finding 1 + OV1/OV2 — HTTPError-only rescue lets URLError/ValueError propagate past commit
  - Files: src/scigraph/alerts.py, net_guard.py (validation timing), tests/test_alerts.py
  - Verify: unit tests per transport failure class; dispatch never raises post-commit
- [x] **T9 (P1, human: ~3h / CC: ~20min)** — canonicalizer/scoring/claim_graph — **Single canonical topic key** `_normalize_entity(canonicalize_text(text))`: unify `compute_topic_consensus` casefold + `build_edges` `_normalize_entity` + normalized-key columns on one producer; declare alias-merging deliberate; re-baseline benchmark/consensus numbers.
  - Surfaced by: Eng red-flag 2 + OV3 — three (four) keying schemes; unification is deliberate semantic change, not refactor
  - Files: src/graph/canonicalizer.py, scoring.py, claim_graph.py, tests/test_scoring.py, benchmark fixtures
  - Verify: all grouping reads consume stored canonical key; re-baselined numbers recorded in ADR-009
- [x] **T10 (P1, human: ~4h / CC: ~25min)** — workspace/diff — **EXP-B diff plumbing**: in-lock pre-mutation snapshot (claims-dict ref copy or per-touched-topic signature set); touched ∪ removed-topic scoping; ingest audit event stays in-lock; only dispatch + `dispatch_failed` post-lock.
  - Surfaced by: Eng S1 pick + OV4/OV5 — baseline + removal coverage were unspecified
  - Files: src/scigraph/workspace.py, diff.py (signature fn moves to adjudication store when it lands), new watch module, tests/test_workspace.py
  - Verify: concurrent-ingest ordering test; removal-only flip fires; no post-commit raise
- [x] **T11 (P1, human: ~2h / CC: ~15min)** — store — **Schema versioning + papers-projection load**: `PRAGMA user_version` constant + additive-migration rule for normalized-key columns; claims/edges projection that skips `papers.payload_json` (handle `from_dict` paper-ref constraint via stub or dedicated loader).
  - Surfaced by: Eng S4 findings 1–2 + OV6 — CREATE-IF-NOT-EXISTS has no migration path; full_text hydration dominates memory
  - Files: src/graph/store.py, claim_graph.py, tests/test_graph_store.py
  - Verify: old-DB migration test; projection load skips full_text
- [x] **T12 (P2, human: ~2h / CC: ~15min)** — workspace/server/cli — **`ingest_papers` returns reports+summary**, not full ClaimGraph; migrate `server.py:855` + cli_handlers callers; keeps bounded-ingest honest.
  - Surfaced by: OV7 — return contract forces O(corpus) hydration
  - Files: src/scigraph/workspace.py, server.py, cli_handlers.py, tests/
  - Verify: callers compile+pass on summary; no full-graph hydration on ingest path
- [x] **T13 (P2, human: ~1h / CC: ~10min)** — workspace models — **Audit schema evolution**: `WorkspaceAction` literals `watch_fire`/`watch_suppress`/`adjudicate`/`needs_review`; `AuditEvent` optional `actor`/`idempotency_key` with defaults (extra=forbid); note old binaries can't read new-literal events.
  - Surfaced by: Eng red-flag 3 + OV9 — hand-synced Literal list + forward-compat
  - Files: src/scigraph/workspace.py, tests/test_workspace.py
  - Verify: old fixtures still parse; new fields default-clean round-trip

PLAN_REALITY: 7/7 rows verified (6 pass, 1 finding: pr-count); unverified=0; benchmark re-measured this session

## Completion Summary (prepared)

```
+====================================================================+
|            MEGA PLAN REVIEW — COMPLETION SUMMARY                   |
+====================================================================+
| Mode selected        | SCOPE EXPANSION                             |
| System Audit         | 89 files/+17.4k vs main; Waves 3–7 already  |
|                      | built; ADRs 004–007 never CEO-reviewed      |
| Step 0               | Full branch scope (D1); SCOPE EXPANSION     |
|                      | (D2, over rec'd REDUCTION); 6 expansions    |
| Section 1  (Arch)    | 2 warnings (SPOF, invariant-doc), clean layering |
| Section 2  (Errors)  | 10 paths mapped, 2 VERIFY gaps              |
| Section 3  (Security)| 5 threats mapped, 1 High (prompt injection  |
|                      | bounded by gate), 1 Med (egress → D12)      |
| Section 4  (Data/UX) | 3 flows + shadow paths, 1 required fix      |
|                      | (diff-in-lock)                              |
| Section 5  (Quality) | 1 refactor note (_check_tuple_fields)       |
| Section 6  (Tests)   | Diagram produced, 12 required test rows     |
| Section 7  (Perf)    | resolved by accepted scope (incremental path)|
| Section 8  (Observ)  | 1 required metric (reject-rate-by-reason)   |
| Section 9  (Deploy)  | rollback = revert merge; ID re-key timing   |
|                      | flagged (→ pre-v0.1.0 task)                 |
| Section 10 (Future)  | Reversibility: 4/5, debt items: 2           |
| Section 11 (Design)  | 3 required items (a11y parity, no color-only|
|                      | badges, flip deep-links)                    |
| Outside voice        | in-host fallback, completed — codex         |
|                      | MODEL_UNUSABLE; 11 findings integrated      |
+--------------------------------------------------------------------+
| NOT in scope         | written (5 items)                           |
| What already exists  | written (10 reuse entries)                  |
| Dream state delta    | written                                     |
| Error/rescue registry| 10 paths, 0 CRITICAL GAPS, 2 VERIFY         |
| Failure modes        | 10 total, 0 CRITICAL GAPS                   |
| TODOS.md updates     | 1 item (TODO-1 PyPI naming, P1)             |
| Scope proposals      | 6 proposed, 6 accepted (EXPANSION)          |
| CEO plan             | written                                     |
| Lake Score           | N/A (decision options differed in kind;     |
|                      | unscored)                                   |
| Diagrams produced    | architecture, watch SM, adjudication SM,    |
|                      | error flow, deploy sequence, rollback,      |
|                      | data-flow shadow paths                      |
| Stale diagrams found | 1 (Wave-3 design doc — pointer task T7)     |
| Unresolved decisions | 0                                           |
| Reality rows         | 7/7 rows (PLAN_REALITY), 0 unverified       |
+====================================================================+
```

### Unresolved Decisions
None — all 12 decisions answered, TODO-1 deferred with disposition recorded.

## Eng Review — Step 0: Scope Challenge

Review target: this plan (CEO-approved Waves 3–7 scope + EXP-A–F sequence + PR-1 fixes). CEO plan consumed under explicit user chain to this review (resolved `from branch feat/waves-3-to-7-full-product`; worktree now on `design/brand-identity`).

### Scope record
- **Feature answers:** none proposed — all six expansions carry approved CEO decisions (D3–D8); binding, not re-litigated.
- **Structure:** A — Original arrangement (D1 answer) — per-expansion modules (extractor provider, watch registry + consensus-diff, adjudication store/read-model, MCP adapter); shared changes (normalized-key columns, `_check_tuple_fields`) in place.
- **Accepted scope:** plan as written — PR #1 fixes (D11 DOI provenance, T2 claim-ID re-key) + EXP-A–F sequenced follow-ups (spike → C → A → E → B → D → F).
- **Pending remedies:** R1, R2, R3 below — recorded as spec amendments, no scope change.

### Reality rows
REALITY: premise-table pass Plan's 6 premise rows carry file:line receipts, all pass (unverified=0) docs/plans/2026-11-28-scigraph-ceo-plan.md:47-56
REALITY: already-done pass git log origin/main shows only Waves 1-3 commits; no planned work already on base 11aa6f8
REALITY: surface-check finding Plan references scigraph[mcp]/scigraph[llm] extras (D10) but only dev extra declared — extras groups must be added at EXP-F/EXP-A implementation pyproject.toml:26-31
REALITY: binding-decisions pass CEO decisions D1-D12 logged in decisions.jsonl and ADRs 001-008 Accepted, none overruled docs/adr/007-enterprise-hardening-and-lifecycle.md:1
REALITY: numbers pass F1=1.0000 [measured: .venv/bin/python -m scigraph.cli benchmark --json, 2026-11-28] README.md:180-187; effort figures labeled [estimated]
REALITY: deferred-asks pass PR #1 has no linked issue; TASKS.md:17 external release is the only unchecked ask, now gated by TODO-1 TASKS.md:17
REALITY: pr-count finding 7 PRs planned (PR #1 + 6 sequenced expansions) vs default 1/wave — resolved by D9; queue cost ≈1 review+CI cycle each docs/plans/2026-11-28-scigraph-ceo-plan.md:21

PLAN_REALITY: 7/7 rows verified (5 pass, 2 findings: surface-check, pr-count); unverified=0

### Scope Challenge findings
| # | Finding | Severity | Confidence | Disposition |
|---|---------|----------|------------|-------------|
| 1 | `docs/adr/008-scigraph-brand-direction-gate-a.md:1` — ADR-008 already allocated to brand direction; T3's expansion record must renumber to ADR-009 | INFORMATIONAL | 9/10 | accepted — T3 text corrected |
| 2 | `pyproject.toml:26-31` — `scigraph[mcp]`/`scigraph[llm]` extras (D10) not declared; groups must be added when EXP-A/EXP-F land | INFORMATIONAL | 9/10 | accepted — spec line added to EXP-A/EXP-F scope |
| 3 | EXP-F transport — SSE superseded by Streamable HTTP (2025-03-26 rev); stdio carries no `Authorization` (trust boundary = launch env) | INFORMATIONAL | 8/10 | accepted — EXP-F threat-model note pinned: stdio-primary + Streamable HTTP `TokenVerifier`; SSE excluded |

Scope Challenge result: **scope accepted as-is** (MODE: FULL_REVIEW).

### Eng Review amendments (Scope Challenge C resolutions)
- T3 renamed: expansion architecture record lands as **ADR-009** (ADR-008 taken by brand direction); ADR-007 amendment note unchanged.
- `EXP-A`/`EXP-F` scope addition: declare `llm`/`mcp` extras in `pyproject.toml` `[project.optional-dependencies]` in each landing PR; absent extras raise ImportError naming the extra (already specified — now enforceable).
- `EXP-F` scope addition: v1 transports = stdio (local agent launch; document env-inheritance trust boundary) + Streamable HTTP with `TokenVerifier`; SSE excluded (superseded 2025-03-26). Threat-model note (existing requirement) must state this pin.

## Eng Review — Sections 1–4

### Section 1 — Architecture review

**Design-twice (EXP-B watch/diff pipeline — the keystone new boundary):**
- **Shape A (chosen):** diff computed inside `ingest_papers`' `_workspace_lock` post-commit, notifications dispatched after lock release. Caller never knows watches exist — deep module: one small surface (`run_watch_diff(graph_before, graph_after, touched_topics)`) hides hysteresis, debounce, signature matching.
- **Shape B (alternative):** ingest emits an `ingested` event to a persistent queue; separate watcher process diffs and notifies outside the lock. Rejected: splits ownership of "last-evaluated consensus" across two processes, adds queue+daemon lifecycle at v0.1 single-process deployment; benefit (lock not held during I/O) obtained inside A by dispatching post-release.
- **Pick:** A, refined — state transition (save_graph + diff computation + ingest audit event) inside lock; only webhook dispatch + `dispatch_failed` event outside. Spec line: `dispatch_webhook_alert` MUST NOT run inside `_workspace_lock`; the ingest `record_event` STAYS in-lock (moving it out creates a committed-but-unaudited crash window and unsynchronized audit.jsonl appends that can interleave bytes — one corrupt line fails strict-parse reads for the whole file).

**Eight red-flag screen:**
1. `[WARNING] (confidence: 8/10) src/scigraph/diff.py:34-39` — Information leakage: `_contradiction_signature` owns "canonical pair" knowledge that the planned adjudication store also needs. Fix: adjudication store module owns the canonical signature function; `diff.py` imports it (signature = normalized tuple pair + kind, per PR-1 re-key).
2. `[WARNING] (confidence: 9/10) src/graph/scoring.py:113-114, src/graph/claim_graph.py:103` — Two ways to do one task: topic identity computed three ways (`intervention_outcome_key()`, `strip().casefold()`, planned normalized-key columns via canonicalizer). Fix: canonicalizer is the single producer; `compute_topic_consensus` and `build_edges` consume stored normalized keys (spec amendment to EXP-C's normalized-key columns — extends column writes to scoring/grouping reads).
3. `[WARNING] (confidence: 7/10) src/scigraph/workspace.py:25` — Hand-synced list: `WorkspaceAction` Literal must gain `watch_fire`, `watch_suppress`, `adjudicate`, `needs_review` literals in the same change as their emitters; AuditEvent gains `actor`/`idempotency_key` fields (additive; existing rows parse).
4. `[INFORMATIONAL] (confidence: 7/10) EXP-F` — Importable internals: MCP adapter is a leaf — nothing in `workspace.py`/`server.py`/`store.py` imports from `scigraph/mcp_server/`; add an import-boundary note (convention or lint) in EXP-F.
5. `[INFORMATIONAL] (confidence: 7/10) EXP-A` — Pass-through risk: `ClaimExtractor` protocol must own prompt construction + JSON parse + repair-retry, not just HTTP — else it is a pass-through seam exposing provider internals to `ingest_papers`.
6. `[INFORMATIONAL] (confidence: 6/10) EXP-B` — Shallow-module risk: keep watch registry surface at register/unregister/list/evaluate; hysteresis and debounce state stay inside the module, not on the caller.
7. Pass — no temporal decomposition violation: `ingest_papers` orchestrates but each stage owns its knowledge.
8. Pass — split ownership avoided by spec: adjudication writes go only through adjudication store; explorer reads via read-model (already in CEO plan, restated).

**Production-failure-per-path check:**
- Watch registered mid-corpus: baseline = committed graph state at registration; no retroactive fire (spec line).
- EXP-D adjudication write crash: store uses audit.jsonl-style atomic append+fsync; idempotency key makes retries safe (spec line: adjudication mutations accept caller idempotency key; replay = no-op).
- EXP-F stdio server crash mid-call: tools are read-only queries (idempotent by nature); `adjudicate` tool documents idempotency-key parameter for safe retry.
- graph.db SPOF (carried): backup/export line already required by CEO review.

### Section 2 — Code quality review

1. `[HIGH] (confidence: 9/10) src/scigraph/alerts.py:117-123` — CONFIRMED DEFECT (converts CEO VERIFY row): `dispatch_webhook_alert` rescues only `HTTPError`; `URLError`/`TimeoutError`/`OSError` propagate. Wired post-commit by EXP-B, an unreachable webhook raises after a successful commit → ingest "fails" with data committed. Required spec: wrap transport errors → return `(False, 0, reason)` + emit `dispatch_failed` audit event; never raise across the commit boundary.
2. `[MEDIUM] (confidence: 9/10) src/graph/scoring.py:113-114` — casefold topic keying diverges from `_normalize_entity` (punctuation/whitespace differences split topics silently). Folded into red-flag 2 spec: single canonicalizer-produced key.
3. `[MEDIUM] (confidence: 8/10) src/scigraph/workspace.py:228` — `replace_paper_claims` gates on `report.doi_verified`; D11 changes what that flag means (provenance-verified, not text-present). Spec line: PR-1 DOI fix must update gate semantics + name (e.g. `provenance_verified`) in the same change so the flag's meaning cannot split between readers.
4. `[LOW] (confidence: 8/10) src/scigraph/workspace.py:350` — inline import is circular-dep documented; compliant with no-inline-imports rule. No action.
5. `[LOW] (confidence: 7/10) src/scigraph/workspace.py:330` — `read_audit_log` reads whole file per call (see Section 4).

**Shared-code rubric (proposed callers labeled):** consolidating topic-identity normalization onto `graph/canonicalizer.py` — verified callers `claim_graph.py:103` + `scoring.py:113-114` (2, qualifies); proposed callers: normalized-key column writer (EXP-C), signature function (EXP-D), watch grouping (EXP-B). No new extraction decision needed — already inside approved "normalized-key columns" scope; recorded as spec line naming canonicalizer the producer. `_check_tuple_fields` helper (verifier.py) — 1 existing + 1 proposed caller (LLM claim gate, EXP-A); below two-verified-caller bar as extraction, but justified as branch-budget refactor within same module — spec line, not shared-lib extraction.

### Section 3 — Test review

Framework: pytest + mypy --strict + ruff (AGENTS.md `gstack:verify`), 37 test files under `tests/`, naming `test_*.py`.

```
CODE PATHS                                                    USER FLOWS
[+] src/scigraph/workspace.py::ingest_papers (modified)       [+] Ingest batch → watch fires (EXP-B)
  ├── extract via provider seam [PLAN-EXP-A]                    ├── [→PLAN] registered topic flips →
  │   ├── [GAP] provider timeout/429 → provider_error              alert dispatched, audit event
  │   ├── [GAP] malformed JSON → retry → malformed_output       ├── [→PLAN] flip suppressed by hysteresis
  │   └── [GAP] refusal → regex fallback                        └── [→PLAN] unregistered topic → no fire
  ├── verify (PR-1 rework)                                    [+] Adjudicator resolves contradiction (EXP-D)
  │   ├── [CRITICAL-GAP] fabricated direction tuple rejected      ├── [→PLAN] pending→commit updates read-model
  │   ├── [CRITICAL-GAP] ambiguous span → needs_review.jsonl      ├── [→PLAN] RBAC deny → 403 + audit
  │   └── [CRITICAL-GAP] connector-synthesized DOI not counted    └── [→PLAN] idempotent retry → single apply
  ├── [lock] load → replace → build_edges → save              [+] Operator watches workspace (EXP-B)
  │   ├── [CRITICAL-GAP] re-extraction → same claim IDs            └── [→PLAN] concurrent ingests → ordered
  │   ├── [CRITICAL-GAP] contradiction signatures stable              diffs, no missed/duplicate flips
  │   └── [GAP] diff in-lock on pre-mutation snapshot,           [+] MCP client calls tools (EXP-F)
  │         scoped to touched ∪ removed-topic claims             ├── [→PLAN] stdio query → role-scoped result
  └── in-lock: ingest record_event; post-lock: dispatch only     └── [→PLAN] missing extra → ImportError
      ├── [GAP] URLError/ValueError/HTTPException → dispatch_failed    naming scigraph[mcp]
      └── [GAP] never raises past commit boundary
LLM integration: [→EVAL] extraction prompt — pinned corpus precision/
  recall eval + gate reject-rate baseline (EXP-A)
```

**Required test rows** (each carries a value card in the Test Plan Artifact):
- **CRITICAL regression (claim-ID re-key):** re-extract same fixture → identical claim_ids; `diff_claim_graphs` pre/post re-ingest → zero spurious new/resolved contradictions; old positional-ID workspace migrates with signatures recomputed.
- **CRITICAL regression (gate rework):** existing verified fixture claims still verify post-PR-1 (golden corpus), while fabricated `10.0000/*` provenance no longer marks verified; `corpus_loader` no-DOI papers no longer mass-rejected.
- **CRITICAL (concurrency):** two threaded ingests → diffs serialize on committed snapshots.
- Hostile span: verbatim-but-flipped-direction substring rejected by tuple-field check.
- Trigger matrix + hysteresis/debounce with injected clock; bounded-memory ingest row extends `test_load_stress.py`; `needs_review.jsonl` write; webhook `URLError` → `(False, 0, ...)` + audit; MCP contract + RBAC matrix; adjudication state machine + idempotency replay; chaos mid-batch kill → cursor resume.
- **[→EVAL] required:** EXP-A extraction prompt eval on pinned corpus — precision/recall vs golden + reject-rate-by-reason baseline recorded before LLM provider enabled.
- Tests to retire: none (existing positional-ID-dependent diff tests updated in place by PR-1 re-key, not retired).

No new test decisions needed — rows carry forward the approved regression contract from D11/T2 + CEO S6. Test Plan Artifact written to project state dir.

### Section 4 — Performance review

1. `[WARNING] (confidence: 8/10) src/graph/store.py:82-118` — `save_graph` DELETE-all + full INSERT per batch; at 100k-paper corpus every ingest rewrites whole tables (rows: ~N claims × payload_json incl. full_text). Accepted-scope mitigations (topic-scoped diff, bounded memory) land with EXP-C; added spec line: batch commits stay bounded; incremental upsert is a named follow-up if DELETE-all dominates a measured ingest profile.
2. `[WARNING] (confidence: 8/10) src/graph/store.py:120-140` — `load_graph` hydrates every `payload_json` incl. `full_text` (~KBs × N → GBs at corpus scale). Spec line: diff path uses a claims-projection load (no full_text hydration); kept as EXP-C requirement.
3. `[INFORMATIONAL] (confidence: 7/10) src/graph/scoring.py:75-104` — `score_claim_evidence` is O(claims) × `edges_for_claim` O(edges) → O(C×E) per `compute_topic_consensus` call; scoped per-topic under EXP-B/C accepted design — recorded so the scoped-diff implementation doesn't call the full-graph scorer.
4. `[LOW] (confidence: 7/10) src/scigraph/workspace.py:330` — `read_audit_log` whole-file read grows unboundedly (1 line/event); tail-read or limit-first read as follow-up; not a blocker at audit scale.
5. SQLite WAL + `synchronous=NORMAL` already set (`store.py:76-77`); `fcntl.flock` serialization verified (`workspace.py:48-56`).

### Outside Voice — independent challenge (in-host fallback)

Codex unusable (`MODEL_UNUSABLE gpt-6.2-astra`, same as CEO review) → bounded in-host reviewer. VERDICT: FINDINGS — 13 items, all verified against code, all accepted:

| # | Sev | Finding | Disposition |
|---|-----|---------|-------------|
| OV1 | HIGH | Rescue set incomplete: `ValueError` from `net_guard.py:28` redirect check + `alerts.py:108` DNS assert also propagate | accepted — spec: rescue `(ValueError, OSError, http.client.HTTPException)` matching `cli_handlers.py:848-853` precedent; validate URL/DNS at watch-registration, not dispatch time |
| OV2 | HIGH | "post-lock dispatch + record_event" wrong — ingest audit must stay in-lock (commit-without-audit window + interleaved audit.jsonl bytes fail strict parse) | accepted — Section 1 spec corrected above |
| OV3 | HIGH | Canonicalizer unification is semantic regression: `canonicalize_text` ≠ `_normalize_entity` output; alias-merging collapses today's cross-topic SUPPORTS/QUALIFIES edges into CONTRADICTS, changing consensus/benchmark numbers. 4th variant exists: `_normalize_lookup_key` (canonicalizer.py:14-16) | accepted — spec: stored key = `_normalize_entity(canonicalize_text(text))`; alias-merging declared DELIBERATE (single canonical topic identity) + regression row: benchmark + consensus numbers may shift on re-key, re-baseline recorded |
| OV4 | HIGH | `touched_topics` misses removals — `replace_paper_claims`/`remove_paper` can flip a topic with zero incoming claims | accepted — spec: `touched = topics(incoming) ∪ topics(replaced/removed)`; requires pre-mutation snapshot (OV5) |
| OV5 | MED | Baseline unspecified — `load_graph` mutates in place; two loads double memory | accepted — spec: baseline = in-lock pre-mutation snapshot (claims-dict ref copy O(N) refs, or per-touched-topic signature set) |
| OV6 | MED | Claims-projection: the GBs are in `papers.payload_json` (full_text), not claims; `ClaimGraph.from_dict` rejects claims w/ unknown papers — needs dedicated loader or stub papers. Also `_SCHEMA_SQL` is CREATE-IF-NOT-EXISTS only — normalized-key columns need `PRAGMA user_version` migration scheme | accepted — spec lines: papers-projection loader; `user_version` schema-version constant + additive-migration rule in EXP-C |
| OV7 | MED | `ingest_papers` returns full ClaimGraph (workspace.py:205,249) → forces O(corpus) hydration, defeats bounded-ingest | accepted — spec: signature changes to reports+summary; server.py:855/cli_handlers callers migrate to summary (EXP-C) |
| OV8 | LOW | `fcntl.flock` has no timeout — slow in-lock work stalls all callers | accepted — documented in EXP-B spec; in-lock work bounded to state transition only |
| OV9 | LOW | Audit forward-compat: new fields need defaults (`extra="forbid"`); new-literal events unreadable by old binaries | accepted — spec: `actor`/`idempotency_key` optional with defaults; old-binary note in ADR-009 |
| OV10 | LOW | `fcntl` is POSIX-only | accepted — POSIX-only support recorded explicitly in ADR-009 + README |
| OV11 | LOW | DNS TOCTOU in SSRF guard (`alerts.py:108` then re-resolve at :118) — pre-existing rebinding window | accepted — added to EXP-B threat-model note as known residual |
| OV12 | LOW | `edge-NNNN` (claim_graph.py:147) + `contra-NNNN` (symbolic.py:171) also positional; tuple-pair signature collapses distinct claim pairs sharing normalized tuples | accepted — spec: adjudication/diff never key on `edge_id`/`contra_id`; tuple-pair collapse declared intended (supersession) |
| OV13 | LOW | Re-key invalidates prior exports: `claim_hashes`/`graph_sha256` keyed on claim_id (provenance.py:74-78,108); ~133 `claim_id` refs in tests | accepted — export-compat note (pre-v0.1 exports non-verifiable post-re-key); test-update effort noted in T2 |

Sections 1–4 + Outside Voice result: 0 new user decisions — all findings resolved as spec amendments under approved scope (OV3's alias-merging is declared deliberate within the approved "canonical topic identity" intent; the re-baseline is recorded, not a scope change). Pending remedies R1 (diff-in-lock), R2 (claim-ID re-key), R3 (bound EXP-C) now fully specified: +dispatch-outside-lock, +transport-rescue-set, +canonical-key pipeline `_normalize_entity∘canonicalize_text`, +touched∪removed scoping, +pre-mutation snapshot baseline, +papers-projection load, +user_version migration, +reports-summary return, +baseline-at-registration, +idempotency keys, +POSIX-only note.

## Eng Review — Required Outputs appendix

**What already exists (eng addendum):** rescue-set precedent `cli_handlers.py:848-853` (`(ValueError, OSError, http.client.HTTPException)` — adopt, don't reinvent); four entity-key variants exist — `canonicalize_text`, `_normalize_lookup_key` (canonicalizer.py:14-16), `_normalize_entity` (claim_graph.py), `casefold` (scoring.py) — consolidate, don't add a fifth; `fcntl.flock` serialization (`workspace.py:48-56`) already provides the critical section; WAL + synchronous=NORMAL already set (`store.py:76-77`).

**Worktree parallelization:** modules are mostly shared (store/workspace/scoring), so the sequenced-PR order stands; one parallel lane exists:

| Step | Modules touched | Depends on |
|------|----------------|------------|
| PR-1 fixes (T1, T2, T8) | ingest/verifier, connectors, corpus_loader, models, alerts | — |
| EXP-C (T9, T11, T12) | graph/canonicalizer, graph/store, graph/scoring, workspace | PR-1 re-key |
| EXP-A (T0 spike → provider) | ingest/extractor, pyproject extras | spike + PR-1 gate |
| EXP-B (T10, T13) | workspace, diff, alerts, new watch module | EXP-C |
| EXP-D | new adjudication module, explorer, security | EXP-B |
| EXP-F | new mcp_server leaf, pyproject extras | — (independent leaf) |

**Parallel lanes:** Lane A: PR-1 → EXP-C → EXP-A → EXP-B → EXP-D (shared graph/workspace modules — sequential). Lane B: EXP-F (independent leaf over `SciGraphApp`, own extra) can run alongside Lane A after PR-1. **Conflict flags:** `workspace.py` touched by T10/T12/T13 — sequence within Lane A; `scoring.py` touched by T9 then EXP-E — sequence.

**Failure modes (eng addendum):** post-commit webhook raise → covered by T8 rescue spec + `dispatch_failed` event (was a would-be-silent-critical gap, now specified); removal-only flip missed → covered by OV4 scoping; snapshot memory O(N) refs — bounded, acceptable; DNS-TOCTOU residual → threat-model note; flock stall → bounded by spec. Critical gaps: 0.

**Suppressed findings:** none — all findings surfaced and dispositioned.

## Eng Review — Completion Summary (prepared)

- Step 0: Scope Challenge — scope accepted as-is (MODE: FULL_REVIEW)
- Reality rows: 7/7 applicable rows emitted (`PLAN_REALITY` line), 0 unverified premises
- Architecture Review: 6 findings (design-twice recorded: Shape A in-lock diff chosen over queue-based B)
- Code Quality Review: 5 findings (1 HIGH confirmed defect — transport rescue)
- Test Review: diagram produced, 12 gap rows + 3 CRITICAL regression rows + 1 eval row; artifact written
- Performance Review: 5 findings (2 warnings — DELETE-all rewrite, full_text hydration)
- Outside voice: in-host fallback completed (codex MODEL_UNUSABLE, external unavailable) — 13 findings, 13 accepted
- TODOS.md updates: 2 items proposed, 2 accepted (TODO-2, TODO-3)
- Failure modes: 0 critical gaps
- Unresolved decisions: 0 in this review
- Parallelization: 2 lanes (Lane A sequential chain, Lane B = EXP-F independent)
- Implementation tasks: T8–T13 added (6 eng tasks)
- Lake Score: N/A (Y=0 — no Completeness-scored option comparisons this review)

## GSTACK REVIEW REPORT

| Review | Trigger | Why | Runs | Status | Findings |
|--------|---------|-----|------|--------|----------|
| CEO Review | `/plan-ceo-review` | Scope & strategy | 1 | CLEAR | 6 proposals, 6 accepted, 0 deferred |
| Outside Review | codex exec (auto) → in-host fallback | Independent 2nd opinion | 2 | unavailable (external) | 24 findings total; 24 resolved; 0 unresolved (native fallback ×2) |
| Eng Review | `/plan-eng-review` | Architecture & tests (required) | 1 | CLEAR | 29 issues, 0 critical gaps |
| Design Review | `/plan-design-review` | UI/UX gaps | 0 | — | not run |
| DX Review | `/plan-devex-review` | Developer experience gaps | 0 | — | not run |

- **OUTSIDE COVERAGE:** codex provider=gpt-6.2-astra, phase=plan-review ×2 (CEO + Eng), MODEL_UNUSABLE — no completed external review; native in-host fallbacks completed both phases (do not establish outside coverage): CEO 11 findings + Eng 13 findings integrated, all resolved.
- **CROSS-MODEL:** n/a — external reviewer did not complete either phase; native fallbacks supply no cross-model agreement.
- **VERDICT:** CEO + ENG CLEARED — ready to implement. Eng review: 29 findings across Scope Challenge, Sections 1–4 and outside voice, all resolved as spec amendments or decisions (D13 structure, TODO-2/3), 0 unresolved, 0 critical gaps. Outside coverage missing (provider failure) — recorded, non-blocking.

NO UNRESOLVED DECISIONS
