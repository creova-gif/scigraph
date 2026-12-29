"""EXP-E: GRADE-style evidence weighting in claim scoring and consensus.

Covers study-design tiers from connector pubType labels, recency weighting
against a deterministic as-of year, saturating citation bonuses, neutral
defaults for missing signals, determinism, and composition with the EXP-D
adjudication dismissal read model.
"""

from __future__ import annotations

import math

import pytest

from graph import (
    ClaimGraph,
    compute_topic_consensus,
    score_claim_evidence,
    study_design_tier,
)
from scigraph.adjudication import AdjudicationReadModel
from scigraph.models import (
    ClaimTuple,
    ComparisonOperator,
    EffectDirection,
    EvidenceSpan,
    Paper,
    PaperSection,
    RiskOfBias,
    ScientificClaim,
    SectionKind,
    StatisticalEvidence,
    StudyDesign,
    StudyQualitySignals,
)
from scigraph.signatures import contradiction_signature_for_edge_claims

_DIRECTION_CUE: dict[EffectDirection, str] = {
    EffectDirection.INCREASES: "increased",
    EffectDirection.DECREASES: "decreased",
    EffectDirection.NO_EFFECT: "did not significantly alter",
}

def _make_paper_and_claim(
    *,
    paper_id: str,
    doi: str,
    claim_id: str,
    intervention: str = "DrugX",
    condition: str = "Adults",
    outcome: str = "Marker",
    direction: EffectDirection = EffectDirection.INCREASES,
    p_value_raw: str = "p = 0.003",
    p_value: float = 0.003,
    p_operator: ComparisonOperator = ComparisonOperator.EQ,
    sample_size_raw: str = "n = 300",
    sample_size: int = 300,
    effect_size_raw: str | None = "d = 0.40",
    publication_year: int = 2024,
    pub_types: tuple[str, ...] = (),
    cited_by_count: int | None = None,
    quality_signals: StudyQualitySignals | None = None,
) -> tuple[Paper, ScientificClaim]:
    effect_clause = f", {effect_size_raw}" if effect_size_raw else ""
    statement = (
        f"Under {condition}, {intervention} {_DIRECTION_CUE[direction]} {outcome} "
        f"compared with control ({p_value_raw}, {sample_size_raw}{effect_clause})."
    )
    full_text = f"DOI: {doi}\nResults: {statement}"
    start_char = full_text.index(statement)
    end_char = start_char + len(statement)
    results_start = full_text.index("Results:")

    paper = Paper(
        paper_id=paper_id,
        doi=doi,
        title=f"Study {paper_id}",
        authors=("Alice Smith", "Bob Jones"),
        publication_year=publication_year,
        venue="Journal of Reproducible Science",
        full_text=full_text,
        sections=(
            PaperSection(
                kind=SectionKind.RESULTS,
                heading="Results",
                text=full_text[results_start:],
                start_char=results_start,
                end_char=len(full_text),
            ),
        ),
        pub_types=pub_types,
        cited_by_count=cited_by_count,
        quality_signals=quality_signals,
    )
    claim = ScientificClaim(
        claim_id=claim_id,
        paper_id=paper_id,
        doi=doi,
        claim_tuple=ClaimTuple(
            intervention=intervention,
            condition=condition,
            outcome=outcome,
            direction=direction,
        ),
        statistics=StatisticalEvidence(
            p_operator=p_operator,
            p_value=p_value,
            p_value_raw=p_value_raw,
            sample_size=sample_size,
            sample_size_raw=sample_size_raw,
            effect_size_raw=effect_size_raw,
        ),
        evidence_span=EvidenceSpan(
            section=SectionKind.RESULTS,
            start_char=start_char,
            end_char=end_char,
            verbatim_text=statement,
        ),
    )
    return paper, claim


def _single_claim_graph(
    *,
    paper_id: str,
    doi: str,
    claim_id: str,
    publication_year: int = 2024,
    pub_types: tuple[str, ...] = (),
    cited_by_count: int | None = None,
    p_operator: ComparisonOperator = ComparisonOperator.EQ,
    p_value_raw: str = "p = 0.003",
    quality_signals: StudyQualitySignals | None = None,
) -> tuple[ClaimGraph, str]:
    graph = ClaimGraph()
    paper, claim = _make_paper_and_claim(
        paper_id=paper_id,
        doi=doi,
        claim_id=claim_id,
        publication_year=publication_year,
        pub_types=pub_types,
        cited_by_count=cited_by_count,
        p_operator=p_operator,
        p_value_raw=p_value_raw,
        quality_signals=quality_signals,
    )
    graph.add_verified_claim(paper, claim)
    graph.build_edges()
    return graph, claim.claim_id


