# TODOS

Deferred items from plan reviews. Each entry carries enough context to pick up cold.

## TODO-1: Decide PyPI package name before first external release

- **What:** Decide the PyPI/import name for the package before the first external release (TASKS.md:17).
- **Why:** `scigraph` collides with Springer Nature's established SciGraph brand (scholarly linked-data platform). Publishing under a colliding name invites confusion and rename churn after adoption.
- **Pros:** Naming decided deliberately rather than by collision fallback; keeps `pyscigraph` and alternatives on the table while release timing is unknown.
- **Cons:** Deferred branding decisions tend to stay deferred until renames get expensive.
- **Context:** `pyproject.toml` currently names the project `scigraph`. `pyscigraph` exists on PyPI as a distinct package. Surfaced by outside-voice review of `docs/plans/2026-11-28-scigraph-ceo-plan.md`.
- **Effort estimate:** human S / CC S.
- **Priority:** P1 — blocks publish, not development.
- **Depends on / blocked by:** nothing; must resolve before TASKS.md:17 external release.

## TODO-2: Incremental upsert save path for large corpora

- **What:** Replace `save_graph`'s DELETE-all + full re-INSERT (`src/graph/store.py:82-118`) with an upsert that touches only changed papers/claims/edges.
- **Why:** At 100k-paper corpus scale every ingest batch rewrites entire tables, including `full_text` payloads. Accepted EXP-C bounds (bounded ingest, topic-scoped diff) keep this tolerable but it will dominate a large-corpus ingest profile.
- **Pros:** Correct and simple today (single transaction, no drift); clear trigger — implement only when a measured ingest profile shows DELETE-all dominating.
- **Cons:** Upserts add bookkeeping (which rows changed) and a divergence risk if tracking misses a mutation; doing it prematurely buys complexity against an unmeasured bottleneck.
- **Context:** Surfaced by /plan-eng-review Section 4 of `docs/plans/2026-11-28-scigraph-ceo-plan.md`. `save_graph` runs inside `workspace._workspace_lock`; WAL + synchronous=NORMAL already set. Start: measure ingest profile at corpus scale post-EXP-C; if DELETE-all dominates, add per-claim upsert keyed on content-hash claim_id + per-paper upsert keyed on paper_id, with edge diffing per touched topic.
- **Effort estimate:** human M / CC S.
- **Priority:** P3 — follow-up after EXP-C.
- **Depends on / blocked by:** EXP-C bounded ingest + claim-ID re-key (content-hash IDs make upsert keys stable); a measured profile showing DELETE-all is the limiter.

## TODO-3: Tail-read for audit log reads

- **What:** Give `read_audit_log` (`src/scigraph/workspace.py:330`) a seek-based tail read instead of whole-file `read_text().splitlines()`.
- **Why:** audit.jsonl grows one line per event, unbounded; every `limit=N` call currently pays O(file) — read latency and memory grow with workspace age.
- **Pros:** Simple correctness today; deferral is cheap because call sites pass `limit` already.
- **Cons:** Tail-seek parsing has edge cases (partial trailing line, multi-byte UTF-8 boundaries); not worth it while files are small.
- **Context:** Surfaced by /plan-eng-review Section 4. Revisit when audit files exceed ~10k lines or `limit` reads show up in a profile. `export_workspace_bundle` needs the full read regardless — keep a full-read path for it.
- **Effort estimate:** human S / CC XS.
- **Priority:** P3 — follow-up.
- **Depends on / blocked by:** nothing; independent of expansion sequence.

## TODO-4: SSRF connect-time resolution pinning (DNS-rebind TOCTOU)

