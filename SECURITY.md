# Security Policy

## Supported Versions

The following versions of `scigraph` currently receive security updates:

| Version | Supported          |
| ------- | ------------------ |
| 0.1.x   | :white_check_mark: |
| < 0.1.0 | :x:                |

## Reporting a Vulnerability

If you discover a security vulnerability in `creova-gif/scigraph`, please report it responsibly without opening a public GitHub issue.

- **Preferred channel:** Submit a private report via GitHub Security Advisories at <https://github.com/creova-gif/scigraph/security/advisories/new>.
- **What to include:** A clear description of the issue, affected component or endpoint, steps to reproduce (or proof-of-concept), and potential impact.
- **Response timeline:** We aim to acknowledge receipt within 48 hours, provide an initial triage assessment within 5 business days, and coordinate disclosure once a fix is released.

## Implemented Security Controls

`scigraph` enforces defense-in-depth controls across ingestion, API serving, workspace isolation, and provenance:

- **Verbatim DOI / Span Verification:** Claims and extracted evidence spans are validated against source document spans and DOI provenance before graph insertion, preventing ungrounded or fabricated citations.
- **PDF Decompression Bomb Guard:** PDF ingestion enforces a cumulative 50 MiB `/FlateDecode` decompression limit per document to mitigate memory-exhaustion and zip/PDF bomb attacks.
- **SSRF Protection:** Outbound fetches require `https://` URLs, resolve DNS and block private, loopback, link-local, multicast, reserved, and CGNAT (`100.64.0.0/10`) IP ranges, and disable HTTP redirects (`no-redirect` guard).
- **Bearer RBAC & Anti-Eviction Rate Limiting:** HTTP endpoints enforce Bearer token role-based access control alongside anti-eviction rate limiting to prevent brute-force and cache-eviction abuse. `scigraph serve` refuses to bind a non-loopback host without `--tokens` (fail-closed); unauthenticated serving is loopback-only. The loopback check trusts the `localhost`/`localhost.` names literally — a poisoned local resolver or hosts file could rebind them to a public interface (requires local admin; informational residual, TODO-9d). Pin `127.0.0.1`/`::1` explicitly for unauthenticated binds.
- **Workspace `org_id` & Path-Traversal Isolation:** Tenant workspaces are strictly scoped by `org_id` with canonicalized path-traversal checks ensuring all file reads and writes remain confined to the tenant's workspace root.
- **HMAC-SHA256 Provenance:** Graph artifacts, audit records, and provenance manifests support HMAC-SHA256 integrity signing and verification.
- **MCP Transport Auth Boundary:** The optional MCP surface (`axiom-scigraph[mcp]` extra, `scigraph mcp`) reuses `AuthGate`/`TokenPolicy` unchanged. Stdio transport is a local trust boundary — whoever launches the process controls credentials via `--bearer-token(-file)` or `SCIGRAPH_MCP_BEARER_TOKEN(_FILE)` env vars, and calls fail closed (401) when policies are configured without a token. Streamable HTTP requires a per-call `Authorization: Bearer` validated by the SDK token verifier plus per-tool role checks in `SciGraphApp`; non-loopback binds without `--tokens` are refused. See `docs/adr/011-mcp-surface.md`.
