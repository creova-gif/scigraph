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

Watch fire: `mutation commit (ingest/adjudication/removal) → flock-held consensus diff on touched topics → flip? → hysteresis window → dispatch | digest-cap | audit event`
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

- [ ] **T0 (P1, human: ~4h / CC: ~30min)** — EXP-A precondition — **Admit-rate spike**: LLM proposer + strengthened gate over ~50 real arXiv/EuropePMC abstracts, recorded fixtures; report admit rate + reject-reason histogram. If <10%, revisit StatisticalEvidence schema relaxation before EXP-A build.
  - Surfaced by: Outside voice F2/F9 — real-world admit rate ~0; spike is the cheap falsifier of the expansion thesis
  - Files: tests/fixtures/, spike script (to be determined)
  - Verify: spike report artifact with admit-rate number + histogram
- [ ] **T1 (P1, human: ~6h / CC: ~40min)** — verifier + ingest — **D11 provenance-aware DOI verification**: `doi_provenance: parsed|connector_metadata|fabricated` on Paper; scope verbatim check to parsed text; remove/mark `10.0000/*` placeholders; decouple claim-level from DOI-level verification; fix corpus_loader inconsistency.
  - Surfaced by: Outside voice F1 (Critical) — circular DOI check on synthesized full_text
  - Files: src/ingest/verifier.py, connectors.py, tabular.py, corpus_loader.py, models.py, tests/
  - Verify: connector-paper claims verify via `connector_metadata` provenance; fabricated DOIs never marked verified; corpus_loader papers verify claims with `doi_unverified` flag
- [ ] **T2 (P1, human: ~3h / CC: ~20min)** — extractor/models — **Pre-v0.1.0 claim-ID re-key** to content-hash (`paper_id + normalized tuple + ordinal`); update edge payloads, explorer, SARIF refs.
  - Surfaced by: Outside voice F6 — positional IDs persist in PR #1 before EXP-A can re-key (migration burden)
  - Files: src/ingest/extractor.py, src/graph/, explorer, sarif emitter, tests/
  - Verify: re-extract same paper → identical claim IDs; existing tests updated
- [ ] **T3 (P1, human: ~2h / CC: ~15min)** — docs — **ADR-008**: expansion architecture record — signature-keyed records (normalized content, never IDs), content-hash claim IDs, single canonical topic key, adjudication read-model, extras dependency policy (supersedes part of ADR-007).
  - Surfaced by: S10 — invariant must be written down
  - Files: docs/adr/008-*.md, docs/adr/007 (amendment note)
  - Verify: ADR committed; ADR-007 amended for extras carve-out
- [ ] **T4 (P2, human: ~1h / CC: ~10min)** — alerts/connectors — **VERIFY rescue paths**: webhook dispatch timeout/retry/target-URL net_guard validation; connector 429/malformed-feed behavior. Close the two VERIFY registry rows.
  - Surfaced by: S2/S3 — unverified rescue claims
  - Files: src/scigraph/alerts.py, src/ingest/connectors.py, tests/
  - Verify: unit tests for dispatch failure + SSRF-blocked target; connector 429 test
- [ ] **T5 (P3, human: ~2h / CC: ~15min)** — ops/docs — **Workspace backup note** + ops runbook for graph.db SPOF (audit.jsonl is replay trail; document file-backup story).
  - Surfaced by: S1 — single SQLite file per workspace
  - Files: docs/ (to be determined)
  - Verify: runbook section exists
- [ ] **T6 (P2, human: ~1h / CC: ~10min)** — README — **Update "verified DOI" language** to provenance-aware semantics post-T1 (docs must not overclaim what the gate checks).
  - Surfaced by: stale-diagram audit — README overclaims under D11
  - Files: README.md
  - Verify: README matches implemented provenance model
- [ ] **T7 (P3, human: ~30min / CC: ~5min)** — designs — **Pointer note** in `docs/designs/scigraph-scope-expansion.md` marking it Wave-3-scoped, superseded by this plan for Waves 4–7.
  - Surfaced by: stale-diagram audit
  - Files: docs/designs/scigraph-scope-expansion.md
  - Verify: header note added

_No new tasks from Sections 5, 7, 9, 11 beyond the items above (their findings folded into the accepted-scope amendment lines)._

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

## GSTACK REVIEW REPORT

| Review | Trigger | Why | Runs | Status | Findings |
|--------|---------|-----|------|--------|----------|
| CEO Review | `/plan-ceo-review` | Scope & strategy | 1 | CLEAR | 6 proposals, 6 accepted, 0 deferred |
| Outside Review | codex exec (auto) → in-host fallback | Independent 2nd opinion | 1 | unavailable (external) | 11 findings; 11 resolved; 0 unresolved (native fallback) |
| Eng Review | `/plan-eng-review` | Architecture & tests (required) | 0 | — | not run |
| Design Review | `/plan-design-review` | UI/UX gaps | 0 | — | not run |
| DX Review | `/plan-devex-review` | Developer experience gaps | 0 | — | not run |

- **OUTSIDE COVERAGE:** codex provider=gpt-6.2-astra, phase=plan-review, MODEL_UNUSABLE — no completed external review; native in-host fallback completed (does not establish outside coverage); 11 findings integrated, all resolved (D11/D12 decisions + spec amendments + tasks).
- **CROSS-MODEL:** n/a — external reviewer did not complete; native fallback supplies no cross-model agreement.
- **VERDICT:** CLEAN — SCOPE EXPANSION mode, 6/6 expansions accepted with required-behavior corrections, 12 decisions approved, 0 unresolved, 0 critical gaps. Outside coverage missing (provider failure) — recorded, non-blocking.

NO UNRESOLVED DECISIONS