- **What:** `net_guard.assert_public_dns_resolution` validates resolved IPs, but `urllib` re-resolves the hostname at connect time in `connectors.default_https_fetcher` and `alerts.dispatch_webhook_alert` — a DNS-rebinding answer between check and connect can point at a private IP. Also audit the injected-`sender` path in `dispatch_webhook_alert`, which skips the DNS layer entirely (test seam; production senders should be wrapped by the guarded default).
- **Why:** Residual after the proxy-env bypass fix (ProxyHandler({}) now disables env proxies); documented TOCTOU in ADR-004/005. Bounded: connectors hardcode arxiv/europepmc; webhook URLs are operator-supplied.
- **Context:** Ship-pass-1 findings (adversarial F2, red-team alerts.py:108, batched-security net_guard:47). Fix = connect to the validated IP (pinned resolver / URL rewrite with Host+SNI preserved) or a resolver-pinning opener.
- **Effort estimate:** human M / CC M.
- **Priority:** P2.
- **Depends on / blocked by:** none.

## TODO-5: Audit log read resilience vs torn tail lines

- **What:** `read_audit_log` (workspace.py) strict-validates every line — one torn append (crash mid-write) makes all subsequent reads raise. Decide the contract: fail-loud is integrity-safe but self-DoSes `/api/v1/audit`; options are skip+surface corrupt tail as a distinct error entry, or quarantine.
- **Why:** Ship-pass-1 red-team finding. Fail-loud is defensible for a tamper-evident trail; needs a design call on availability-vs-integrity.
- **Context:** Surfaced by ship pass 1 (workspace.py:455).
- **Effort estimate:** human S / CC S.
- **Priority:** P3.
- **Depends on / blocked by:** none.

## TODO-6: Server compute paths outside the global lock

- **What:** `GET /`, `/api/v1/report`, `/api/v1/prioritize`, `/api/v1/consensus` run O(claims²) `detect_contradictions` + render inside `SciGraphApp._lock`, serializing `/health` under load (liveness probes fail; one request pins the process). Move report/contradiction compute onto a consistent snapshot taken under the lock, then release.
- **Why:** With token auth now required beyond loopback, exposure is reduced but any authenticated client can still pin the server.
- **Context:** Ship-pass-1 red-team finding (server.py:564). Related: per-read 30s socket timeout allows slow-drip thread pinning; keep-alive 413 path doesn't drain the declared body (misaligned pipelined parse).
- **Effort estimate:** human M / CC M.
- **Priority:** P2.
- **Depends on / blocked by:** none.

## TODO-7: Dead CLI/config surface audit

- **What:** `--all` on `scigraph verify` parsed but unused; `provenance`/`export-bundle` HMAC key paths unreachable from CLI; `/metrics` + `/openapi.json` remain unauthenticated when AuthGate is configured (confirm intent — mild info disclosure). Also: `AuthGate.authorize` is last-match-wins on duplicate token_sha256; `/api/v1/audit` needs only `reader` (admin role unused); `scigraph alert` webhook_url in argv leaks to shell history/process list — prefer env/file input. Wall-clock perf assertions in test_scale_perf.py:92 + test_exporters_perf.py:192-233 will flake on loaded CI — gate behind an opt-in marker.
- **Why:** Ship-pass-1 informational cluster (adversarial F8/F9, targeted a/b/e, batched-testing). Each is small; batch them.
- **Effort estimate:** human S / CC S.
- **Priority:** P3.
- **Depends on / blocked by:** none.

## TODO-8: Design-doc residue (exploratory artifacts)

- **What:** 4 residual design-checklist findings on docs/design artifacts: extreme negative tracking on directions/03 (decorative), signal-color decoration on directions/05 (violates own accent_rule), 9px honesty caption on screens/s14 (below declared scale), 120px 404 numeral on screens/s25 (above display-xl token).
- **Why:** Exploratory direction files are aspirational, not the approved system; screens/s14 tiny-text is on an approved screen and worth a token decision.
- **Context:** Ship-pass-1 design-lite + batched-design findings.
- **Effort estimate:** human S.
- **Priority:** P3 — next design pass.
- **Depends on / blocked by:** none.

## TODO-9: Pass-2 residual items (design calls)