def test_study_design_tier_classification() -> None:
    assert study_design_tier(("Randomized Controlled Trial", "Journal Article")) == "high"
    assert study_design_tier(("Clinical Trial",)) == "high"
    assert study_design_tier(("Meta-Analysis",)) == "high"
    assert study_design_tier(("Systematic Review",)) == "high"
    assert study_design_tier(("Observational Study",)) == "moderate"
    assert study_design_tier(("Cohort Study",)) == "moderate"
    assert study_design_tier(("Case-Control",)) == "moderate"
    assert study_design_tier(("Comparative Study",)) == "moderate"
    assert study_design_tier(("Evaluation Study",)) == "moderate"
    assert study_design_tier(("Multicenter Study",)) == "moderate"
    assert study_design_tier(("Review",)) == "low"
    assert study_design_tier(("Case Reports",)) == "low"
    assert study_design_tier(("Letter",)) == "low"
    assert study_design_tier(("Editorial",)) == "low"
    # Highest matched tier wins regardless of label order.
    assert study_design_tier(("Review", "Randomized Controlled Trial")) == "high"
    # Unrecognized / absent labels are explicitly neutral.
    assert study_design_tier(("Journal Article",)) == "neutral"
    assert study_design_tier(()) == "neutral"


def test_high_quality_study_outranks_low_quality() -> None:
    graph = ClaimGraph()
    paper_rct, claim_rct = _make_paper_and_claim(
        paper_id="p-rct",
        doi="10.1000/w.1",
        claim_id="c-rct",
        intervention="Aspirin",
        pub_types=("Randomized Controlled Trial", "Journal Article"),
    )
    paper_review, claim_review = _make_paper_and_claim(
        paper_id="p-review",
        doi="10.1000/w.2",
        claim_id="c-review",
        intervention="Ibuprofen",
        pub_types=("Review",),
    )
    graph.add_verified_claim(paper_rct, claim_rct)
    graph.add_verified_claim(paper_review, claim_review)
    graph.build_edges()

    scores = score_claim_evidence(graph, as_of_year=2024)
    rct = scores["c-rct"]
    review = scores["c-review"]

    assert rct.study_design == "high"
    assert review.study_design == "low"
    assert rct.quality_multiplier == 1.0
    assert review.quality_multiplier == 0.7
    assert rct.evidence_strength > review.evidence_strength


def test_neutral_defaults_for_missing_signals() -> None:
    """No pub_types/citations → neutral tier, identity multiplier, zero bonus.

    Mirrors arXiv/local corpora: absent design/citation metadata leaves
    those factors neutral. The recency factor still applies (a paper
    published in 2024 scored as-of 2024 is within the full-credit window).
    """
    graph, claim_id = _single_claim_graph(
        paper_id="p-plain",
        doi="10.1000/n.1",
        claim_id="c-plain",
        publication_year=2024,
    )
    score = score_claim_evidence(graph, as_of_year=2024)[claim_id]
    # Base: n=300 (0.105) + p<0.01 (0.25) + effect_size (0.15) = 0.505
    assert score.study_design == "neutral"
    assert score.quality_multiplier == 1.0
    assert score.citation_bonus == 0.0
    assert score.evidence_strength == 0.505

    # cited_by_count=0 is reported-but-uncited: still zero bonus.
    graph2, claim_id2 = _single_claim_graph(
        paper_id="p-zero",
        doi="10.1000/n.2",
        claim_id="c-zero",
        publication_year=2024,
        cited_by_count=0,
    )
    score2 = score_claim_evidence(graph2, as_of_year=2024)[claim_id2]
    assert score2.citation_bonus == 0.0
    assert score2.evidence_strength == 0.505


def test_recency_monotonicity_and_floor() -> None:
    # Newer papers must never score below older ones at the same base weight.
    strengths = {}
    for year in (2010, 2015, 2020, 2024):
        graph, claim_id = _single_claim_graph(
            paper_id=f"p-{year}",
            doi=f"10.1000/r.{year}",
            claim_id=f"c-{year}",
            publication_year=year,
        )
        strengths[year] = score_claim_evidence(graph, as_of_year=2024)[
            claim_id
        ].evidence_strength
    assert strengths[2024] >= strengths[2020] >= strengths[2015] >= strengths[2010]
    assert strengths[2024] > strengths[2010]

    # Full credit within the grace window; floor for very old papers.
    recent = _single_claim_graph(
        paper_id="p-recent", doi="10.1000/r.recent", claim_id="c-recent",
        publication_year=2021,
    )
    old = _single_claim_graph(
        paper_id="p-old", doi="10.1000/r.old", claim_id="c-old",
        publication_year=1900,
    )
    recent_score = score_claim_evidence(recent[0], as_of_year=2024)["c-recent"]
    old_score = score_claim_evidence(old[0], as_of_year=2024)["c-old"]
    assert recent_score.quality_multiplier == 1.0
    assert old_score.quality_multiplier == 0.85

    # Default reference = corpus's newest publication year (deterministic,
    # no wall clock): an explicit as_of_year pins identical results.
    graph = ClaimGraph()
    for paper_id, year in (("p-new", 2024), ("p-stale", 2010)):
        paper, claim = _make_paper_and_claim(
            paper_id=paper_id,
            doi=f"10.1000/d.{year}",
            claim_id=f"c-{year}",
            intervention=f"Drug{year}",
            publication_year=year,
        )
        graph.add_verified_claim(paper, claim)
    graph.build_edges()
    auto = score_claim_evidence(graph)
    pinned = score_claim_evidence(graph, as_of_year=2024)
    assert auto == pinned
    assert auto["c-2010"].as_of_year == 2024
    topics = compute_topic_consensus(graph)
    assert all(t.as_of_year == 2024 for t in topics)


