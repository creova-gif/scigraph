"""Consensus-watch diff plumbing: in-lock snapshots, touched-topic scoping, flips.

The watch-diff invariant: any consensus-affecting mutation (ingest, removal,
future adjudication) snapshots topic consensus pre-mutation, commits, diffs the
touched topics while the workspace lock is still held, and dispatches any flips
only after the lock is released. Dispatchers never run inside `_workspace_lock`.
"""

from __future__ import annotations

import hashlib
import json
import re
import urllib.parse
from collections.abc import Collection, Sequence
from datetime import date, datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from graph.claim_graph import ClaimGraph, TopicKeyer
from graph.scoring import TopicConsensus, compute_topic_consensus
from scigraph.adjudication import AdjudicationReadModel
from scigraph.io_utils import atomic_write_text
from scigraph.models import (
    ClaimTuple,
    EffectDirection,
    Paper,
    PaperVerificationReport,
)

# (canonical intervention key, canonical outcome key) — the single keying scheme
# shared by edges, consensus, and contradiction grouping (ClaimGraph.canonical_topic_key).
TopicKey = tuple[str, str]

WATCHES_STATE_NAME = "watches.json"
_WATCH_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{0,62}$")


class ConsensusFlip(BaseModel):
    """A consensus change on one topic between a mutation's pre/post boundaries.

    Flip = ``consensus_direction`` change (including consensus forming or
    dissolving) or a contested↔uncontested transition. ``before_*`` fields are
    ``None`` when the topic had no consensus row in the pre-mutation snapshot.
    """

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    intervention_key: str = Field(min_length=1)
    outcome_key: str = Field(min_length=1)
    before_direction: EffectDirection | None
    after_direction: EffectDirection | None
    before_contested: bool
    after_contested: bool
    before_score: float = Field(ge=0.0, le=1.0)
    after_score: float = Field(ge=0.0, le=1.0)


def _claim_topic_key(graph: ClaimGraph, claim_tuple: ClaimTuple) -> TopicKey:
    return (
        graph.canonical_topic_key(claim_tuple.intervention, "intervention"),
        graph.canonical_topic_key(claim_tuple.outcome, "outcome"),
    )


def touched_topics_for_batch(
    graph: ClaimGraph,
    entries: Sequence[tuple[Paper, PaperVerificationReport]],
) -> set[TopicKey]:
    """Topics the batch can touch on ``graph`` (pre-mutation): topics of all
    verified incoming claims ∪ topics of the claims ``replace_paper_claims``
    will remove for the ingested paper_ids."""
    admitted = [
        (paper, report)
        for paper, report in entries
        if report.admitted
    ]
    if not admitted:
        return set()

    touched: set[TopicKey] = set()
    for _, report in admitted:
        for claim in report.verified_claims:
            key = _claim_topic_key(graph, claim.claim_tuple)
            if all(key):
                touched.add(key)

    admitted_paper_ids = {paper.paper_id for paper, _ in admitted}
    for claim in graph.claims:
        if claim.paper_id in admitted_paper_ids:
            key = _claim_topic_key(graph, claim.claim_tuple)
            if all(key):
                touched.add(key)
    return touched


def touched_topics_for_paper(graph: ClaimGraph, paper_id: str) -> set[TopicKey]:
    """Topics touched by removing ``paper_id``: topics of its existing claims."""
    return {
        key
        for claim in graph.claims
        if claim.paper_id == paper_id
        and all(key := _claim_topic_key(graph, claim.claim_tuple))
    }


def snapshot_topic_consensus(
    graph: ClaimGraph,
    touched: set[TopicKey],
    *,
    dismissed: AdjudicationReadModel | None = None,
    as_of_year: int | None = None,
) -> dict[TopicKey, TopicConsensus]:
    """Pre-mutation consensus rows for the touched topics only.

    ``compute_topic_consensus`` still walks the full graph (priced at boutique
    scale until the incremental path lands) — scoping applies to the retained
    rows, not the compute. ``dismissed`` carries the adjudication read model
    so dismissed contradictions stop penalizing evidence weights.
    ``as_of_year`` pins the EXP-E recency reference; the incremental ingest
    path passes the corpus-wide ``MAX(publication_year)`` explicitly because
    its scoped view only contains touched-topic papers.
    """
    if not touched:
        return {}
    return {
        (topic.intervention, topic.outcome): topic
        for topic in compute_topic_consensus(
            graph, dismissed=dismissed, as_of_year=as_of_year
        )
        if (topic.intervention, topic.outcome) in touched
    }


