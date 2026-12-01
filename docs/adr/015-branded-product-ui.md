# ADR-015: AXIOM branded product UI — serving model and screen scope

- **Status:** Accepted
- **Owner:** Justin Mafie

## Context

SciGraph's only product surface was `scigraph.explorer` — a single-file,
dark-theme HTML report served at `/`. The design system (AXIOM, Gate-B
approved) specifies an in-app product UI across screens S01–S12
(`docs/design/SCIGRAPH_SCREEN_INVENTORY.md`), with hard rules in
`SCIGRAPH_ENGINEERING_HANDOFF.md` and the epistemic-transparency
constitution in `SCIGRAPH_EPISTEMIC_TRANSPARENCY.md`.

Constraints: ADR-009 keeps the core zero-dependency (stdlib + pydantic
only — no npm, no build step, no framework). The REST API already exists
and must not change shape. The server binds one workspace/org per
`SciGraphApp` instance — there is no workspace switching in the API.

## Decision

1. **Serving model.** Hand-written static assets live in
   `src/scigraph/ui/` (`index.html`, `sg.css`, `sg.js`, `screens.js`,
   `brand/*.svg`) and are served by `SciGraphApp` itself — no build step,
   no new dependencies. `/` now serves the AXIOM app shell with
   per-instance context injected as `window.SG_CTX`
   (`org_id`, `workspace_id`, `api_version`, `mode`, `auth_required`).
2. **Routes.**
   - `/` and `/app` → AXIOM shell. `/` stays inside the existing auth gate
     (as before); `/app` is deliberately ungated so a browser session can
     load the shell and enter a Bearer token before any gated call — the
     shell carries no data.
   - `/classic` and `/explorer` → the preserved pre-AXIOM explorer
     (`render_claim_graph_html`), now auth-gated alongside `/`.
     `consensus_flip_explorer_path` deep links were updated to `/classic`
     so watch alerts keep landing on the explorer's consensus row.
   - `/ui/<asset>` → static assets, traversal-safe allowlist
     (`.css .js .svg .html .txt .json`), unauthenticated (no data).
   - `GET /api/v1/edges` → evidence edges (needed by S05; previously only
     reachable inside the explorer HTML).
   - `GET /api/v1/benchmark` → `evals.benchmark.evaluate_benchmark()`
     payload, computed once and cached per app instance (deterministic).
   - `GET /api/v1/contradictions` payloads now always include the
     content `signature` (previously only implied via adjudication
     status), so the S06 adjudication form can POST
     `/api/v1/adjudications`.
3. **Auth/workspace in the UI.** The UI mirrors the existing model: it
   sends `Authorization: Bearer <token>` on `fetch` when a token is
   stored in `localStorage` (`scigraph.bearer_token`, set/cleared in S12
   Workspace Settings — never echoed back). Workspace context is
   server-bound and read-only in the UI (record-header strip shows
   `SG-WS-<id>` or `SG-LOCAL`); there is no workspace picker because the
   API has none.
4. **Screen scope.** S01–S12 implemented as hash-routed views
   (`#/studio` … `#/settings`) composing existing endpoints. Marketing
   surfaces S13+ are out of scope (residual). S09 reports aggregate
   `BenchmarkMetrics`; per-layout breakdown and failure cases remain
   CLI-only (`scigraph benchmark`) — shown as designed absence.
5. **AXIOM enforcement.** `sg.css` carries the token layer verbatim
   (`--sg-*`); `--sg-signal*` is used only for verification-pass chrome
   (verified lozenge fill, PASS rows) and the S06 contradiction seam.
   State is always shape + glyph + label; the honesty line
   "Verified source ≠ scientific truth" renders on every citation-capable
   screen; missing data renders as `— not reported` / `SOURCE-MISSING` /
   `UNMAPPED`. The only functional motion is instantaneous state commit;
   `prefers-reduced-motion` collapses everything.

## Alternatives Considered

- **Framework/build step (React/Vite/etc.)** — rejected by ADR-009
  zero-dep constraint and the handoff's "no framework" directive.
- **Workspace picker in UI** — rejected: the API binds org/workspace at
  `SciGraphApp` construction; inventing a picker would require new API
  surface for no backend capability.
- **Cookie/session auth for the shell** — rejected: the AuthGate model is
  Bearer-token RBAC; `/app` + localStorage token mirrors it without
  inventing a new flow.
- **Serving the old explorer at `/` and AXIOM at `/app`** — rejected:
  `/` is the product entry point and should be the branded app; the old
  explorer is preserved at `/classic`.

## Consequences & Failure Modes

- The app shell depends on Google Fonts (Space Grotesk, IBM Plex Mono)
  with system fallbacks; offline use degrades to system-ui/mono —
  acceptable per the font strategy (Archivo Black is marketing-only and
  not shipped).
- `/api/v1/benchmark` runs a full deterministic audit on first request
  (~sub-second on the synthetic corpus; cached thereafter). It is
  workspace-independent by design.
- JS glyph minting reimplements SHA-256 in `sg.js` (synchronous, UTF-8
  correct, verified against known vectors) because the mint spec must
  run offline without `crypto.subtle`.
- Residuals: S13+ marketing surfaces, per-layout benchmark failure cases
  over REST, `scigraph report` HTML template token alignment (explorer
  remains the report renderer — noted for a follow-up), and PROPOSED
  component states pending registry promotion.
