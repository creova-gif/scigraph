from __future__ import annotations

import math
from collections.abc import Collection, Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from graph.claim_graph import ClaimGraph
from scigraph.adjudication import AdjudicationReadModel
from scigraph.models import (
    ComparisonOperator,
    EdgeRelation,
    EffectDirection,
    EvidenceEdge,
    Paper,
    RiskOfBias,
    ScientificClaim,
    StudyDesign,
)
from scigraph.signatures import contradiction_signature_for_edge_claims

EvidenceTier = Literal["HIGH", "MODERATE", "PRELIMINARY"]

# GRADE-style study-design tiers inferred from connector-supplied pubType
# labels (EuropePMC ``pubTypeList``). ``neutral`` means the source carried no
# usable design signal (arXiv abstracts, local corpora, unrecognized labels) —
# an explicit identity weight, documented in docs: absence of metadata is not
# evidence of low rigor, so neutral claims are not penalized.
StudyDesignTier = Literal["high", "moderate", "low", "neutral"]

# Multiplicative downgrade factors applied to the base statistical/graph
# evidence weight. GRADE downgrades certainty; factors never exceed 1.0.
_DESIGN_FACTOR: dict[StudyDesignTier, float] = {
    "high": 1.0,
    "moderate": 0.9,
    "low": 0.7,
    "neutral": 1.0,
}

# Substring needles matched against normalized (lowercased, hyphen→space)
# pubType labels. Order is irrelevant — the strongest matched tier wins, so
# "Systematic Review" (contains "review") still classifies as high.
_STUDY_DESIGN_NEEDLES: tuple[tuple[StudyDesignTier, tuple[str, ...]], ...] = (
    (
        "high",
        (
            "randomized controlled trial",
            "clinical trial",
            "meta analysis",
            "systematic review",
        ),
    ),
    (
        "moderate",
        (
            "observational study",
            "cohort study",
            "case control",
            "comparative study",
            "evaluation study",
            "multicenter study",
            "multi center study",
        ),
    ),
    (
        "low",
        (
            "review",
            "case report",
            "letter",
            "editorial",
            "comment",
        ),
    ),
)

_TIER_RANK: dict[StudyDesignTier, int] = {"low": 0, "neutral": -1, "moderate": 1, "high": 2}

# EXP-E: extraction-emitted study designs (``Paper.quality_signals``) fill
# the tier ONLY when connector pubType metadata was neutral — a
# full-text signal never overrides or inflates a metadata-graded paper.
_SIGNAL_DESIGN_TIER: dict[StudyDesign, StudyDesignTier] = {
    StudyDesign.RANDOMIZED_CONTROLLED_TRIAL: "high",
    StudyDesign.META_ANALYSIS: "high",
    StudyDesign.SYSTEMATIC_REVIEW: "high",
    StudyDesign.COHORT: "moderate",
    StudyDesign.CASE_CONTROL: "moderate",
    StudyDesign.CROSS_SECTIONAL: "moderate",
    StudyDesign.CASE_SERIES: "low",
    StudyDesign.OTHER: "neutral",
}

# Risk-of-bias downgrade folded into the quality multiplier (GRADE-style:
# factors never exceed 1.0). Coarse three-level judgment — an RoB signal
# can only downgrade, never upgrade.
_ROB_FACTOR: dict[RiskOfBias, float] = {
    RiskOfBias.LOW: 1.0,
    RiskOfBias.SOME_CONCERNS: 0.85,
    RiskOfBias.HIGH: 0.6,
}

# Recency: full credit for papers up to _RECENCY_FULL_CREDIT_YEARS old, then a
# linear decay to _RECENCY_FLOOR. Monotonic non-increasing in paper age.
_RECENCY_FULL_CREDIT_YEARS = 5
_RECENCY_DECAY_PER_YEAR = 0.015
_RECENCY_FLOOR = 0.85

# Citation impact: small saturating additive bonus, capped so a highly cited
# paper can never dominate the statistical/graph evidence weight.
_CITATION_BONUS_SCALE = 0.02
_CITATION_BONUS_CAP = 0.05


