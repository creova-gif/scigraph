# Changelog

All notable changes to SciGraph will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- **Password-reset delivery bridge (TODO-16 ops):** `scigraph.reset_bridge` + `scripts/password_reset_bridge.py` — a stdlib-only reference bridge that receives the `password_reset_webhook_url` envelope and relays the single-use token to the account email over SMTP (env-only config: `SCIGRAPH_BASE_URL`, `BRIDGE_SECRET` path secret, `SMTP_*`). The bridge validates the envelope shape and `sgreset_` prefix, builds the `?reset_token=` deep link the S26 sign-in screen reads, never logs tokens or links, and binds loopback behind the operator's TLS proxy (the webhook URL must be public HTTPS per `net_guard`). Runbook: `docs/ops/password-reset-bridge.md`.
- **Member/role management (TODO-16):** `AccountStore.update_account` changes role/org/label/workspace scope in place — sessions resolve `TokenPolicy` live from the account record, so changes take effect on the next request without revocation (unlike `remove`+`add`, which loses the ORCID link and history). `scigraph account update --email … [--role --org --workspace|--clear-workspace --label]` exposes it on the CLI; workspace is tri-state (flag absent = keep, `--clear-workspace` = org-level, value = set). Admin-only `GET /api/v1/auth/accounts` lists members with `password_hash` stripped at the store boundary, and `POST /api/v1/auth/accounts/update` applies changes (`workspace_id` key-presence semantics: absent keeps, `null` clears, string sets). S12 Settings gains a MEMBERS panel for admin accounts — per-member role select + SAVE — alongside the existing ACTIVE SESSIONS panel.
- **Self-serve password reset (TODO-16):** `POST /api/v1/auth/password-reset/request` mints a single-use `sgreset_…` token (SHA-256 digest only persists, 1-hour TTL, one live token per account — re-request invalidates the prior) and delivers it through an operator-configured `password_reset_webhook_url` in `scigraph.toml`. The webhook POST is SSRF-guarded exactly like pipeline alerts (public-HTTPS validation + connect-time DNS pinning, redirects blocked, injectable `sender` seam for tests); the endpoint always answers a generic `accepted` so it never reveals whether an email exists. `POST /api/v1/auth/password-reset/confirm` consumes the token, rotates the password under the same 12–1024 policy as `change_password`, and revokes all sessions for the account. Both endpoints are auth-exempt (the token IS the credential) and share a 10 req/min/IP limiter. Delivery failures degrade to a `safe_warn` log line — the token stays valid for its TTL. S26 sign-in gains a FORGOT PASSWORD pane (request) and a reset-confirm pane that also deep-links from `?reset_token=…`; `SG.requestPasswordReset`/`SG.confirmPasswordReset` added to `sg.js`.

### Fixed

- **AXIOM token violations in shipped UI (design QA):** graph-edge SVG strokes hardcoded `#0E0E0D` — now `stroke: var(--sg-ink)` via `.sg-edge-g line`, keeping the achromatic edge grammar tokenized. S26 auth messages referenced undefined `--sg-fail`/`--sg-pass` vars whose hex fallbacks rendered off-system red (`#b3261e`) and non-phosphor green (`#1a7f37`); pass text now uses `var(--sg-signal-text)` and failures use the system's monochrome ink + `!` prefix convention. Literal-color sweep of the UI bundle is clean.

## [0.7.0] - 2026-12-29

### Added

- **Study-quality signals (TODO-12 / EXP-E):** `Paper.quality_signals` now carries an optional `StudyQualitySignals` record — fine-grained `StudyDesign` (RCT, meta-analysis, systematic review, cohort, case-control, cross-sectional, case-series, other) and a three-level `RiskOfBias` judgment, each bound to a verbatim evidence quote from `full_text`. Two source channels merge by per-field consensus in `ingest/quality.py`: deterministic author-declared design-phrase detection (evidence = matched surface text, attested by construction) and provider-emitted `ClaimProposal.quality` objects, whose evidence must be an exact `full_text` substring. Conflicting values across sources resolve to absent — disagreement is never evidence — and a `None` merge clears stale signals on re-ingest. The extraction prompt documents the optional `quality` object (repeat the same judgment on every claim; never guess). Wired at both ingest boundaries: `WorkspaceManager.ingest_papers` (regex + provider paths) and the single-store CLI ingest.
- **Evidence scoring uses the signals:** `score_claim_evidence` fills the study-design tier from extraction ONLY when connector `pub_types` metadata was neutral — full-text signals never override or inflate a metadata-graded paper — and folds risk-of-bias into the quality multiplier as a downgrade-only factor (some_concerns ×0.85, high ×0.6). `ClaimEvidenceScore.risk_of_bias` surfaces the judgment for transparency.

### Fixed

