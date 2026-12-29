"""Deterministic study-quality signal detection and consensus merge (EXP-E / TODO-12).

Two signal sources converge on ``Paper.quality_signals``:

- :func:`deterministic_quality_signals` — author-declared design labels
  found verbatim in ``full_text`` (e.g. "randomized controlled trial",
  "cohort study"). Evidence is the matched surface text itself, so
  attestation is guaranteed by construction.
- Provider-emitted ``ClaimProposal.quality`` signals, evidence-checked
  and aggregated in ``claims_from_proposals`` (providers.py).

:func:`merge_study_quality` combines any number of sources per field by
consensus: a field survives only when every reporting source agrees —
disagreement resolves to absent (neutral), never to a guess.
"""

import re
from collections.abc import Callable, Sequence

from scigraph.models import (
    RiskOfBias,
    StudyDesign,
    StudyQualitySignals,
)

# Ordered by evidence strength: a systematic review or meta-analysis that
# cites "randomized controlled trial" describes its *included studies*,
# so review-type labels must win over the designs they aggregate.
_DESIGN_PHRASES: tuple[tuple[StudyDesign, tuple[str, ...]], ...] = (
    (
        StudyDesign.META_ANALYSIS,
        ("meta-analysis", "meta analysis", "metaanalysis"),
    ),
    (
        StudyDesign.SYSTEMATIC_REVIEW,
        ("systematic literature review", "systematic review"),
    ),
    (
        StudyDesign.RANDOMIZED_CONTROLLED_TRIAL,
        (
            "randomized controlled trial",
            "randomised controlled trial",
            "randomized clinical trial",
            "randomised clinical trial",
        ),
    ),
    (
        StudyDesign.CASE_CONTROL,
        ("case-control study", "case control study", "case–control study"),
    ),
    (
        StudyDesign.COHORT,
        (
            "prospective cohort study",
            "retrospective cohort study",
            "cohort study",
            "prospective cohort",
            "retrospective cohort",
        ),
    ),
    (
        StudyDesign.CROSS_SECTIONAL,
        ("cross-sectional study", "cross sectional study"),
    ),
    (
        StudyDesign.CASE_SERIES,
        ("case series", "case-series", "case-series study"),
    ),
)


def _compile_phrases(phrases: Sequence[str]) -> re.Pattern[str]:
    # Longest alternatives first so "systematic literature review" wins
    # over a shorter overlapping match.
    alternatives = sorted((re.escape(p) for p in phrases), key=len, reverse=True)
    return re.compile("|".join(alternatives), re.IGNORECASE)


_DESIGN_PATTERNS: tuple[tuple[StudyDesign, re.Pattern[str]], ...] = tuple(
    (design, _compile_phrases(phrases)) for design, phrases in _DESIGN_PHRASES
)


def deterministic_quality_signals(full_text: str) -> StudyQualitySignals | None:
    """Detect an author-declared study design label in ``full_text``.

    Returns signals carrying the matched surface text as evidence —
    attestation by construction. Only the first (strongest) design
    category found is reported; risk-of-bias is never inferred
    deterministically (it requires judgment the regex layer cannot
    honestly provide).
    """
    for design, pattern in _DESIGN_PATTERNS:
        match = pattern.search(full_text)
        if match is not None:
            return StudyQualitySignals(
                study_design=design,
                study_design_evidence=match.group(0),
            )
    return None


def _field_consensus[V: (RiskOfBias, StudyDesign)](
    sources: Sequence[StudyQualitySignals],
    value_of: Callable[[StudyQualitySignals], V | None],
    evidence_of: Callable[[StudyQualitySignals], str | None],
) -> tuple[V, str] | None:
    """Consensus on one signal field across sources.

    Every source that reports the field votes with its value; sources
    that abstain (``None``) do not vote. Exactly one distinct value must
    emerge — zero votes or conflicting votes both resolve to ``None``.
    The evidence quote is taken from the first reporting source (the
    model invariant guarantees it is non-``None`` whenever the value is).
    """
    votes: dict[V, str] = {}
    for source in sources:
        value = value_of(source)
        if value is None:
            continue
        evidence = evidence_of(source)
        if evidence is not None and value not in votes:
            votes[value] = evidence
    if len(votes) != 1:
        return None
    return next(iter(votes.items()))


def merge_study_quality(
    *sources: StudyQualitySignals | None,
) -> StudyQualitySignals | None:
    """Merge quality-signal sources by per-field consensus.

    Returns ``None`` when no source reports anything, or when every
    reported field failed consensus — callers should treat ``None`` as
    "clear/absent" so re-ingestion can also *remove* stale signals a
    conflicting source has neutralized.
    """
    present = [source for source in sources if source is not None]
    if not present:
        return None
    design = _field_consensus(
        present,
        lambda s: s.study_design,
        lambda s: s.study_design_evidence,
    )
    rob = _field_consensus(
        present,
        lambda s: s.risk_of_bias,
        lambda s: s.risk_of_bias_evidence,
    )
    if design is None and rob is None:
        return None
    return StudyQualitySignals(
        study_design=design[0] if design is not None else None,
        study_design_evidence=design[1] if design is not None else None,
        risk_of_bias=rob[0] if rob is not None else None,
        risk_of_bias_evidence=rob[1] if rob is not None else None,
    )