class ClaimEvidenceScore(BaseModel):
    """Deterministic evidence quality score for a single verified scientific claim."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    claim_id: str = Field(min_length=1)
    paper_id: str = Field(min_length=1)
    sample_size_n: int | None
    p_value: float | None
    has_effect_size: bool
    replication_count: int = Field(ge=0)
    contradiction_count: int = Field(ge=0)
    evidence_strength: float = Field(ge=0.0, le=1.0)
    tier: EvidenceTier
    # EXP-E GRADE-style weighting (additive fields; study-design/citation
    # factors default to neutral, but the recency factor always applies —
    # corpora with >5y publication-year spread score lower than pre-EXP-E).
    study_design: StudyDesignTier = "neutral"
    quality_multiplier: float = Field(default=1.0, ge=0.0, le=1.0)
    citation_bonus: float = Field(default=0.0, ge=0.0, le=_CITATION_BONUS_CAP)
    as_of_year: int | None = None
    # EXP-E: extraction-emitted risk-of-bias judgment, surfaced for
    # transparency. Already folded into ``quality_multiplier``; ``None``
    # means no attestable RoB signal existed.
    risk_of_bias: RiskOfBias | None = None


class TopicConsensus(BaseModel):
    """Aggregated directional consensus for an (intervention, outcome) topic."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    intervention: str = Field(min_length=1)
    outcome: str = Field(min_length=1)
    supporting_claims: int = Field(ge=0)
    contradicting_claims: int = Field(ge=0)
    neutral_claims: int = Field(ge=0)
    consensus_direction: EffectDirection | None
    consensus_score: float = Field(ge=0.0, le=1.0)
    contested: bool
    # Reference year used for recency weighting (None → recency neutral).
    as_of_year: int | None = None


def _tier_for_strength(strength: float) -> EvidenceTier:
    if strength >= 0.70:
        return "HIGH"
    if strength >= 0.40:
        return "MODERATE"
    return "PRELIMINARY"


def _edge_contradiction_dismissed(
    graph: ClaimGraph,
    claims_by_id: dict[str, ScientificClaim],
    edge: EvidenceEdge,
    dismissed: AdjudicationReadModel,
) -> bool:
    """Whether a CONTRADICTS edge's contradiction is adjudication-dismissed.

    Maps the edge back to its semantic signature (never positional IDs) and
    checks the adjudication read model — parent ``dismiss`` verdicts exclude
    the edge outright; split children exclude only their own condition.
    """
    claim_a = claims_by_id.get(edge.source_claim_id)
    claim_b = claims_by_id.get(edge.target_claim_id)
    if claim_a is None or claim_b is None:
        return False
    signature = contradiction_signature_for_edge_claims(graph, claim_a, claim_b)
    condition_key = graph.canonical_topic_key(
        claim_a.claim_tuple.condition, "condition"
    )
    return dismissed.dismisses_edge(signature, condition_key)


def _normalize_pub_type(raw: str) -> str:
    return " ".join(raw.casefold().replace("-", " ").split())


def study_design_tier(pub_types: tuple[str, ...]) -> StudyDesignTier:
    """Classify a paper's study design from connector pubType labels.

    Returns the strongest tier matched across all labels; ``neutral`` when no
    label carries a recognized design signal.
    """
    best: StudyDesignTier = "neutral"
    best_rank = _TIER_RANK["neutral"]
    for raw in pub_types:
        norm = _normalize_pub_type(raw)
        if not norm:
            continue
        for tier, needles in _STUDY_DESIGN_NEEDLES:
            if _TIER_RANK[tier] > best_rank and any(
                needle in norm for needle in needles
            ):
                best = tier
                best_rank = _TIER_RANK[tier]
    return best


def _recency_factor(publication_year: int, as_of_year: int) -> float:
    """Recency multiplier: 1.0 for recent work, decaying with age."""
    age = max(0, as_of_year - publication_year)
    excess = max(0, age - _RECENCY_FULL_CREDIT_YEARS)
    return max(_RECENCY_FLOOR, 1.0 - _RECENCY_DECAY_PER_YEAR * excess)


def _citation_bonus(cited_by_count: int | None) -> float:
    """Saturating citation bonus; None/0 (unreported or uncited) → 0.0."""
    if cited_by_count is None or cited_by_count <= 0:
        return 0.0
    return min(_CITATION_BONUS_CAP, _CITATION_BONUS_SCALE * math.log1p(cited_by_count))


def _resolve_as_of_year(graph: ClaimGraph, as_of_year: int | None) -> int | None:
    """Explicit ``as_of_year`` wins; otherwise the corpus's newest publication
    year is the deterministic reference (no wall-clock reads in scoring)."""
    if as_of_year is not None:
        return as_of_year
    years = [paper.publication_year for paper in graph.papers]
    return max(years) if years else None