- **Indexed paper-admission replay guards (TODO-11 aj):** `_admit_paper` previously scanned every stored paper and re-normalized each `full_text` per admission — O(papers × text) per admit, O(k·m) for a k-paper batch into an m-paper graph. The DOI and identical-text guards now run off maintained indexes (`_doi_index`, `_text_index` keyed by the same `paper_text_fingerprint` identity the SQLite `text_key` column enforces), giving O(1) lookups per admit (~0.05 ms into a 600-paper graph in local measurement). Indexes are maintained on admit/replace/remove and populated by `from_dict`, `trusted_projection`, and `snapshot()`; guard semantics and error messages are unchanged.
- **Benchmark-audit error boundaries (TODO-11 ak):** `run_benchmark_audit`/`evaluate_benchmark` failures previously propagated uncaught — a traceback from `scigraph benchmark`, `scigraph report` (no `--input`), and dropped connections on `/api/v1/benchmark[/audit]`. All three CLI/server boundaries now catch `(ValueError, RuntimeError)`: the CLI exits 2 with a stderr line and the API returns a JSON 500 (matching `doctor`'s benchmark-gate precedent). A failed audit is not cached, so the next request retries.
- **`safe_warn` dead-stderr coverage (TODO-11 at):** added direct tests for the previously uncovered fallback branches — `python -W error` promotion plus `sys.stderr` unavailable (`None` or a `write` raising `OSError`) must degrade silently, never raise.
- **Ingest error-audit coverage (TODO-11 ao):** the pre-commit audit boundary in `WorkspaceManager.ingest_papers` now catches `Exception` instead of only `ValueError` — store read failures, edge-build errors, and `batch_transaction`/sqlite failures inside the workspace lock all record an `status="error"` audit event before re-raising. Validation rejections keep the `"Ingest rejected:"` detail; infrastructure failures report `"Ingest failed:"`. Post-commit failures remain outside the boundary by design (the mutation already persisted).

## [0.6.0] - 2026-12-29

### Added

- **OpenAlex connector (TODO-12):** `fetch_openalex_papers` / `parse_openalex_json` query the OpenAlex `/works` API (SSRF-guarded `default_https_fetcher`, `10 MiB` cap) and reconstruct abstracts from `abstract_inverted_index`; works without a usable DOI get a deterministic `10.0000/openalex.<work-key>` fallback, `cited_by_count` and work `type` now populate the existing Paper metadata fields (previously EuropePMC-only). `fetch_openalex_page` joins `_PAGE_FETCHERS`, so `WorkspaceManager.ingest_source(source="openalex", …)` gets cursor pagination, dedup, and politeness for free; `scigraph fetch --source openalex` is exposed alongside arxiv/europepmc.
- **LLM claim extraction operator surface:** `scigraph.toml` gains `llm_model`, `llm_base_url`, `llm_api_key_env` (env var *name*, never the key), and `llm_timeout_seconds`. `scigraph workspace ingest --extractor llm` and `scigraph watch --extractor llm` build an OpenAI-compatible provider (hosted API or local Ollama/LM Studio) via `scigraph.llm_config.build_claim_extractor`; proposals still pass the deterministic verbatim gate unchanged. New `scigraph workspace egress-opt-in` command records/revokes (`--disable`) the per-workspace D12 egress opt-in from the CLI — external endpoints fail closed with an actionable hint until opted in, loopback endpoints need no key or opt-in. Requires the `axiom-scigraph[llm]` extra. Single-store `ingest`/`pipeline`/`serve` paths intentionally remain regex-only.
- **Provider-output robustness (live-tested against Ollama):** the extraction prompt now documents the true nested `ClaimProposal` schema plus the verifier's lexical contract (entity strings must appear case-sensitively inside `verbatim_text`; direction cues are injected from `DIRECTION_VERBS` so prompt and gate cannot drift). The parser tolerates flat claim dicts, `statistics`/`verbatim_text` misplaced inside `claim_tuple`, and derives `p_operator`/`p_value`/`sample_size` from the `*_raw` tokens using the verifier's own patterns; malformed proposals are dropped individually so one bad claim no longer voids a whole payload, and per-paper provider failures are isolated and reported in the ingest summary instead of aborting the batch.
- **Golden provider fixtures (TODO-13):** `RecordingClaimExtractor` wraps any `ClaimExtractor` and captures proposals per `paper_id`; `FixtureClaimExtractor.from_json`/`to_json` round-trip them as golden-fixture JSON. `scripts/record_provider_fixtures.py` records a live provider over the pinned spike corpus or the demo corpus (`--corpus spike|demo`, `--max-papers`, `--stat-sentences-only`). First real-model recordings committed under `tests/fixtures/providers/` and pinned by `tests/test_provider_fixtures.py`: Ollama `medgemma:4b` over the demo corpus yields 8 proposals → 5 gate-verified claims (reject histogram: `condition_not_verbatim` ×3, `intervention_not_verbatim` ×2), and over the spike corpus yields zero proposals (abstracts carry no co-located statistics — correct abstention).

### Fixed

- **Stat co-location gate (TODO-11 v):** `verify_claim_verbatim` previously attested each statistic raw (`p`, `n`, effect-size) independently anywhere inside the evidence span, so a multi-sentence quote could recombine `n = 400` from one sentence with `p = 0.001` from another into a single "verified" claim. All attested raws must now share one sentence within the span — sentence boundaries are terminal `.!?` runs with abbreviation tails (`et al.`, `Fig.`, `vs.`, initials, single letters) exempted so honest claims are not split — otherwise the claim fails with the new `STAT_EVIDENCE_NOT_COLOCATED` reason. The check runs only when every raw is verbatim-present, so it never double-reports `*_NOT_VERBATIM`.
- **Topic-scoped consensus recompute (TODO-2):** profiling a ~200-paper / ~2k-claim workspace showed `save_graph`'s DELETE-all rewrite is only ~0.10s per mutation while `compute_topic_consensus` cost ~0.42s *per call* (twice per `remove_paper`, per ingest batch) because it re-scored the entire corpus. `score_claim_evidence` now indexes edges once (O(C·E) → O(C+E)) and both scoring functions accept a claim/topic scope; `snapshot_topic_consensus` and `run_watch_diff` pass the touched-topic set, so mutation cost tracks topics touched rather than corpus size. Scoped rows are identical to the full compute — claim scores depend only on intra-topic edges plus corpus-wide paper/year context.
- **Canonicalizer config survives persistence:** `ClaimGraph.to_dict`/`from_dict` and `GraphSQLiteStore` now round-trip custom `EntityCanonicalizer` alias rules — JSON bundles carry a `canonicalizer_rules` key (absent → defaults, `[]` → no rules) and SQLite stores persist them in `graph_meta`; `save_graph`, `load_graph`, `batch_transaction`, and the v2 column backfill all derive topic keys with the graph's own canonicalizer instead of silently reverting to defaults.
- **Topic-group edge bound (TODO-11 q):** `topic_edges_for_claims` now raises `ValueError` when a single (intervention, outcome) group exceeds `MAX_TOPIC_GROUP_CLAIMS` (1024) — edge construction is O(k²) per group, so a crafted bundle could previously pin load indefinitely. Failing loud (rather than truncating) preserves the invariant that derived edges never silently hide contradictions; the bound covers `build_edges`, the incremental store path, and bundle loads identically.
- **Direction-cue lexicon extended (TODO-13):** `DIRECTION_VERBS` grows from 18 to 56 unambiguous cues — common result phrasing (`boosted`, `downregulated`, `diminished`, `blunted`, `impaired`, present-tense `increases`/`reduces`/`inhibits`, hyphenated `up-/down-regulated`, statistical comparatives `significantly higher|lower|greater|fewer|smaller`) and no-effect phrasing (`no significant difference`, `not significantly different`, `remained unchanged`, `had no effect on`). Bidirectional phrasing (`associated with`, `led to`) stays excluded — a bare cue cannot say which way the outcome moved. The regex extractor's verb alternation is now generated from `DIRECTION_VERBS` (longest-first) instead of a hand-maintained duplicate, so the lexicon, verifier cue check, LLM prompt injection, and regex template can no longer drift apart. Substring matching means negated contexts (`not increased`) still satisfy a cue — the documented lexical-gate limitation is unchanged.
- **Content-derived solver artifact IDs (TODO-11 o):** `detect_contradictions`/`propose_falsifiable_experiments` now mint `contra-<sha256[:16]>`/`exp-<sha256[:16]>` digests bound to the claim pair + kind / contradiction id instead of positional `contra-NNNN`/`exp-NNNN` counters — IDs are stable under claim insertion order and a same-count different-claims payload can no longer renumber them (edge IDs were already content-derived). Adjudication records were already keyed on semantic signatures, unaffected. **Upgrade note:** experiment runs logged under sequential IDs remain in `experiment_runs.jsonl` as history but no longer join regenerated proposals (replication reads `untested` for those pairs).

### Removed

- **Dead AXIOM UI CSS:** removed stylesheet rules with no references in shipped JS — `sg-body`, `sg-mono-kicker`, `sg-textarea` (selector + rules), `sg-verified-text`, `sg-claim-card-body`, `sg-unsat` parent rules (`sg-unsat-core` ships and stays), `sg-chips`/`sg-chip`, `sg-tabs`, `sg-mono-pre`, `sg-report-frame`. Component-registry rows updated to record shipped class names (`sg-unsat-core`) and the server-rendered report surface.

## [0.5.0] - 2026-12-28

### Added

- **ORCID sign-in (TODO-16):** optional OAuth2 authorization-code flow against ORCID (`/authenticate` scope only). Configure `orcid_client_id` (+ optional `orcid_client_secret`, `orcid_redirect_uri`, sandbox base URLs) in `scigraph.toml` and run `scigraph serve --accounts …` — the sign-in screen then shows a working CONTINUE WITH ORCID button. `GET /api/v1/auth/orcid/start` redirects to ORCID with a single-use, 10-minute state nonce; `GET /api/v1/auth/orcid/callback` exchanges the code, reads ORCID-verified emails from the member record, and email-matches them to operator-provisioned accounts — ORCID never auto-provisions. The matched account's `orcid_id` is recorded on first link; sessions appear in the admin session panel like password logins. All ORCID traffic uses an injectable transport (no new dependencies). **Live-verified against production ORCID** — confidential public client with PKCE + client secret.

### Changed

- **Positioning:** product name/description updated to "SciGraph — the reasoning memory layer for R&D labs" across `pyproject.toml` (PyPI), README, the CLI help tagline, and the moat/strategy doc set, matching the marketing-site positioning.
- **ORCID sign-in matching:** accounts can now be provisioned with a pre-linked ORCID iD (`scigraph account add --orcid 0000-…`) which is the primary sign-in match — it works even when the member's emails are not publicly visible (the free Public API client cannot read limited-visibility emails). ORCID-verified email match remains as a fallback and still records the iD link on first use. ORCID token/record error responses now surface ORCID's own error detail on the sign-in error page.
- **Marketing site:** added `robots.txt`, `sitemap.xml`, and Open Graph/Twitter card metadata on `legal.html`.

### Fixed

- **ORCID sign-in:** added mandatory PKCE (S256) to the authorization-code flow — public ORCID clients reject token exchange without it (live sign-in failed with HTTP 401). The verifier is stored with the single-use state nonce; confidential clients accept PKCE too.
- **Marketing site + product UI accessibility pass:** added the `ink-62` tertiary-text token (WCAG AA on paper; `ink-45` is now decorative/disabled only per the token spec) across `site.css` and `sg.css`; fixed footer `.honesty` chip rendering ink-on-ink (invisible text on every page); fixed `.section`/`.hero`/`.honesty` padding shorthands zeroing `.wrap`'s horizontal inset on index/methodology/pricing/careers; raised sub-11px functional text to the 11–12px floor; fixed an undefined `--sg-ink-65` token in the onboarding steps; repositioned marketing copy as "the reasoning memory layer for R&D labs — captures why experiments failed and pivoted."

## [0.4.0] - 2026-12-03

### Added

- **Routed multi-org serving (ADR-018):** `scigraph serve --workspace-root R --tokens|--accounts` without `--org`/`--workspace` now serves multiple tenants from one process — each request resolves its `(org_id, workspace_id)` scope from token claims, graphs lazy-load through `WorkspaceManager` into a bounded LRU cache (32), and tenant scope can never come from client parameters. `TokenPolicy` (static `--tokens`) and `Account` (`scigraph account add --workspace`) carry an optional `workspace_id`; org-scoped tokens in routed mode get `403 workspace_scope_required`, unknown workspaces `404`. Bound single-workspace serving is unchanged; `/api/v1/auth/me` and login responses report `workspace_id`; app shell reports `mode: "routed"`.
- **Admin session management (TODO-16):** `GET /api/v1/auth/sessions` lists live account sessions and `POST /api/v1/auth/sessions/revoke` revokes one by its session id (the one-way token SHA-256 digest — never the raw token). Both require the `admin` role when auth is enabled. The S12 Settings screen shows an ACTIVE SESSIONS panel with per-session revoke buttons for admin accounts.
- **Experiment-run reproducibility tracking:** `POST /api/v1/experiments/runs` records the outcome (`supported` / `refuted` / `inconclusive`, optional note + evidence_ref) of executing a proposed falsifiable experiment — adjudicator role when auth is enabled, `experiment_id` validated against the currently proposed set. `GET /api/v1/experiments/runs` lists the workspace `experiment_runs.jsonl` log. `GET /api/v1/contradictions` now stamps each experiment with a derived `replication` rollup (`untested` / `replicated` / `contested` / `refuted` / `inconclusive`), and the S09 experiments screen renders it. Runs are append-only, audited as `experiment_run`, and trimmed to the same retention bound as the review queue.
- **Print & ID collateral (KIT-01) and backdrop drops (KIT-02):** 12 print-ready SVGs in `docs/design/collateral/` generated from the Paper artboards — business cards (front/back), staff ID badge, US Letter letterhead, specimen mail label, C-register decal, and six 600×600 pattern tiles (claim-glyph field, contour density, edge grammar, phosphor moment, accession register, ×-node). All text is outlined vector paths; glyph primitives are drawn shapes (absent from the brand fonts' cmap). Generator: `scripts/generate_collateral_assets.py`.
- **Flyer/poster kit (S15) and social kit (KIT-03):** seven more collateral SVGs — A3 poster, 5×7in hand-bill, 2×1m conference banner, verification spec-card handout, 400×400 social avatar, 1500×500 header banner, and 1080×1080 launch post card. Same outlined-vector pipeline; DESIGN_MANIFEST K3/K4 now `SHIPPED + ARTBOARD`.
- **Research log page:** `site/research-log.html` — the KIT-04 comms surface that had no shipped counterpart. Four entries (reject drawer, gate-check, UNSAT cores, deterministic claim glyphs) describing shipped mechanisms, linked from every site footer.
- **Author & citation entity resolution (ADR-017):** new `graph.entities` module resolves paper author strings into deterministic `Author` entities (`auth-<sha256>` ids from normalized token multisets; near-matches stay separate and are flagged `ambiguous_candidate` — never silently merged). `Paper` gains optional `reference_dois` for structured source reference data; `derive_citation_edges` produces `CitationEdge`s only on exact case-insensitive DOI matches (fabricated `10.0000/*` DOIs excluded, ambiguous/unmatched refs produce no edge). New read endpoints `GET /api/v1/authors` and `GET /api/v1/citations`; `GET /api/v1/papers` payloads now carry resolved `author_ids`.
- **Reference-DOI enrichment:** `scigraph fetch --source europepmc --references` enriches PMCID papers with structured reference DOIs parsed from EuropePMC `fullTextXML` JATS `<ref>` entries (`article-id`/`pub-id` with `pub-id-type="doi"` and `ext-link-type="doi"` hrefs — no prose parsing). Best-effort per paper: fetch/parse failures leave `reference_dois` empty rather than blocking ingest. Enables real citation edges once corpora containing matched DOIs are ingested.

## [0.3.1] - 2026-12-02

### Added

- **DOI provenance on claim responses (TODO-9a):** `GET /api/v1/claims` now stamps each claim with its paper's `doi_provenance` tier, so consumers can distinguish connector-trusted identity from record-declared/fabricated without a second lookup.
- **Outlined brand assets (AXIOM v1.0):** all brand SVGs (`wordmark`, `wordmark-extended`, lockups, marks, `og-card`, `social-preview`, `github-avatar`) now use vector paths generated from Space Grotesk 700 / IBM Plex Mono / Archivo Black instead of `<text>` elements — logos render identically everywhere including `<img>` contexts where webfonts can't load. New assets: `wordmark-on-ink.svg` (inkfield variant), `mark-claim-glyph.svg`, `mark-verified.svg`. `og-card.png` regenerated; Space Grotesk 700 added to font loads.

### Fixed

- **Experiment/kind consistency (TODO-11h):** `same_condition` is now a single shared predicate (canonical keys decide; raw fallback casefolds+strips) used by both edge building and contradiction detection, and `propose_falsifiable_experiments` branches on `ContradictionPair.kind` instead of re-normalizing raw condition strings — experiment arms can no longer disagree with the detected contradiction kind.
- **DOI attestation case-insensitivity (TODO-11k):** `doi_is_verbatim` now compares casefolded — DOIs are case-insensitive per the DOI handbook, so canonical-case records attest lowercase prose instead of demoting to `RECORD_DECLARED`.
- **Satisfiability/detection symmetry (TODO-11l):** `check_claim_set_satisfiability` now includes claims whose condition fails canonicalization (raw strip/casefold fallback key, matching `same_condition`) instead of skipping them — the UNSAT check sees the same claim set `detect_contradictions` compares.
- **`from_dict` DOI re-attestation (TODO-11j):** claim re-verification on graph load now attests each paper's DOI once per paper (`paper_doi_verbatim` seam on `verify_claim_verbatim`) instead of once per claim — O(papers × full_text) instead of O(claims × full_text).

### Documentation

- **TODO-9b:** documented that a paper failing the admit gate on re-ingest mutates nothing — the last-admitted row and verified claims stay self-consistent (visible via `IngestSummary.reports` + audit `rejected` status).
- **TODO-9d:** SECURITY.md now notes `_is_loopback_host` name-trusts `localhost` (poisoned local resolver = local-admin precondition; pin `127.0.0.1`/`::1` for unauthenticated binds).
- **TODO-10:** edge-semantics trade-offs documented at the code sites — DOI trailing-punct truncation (models.py), `""` un-normalizable condition keys (claim_graph.py `same_condition`), export-root degenerate cases (workspace.py).

## [0.3.0] - 2026-12-02

### Added

- **Needs-review resolve endpoint:** `POST /api/v1/needs-review/resolve` records operator triage (`accepted`/`dismissed`) for staged EXP-A proposals into append-only `needs_review_resolutions.jsonl` (newest record per `(paper_id, claim_id)` wins; adjudicator role when auth is enabled). `GET /api/v1/needs-review` now returns the pending queue by default with `?include_resolved=true` for full history, and the S04 panel gained ACCEPT/DISMISS actions.
- **Review-queue retention bound:** `needs_review.jsonl` and `needs_review_resolutions.jsonl` are tail-trimmed to the newest 5,000 lines past a 10,000-line cap on every append.
- **HMAC-signed provenance from the CLI:** `--hmac-key env:VAR|file:PATH` on `provenance build|verify` and `workspace export-bundle` signs/verifies manifests; literal keys are rejected so they can't leak via argv.
- **Secret indirection for webhook URLs:** `--webhook-url` on `alert` and `workspace watch add` accepts `env:VAR`/`file:PATH` specs.

### Changed

- **Audit tail reads:** `read_audit_log` uses backward chunked seeks when `limit` is set without an `action` filter — O(tail) instead of O(file) for the common case.
- **Server compute off the global lock:** `GET /`, `/api/v1/report`, `/api/v1/contradictions`, `/api/v1/consensus`, `/api/v1/prioritize`, and `/api/v1/explorer` now run O(claims²) work on a `ClaimGraph.snapshot()` taken under `SciGraphApp._lock`, so `/health` and cheap endpoints are no longer serialized behind report renders.
- **Torn-append resilience:** `read_audit_log`, `read_needs_review`, and the resolution log skip malformed JSONL lines (surfaced via `safe_warn` + `scigraph status` torn-line counts) instead of failing the whole read; `io_utils.append_jsonl` repairs a missing trailing newline before appending so the next record can't merge into a torn fragment. Applied to audit, staging, resolution, and adjudication appends.
- **Committed-mutation audit safety:** all post-commit `record_event` sites inside `_workspace_lock` now use `_committed_event` — an audit-append failure warns instead of reporting an already-committed mutation as failed.
- **Auth hardening:** `AuthGate.enabled` is now a derived read-only property; duplicate `token_sha256` digests are rejected at construction; `/metrics` requires a token when auth is enabled (`/openapi.json` stays public as the published API contract); `/api/v1/audit` now requires the `adjudicator` role.
- **Request-body deadline:** `BODY_READ_DEADLINE_SECONDS` (30s) bounds the whole POST body read, so slow-drip clients can no longer pin handler threads under the per-read socket timeout.
- **PDF self-DOI extraction:** `_load_paper_from_pdf` prefers `DOI:`-labeled/`doi.org` occurrences over first-token capture, so cited DOIs in prose can't be adopted as paper identity.
- **Workspace init race:** `init_workspace` re-checks `workspace.json` inside the workspace flock — concurrent inits now have exactly one winner.
- **`verify --all` removed:** it was a no-op alias of the default (verify already runs all 30 benchmark papers when `--paper-id`/`--input` are omitted).
- **Perf-test flake gate:** wall-clock assertions in `test_scale_perf.py`/`test_exporters_perf.py` are opt-in via `SCIGRAPH_PERF_ASSERTS=1`; functional assertions always run.
- **`accounts.json` permissions:** the account store is chmod'd `0600` on POSIX after every write.
- **Connect-time DNS pinning (TODO-4):** connector fetches and webhook dispatch now resolve the host once and dial only the validated public IPs via `net_guard.build_pinned_https_opener` — `Host` header, TLS SNI, and cert checks keep the original hostname while a DNS rebind between check and connect can no longer redirect traffic to a private address.

## [0.2.0] - 2026-12-02

### Added

- **Demo GIF:** `docs/assets/demo.gif` embedded in the README — real capture of `pipx install axiom-scigraph` → `scigraph demo` → `scigraph status` → HTML report → AXIOM claim-graph and contradiction screens.
- **Operator-provisioned accounts + session auth (ADR-016):**
  - `scigraph account {add,list,disable,enable,passwd,remove}` manages users in a JSON store; `scigraph serve --accounts <file>` enables email+password sign-in. Accounts are never self-serve — eval licenses are issued by sales (AXIOM S26 commercial model).
  - `POST /api/v1/auth/login` (PBKDF2-SHA256 passwords, 10/min/IP rate limit, generic 401s), `POST /api/v1/auth/logout`, `GET /api/v1/auth/me`. Sessions are `sgsess_` bearer tokens (30-day TTL, digest-only storage) resolving through `AuthGate`'s session resolver — all endpoints, RBAC roles, and MCP HTTP transport work unchanged.
  - AXIOM UI: S26 sign-in card gates the app when `accounts_enabled` + `auth_required` and no token is stored; Settings gains an ACCOUNT panel (identity, role, session expiry, sign-out); empty workspaces show a first-run onboarding panel (ingest → verify → explore).
  - `serve --org` may now be used without `--workspace-root` to scope auth org matching on standalone stores (`--workspace` still requires a root).
  - **No payment flow** — pricing is sales-led by design (REQUEST EVAL LICENSE / TALK TO US); no checkout or payment instruments are stored.
- **Marketing site growth pages (AXIOM S22–S26):** `site/pricing.html` (OPEN/TEAM/ENTERPRISE tiers, eval-license CTAs), `site/methodology.html`, `site/signin.html`, `site/careers.html`, plus nav updates — all in the AXIOM marketing register.

## [0.1.1] - 2026-12-01

### Fixed

- **Wheel missing AXIOM UI assets:** `src/scigraph/ui/` (HTML/CSS/JS/SVG) was not declared as package data, so `scigraph serve` from a PyPI install returned "UI shell unavailable" for `/` and `/app`. Added `[tool.setuptools.package-data]` + `MANIFEST.in`; verified all 8 assets ship in wheel and sdist.
- **`scigraph --version` hardcoded:** now resolves from `importlib.metadata` (installed) or `pyproject.toml` (source checkout) so it can never drift from the release version.

## [0.1.0] - 2026-12-01

### Changed

- **PyPI distribution name:** the installable distribution is `axiom-scigraph` (avoids confusion with Springer Nature's SciGraph knowledge-graph product). The `scigraph` console script, import package, and all CLI/API surfaces are unchanged. Extras are `axiom-scigraph[mcp]` and `axiom-scigraph[llm]`; install docs live across README, `site/`, and SECURITY.md.

### Added

- **AXIOM branded product UI (ADR-015):**
  - `/` now serves the AXIOM app shell (`src/scigraph/ui/`: hand-written HTML/CSS/JS, zero-dep per ADR-009) implementing screens S01–S12 — Research Studio, Paper Library, Evidence Inspector, Verify Queue, Claim Graph (SVG, achromatic edges, sha256 claim-glyph mint), Contradiction Specimen with adjudication, Reasoning Inspector, Experiment proposals, Benchmark Dashboard, Research Gaps, Outputs/Reports, Workspace Settings.
  - `/app` serves the same shell ungated so Bearer-token entry is possible before gated calls; `/classic` and `/explorer` preserve the pre-AXIOM explorer (now auth-gated; watch-alert deep links updated).
  - New read endpoints: `GET /api/v1/edges` (graph edges for S05) and `GET /api/v1/benchmark` (cached deterministic benchmark metrics for S09); `GET /api/v1/contradictions` payloads now always carry the content `signature` for adjudication.
  - AXIOM hard rules enforced: `--sg-signal*` restricted to verification-pass chrome, state = shape+glyph+label, designed absences (`— not reported`, `SOURCE-MISSING`, `UNMAPPED`), mandatory honesty line, WCAG 2.1 AA semantics, `prefers-reduced-motion` fallback.
- **AXIOM/EXP-A residuals (TODO-13/TODO-15 follow-up):**
  - `scigraph report` HTML explorer rethemed to `--sg-*` AXIOM tokens (paper/ink light theme, mono data, honesty line); all report content preserved.
  - `GET /api/v1/benchmark/audit` — additive JSON audit bundle (aggregate metrics + per-paper TP/FP/FN outcomes + per-decoy verification results + reports/contradictions/experiments) sharing the single cached deterministic run with `GET /api/v1/benchmark`.
  - `GET /api/v1/needs-review` — read-only, workspace-scoped view of the `needs_review.jsonl` staging queue with `?limit=` tail semantics; reader-role gated like other `/api/v1` reads.
  - S04 Verify Queue renders staged proposals with a designed empty state; S09 Benchmark Dashboard renders the per-extraction-path breakdown, per-paper outcomes table, and retained failure cases (extraction misses + decoy gate leaks); S05 node selection reveals the edge neighborhood with 240ms traverse motion (`prefers-reduced-motion` collapses it).
  - `OpenAICompatExtractor` maps transport/SDK failures to `ProviderTransportError` — distinct from `ProviderResponseError` so dead endpoints never burn the JSON repair-retry; covered by stubbed-transport tests (no network, no `openai` SDK required).

- **Delight scan / productization:**
  - `scigraph demo` — bundled 5-paper open-access showcase corpus (`src/scigraph/demo.py`) plus one curated contradiction paper, ingested into a `demo/showcase` workspace with corpus snapshot and next-step commands.
  - `scigraph watch <dir>` — stdlib polling watcher (`src/scigraph/dirwatch.py`) that re-ingests dropped `.json`/`.pdf`/`.csv`/`.tsv`/`.xml` files into a workspace once their size/mtime signature stabilizes; `--once`, `--interval`, `--json`, graceful Ctrl-C.
  - `scigraph status` — read-only health dashboard (`src/scigraph/status.py`) over a workspace root or standalone store: papers/claims/edges, schema version, watch registry count, audit health incl. torn-line count, last ingest timestamp.
  - `scigraph report --open` — materialize the HTML report (to `--output` or a temp file) and open it via `webbrowser`, degrading gracefully when no browser is available.
  - pipx-ready packaging: `[project.urls]`, extra keywords/classifiers, and README `pipx install` docs.
  - README CI badge now points at the real GitHub Actions workflow.
- **Wave 1 — Core Claim Graph & Symbolic Contradiction Engine (ADR-001):**
  - Typed claim tuples and strict Pydantic v2 domain models (`scigraph.models`).
  - Verbatim evidence verification (`ingest.verifier`), claim graph (`graph.claim_graph`), symbolic contradiction solver (`solver.symbolic`), and 30-paper benchmark (`evals.benchmark`).
- **Wave 2 — CLI, Exporters & Quantitative Regime Solver:**
  - `scigraph` CLI (`scigraph.cli`), interactive HTML explorer (`scigraph.explorer`), quantitative regime boundary solver (`solver.regime`), SARIF/JSON/Markdown exporters (`scigraph.exporters`), and statistical power calculator.
- **Wave 3 — PDF Ingestion & Persistent Graph Store (ADR-002):**
  - FlateDecode PDF extraction and open-access corpus loaders (`ingest.corpus_loader`, `ingest.extractor`, `ingest.open_access_corpus`) and persistent graph storage (`graph.store`).
- **Wave 4 — Multi-Tenant Workspaces, Scoring & HTTP Server (ADR-003):**
  - Isolated multi-tenant workspaces (`scigraph.workspace`), evidence scoring (`graph.scoring`), graph diffing (`scigraph.diff`), and HTTP API server (`scigraph.server`).
- **Wave 5 — Connectors, Provenance, RBAC & Pipeline (ADR-004):**
  - Literature connectors (`ingest.connectors`), provenance tracking (`scigraph.provenance`), RBAC/security controls (`scigraph.security`), configuration (`scigraph.config`), and unified ingestion-to-solver pipeline (`scigraph.pipeline`).
- **Wave 6 — Canonicalization, Prioritization & Alerts (ADR-005):**
  - Entity canonicalization (`graph.canonicalizer`), experiment prioritizer (`solver.prioritizer`), and webhook/alerting (`scigraph.alerts`).
- **Wave 7 — Diagrams, Tabular/PubMed Ingestion, Protocols & Doctor (ADR-006):**
  - Mermaid and Graphviz DOT diagram generation (`scigraph.diagrams`), CSV/TSV and PubMed EFetch XML ingestion (`ingest.tabular`), experimental protocol generation (`solver.protocols`), and environment diagnostics (`scigraph.doctor`).
- **Security:** Centralized SSRF network guards (`net_guard`) with redirect blocking, anti-eviction sliding-window rate limiting, and a documented `SECURITY.md` policy.
- **Operations:** Shared atomic file writes (`io_utils`), SQLite WAL mode with query pushdown, RFC 9110 `HEAD /health` and `405 Allow` responses, `GET /metrics`, `Dockerfile`, and `.env.example`.
- **Accessibility:** WCAG 2.1 AA semantics in the interactive HTML Claim-Graph Explorer (`aria-pressed`, `aria-live`, landmark regions, and keyboard-focusable tables).
- **Lifecycle:** Workspace paper removal (`DELETE /api/v1/papers/{paper_id}` and `scigraph workspace remove-paper`), atomic compliance bundle export (`scigraph workspace export-bundle`), `GET /api/v1/consensus`, `GET /api/v1/prioritize`, `GET /api/v1/audit`, and GraphML diagram export (`scigraph diagram --format graphml`).
- **Provenance & Verification (T0–T2):** Provenance-aware DOI verification (`ingest.verifier`), content-hash claim IDs stable across re-extraction (`ingest.extractor`), and a measured admit-rate spike (`docs/spikes/`) that motivated relaxing `StatisticalEvidence` gating.
- **Platform Hardening (T3–T13, ADR-007/009):** Canonical topic keys across edges, consensus, contradiction detection, and watch diffs; schema versioning with additive-migration rules (`PRAGMA user_version`); `ingest_papers` reports + summary return; additive audit-event schema (`actor`, `idempotency_key`); webhook transport rescue; workspace backup/SPOF runbook (`docs/ops/workspace-backup.md`); consensus-flip watch diff plumbing (`scigraph.watch`).
- **Adjudication (EXP-D, ADR-010):** Signature-keyed contradiction adjudication records (`scigraph.adjudication`, `scigraph.signatures`) with append-only fsync JSONL log, atomic split batches, derived supersession, orphan flagging, `adjudicator` ApiRole, REST (`GET`/`POST /api/v1/adjudications`), CLI (`workspace adjudicate`/`adjudications`), explorer badges + audit trail, and MCP tools.
- **Evidence Weighting (EXP-E):** GRADE-style study-design tiers, recency, and citation weighting in `score_claim_evidence`/`compute_topic_consensus` (`graph.scoring`); `Paper.pub_types`/`cited_by_count` captured from EuropePMC (`ingest.connectors`); deterministic `as_of_year`.
- **MCP Surface (EXP-F, ADR-011):** Model Context Protocol server exposing 12 tools over `SciGraphApp.handle_request` (identical authz/rate-limit/workspace semantics to REST) via the `axiom-scigraph[mcp]` extra — stdio and Streamable HTTP transports, bearer-token resolution, loopback-bind invariant, per-client rate-limit buckets.
- **Corpus-Scale Ingestion (EXP-C, ADR-012):** Incremental claim/edge persistence with single-transaction batch commits (claims + edges + resume cursor), paginated connector cursors with resumable `ingest_state`, per-source rate politeness, canonical-DOI dedup with supersede semantics, schema v2 additive migration, and memory-bounded ingest that never hydrates the full corpus.
- **LLM Claim Extraction (EXP-A, ADR-013):** Injectable `ClaimExtractor` provider seam (`axiom-scigraph[llm]` extra, local-model option, per-run budget caps, recorded fixtures), strengthened verbatim gate with lexical `claim_tuple` field checks against raw evidence spans, deterministic span-offset resolution with `span_ambiguous` → `needs_review.jsonl` staging, content-hash claim IDs, fail-closed per-workspace egress opt-in (D12), and gate reject-rate-by-reason telemetry.
- **Standing Surveillance (EXP-B, ADR-014):** Persisted per-workspace topic-watch registry (`watches.json`) with register/unregister/list across CLI, REST (`/api/v1/watches`), and MCP; `consensus_flip` alerts on direction change or contested↔uncontested transitions keyed by canonical topic; hysteresis + per-watch daily digest cap; uniform post-commit in-lock diff across ingest, removal, verify-persist, connector pulls, and adjudication commits; explorer topic-consensus section with deep-linkable anchors.
- **Verifier Hardening:** Multi-pass adversarial review of the statistical-evidence gate — fold-compound magnitude detection (stem × separator × suffix matrix with approximator/bound-idiom lookahead), claimed-statistic exemption forgery guard, homoglyph/invisible-character normalization, and a documented residual ledger in `TODOS.md`.
- **Operations:** `.github/dependabot.yml` (pip + github-actions, weekly).