def test_citation_count_effect_is_saturating_and_bounded() -> None:
    graph = ClaimGraph()
    for suffix, cited in (("none", None), ("zero", 0), ("some", 5), ("many", 500)):
        paper, claim = _make_paper_and_claim(
            paper_id=f"p-cite-{suffix}",
            doi=f"10.1000/cite.{suffix}",
            claim_id=f"c-cite-{suffix}",
            intervention=f"Compound{suffix}",
            cited_by_count=cited,
        )
        graph.add_verified_claim(paper, claim)
    graph.build_edges()

    scores = score_claim_evidence(graph, as_of_year=2024)
    none_score = scores["c-cite-none"]
    zero_score = scores["c-cite-zero"]
    some_score = scores["c-cite-some"]
    many_score = scores["c-cite-many"]

    assert none_score.citation_bonus == 0.0
    assert zero_score.citation_bonus == 0.0
    assert none_score.evidence_strength == zero_score.evidence_strength
    assert some_score.citation_bonus == pytest.approx(
        min(0.05, 0.02 * math.log1p(5))
    )
    assert many_score.citation_bonus == 0.05  # capped
    assert (
        none_score.evidence_strength
        < some_score.evidence_strength
        < many_score.evidence_strength
    )
    # Bonus is additive and small: it can never dominate the base weight.
    assert many_score.evidence_strength <= 1.0


def test_scoring_is_deterministic() -> None:
    graph, claim_id = _single_claim_graph(
        paper_id="p-det",
        doi="10.1000/det.1",
        claim_id="c-det",
        publication_year=2020,
        pub_types=("Randomized Controlled Trial",),
        cited_by_count=42,
    )
    first = score_claim_evidence(graph)
    second = score_claim_evidence(graph)
    assert first == second
    assert first[claim_id].model_dump_json() == second[claim_id].model_dump_json()
    topics_first = compute_topic_consensus(graph)
    topics_second = compute_topic_consensus(graph)
    assert topics_first == topics_second


def test_weighting_composes_with_adjudication_dismissal() -> None:
    """EXP-D dismissal removes the contradiction penalty; EXP-E weighting
    still differentiates study designs on the adjusted base weight."""
    graph = ClaimGraph()
    paper_rct, claim_rct = _make_paper_and_claim(
        paper_id="p-w-rct",
        doi="10.1000/wc.1",
        claim_id="c-w-rct",
        direction=EffectDirection.INCREASES,
        pub_types=("Randomized Controlled Trial",),
    )
    paper_review, claim_review = _make_paper_and_claim(
        paper_id="p-w-review",
        doi="10.1000/wc.2",
        claim_id="c-w-review",
        direction=EffectDirection.DECREASES,
        pub_types=("Review",),
    )
    graph.add_verified_claim(paper_rct, claim_rct)
    graph.add_verified_claim(paper_review, claim_review)
    graph.build_edges()

    signature = contradiction_signature_for_edge_claims(
        graph, claim_rct, claim_review
    )
    read_model = AdjudicationReadModel(
        dismissed_signatures=frozenset({signature}),
        dismissed_conditions=frozenset(),
        effects=(),
        views=(),
    )

    before = score_claim_evidence(graph, as_of_year=2024)
    assert before["c-w-rct"].contradiction_count == 1
    assert before["c-w-review"].contradiction_count == 1

    after = score_claim_evidence(graph, dismissed=read_model, as_of_year=2024)
    assert after["c-w-rct"].contradiction_count == 0
    assert after["c-w-review"].contradiction_count == 0
    # Dismissal raises both scores (penalty removed) and the design
    # multiplier still orders RCT above Review afterwards.
    assert after["c-w-rct"].evidence_strength > before["c-w-rct"].evidence_strength
    assert after["c-w-review"].evidence_strength > before[
        "c-w-review"
    ].evidence_strength
    assert after["c-w-rct"].evidence_strength > after["c-w-review"].evidence_strength

    topics = compute_topic_consensus(graph, dismissed=read_model, as_of_year=2024)
    assert len(topics) == 1
    assert topics[0].as_of_year == 2024