def run_watch_diff(
    graph_after: ClaimGraph,
    before: dict[TopicKey, TopicConsensus],
    touched: set[TopicKey],
    *,
    dismissed: AdjudicationReadModel | None = None,
    as_of_year: int | None = None,
) -> tuple[ConsensusFlip, ...]:
    """Diff post-mutation consensus against the pre-mutation snapshot, scoped to
    ``touched``. Called while the workspace lock is held; results are dispatched
    by the caller after lock release."""
    if not touched:
        return ()
    after = {
        (topic.intervention, topic.outcome): topic
        for topic in compute_topic_consensus(
            graph_after, dismissed=dismissed, as_of_year=as_of_year
        )
    }

    flips: list[ConsensusFlip] = []
    for key in sorted(touched):
        b = before.get(key)
        a = after.get(key)
        if b is None and a is None:
            continue
        before_direction = b.consensus_direction if b is not None else None
        after_direction = a.consensus_direction if a is not None else None
        before_contested = b.contested if b is not None else False
        after_contested = a.contested if a is not None else False
        if before_direction == after_direction and before_contested == after_contested:
            continue
        flips.append(
            ConsensusFlip(
                intervention_key=key[0],
                outcome_key=key[1],
                before_direction=before_direction,
                after_direction=after_direction,
                before_contested=before_contested,
                after_contested=after_contested,
                before_score=b.consensus_score if b is not None else 0.0,
                after_score=a.consensus_score if a is not None else 0.0,
            )
        )
    return tuple(flips)


class TopicWatch(BaseModel):
    """One persisted consensus watch: alerts when ``(intervention_key,
    outcome_key)`` flips direction or contested status.

    Registry entries key on ``(topic_key, watch_id)`` — contradiction
    signatures appear only as flip-payload context, never as watch keys, so
    re-extraction/ID re-keying cannot retarget a watch. Quiet-mode state
    (``consecutive_flips``, ``pending_score_delta``, digest counters)
    persists with the registry so hysteresis survives restarts.
    """

    model_config = ConfigDict(strict=True, extra="forbid")

    watch_id: str
    intervention_key: str = Field(min_length=1)
    outcome_key: str = Field(min_length=1)
    webhook_url: str = Field(min_length=1)
    # Hysteresis: fire when the topic has flipped on ``min_consecutive_flips``
    # consecutive diffs, OR any observed |score delta| reaches
    # ``min_score_delta`` (0.0 disables the delta path). Defaults fire on the
    # first flip.
    min_consecutive_flips: int = Field(default=1, ge=1)
    min_score_delta: float = Field(default=0.0, ge=0.0, le=1.0)
    # Per-watch per-UTC-day digest cap; flips beyond the cap are suppressed.
    daily_digest_cap: int = Field(default=10, ge=1)
    # Quiet-mode runtime state (persisted; reset on fire/unregister).
    consecutive_flips: int = Field(default=0, ge=0)
    pending_score_delta: float = Field(default=0.0, ge=0.0, le=1.0)
    fired_on: str | None = None  # ISO date (UTC) of the current digest window
    fired_on_count: int = Field(default=0, ge=0)
    last_fired_at_utc: str | None = None
    created_at_utc: str = Field(min_length=1)
    actor: str = ""

    @classmethod
    def new(
        cls,
        *,
        watch_id: str,
        intervention_key: str,
        outcome_key: str,
        webhook_url: str,
        min_consecutive_flips: int = 1,
        min_score_delta: float = 0.0,
        daily_digest_cap: int = 10,
        actor: str = "",
        created_at_utc: str,
    ) -> TopicWatch:
        if _WATCH_ID_PATTERN.fullmatch(watch_id) is None:
            raise ValueError(
                f"Invalid watch_id {watch_id!r}: must match "
                "^[a-z0-9][a-z0-9._-]{0,62}$"
            )
        return cls(
            watch_id=watch_id,
            intervention_key=intervention_key,
            outcome_key=outcome_key,
            webhook_url=webhook_url,
            min_consecutive_flips=min_consecutive_flips,
            min_score_delta=min_score_delta,
            daily_digest_cap=daily_digest_cap,
            created_at_utc=created_at_utc,
            actor=actor,
        )


class WatchFire(BaseModel):
    """A watch that reached its fire condition on one consensus flip."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    watch: TopicWatch
    flip: ConsensusFlip


class WatchEvaluation(BaseModel):
    """Result of evaluating the registry against one mutation's flips."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    watches: tuple[TopicWatch, ...]
    fired: tuple[WatchFire, ...] = ()
    suppressed: tuple[WatchFire, ...] = ()
    changed: bool = False


def topic_anchor_id(intervention_key: str, outcome_key: str) -> str:
    """Stable DOM anchor for a topic's explorer consensus row."""
    digest = hashlib.sha256(
        f"{intervention_key}\x1f{outcome_key}".encode()
    ).hexdigest()
    return f"topic-{digest[:12]}"


def consensus_flip_explorer_path(intervention_key: str, outcome_key: str) -> str:
    """Explorer deep link for a flipped topic (lands on its consensus row)."""
    return (
        "/classic?"
        + urllib.parse.urlencode(
            {"intervention": intervention_key, "outcome": outcome_key}
        )
        + f"#{topic_anchor_id(intervention_key, outcome_key)}"
    )


