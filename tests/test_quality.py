"""EXP-E / TODO-12: deterministic study-quality signals and consensus merge.

Covers ``ingest.quality`` — author-declared design-phrase detection with
verbatim evidence, per-field consensus merge semantics (agreement
survives, conflict resolves to absent), and the ``StudyQualitySignals``
model invariant that every signal carries its evidence quote.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from ingest.quality import deterministic_quality_signals, merge_study_quality
from scigraph.models import RiskOfBias, StudyDesign, StudyQualitySignals


def _signals(
    *,
    design: StudyDesign | None = None,
    design_evidence: str | None = None,
    rob: RiskOfBias | None = None,
    rob_evidence: str | None = None,
) -> StudyQualitySignals:
    return StudyQualitySignals(
        study_design=design,
        study_design_evidence=design_evidence,
        risk_of_bias=rob,
        risk_of_bias_evidence=rob_evidence,
    )


# ---------------------------------------------------------------------------
# Model invariant: value and evidence are set together
# ---------------------------------------------------------------------------


def test_signals_require_paired_value_and_evidence() -> None:
    with pytest.raises(ValidationError):
        StudyQualitySignals(study_design=StudyDesign.COHORT)
    with pytest.raises(ValidationError):
        StudyQualitySignals(study_design_evidence="a cohort study")
    with pytest.raises(ValidationError):
        StudyQualitySignals(risk_of_bias=RiskOfBias.LOW)
    with pytest.raises(ValidationError):
        StudyQualitySignals(risk_of_bias_evidence="low risk of bias")


def test_signals_reject_short_evidence() -> None:
    with pytest.raises(ValidationError):
        _signals(design=StudyDesign.COHORT, design_evidence="cohort")


# ---------------------------------------------------------------------------
# Deterministic design-phrase detection
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("phrase", "expected"),
    [
        ("a randomized controlled trial of DrugX", StudyDesign.RANDOMIZED_CONTROLLED_TRIAL),
        ("a randomised controlled trial", StudyDesign.RANDOMIZED_CONTROLLED_TRIAL),
        ("we performed a meta-analysis of 12 trials", StudyDesign.META_ANALYSIS),
        ("this systematic review synthesizes", StudyDesign.SYSTEMATIC_REVIEW),
        ("a systematic literature review", StudyDesign.SYSTEMATIC_REVIEW),
        ("a prospective cohort study", StudyDesign.COHORT),
        ("a retrospective cohort", StudyDesign.COHORT),
        ("a case-control study", StudyDesign.CASE_CONTROL),
        ("a cross-sectional study", StudyDesign.CROSS_SECTIONAL),
        ("we report a case series of 5 patients", StudyDesign.CASE_SERIES),
    ],
)
def test_deterministic_detection_per_design(
    phrase: str, expected: StudyDesign
) -> None:
    signals = deterministic_quality_signals(f"Methods. {phrase} was conducted.")
    assert signals is not None
    assert signals.study_design == expected
    # Evidence is the verbatim surface text — attestation by construction.
    assert signals.study_design_evidence is not None
    assert signals.study_design_evidence in f"Methods. {phrase} was conducted."
    assert signals.risk_of_bias is None


def test_detection_is_case_insensitive_but_evidence_preserves_surface() -> None:
    text = "This was a Randomized Controlled Trial across sites."
    signals = deterministic_quality_signals(text)
    assert signals is not None
    assert signals.study_design == StudyDesign.RANDOMIZED_CONTROLLED_TRIAL
    assert signals.study_design_evidence == "Randomized Controlled Trial"


def test_detection_prefers_review_over_aggregated_designs() -> None:
    # A systematic review *of* RCTs mentions both phrases; the review label
    # describes the paper itself and must win.
    text = (
        "This systematic review includes randomized controlled trials "
        "and cohort studies of the intervention."
    )
    signals = deterministic_quality_signals(text)
    assert signals is not None
    assert signals.study_design == StudyDesign.SYSTEMATIC_REVIEW


def test_detection_returns_none_without_design_label() -> None:
    assert deterministic_quality_signals("Results. DrugX increased Y (n = 30).") is None
    assert deterministic_quality_signals("") is None


# ---------------------------------------------------------------------------
# Consensus merge
# ---------------------------------------------------------------------------


def test_merge_no_sources_returns_none() -> None:
    assert merge_study_quality() is None
    assert merge_study_quality(None, None) is None


def test_merge_single_source_passes_through() -> None:
    source = _signals(
        design=StudyDesign.COHORT,
        design_evidence="a cohort study",
        rob=RiskOfBias.LOW,
        rob_evidence="low risk of bias was assessed",
    )
    merged = merge_study_quality(source)
    assert merged == source


def test_merge_agreeing_sources_keep_first_evidence() -> None:
    first = _signals(
        design=StudyDesign.COHORT,
        design_evidence="a cohort study",
        rob=RiskOfBias.HIGH,
        rob_evidence="high risk of bias",
    )
    second = _signals(
        design=StudyDesign.COHORT,
        design_evidence="cohort study",
        rob=RiskOfBias.HIGH,
        rob_evidence="overall high risk",
    )
    merged = merge_study_quality(first, second)
    assert merged is not None
    assert merged.study_design == StudyDesign.COHORT
    assert merged.study_design_evidence == "a cohort study"
    assert merged.risk_of_bias == RiskOfBias.HIGH


def test_merge_conflicting_design_drops_field_but_keeps_rob() -> None:
    cohort = _signals(
        design=StudyDesign.COHORT,
        design_evidence="a cohort study",
        rob=RiskOfBias.LOW,
        rob_evidence="low risk of bias",
    )
    rct = _signals(
        design=StudyDesign.RANDOMIZED_CONTROLLED_TRIAL,
        design_evidence="a randomized controlled trial",
        rob=RiskOfBias.LOW,
        rob_evidence="low risk of bias",
    )
    merged = merge_study_quality(cohort, rct)
    assert merged is not None
    assert merged.study_design is None
    assert merged.study_design_evidence is None
    assert merged.risk_of_bias == RiskOfBias.LOW


def test_merge_fully_conflicting_sources_returns_none() -> None:
    a = _signals(
        design=StudyDesign.COHORT,
        design_evidence="a cohort study",
        rob=RiskOfBias.LOW,
        rob_evidence="low risk",
    )
    b = _signals(
        design=StudyDesign.CASE_SERIES,
        design_evidence="a case series",
        rob=RiskOfBias.HIGH,
        rob_evidence="high risk",
    )
    assert merge_study_quality(a, b) is None


def test_merge_abstaining_sources_do_not_block_consensus() -> None:
    reporting = _signals(
        design=StudyDesign.COHORT,
        design_evidence="a cohort study",
    )
    abstaining = _signals()
    merged = merge_study_quality(abstaining, reporting, None)
    assert merged is not None
    assert merged.study_design == StudyDesign.COHORT
