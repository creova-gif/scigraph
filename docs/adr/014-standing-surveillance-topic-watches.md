# ADR-014: Standing Surveillance — Persisted Topic Watches + Consensus-Flip Alerts (EXP-B)

- **Status:** Accepted
- **Owner:** Justin Mafie
- **Implements:** CEO plan EXP-B (D4), deep-review rows S2/S3/S4/S11, watch state machine (`docs/plans/2026-11-28-scigraph-ceo-plan.md`)

## Context

`compute_topic_consensus` and webhook dispatch existed, but nothing persisted
*what to watch* or *when not to fire*. EXP-B adds per-workspace saved topic
watches: each consensus-affecting mutation diffs consensus on the topics it
touched and POSTs a `consensus_flip` alert to registered webhook URLs, with
hysteresis (quiet mode) and a per-watch daily digest cap so alert streams
stay signal-dense.

The in-lock diff plumbing (`run_watch_diff`, `ConsensusFlip`,
`touched_topics_for_*`, post-commit dispatch seam) landed earlier as T10;
this ADR covers the registry, quiet mode, alerting, and surfaces built on it.

## Decision

1. **Registry: `watches.json` per workspace** (`scigraph/watch.py`).
   Entries key on `(topic_key, watch_id)` where `topic_key` is the canonical
   `(intervention, outcome)` pair produced by `TopicKeyer` — per plan §240,
   watches are topic-keyed and contradiction signatures appear only as flip
   payload context, never as watch keys (positional `contra-NNNN` IDs would
   silently retarget on re-extraction). `TopicWatch` carries the webhook URL,
   hysteresis knobs, digest cap, and persisted quiet-mode state
   (`consecutive_flips`, `pending_score_delta`, `fired_on`/`fired_on_count`,
   `last_fired_at_utc`). Mutations run inside `_workspace_lock` with atomic
   writes; missing file → empty registry, corrupt file → `ValueError` on
   management surfaces and `dispatch_failed` audit on the dispatch path.

2. **Flip semantics (unchanged from T10):** `consensus_direction` change
   (including consensus forming/dissolving) OR contested↔uncontested
   transition, scoped to topics touched by the batch, computed inside
   `_workspace_lock` post-commit.

3. **Quiet mode = hysteresis + digest cap** (`evaluate_watches`, pure and
   clock-injectable). For each watch whose topic the diff touched: a flip
   increments the consecutive-flip streak and records the max |score delta|;
   a touched topic with *no* flip resets the streak. Fire when
   `streak >= min_consecutive_flips` OR `pending_delta >= min_score_delta`
   (delta path disabled at 0.0; defaults fire on first flip). The UTC-day
   digest cap suppresses fires beyond `daily_digest_cap` and resets the
   streak so suppressed flips cannot accumulate. State persists with the
   registry — hysteresis survives restarts.

4. **Uniform trigger invariant.** `_dispatch_consensus_flips` now evaluates
   the registry itself post-lock (registry RMW re-acquires `_workspace_lock`
   briefly; webhook I/O happens only after release), so every
   consensus-affecting mutation fires watches with no caller opt-in:
   `ingest_papers` (CLI `workspace ingest`, `ingest_source` connector pages,
   `POST /api/v1/verify?persist=true`), `remove_paper`
   (`workspace remove-paper`, `DELETE /api/v1/papers/{id}`), and
   `adjudicate_contradiction` (CLI/REST/MCP — EXP-D human decisions still
   notify subscribers). Audit actions `watch_register`,
   `watch_unregister`, `watch_fire`, `watch_suppress`, `dispatch_failed`
   are additive-only appends to `audit.jsonl`.

5. **Alerting.** `AlertEventType` gains `consensus_flip`; `AlertPayload`
   gains optional `watch_id`/`topic_intervention`/`topic_outcome`/
   `explorer_path` (additive). `build_consensus_flip_payload` emits one
   payload per fired watch per batch. Webhook transport reuses
   `dispatch_webhook_alert` with the `WebhookSender` seam injected via
   `WorkspaceManager(webhook_sender=...)`.

6. **SSRF (S3).** `register_watch` validates `webhook_url` with
   `validate_public_https_url` at registration (fail fast, no DNS); dispatch
   re-validates and resolves DNS per send via `assert_public_dns_resolution`
   inside `dispatch_webhook_alert`. Redirects are blocked (`NoRedirectHandler`).

7. **Transport rescue (S2).** Verified: `dispatch_webhook_alert` never raises
   — `ValueError`/`OSError`/`http.client.HTTPException` all return
   `(False, 0, reason)`; non-2xx returns `(False, code, ...)`; the sender
   seam and the whole fire path are additionally wrapped so any residual
   exception becomes a `dispatch_failed` audit event post-commit.

8. **Surfaces.** REST: `GET /api/v1/watches` (reader),
   `POST /api/v1/watches` and `DELETE /api/v1/watches/{watch_id}` (admin —
   webhook registration is an egress-config mutation). CLI:
   `scigraph workspace watch add|remove|list`. MCP: `scigraph_watches`
   (reader), `scigraph_watch_add`/`scigraph_watch_remove` (admin), all routed
   through `SciGraphApp.handle_request` for authz/rate-limit parity.

9. **Explorer deep link.** `consensus_flip` payloads carry
   `explorer_path = /?intervention=…&outcome=…#topic-<sha12>`. The explorer
   gained a "Topic Consensus" section: one row per canonical topic with a
   stable `topic_anchor_id` anchor, text-labelled direction/contested badges
   (never color-only), and `?intervention=&outcome=` focus that canonicalizes
   through the graph's own `TopicKeyer`, highlights the row
   (`data-focused`, visible outline), and renders a `role="status"` banner.

## Alternatives Considered

- **Event queue + watcher process** (plan Shape B): rejected — splits
  last-evaluated-consensus ownership across processes and adds daemon
  lifecycle at v0.1 single-process deployment; webhook I/O is kept out of
  the lock by dispatching post-release instead.
- **Watch keyed on contradiction signature:** rejected per plan §240 —
  signatures are pair-scoped and unstable across re-extraction; topics are
  the stable surveillance unit.
- **Full-graph consensus recompute per mutation:** retained — the scoped
  pre/post snapshots already limit retained rows to touched topics while
  `compute_topic_consensus` walks the graph; priced at boutique scale until
  EXP-C's incremental path generalizes. Correctness invariant: flip math is
  identical to `compute_topic_consensus` because it *is* that function.

## Consequences & Failure Modes

- `run_pipeline` targets standalone stores, not workspaces — watches are
  workspace-scoped, so pipeline runs do not fire watches (same boundary as
  audit/adjudication today). Documented limitation, not a silent gap.
- A corrupt `watches.json` fails watch management loudly and degrades the
  dispatch path to `dispatch_failed` audits — ingest commits are never
  blocked by registry state.
- Hysteresis "consecutive" counts *flip-producing diffs* on the watched
  topic; non-flip diffs reset the streak only when the topic was touched.
  Untouched topics carry no information and are left alone.
- `WorkspaceAction` gained `watch_register`/`watch_unregister` literals —
  additive schema evolution; older binaries cannot read events carrying
  them (same caveat as prior literal additions).
- Watch state and flip dispatch are best-effort post-commit: a crash between
  commit and dispatch loses that batch's notifications (audit retains the
  ingest event; next mutation re-diffs from the new baseline).
