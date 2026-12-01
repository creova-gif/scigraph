"""Consensus-watch diff plumbing: in-lock snapshots, touched-topic scoping, flips.

The watch-diff invariant: any consensus-affecting mutation (ingest, removal,
future adjudication) snapshots topic consensus pre-mutation, commits, diffs the
touched topics while the workspace lock is still held, and dispatches any flips
only after the lock is released. Dispatchers never run inside `_workspace_lock`.
"""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict, Field

from graph.claim_graph import ClaimGraph
from graph.scoring import TopicConsensus, compute_topic_consensus
from scigraph.adjudication import AdjudicationReadModel
from scigraph.models import (
    ClaimTuple,
    EffectDirection,
    Paper,
    PaperVerificationReport,
)

# (canonical intervention key, canonical outcome key) — the single keying scheme
# shared by edges, consensus, and contradiction grouping (ClaimGraph.canonical_topic_key).
TopicKey = tuple[str, str]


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