def _paper_quality_factors(
    paper: Paper | None,
    as_of_year: int | None,
) -> tuple[StudyDesignTier, float, float, RiskOfBias | None]:
    """(study_design tier, quality multiplier, citation bonus, risk_of_bias).

    Connector ``pub_types`` grade the design tier first; an extraction
    signal (``quality_signals.study_design``) fills in only when metadata
    was neutral. The RoB judgment multiplies the quality factor —
    downgrade-only, so it can never inflate a score. All inputs are pure
    functions of stored paper fields.
    """
    if paper is None:
        return "neutral", 1.0, 0.0, None
    signals = paper.quality_signals
    tier = study_design_tier(paper.pub_types)
    if tier == "neutral" and signals is not None and signals.study_design is not None:
        tier = _SIGNAL_DESIGN_TIER[signals.study_design]
    multiplier = _DESIGN_FACTOR[tier]
    risk_of_bias = signals.risk_of_bias if signals is not None else None
    if risk_of_bias is not None:
        multiplier *= _ROB_FACTOR[risk_of_bias]
    if as_of_year is not None:
        multiplier *= _recency_factor(paper.publication_year, as_of_year)
    return tier, multiplier, _citation_bonus(paper.cited_by_count), risk_of_bias


def score_claim_evidence(
    graph: ClaimGraph,
    *,
    dismissed: AdjudicationReadModel | None = None,
    as_of_year: int | None = None,
    claims: Sequence[ScientificClaim] | None = None,
) -> dict[str, ClaimEvidenceScore]:
    """Deterministically score each claim in a ClaimGraph by statistical & graph evidence.

    ``dismissed`` is the adjudication read model: contradictions with a
    current ``dismiss`` verdict no longer count toward the
    ``contradiction_count`` penalty (EXP-D read model).

    EXP-E GRADE-style weighting: the base statistical/graph weight is then
    multiplied by study-design and recency factors and incremented by a
    saturating citation bonus, all pure functions of stored ``Paper`` fields
    (``pub_types``, ``publication_year``, ``cited_by_count``). Risk-of-bias is
    neutral pending EXP-A full-text signals. ``as_of_year`` is the recency
    reference; when omitted it defaults to the corpus's newest publication
    year (deterministic — scoring never reads the wall clock). Pass an
    explicit year to pin results across corpus growth.
    """
    scores: dict[str, ClaimEvidenceScore] = {}
    claims_by_id = {claim.claim_id: claim for claim in graph.claims}
    papers_by_id = {paper.paper_id: paper for paper in graph.papers}
    resolved_as_of_year = _resolve_as_of_year(graph, as_of_year)

    # Index edges once (O(E)) — ``ClaimGraph.edges_for_claim`` scans every edge
    # per claim (O(C·E)), which dominates scoring on large graphs. A self-loop
    # edge must still count once, matching ``edges_for_claim``'s ``or``.
    edges_by_claim: dict[str, list[EvidenceEdge]] = {}
    for edge in graph.edges:
        edges_by_claim.setdefault(edge.source_claim_id, []).append(edge)
        if edge.target_claim_id != edge.source_claim_id:
            edges_by_claim.setdefault(edge.target_claim_id, []).append(edge)

    claims_to_score = graph.claims if claims is None else claims
    for claim in sorted(claims_to_score, key=lambda c: c.claim_id):
        stats = claim.statistics
        sample_size_n: int | None = stats.sample_size
        p_value: float | None = stats.p_value
        has_effect_size = stats.effect_size_raw is not None

        base_weight = 0.0
        if sample_size_n is not None:
            base_weight += min(0.35, sample_size_n / 1000.0 * 0.35)

        # Only operators establishing an upper bound on the true p-value
        # ("=", "<", "<=") justify a significance bonus: ">=" reports a lower
        # bound, so the actual p could be nonsignificant.
        if p_value is not None and stats.p_operator in (
            ComparisonOperator.EQ,
            ComparisonOperator.LT,
            ComparisonOperator.LE,
        ):
            if p_value < 0.01:
                base_weight += 0.25
            elif p_value < 0.05:
                base_weight += 0.15

        if has_effect_size:
            base_weight += 0.15

        edges = edges_by_claim.get(claim.claim_id, ())
        replication_count = sum(
            1
            for edge in edges
            if edge.relation in (EdgeRelation.SUPPORTS, EdgeRelation.REPLICATES)
        )
        contradiction_count = sum(
            1
            for edge in edges
            if edge.relation == EdgeRelation.CONTRADICTS
            and not (
                dismissed is not None
                and _edge_contradiction_dismissed(
                    graph, claims_by_id, edge, dismissed
                )
            )
        )

        base_weight += min(0.25, replication_count * 0.10)
        base_weight -= contradiction_count * 0.15

        (
            study_design,
            quality_multiplier,
            citation_bonus,
            risk_of_bias,
        ) = _paper_quality_factors(
            papers_by_id.get(claim.paper_id), resolved_as_of_year
        )
        evidence_strength = round(
            max(
                0.0,
                min(
                    1.0,
                    base_weight * quality_multiplier + citation_bonus,
                ),
            ),
            4,
        )
        tier = _tier_for_strength(evidence_strength)

        scores[claim.claim_id] = ClaimEvidenceScore(
            claim_id=claim.claim_id,
            paper_id=claim.paper_id,
            sample_size_n=sample_size_n,
            p_value=p_value,
            has_effect_size=has_effect_size,
            replication_count=replication_count,
            contradiction_count=contradiction_count,
            evidence_strength=evidence_strength,
            tier=tier,
            study_design=study_design,
            quality_multiplier=quality_multiplier,
            citation_bonus=citation_bonus,
            as_of_year=resolved_as_of_year,
            risk_of_bias=risk_of_bias,
        )

    return scores


