# Workspace Backup & Recovery Runbook

Scope: `WorkspaceManager` tenant workspaces (`<root>/<org_id>/<workspace_id>/`).
Each workspace is a self-contained directory — the recovery unit is the
directory, not any single file.

## Files that matter

| File | Role | Replaceable? |
|------|------|--------------|
| `workspace.json` | tenant config (org/workspace/name/created_at) | no — recreate with `workspace init` |
| `graph.db` (+ `-wal`/`-shm`) | **the graph — single point of failure** | no — this is the data |
| `audit.jsonl` | append-only provenance event trail | no — evidence trail, not a data replay log |
| `adjudications.jsonl` | append-only adjudication decisions (EXP-D) | no — read model derives dismissals/splits from it |
| `.workspace.lock` | advisory flock file | yes — regenerated |

`audit.jsonl` records *actions and counts*, not paper payloads. It is the
provenance and replay-intent trail — it tells you what happened and lets you
re-drive ingestion from source corpora — but it cannot rebuild `graph.db` on
its own. A backup that omits `graph.db` restores a workspace skeleton, not the
data.

## Backup procedures

Pick one; all copy the same set: `workspace.json`, `graph.db`, `audit.jsonl`.

1. **SQLite online backup (preferred, safe under load).** `graph.db` runs in
   WAL mode with `busy_timeout`; use the SQLite backup API rather than copying
   the file while writers may be active:

   ```bash
   python3 -c "
   import sqlite3
   src = sqlite3.connect('/path/to/org/ws/graph.db')
   dst = sqlite3.connect('/backups/org/ws/graph.db')
   src.backup(dst)
   "
   ```

   Then copy `workspace.json` and `audit.jsonl` normally.

2. **Workspace bundle export (portable snapshot).**
   `scigraph workspace export-bundle --org X --workspace Y --output <dir>`
   writes `graph.json`, `provenance.json`, `workspace.json`, `audit.jsonl`,
   and `adjudications.jsonl` (when present) as
   an atomic bundle — the right artifact for off-host or long-term retention,
   and HMAC-signable for integrity.

3. **Cold copy (only when the process is stopped).** Copy the whole workspace
   directory. Never copy `graph.db` alone while a live process might hold WAL
   frames — a checkpoint may not have flushed them.

## Restore

- **From `graph.db` backup:** stop the process, place the backed-up `graph.db`
  (and `workspace.json`/`audit.jsonl`/`adjudications.jsonl`) in the workspace
  directory, restart.
- **From bundle:** `workspace init` a fresh workspace, then `scigraph workspace
  ingest` the bundle's `graph.json` papers into it. Two caveats: (1) provenance
  re-derives from evidence — connector-sourced papers whose DOI is absent from
  their own `full_text` land as `record_declared` and are rejected by the admit
  gate unless you pass `--trust-connector-provenance` (the operator's explicit
  assertion that the file came from trusted connectors); (2) claims and edges
  are re-derived deterministically — the bundle's `audit.jsonl` and
  `provenance.json` are retained alongside for evidence continuity. To
  preserve adjudication decisions, copy the bundle's `adjudications.jsonl`
  into the restored workspace directory before serving traffic.

## SPOF posture

One `graph.db` per workspace, on local disk, is a deliberate boutique-scale
choice (ADR-002/003). Failure modes and their recovery path:

| Failure | Recovery |
|---------|----------|
| Accidental deletion | restore `graph.db` from file backup, or re-ingest from a bundle |
| Corruption (disk/OS) | restore from file backup; `PRAGMA integrity_check` to triage |
| Newer binary needed downgrade | `PRAGMA user_version` refusal is loud — no silent downgrade path |

Frequency guidance: bundle export on a scheduled cadence (e.g., daily) for
workspaces holding ingested corpora; SQLite online backup before any schema-
version upgrade of the binary.