- **What:** (a) Provenance tiers are invisible to claim consumers — `doi_provenance` lives on the paper; `GET /api/v1/claims` cannot distinguish a verified claim on connector-trusted DOI vs record-declared. Consider propagating tier into claim-facing responses or requiring `provenance_verified` for workspace persist. (b) Re-ingesting a previously-admitted paper that now fails the admit gate leaves its stale claims in the graph silently — document or clean. (c) `watch_fire`, `watch_suppress`, `adjudicate`, `needs_review` action literals are declared but never emitted — schema ahead of emitters. (d) `_is_loopback_host` name-trusts `localhost` — a poisoned local resolver could rebind (requires local admin; informational).
- **Why:** Ship-pass-2 findings (adversarial #4, fix-delta #16/#13, both INFOs).
- **Context:** workspace.py:285 admit gate; server.py claim responses; WorkspaceAction literal.
- **Effort estimate:** human S / CC S.
- **Priority:** P3.
- **Depends on / blocked by:** none.

## TODO-10: DOI-token edge semantics (documentation/follow-up)

- **What:** (a) Real registered DOIs ending in `.,;:)]}` (e.g. SICI-style `10.x/foo(1)`) are truncated at prose-capture — internally consistent (still attests PARSED) but a structured record declaring the canonical form won't match (fail-closed RECORD_DECLARED). (b) Two distinct un-normalizable conditions both map to `""` and compare equal — can misclassify CONDITION_DEPENDENT divergences as DIRECT_DIRECTION_CONFLICT (same convention as build_edges). (c) Export root check's drive-root/`/` degenerate cases — unreachable on supported (POSIX-only) platforms.
- **Why:** Ship-pass-4 LOW findings; each is a bounded trade-off, none blocking.
- **Context:** models.py clean_doi_token/doi_is_verbatim; solver/symbolic.py condition compare; workspace.py export guard.
- **Effort estimate:** human S / CC S.
- **Priority:** P3.
- **Depends on / blocked by:** none.

## TODO-11: Adversarial-pass deferred findings (Step 11, F5-F13)

- **What:** (a) `record_event` call sites inside `_workspace_lock` raise post-commit → committed mutation reported as failure, retried ops hit inconsistent state; divergent from the dispatcher's never-propagate contract (workspace.py). (b) `AuthGate.enabled` is a writable attribute — post-bind swap voids the loopback invariant; make it a derived property (security.py). (c) First-DOI-token capture can adopt a cited/reference DOI as self-identity; prefer `DOI:`-labeled occurrence (corpus_loader.py). (d) Slow-drip request bodies pin handler threads — needs an overall request deadline, not per-read (server.py; relate to TODO-6). (e) `read_audit_log` corrupt-line failure maps to HTTP 400 not 500 (server.py; relates to TODO-5). (f) Export manifest `audit_chain_head` excludes the export event itself — verifier replaying live log sees mismatch; correct-by-construction but undocumented (workspace.py). (g) init_workspace check-then-create TOCTOU (workspace.py).
- **Why:** Ship Step-11 adversarial findings F5-F13; MEDIUM/LOW, none blocking after F1-F4 fixes.
- **Context:** src/scigraph/workspace.py, src/scigraph/server.py, src/scigraph/security.py, src/ingest/corpus_loader.py.
- **Effort estimate:** human M / CC M.
- **Priority:** P2.
- **Depends on / blocked by:** none.
- **Pass-2 residuals also deferred here:** (h) `same_condition` predicate duplicated with byte-exact raw fallback — casefold/strip it and share one predicate; `propose_falsifiable_experiments` uses bare `_normalize_entity` and disagrees with `detect_contradictions` (symbolic.py:221). (i) `load_claims_and_edges` is a permanently unverified projection — keep internal-only or re-verify lazily (store.py:166). (j) `from_dict` re-verification is O(claims × full_text) — cache per-paper DOI attestation and cap span sizes (claim_graph.py:254). (k) `doi_is_verbatim` is case-sensitive while real DOIs are not — canonical-case records vs lowercase text demote to RECORD_DECLARED (models.py). (l) empty-canonical claims are skipped in satisfiability but still compared in detect_contradictions — kind/UNSAT asymmetry (symbolic.py:104 vs 152).
- **Pass-3 residuals also deferred here:** (m) `record_event` call sites inside `_workspace_lock` can raise post-commit — committed mutation reported as failure (workspace.py). (n) `load_claims_and_edges` returns stored edge payloads verbatim — trusted projection documented in docstring; any future edge consumer must route through `load_graph` (store.py:166). (o) edge/contra/exp ids are sequential not content-derived — canonical under claim_id ordering now, but a same-count different-claims payload still renumbers; hash-based ids would be stronger (claim_graph.py, symbolic.py). (p) `from_dict` ignores the serialized canonicalizer config — a graph built with custom alias rules reloads under defaults (claim_graph.py). (q) `from_dict` re-verification is O(claims × full_text) and `build_edges` is O(k²) per topic group — a crafted bundle can pin load; cap group size or memoize (claim_graph.py). (r) metric-shape gate on `effect_size_raw` is heuristic — a verbatim `<word> = <digit>` substring still earns the evidence weight; a parsed numeric field would be stronger (verifier.py).
- **Pass-4 residuals also deferred here:** (s) effect-slot strictness contract — `effect_size_raw` that is verbatim but not metric-shaped (e.g. `(ITT; ...)`, `(adjusted model; ...)`, Unicode `β = 0.4`) fails the whole claim; contract is "metric-with-digit or drop" (verifier.py). (t) `[^\w\s]*\d` over-blocks no-space adjacency like `p = 0.01[0.2]` — conservative, revisit if hand-authored corpora hit it. (u) pre-hardening `graph.db` stores whose claims violate the new gates are unloadable (`from_dict` raises) — release-note the hard boundary, no migration path (store.py/claim_graph.py).
- **Pass-5 residuals also deferred here:** (v) cross-sentence stat recombination — `_raw_token_in_span` attests each raw independently anywhere in the span, so `n = 400` and `p = 0.001` stated in different sentences can be recombined into one attested claim; consider a max span length or same-parenthetical co-location requirement (verifier.py). (w) space-separated second numeric value (`p = 0.05 0.01`, `n = 10 00`) still attests — `<space><digits>` of 1-2 digits is kept for legit prose like `n = 40 3 reps`; narrower than the old whitespace gap but not closed (verifier.py). (x) same-paper claim stuffing — distinct claim_ids with identical content on one paper mint same-paper SUPPORTS edges; bounded (no REPLICATES weight) and same-content repeats are legitimate on the extract path, so no dedup at load (claim_graph.py). (y) `_P_TOKEN_PATTERN` is lowercase-p only while `_N_TOKEN_PATTERN` accepts `[nN]` — hand-authored `P = 0.05` raws get P_VALUE_NUMERIC_MISMATCH (verifier.py). (z) semantic effect-label ambiguity — verbatim `d = 0.10`/`hr = 3` in non-effect contexts still gates through; a parsed numeric effect field would be stronger than regex shape (verifier.py, symbolic.py). (aa) `check_claim_set_satisfiability` UNSAT-core strings keep input order — cosmetic unless consumers parse them (symbolic.py).
- **Pass-6 residuals also deferred here:** (ab) letter-suffixed compound continuations still attest a prefix raw — `n = 10` inside `n = 10-fold`/`n = 10-year`/`n = 10/arm`; the right boundary only blocks digit/marker continuations, and the extractor's own `n\s*=\s*\d+` capture emits the prefix too (verifier.py, extractor.py). (ac) fuzzy near-duplicate replay — the text key is exact after Cf-strip+whitespace collapse, so a replayed source with small word edits still loads; shingle/simhash dedup would be stronger (claim_graph.py). (ad) `[^\w]*[%‰‱]` still bridges parens — `n = 10 (3%)`-style annotation claim is ambiguous; kept conservative (verifier.py). (ae) `(?![np]\b)` n/p exclusion is evadable by glued prefixes (`n1 = 30`, `np = 2`, `n.x = 5`, `p.adj = 0.03`); tightening to n/p-prefixed labels would also reject legit `nnt`/`power`/`p.adjusted` metric names — semantic ambiguity stays documented (verifier.py). (af) `,`/space into ≥3 digits blocks ambiguous prose (`n = 40, 200 males`, `p < 0.05, 100% responded`) — fail-closed, no corpus measurement of the recall cost (verifier.py).
- **Pass-7 residuals also deferred here:** (ag) comma/semicolon separator then a signed digit (`n = 10 , -5`, `n = 10; -5`) still attests — `,`/`;` are excluded from the connector class (verifier.py). (ah) a Cf char (e.g. ZWSP) inside `[^\w\s]*\d` can bridge a paren to a digit — `n = 10\u200b(3 replicates)` over-blocks on PDF-extraction artifacts; evaluating boundaries on Cf-stripped text would shift offsets (verifier.py). (ai) `save_graph` serializes in-memory state without re-running `from_dict` validation — a `graph._claims[...]` poke persists an unloadable store; only the `_*` test seam can reach it, but pass-6's invariant ("never persist a state the loader rejects") does not cover the save boundary (store.py). (aj) `_admit_paper` is O(papers × full_text) per admission — O(k·m) for a k-paper batch into an m-paper graph; a maintained text_key index would amortize (claim_graph.py). (ak) `run_benchmark_audit` in `_cmd_report` is outside the ingest try/except — an `_admit_paper` raise there would propagate uncaught (cli_handlers.py). (al) fabricated `10.0000/<stem>` DOIs can still collide on sanitized stems (`study 1.pdf` vs `study_1.pdf`) — allowed now since the tier is dedup-exempt, but content-hash suffixes would give distinct identities (corpus_loader.py, tabular.py).
- **Pass-9 residuals also deferred here:** (ap) marker tail excludes `=`/`/`/`(` deliberately — `n = 10 to =15`, `n = 10 or/15`, `n = 10 vs: 15`, `n = 10 vs (15)`, `n = 10 (vs) 15`, `n = 10 versus the 15`, `n = 10 v.s. 15`, `n = 10 to <15` still attest; `=`/`/` after `or`/`and` are legit metric separators (`or = 1.5` odds ratio) and the tail only tolerates `[\s\-–—+±~.]` — widening further over-blocks legit prose like `or (95% CI)` (verifier.py). (aq) `or`/`and`+digit is inherently ambiguous — `n = 10 or 15` (disjunction) and `p = 0.05 and 95% CI` (co-statistic) both block; semantic disambiguation needs parsing, not regex (verifier.py). (ar) marker introducer `[^\w]+` spans sentence boundaries — `Results: n = 40. Over 5 years, 12 events.` rejects a verbatim-true raw; excluding `.!?` would reopen `n = 10. To 15 enrolled` — needs a corpus recall measurement, not more regex (verifier.py; extends an).
- **Pass-8 residuals also deferred here:** (am) marker+connector composition — `n = 10 or.5`, `n = 10 and=15` attest (marker needs `[ws-]*digit`, connector needs the first char to be punct; the two branches don't compose) and spelled-out continuations (`n = 10 to fifteen`) attest (verifier.py). (an) duration/period markers over-block — `n = 40 over 3 years`, `n = 30 through 2020`, `n = 50 until 2019`, `p = 0.05 and 95% CI` are verbatim-true raws rejected by the marker clause; fail-closed, recall cost unmeasured (verifier.py). (ao) the ingest error-audit covers only `replace_paper_claims` ValueErrors — `load_graph`/`build_edges`/`save_graph`/`run_watch_diff` failures in the same lock escape unaudited; error events also report batch-computed counts, not persisted counts (workspace.py).
- **Pass-11 residuals also deferred here:** ~~(as) `_BOUNDARY_RAW_SCAN` caps the raw scan at 2048 chars~~ — resolved in pass-12: the tail scan is unbounded and the window measures normalized chars. (at) `safe_warn` has no test coverage — the `-W error` stderr fallback path is untested (io_utils.py). (au) `strip_format_chars` is applied at DOI/verbatim/text-key boundaries but `full_text` itself is stored unstripped — a Cf-difference between store and re-check input can never diverge today only because every comparison normalizes first; a future raw-comparison consumer must use the helper (models.py, claim_graph.py).
- **Pass-12 residuals also deferred here:** (av) superscript/spaced exponents attest — `n = 10² screened`, `n = 10 e-15` (No-category chars and `e` are not continuations); footnote vs exponent semantics are ambiguous (verifier.py). (aw) `;`-into-3-digit asymmetry — `n = 10; 500` attests while `, 500` blocks; `;` is a sentence separator, not a grouping char, kept consistent with the `;`-list exemption (verifier.py). (ax) the homoglyph table covers common Cyrillic/Greek lookalikes only — a full confusable skeleton (other scripts, digit lookalikes) is a larger project (verifier.py). (ay) `,`-prefixed signed values now block (`n = 12, −0.3 SD`) — the punct-run collapse prefers the connector over the separator; plausible-prose recall cost unmeasured (verifier.py). (az) marker-word splits via interposed punct/space/underscore — `n = 10 t_o 15`, `n = 10 t o 15`, `n = 10 o.r 15` attest; `t_o` is one `\w` token and `o.r` splits outside every arm (verifier.py; extends am/ap).
- **Pass-13 residuals also deferred here:** (ba) diacritic marker variants — `n = 10 tó 15`, `n = 10 tö 15`, `n = 10 tȯ 15` attest; NFKC does not decompose canonical-composite letters, and the accent/dot renders visibly so the raw is defensible verbatim (extends az). (bb) homoglyph table coverage is best-effort — Cherokee, Georgian, other lookalike scripts and digit confusables remain (extends ax). ~~(bc) comparative idioms after a comma introducer (`n = 10, or more`) still attest~~ — resolved in pass-14: the comparative arm now accepts any non-word introducer. (bd) fractions and non-Nd numerals — `n = 10 ½`, `n = 10 Ⅻ`, CJK numerals attest inside the documented space+digit residual (extends w). (be) bracket-first punct runs keep the annotation exemption — `n = 10 ,(-15` attests; consistent with `n = 10 (-15)` legit but the connector survives visually (verifier.py; pinned by regression test in pass-14). (bf) `n = 10 ;15`/`; 500` attest — `;` is a list separator, not a grouping char (extends aw). (bg) legit Greek/Russian text folds homoglyphs into marker words — `n = 10 νο 15` blocks even when `ν` is genuinely Greek; conservative direction (verifier.py).
- **Pass-14 residuals also deferred here:** (bh) `per` + digit over-blocks legit prose — `n = 10 per 2 groups`, `n = 40 per 1000 person-years` reject; disambiguation needs parsing (extends an). (bi) version strings block — `n = 10 v1.2`, `ε5`/`ν5` fold to `e5`/`v5` and trip the e-notation/`v` arms; antigen/version recall cost unmeasured (extends bg). (bj) `=`/`(`/`'` excluded from the marker bridge deliberately — `n = 10 to =15`, `n = 10 vs (15)` still attest; `=` is a legit metric separator (`or = 1.5` odds ratio) (extends ap). (bk) `n = 10 and 95% CI`-style co-statistics without a comma still block — the `and` arm requires whitespace/dash and no comma exemption (extends an/aq). (bl) `full_text` is stored unstripped — every consumer normalizes first today (strip_format_chars at DOI/verbatim/text-key boundaries); a future raw-byte consumer must reuse the helper (extends au; now three boundary sites share it: models.py doi_is_verbatim, verifier.py, claim_graph.py text key).
