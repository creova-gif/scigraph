# ADR-016: Operator-Provisioned Accounts and Sales-Led Commercial Surface
- **Status:** Accepted
- **Owner:** Justin Mafie

## Context

The AXIOM v1.0 design system (Paper file `01M8HV4DQXQQ1TGMG8V6N6WW4A`)
specifies product surfaces that assume user accounts: S26 Sign In,
operator-provisioned eval licenses, and a pricing page whose tiers
(OPEN / TEAM / ENTERPRISE) are all "request eval license" or "talk to us"
— there is no self-serve checkout anywhere in the design. The marketing
site (`site/pricing.html`, `site/signin.html`) repeats this: eval
licenses are issued via sales, not self-serve.

SciGraph already had the hard parts of an auth system: `AuthGate`
constant-time Bearer-token RBAC (`reader`/`ingestor`/`adjudicator`/`admin`),
org scoping, rate limiting, and an ungated `/app` shell for token entry.
What was missing was a way for a *browser* user to obtain credentials
without an operator hand-editing a token policy file.

## Decision

1. **Accounts are operator-provisioned, never self-serve.** A new
   `scigraph account` CLI (`add`, `list`, `disable`, `enable`, `passwd`,
   `remove`, `update`) manages users in a single JSON store
   (`accounts.json`). `update` changes role/org/workspace/label in place —
   sessions resolve policy live from the account record, so no revocation
   is needed (added post-ADR; see CHANGELOG).
   `scigraph serve --accounts <file>` enables the auth surface. This
   mirrors the commercial model: licenses are issued by sales and
   credentials handed out of band.

2. **Passwords are PBKDF2-HMAC-SHA256** (600k iterations, per-hash work
   factor, constant-time verify, dummy-hash timing parity for unknown
   users). Minimum length 12. Email is the identity, normalized
   lowercase.

3. **Sessions are Bearer tokens** (`sgsess_` prefix, 30-day TTL) stored
   only as SHA-256 digests — the same convention as `TokenPolicy`. A
   session resolves through `AuthGate`'s new `session_resolver` hook into
   a `TokenPolicy` carrying the account's role/org, so *every* existing
   endpoint, the MCP HTTP transport, and RBAC checks work unchanged.
   Logout, disable, password rotation, and removal all revoke sessions.

4. **Auth API**: `POST /api/v1/auth/login` (rate-limited 10/min/IP,
   generic `invalid credentials` — never reveals account existence),
   `POST /api/v1/auth/logout`, `GET /api/v1/auth/me` (reports account or
   static-token identity).

5. **UI**: when `accounts_enabled` is in the shell context and no token
   is stored, the AXIOM app renders the S26 sign-in card (email+password,
   token fallback, ORCID noted as hosted-deployments-only). Settings
   gains an ACCOUNT panel with sign-out. An empty workspace shows a
   first-run onboarding panel (ingest → verify → explore).

6. **No payment flow is built.** Pricing is sales-led by design; the
   "REQUEST EVAL LICENSE" CTAs route to contact/eval-request surfaces,
   not checkout. Self-serve billing would contradict the zero-fabrication
   posture (we do not store payment instruments) and the design.

7. **`--org` may now be passed without `--workspace-root`** to scope auth
   org matching on a standalone store — required so account orgs can be
   matched on non-workspace deployments. `--workspace` still requires a
   workspace root.

## Alternatives Considered

- **Self-serve signup + email verification**: rejected — contradicts the
  sales-led licensing model and adds an email dependency the local-first
  tool does not otherwise have.
- **JWT sessions**: rejected — the existing `AuthGate` already does
  constant-time digest lookup; opaque tokens are simpler, revocable
  server-side, and need no signing key management.
- **SQLite for accounts**: rejected — the store is a single JSON document
  written atomically, consistent with `needs_review.jsonl` and watch
  registries; account counts are small (licensed seats).
- **Hosted multi-tenant SaaS**: out of scope — SciGraph is a local
  instrument; `--accounts` supports a *hosted workspace* deployment
  (one operator, many licensed users) without changing the architecture.

## Consequences & Failure Modes

- **Session tokens in localStorage** are XSS-exposed like any SPA token;
  mitigated by the shell being fully static with no third-party scripts,
  `httpOnly` being unavailable to `fetch` anyway, and 30-day TTL +
  server-side revocation.
- **`accounts.json` contains password hashes** — file permissions are the
  operator's responsibility (documented in `scigraph account --help` and
  SECURITY.md); PBKDF2 makes offline cracking expensive.
- **Org scoping is single-org per deployment**: all accounts must share
  the server's `--org`/config `default_org`. Multi-org account stores
  would need per-request org routing — deliberately deferred.
- **Password reset is webhook-mediated, not email-native** — amended
  2026-12-29: `password_reset_webhook_url` delivers single-use
  `sgreset_` tokens through the operator's own channel (mail gateway,
  chatops bridge, ticketing hook). This preserves the no-mail-dependency
  local-first posture while still giving users a self-serve path;
  `scigraph account passwd` remains the operator-mediated fallback.
- **ORCID sign-in is not implemented** — the S26 design shows it as a
  hosted-deployment option; it requires an OAuth provider decision.