def load_watch_registry(ws_dir: Path) -> list[TopicWatch]:
    """Load ``watches.json``; missing file → empty registry.

    A corrupt registry raises ``ValueError`` — mutation surfaces fail loud,
    while the post-commit dispatch path catches and audits ``dispatch_failed``.
    """
    path = ws_dir / WATCHES_STATE_NAME
    if not path.exists():
        return []
    try:
        decoded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Corrupt watch registry {path}: {exc}") from exc
    if not isinstance(decoded, dict):
        raise ValueError(f"Corrupt watch registry {path}: expected an object")
    raw_watches = decoded.get("watches")
    if not isinstance(raw_watches, list):
        raise ValueError(f"Corrupt watch registry {path}: missing 'watches' list")
    return [TopicWatch.model_validate(item) for item in raw_watches]


def save_watch_registry(ws_dir: Path, watches: Sequence[TopicWatch]) -> None:
    """Atomically persist the watch registry (``watches.json``)."""
    payload = {
        "version": 1,
        "watches": [watch.model_dump(mode="json") for watch in watches],
    }
    atomic_write_text(
        ws_dir / WATCHES_STATE_NAME,
        json.dumps(payload, indent=2, sort_keys=True) + "\n",
        prefix=f".{WATCHES_STATE_NAME}.",
    )


def evaluate_watches(
    watches: Sequence[TopicWatch],
    flips: Sequence[ConsensusFlip],
    touched: Collection[TopicKey],
    *,
    today: date,
    fired_at: datetime,
) -> WatchEvaluation:
    """Apply one mutation's diff to the registry (pure; caller persists).

    Only watches whose topic appears in ``touched`` are evaluated — a topic
    absent from the diff carries no information, so its streak is untouched.
    For a touched topic: a flip increments the consecutive streak and records
    the max |score delta|; a touched topic with NO flip resets the streak
    (hysteresis: N consecutive flip diffs, or one delta past threshold).
    The daily digest cap suppresses fires beyond ``daily_digest_cap`` per UTC
    day and resets the streak so suppressed flips cannot accumulate.
    """
    flip_by_topic = {
        (flip.intervention_key, flip.outcome_key): flip for flip in flips
    }
    fired: list[WatchFire] = []
    suppressed: list[WatchFire] = []
    updated: list[TopicWatch] = []
    changed = False
    fired_at_iso = fired_at.isoformat()
    today_iso = today.isoformat()

    for watch in watches:
        topic: TopicKey = (watch.intervention_key, watch.outcome_key)
        if topic not in touched:
            updated.append(watch)
            continue

        flip = flip_by_topic.get(topic)
        streak = watch.consecutive_flips
        pending_delta = watch.pending_score_delta
        if flip is None:
            # Diff touched the topic but produced no flip — streak broken.
            if streak or pending_delta:
                streak = 0
                pending_delta = 0.0
                changed = True
            updated.append(
                watch
                if streak == watch.consecutive_flips
                and pending_delta == watch.pending_score_delta
                else watch.model_copy(
                    update={
                        "consecutive_flips": streak,
                        "pending_score_delta": pending_delta,
                    }
                )
            )
            continue

        streak += 1
        flip_delta = abs(flip.after_score - flip.before_score)
        pending_delta = max(pending_delta, flip_delta)
        meets_streak = streak >= watch.min_consecutive_flips
        meets_delta = (
            watch.min_score_delta > 0.0 and pending_delta >= watch.min_score_delta
        )
        if not (meets_streak or meets_delta):
            updated.append(
                watch.model_copy(
                    update={
                        "consecutive_flips": streak,
                        "pending_score_delta": pending_delta,
                    }
                )
            )
            changed = True
            continue

        in_window = watch.fired_on == today_iso
        count_today = watch.fired_on_count if in_window else 0
        if count_today >= watch.daily_digest_cap:
            suppressed_watch = watch.model_copy(
                update={
                    "consecutive_flips": 0,
                    "pending_score_delta": 0.0,
                }
            )
            suppressed.append(WatchFire(watch=suppressed_watch, flip=flip))
            updated.append(suppressed_watch)
            changed = True
            continue

        fired_watch = watch.model_copy(
            update={
                "consecutive_flips": 0,
                "pending_score_delta": 0.0,
                "fired_on": today_iso,
                "fired_on_count": count_today + 1,
                "last_fired_at_utc": fired_at_iso,
            }
        )
        fired.append(WatchFire(watch=fired_watch, flip=flip))
        updated.append(fired_watch)
        changed = True

    return WatchEvaluation(
        watches=tuple(updated),
        fired=tuple(fired),
        suppressed=tuple(suppressed),
        changed=changed,
    )


def canonicalize_watch_topic(intervention: str, outcome: str) -> TopicKey:
    """Canonicalize user-supplied watch topic strings to registry keys."""
    keyer = TopicKeyer()
    return (
        keyer.key(intervention, "intervention"),
        keyer.key(outcome, "outcome"),
    )