def test_ge_p_operator_gets_no_significance_bonus() -> None:
    """``p >= x`` reports a lower bound — the true p could be nonsignificant,
    so it must not earn the same bonus as an upper-bound operator."""
    eq_graph, eq_id = _single_claim_graph(
        paper_id="p-eq", doi="10.6000/eq.001", claim_id="c-eq", p_operator=ComparisonOperator.EQ
    )
    ge_graph, ge_id = _single_claim_graph(
        paper_id="p-ge",
        doi="10.6000/ge.001",
        claim_id="c-ge",
        p_operator=ComparisonOperator.GE,
        p_value_raw="p >= 0.003",
    )
    eq_score = score_claim_evidence(eq_graph, as_of_year=2024)[eq_id]
    ge_score = score_claim_evidence(ge_graph, as_of_year=2024)[ge_id]
    assert eq_score.evidence_strength > ge_score.evidence_strength


# ---------------------------------------------------------------------------
# EXP-E / TODO-12: extraction-emitted study design + risk-of-bias signals
# ---------------------------------------------------------------------------


def _signals(
    *,
    design: StudyDesign | None = None,
    rob: RiskOfBias | None = None,
) -> StudyQualitySignals:
    return StudyQualitySignals(
        study_design=design,
        study_design_evidence="a cohort study" if design else None,
        risk_of_bias=rob,
        risk_of_bias_evidence="overall high risk of bias" if rob else None,
    )


def test_extracted_design_fills_neutral_metadata_tier() -> None:
    """A cohort-study signal upgrades neutral metadata to moderate."""
    graph, claim_id = _single_claim_graph(
        paper_id="p-cohort",
        doi="10.1000/q.1",
        claim_id="c-cohort",
        quality_signals=_signals(design=StudyDesign.COHORT),
    )
    score = score_claim_evidence(graph, as_of_year=2024)[claim_id]
    assert score.study_design == "moderate"
    assert score.quality_multiplier == 0.9
    # 0.505 base * 0.9 moderate factor.
    assert score.evidence_strength == round(0.505 * 0.9, 4)


def test_extracted_design_never_overrides_metadata_tier() -> None:
    """pubType 'Review' (low) stays low even with an RCT signal — full-text
    extraction cannot inflate a metadata-graded paper."""
    graph, claim_id = _single_claim_graph(
        paper_id="p-review-signal",
        doi="10.1000/q.2",
        claim_id="c-review-signal",
        pub_types=("Review",),
        quality_signals=_signals(
            design=StudyDesign.RANDOMIZED_CONTROLLED_TRIAL
        ),
    )
    score = score_claim_evidence(graph, as_of_year=2024)[claim_id]
    assert score.study_design == "low"
    assert score.quality_multiplier == 0.7


def test_other_design_signal_stays_neutral() -> None:
    graph, claim_id = _single_claim_graph(
        paper_id="p-other",
        doi="10.1000/q.3",
        claim_id="c-other",
        quality_signals=_signals(design=StudyDesign.OTHER),
    )
    score = score_claim_evidence(graph, as_of_year=2024)[claim_id]
    assert score.study_design == "neutral"
    assert score.quality_multiplier == 1.0


def test_risk_of_bias_downgrades_multiplier_and_surfaces() -> None:
    graph, claim_id = _single_claim_graph(
        paper_id="p-rob",
        doi="10.1000/q.4",
        claim_id="c-rob",
        quality_signals=_signals(
            design=StudyDesign.RANDOMIZED_CONTROLLED_TRIAL,
            rob=RiskOfBias.HIGH,
        ),
    )
    score = score_claim_evidence(graph, as_of_year=2024)[claim_id]
    assert score.study_design == "high"
    # high design (1.0) * high RoB (0.6).
    assert score.quality_multiplier == 0.6
    assert score.risk_of_bias == RiskOfBias.HIGH
    assert score.evidence_strength == round(0.505 * 0.6, 4)


def test_low_risk_of_bias_is_identity_and_surfaced() -> None:
    graph, claim_id = _single_claim_graph(
        paper_id="p-low-rob",
        doi="10.1000/q.5",
        claim_id="c-low-rob",
        quality_signals=_signals(rob=RiskOfBias.LOW),
    )
    score = score_claim_evidence(graph, as_of_year=2024)[claim_id]
    assert score.quality_multiplier == 1.0
    assert score.risk_of_bias == RiskOfBias.LOW


def test_no_signals_leaves_risk_of_bias_none() -> None:
    graph, claim_id = _single_claim_graph(
        paper_id="p-nosig",
        doi="10.1000/q.6",
        claim_id="c-nosig",
    )
    score = score_claim_evidence(graph, as_of_year=2024)[claim_id]
    assert score.risk_of_bias is None