def compute_topic_consensus(
    graph: ClaimGraph,
    *,
    dismissed: AdjudicationReadModel | None = None,
    as_of_year: int | None = None,
    topics: Collection[tuple[str, str]] | None = None,
) -> tuple[TopicConsensus, ...]:
    """Compute directional consensus per normalized (intervention, outcome) topic.

    ``dismissed`` flows through to ``score_claim_evidence`` so adjudicated
    contradictions stop penalizing claim evidence weights. ``as_of_year`` is
    the EXP-E recency reference (see ``score_claim_evidence``).

    ``topics`` optionally scopes the compute to the given canonical
    ``(intervention_key, outcome_key)`` pairs — the watch diff path uses this
    so a mutation only re-scores the topics it touched. Per-topic results are
    identical to the unscoped compute: claim scores depend only on the claim,
    its (same-topic) edges, and corpus-wide paper/year context, none of which
    the scope filters.
    """
    resolved_as_of_year = _resolve_as_of_year(graph, as_of_year)
    scope = set(topics) if topics is not None else None
    groups: dict[tuple[str, str], list[ScientificClaim]] = {}
    scoped_claims: list[ScientificClaim] = []

    for claim in graph.claims:
        ct = claim.claim_tuple
        key = (
            graph.canonical_topic_key(ct.intervention, "intervention"),
            graph.canonical_topic_key(ct.outcome, "outcome"),
        )
        if not all(key):
            continue
        if scope is not None and key not in scope:
            continue
        groups.setdefault(key, []).append(claim)
        scoped_claims.append(claim)

    claim_scores = score_claim_evidence(
        graph,
        dismissed=dismissed,
        as_of_year=as_of_year,
        claims=scoped_claims,
    )

    results: list[TopicConsensus] = []
    for (norm_intervention, norm_outcome), claims in sorted(groups.items()):
        inc_claims = [
            c for c in claims if c.claim_tuple.direction == EffectDirection.INCREASES
        ]
        dec_claims = [
            c for c in claims if c.claim_tuple.direction == EffectDirection.DECREASES
        ]
        neutral_claims_list = [
            c for c in claims if c.claim_tuple.direction == EffectDirection.NO_EFFECT
        ]

        inc_count = len(inc_claims)
        dec_count = len(dec_claims)
        neutral_count = len(neutral_claims_list)

        if inc_count > dec_count and inc_count >= neutral_count:
            consensus_direction: EffectDirection | None = EffectDirection.INCREASES
            supporting_claims = inc_count
            contradicting_claims = dec_count
            majority_claims = inc_claims
        elif dec_count > inc_count and dec_count >= neutral_count:
            consensus_direction = EffectDirection.DECREASES
            supporting_claims = dec_count
            contradicting_claims = inc_count
            majority_claims = dec_claims
        elif neutral_count > inc_count and neutral_count > dec_count:
            consensus_direction = EffectDirection.NO_EFFECT
            supporting_claims = neutral_count
            contradicting_claims = inc_count + dec_count
            majority_claims = neutral_claims_list
        else:
            consensus_direction = None
            supporting_claims = inc_count
            contradicting_claims = dec_count
            majority_claims = []

        if consensus_direction is None:
            consensus_score = 0.0
        else:
            claim_weights = {
                c.claim_id: max(claim_scores[c.claim_id].evidence_strength, 0.01)
                for c in claims
            }
            total_weight = sum(claim_weights.values())
            majority_weight = sum(claim_weights[c.claim_id] for c in majority_claims)
            consensus_score = (
                round(max(0.0, min(1.0, majority_weight / total_weight)), 4)
                if total_weight > 0.0
                else 0.0
            )

        contested = inc_count > 0 and dec_count > 0

        results.append(
            TopicConsensus(
                intervention=norm_intervention,
                outcome=norm_outcome,
                supporting_claims=supporting_claims,
                contradicting_claims=contradicting_claims,
                neutral_claims=neutral_count,
                consensus_direction=consensus_direction,
                consensus_score=consensus_score,
                contested=contested,
                as_of_year=resolved_as_of_year,
            )
        )

    return tuple(results)
