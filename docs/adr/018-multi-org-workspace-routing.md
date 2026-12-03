# ADR-018: Multi-Org Workspace Routing for Hosted Serving
- **Status:** Accepted
- **Owner:** Justin Mafie

## Context

ADR-016 shipped operator-provisioned accounts and session auth, but every
account shares the server's single bound scope: `scigraph serve
--workspace-root R --org O --workspace W` loads exactly one
`(org_id, workspace_id)` graph at startup, and the auth gate rejects any
token whose `org_id` does not equal the bound org. `Account.org_id` exists
in the model but is only ever *checked against* the binding — it cannot
*select* a workspace.

TODOS.md TODO-16 records the residual: "Multi-org account stores: all
accounts share the server's `--org`/config `default_org`; per-request org
routing is deferred."

The commercial model (ADR-016, sales-led eval license) implies one hosted
deployment eventually serving multiple customer orgs. Today that requires
one OS process per org — operationally heavy and it multiplies the
attack surface (each process holds its own accounts file, rate limiter,
and audit log).

The house invariants that constrain the design:

- **Tenant isolation is absolute.** A token for org A must never read or
  mutate org B's papers, claims, needs-review queue, watches, or audit
  log — including via query parameters.
- **Determinism / fail-closed.** Workspace resolution must be derived
  from authenticated token claims, never from client-supplied scope
  parameters. Unknown org/workspace → 403/404, never a fallback.
- **Local-first stays local-first.** Single-workspace `serve` (no
  accounts, or accounts + bound `--org`/`--workspace`) must behave
  byte-for-byte as today. Multi-org is opt-in.

## Decision (proposed)

1. **Tokens carry an optional `workspace_id` claim.** `TokenPolicy`
   (static `--tokens` entries) and `Account` gain an optional
   `workspace_id: str | None`. Account provisioning gains
   `scigraph account add --workspace <slug>`; sessions inherit the
   account's workspace at login. `None` means "org-scoped token" —
   valid only in bound mode against the server's default workspace,
   exactly as today.

2. **Two serving modes, explicitly chosen at startup:**

   - **Bound mode (unchanged):** `--org` + `--workspace` given → single
     workspace graph loaded at startup; org check stays as-is.
   - **Routed mode (new):** `--workspace-root` + `--tokens` (or
     `--accounts`) given *without* `--org`/`--workspace` → no graph is
     loaded at startup. Each authenticated request resolves its scope
     from the token's `(org_id, workspace_id)` claims.

   `--org` alone remains valid: it scopes auth org-matching without
   binding a workspace (pre-existing behavior for standalone stores and
   unbound workspace serving). Routed mode engages only when *neither*
   `--org` nor `--workspace` is in effect.

3. **Scope comes from the token, never the request.** In routed mode,
   workspace-scoped endpoints ignore any client-supplied org/workspace
   parameters entirely; the authenticated `(org_id, workspace_id)` is
   the only scope. This is the critical difference from bound mode,
   where scope is a server constant. Query params that today select
   sub-resources (e.g. `?paper_id=`) are unaffected; params that would
   imply scope are rejected as unknown/ignored per endpoint contract.

4. **Graphs are resolved lazily and cached.** `SciGraphApp` gains a
   bounded cache `dict[(org_id, workspace_id), ClaimGraph]` behind the
   existing workspace lock, populated via
   `WorkspaceManager.load_graph`. Cache is per-process, keyed by the
   validated slug pair, and invalidated on workspace re-ingest within
   the same process (the lock already serializes mutations). Memory is
   bounded by an LRU cap (proposed: 32 workspaces) — eviction reloads
   from disk, which is the source of truth.

5. **`/api/v1/auth/me` and login responses include `workspace_id`** so
   clients can display and verify their resolved scope. `/health`
   reports `mode: "routed"` plus the count of cached workspaces, not
   per-tenant data.

6. **Admin surfaces stay single-scope.** Session management
   (`/api/v1/auth/sessions*`) is deployment-wide and remains
   admin-gated regardless of the caller's org — an admin token is a
   deployment role, not a tenant role. Workspace watches, adjudications,
   and audit log reads resolve to the *caller's* workspace in routed
   mode.

## Alternatives Considered

- **Process-per-org (status quo).** Zero code, but N processes, N
  accounts files, N audit logs, and N failure domains for what is
  logically one deployment. Rejected as the target state; remains the
  fallback for tenants needing hard isolation.
- **Path-based routing** (`/o/{org}/w/{ws}/api/...`). Rejected: puts
  tenant identity in URLs (logs, referer headers, browser history),
  breaks the existing `/api/v1` contract, and tempts implementations to
  trust the path over the token.
- **Single shared graph across orgs with row-level filters.** Rejected:
  SciGraph's store is file-per-workspace with content-hash identity;
  cross-tenant filtering inside one graph would violate the
  verbatim-binding provenance model and make deletion/audit semantics
  ambiguous.
- **Workspace_id mandatory on all accounts.** Rejected for
  compatibility: existing accounts files and bound-mode deployments
  must keep working; `None` preserves current semantics.

## Consequences & Failure Modes

- **Cache coherence:** a workspace re-ingested through *another*
  process while cached here serves stale graph data until eviction or
  restart. Mitigation: document that routed mode assumes a single
  writer per workspace (same assumption bound mode already makes); a
  future `store_version`/mtime check can invalidate cheaply.
- **Memory:** up to `LRU cap` graphs resident. Each graph is the
  paper+claim set for one workspace — fine for eval-scale corpora,
  needs measurement before large tenants.
- **Token claim migration:** static `--tokens` files gain an optional
  field — old files load unchanged. Account files gain an optional
  field — old files load unchanged (`Account` is `extra="forbid"`, so
  the field must be added before any file uses it; no migration needed
  since it defaults to `None`).
- **Org-only tokens in routed mode:** a token with `workspace_id=None`
  in routed mode is rejected (403 `workspace_scope_required`) — there
  is no default workspace to fall back to without reintroducing the
  ambiguity this ADR removes.
- **Audit attribution:** audit events already record actor labels;
  routed mode adds the resolved `(org_id, workspace_id)` to the event
  detail so cross-tenant audit queries stay unambiguous.
- **What this does NOT do:** it does not add self-serve org signup,
  per-org billing, or ORCID sign-in — those remain TODO-16/ADR-016
  residuals gated on provider decisions.
