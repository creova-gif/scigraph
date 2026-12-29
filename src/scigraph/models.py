import re
import unicodedata
from enum import StrEnum
from typing import Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationInfo,
    field_validator,
    model_validator,
)

from scigraph.io_utils import (
    is_boundary_invisible,
    is_format_or_mark,
    is_punct_glue,
    is_word_glue,
    strip_format_chars,
)

DOI_PATTERN = re.compile(r"^10\.\d{4,9}/[-._;()/:A-Za-z0-9]+$")

# Left-boundary guarded: a DOI embedded in a longer token (``9910.1234/x``,
# ``v1.10.1234/x``) is not a verbatim occurrence.
DOI_SEARCH_PATTERN = re.compile(r"(?<![\w.+-])10\.\d{4,9}/[-._;()/:A-Za-z0-9]+")
# Trailing prose punctuation never counts as part of an attested DOI —
# "doi: 10.x/y." at sentence end still attests 10.x/y.
# Known edge (TODO-10a): a *registered* DOI genuinely ending in one of
# these chars (SICI-style "10.x/foo(1)") is truncated at prose-capture.
# Internally consistent — it still attests PARSED — but a structured
# record declaring the canonical untruncated form won't match and
# demotes to RECORD_DECLARED (fail-closed).
_DOI_TRAILING_PROSE = ".,;:)]}"


def clean_doi_token(token: str) -> str:
    """Strip trailing prose punctuation from a raw DOI capture so stored DOIs
    match attestation semantics (``doi_is_verbatim`` rstrips the same set)."""
    return token.rstrip(_DOI_TRAILING_PROSE)


def doi_is_verbatim(doi: str, text: str) -> bool:
    """True iff ``doi`` appears in ``text`` as a complete DOI token.

    DOI candidates are extracted with longest-match semantics, so a declared
    "10.1234/a" cannot attest inside text containing "10.1234/abc" — the
    extracted token is the longer DOI and the comparison is exact.

    Invisible chars (format controls, non-spacing marks, non-printing
    C*) are stripped first, so ``99\\u206010.1234/x`` cannot attest
    ``10.1234/x`` (it renders ``9910.1234/x`` — glued) and
    ``10.1234/x\\u200b`` still attests.

    Boundaries are evaluated with the same scan as stat raws: invisible
    chars and combining marks are walked past on the left (``x−10.``
    with U+2212, ``x\\x0110.`` render glued), and a mark or word char
    continuing right after the charset match keeps the token going
    (``10.1234/x\\u093fy`` renders ``x\\u093fy`` — not ``x``).
    """
    if not doi or not text:
        return False
    stripped = strip_format_chars(text)
    for match in DOI_SEARCH_PATTERN.finditer(stripped):
        left = match.start() - 1
        while left >= 0 and is_boundary_invisible(stripped[left]):
            left -= 1
        if left >= 0 and is_word_glue(stripped[left]):
            continue
        # Marks after the charset match render on the last char's
        # cluster (Mc keeps a glyph); a word/glue char behind them means
        # the rendered token continues past the match.
        pos = match.end()
        while pos < len(stripped) and is_format_or_mark(stripped[pos]):
            pos += 1
        if pos > match.end():
            continue
        if pos < len(stripped) and is_word_glue(stripped[pos]):
            # Punct-shaped glue (``․``/``…``/``–`` …) is only a
            # continuation when a word-like char follows it — at end or
            # before whitespace it is trailing prose punctuation, same
            # as the attested ``10.1234/x.``/``10.1234/x…`` forms. The
            # whole prose-punct run is consumed (``x․.``/``x․․``/
            # ``x．`` attest like ``x.``); a word/glue char behind the
            # run still means the rendered token continues.
            def _prose_punct(ch: str) -> bool:
                return is_punct_glue(ch) or unicodedata.normalize(
                    "NFKC", ch
                ) in ".,"

            if _prose_punct(stripped[pos]):
                nxt = pos + 1
                while nxt < len(stripped):
                    while nxt < len(stripped) and is_format_or_mark(stripped[nxt]):
                        nxt += 1
                    if nxt < len(stripped) and _prose_punct(stripped[nxt]):
                        nxt += 1
                    else:
                        break
                if nxt < len(stripped) and is_word_glue(stripped[nxt]):
                    continue
            else:
                continue
        # DOIs are case-insensitive per the DOI handbook — a record
        # declaring canonical case still attests lowercase prose (TODO-11k).
        if match.group(0).rstrip(_DOI_TRAILING_PROSE).casefold() == doi.casefold():
            return True
    return False


def derive_doi_provenance(doi: str, full_text: str) -> "DoiProvenance":
    """Evidence-derived DOI provenance — never trusts a declared tier.

    A DOI attested verbatim in the source text is ``PARSED``; a DOI that
    exists only as a record field is ``RECORD_DECLARED`` (unverified).
    The ``10.0000/*`` reserved namespace always stays ``FABRICATED``.
    """
    if doi.startswith("10.0000/"):
        return DoiProvenance.FABRICATED
    if doi_is_verbatim(doi, full_text):
        return DoiProvenance.PARSED
    return DoiProvenance.RECORD_DECLARED


def rederive_untrusted_doi_provenance(paper: "Paper") -> "Paper":
    """Re-derive ``doi_provenance`` on a Paper built from untrusted bytes.

    Used at every deserialization boundary (JSON corpus, HTTP body, store
    files) so a record cannot self-assert ``CONNECTOR_METADATA`` trust or a
    ``PARSED`` tier its own text does not attest.
    """
    derived = derive_doi_provenance(paper.doi, paper.full_text)
    if paper.doi_provenance is derived:
        return paper
    return paper.model_copy(update={"doi_provenance": derived})


class SectionKind(StrEnum):
    TITLE = "title"
    ABSTRACT = "abstract"
    INTRODUCTION = "introduction"
    METHODS = "methods"
    RESULTS = "results"
    DISCUSSION = "discussion"


class EffectDirection(StrEnum):
    INCREASES = "increases"
    DECREASES = "decreases"
    NO_EFFECT = "no_effect"


class ComparisonOperator(StrEnum):
    EQ = "="
    LT = "<"
    LE = "<="
    GE = ">="


class EdgeRelation(StrEnum):
    SUPPORTS = "supports"
    CONTRADICTS = "contradicts"
    REPLICATES = "replicates"
    QUALIFIES = "qualifies"


class DoiProvenance(StrEnum):
    """How a paper's DOI was obtained — what identity evidence the DOI carries."""

    PARSED = "parsed"
    CONNECTOR_METADATA = "connector_metadata"
    RECORD_DECLARED = "record_declared"
    FABRICATED = "fabricated"


class VerificationFailureReason(StrEnum):
    INVALID_DOI_FORMAT = "invalid_doi_format"
    DOI_NOT_VERBATIM_IN_SOURCE = "doi_not_verbatim_in_source"
    SPAN_OUT_OF_BOUNDS = "span_out_of_bounds"
    SPAN_TEXT_MISMATCH = "span_text_mismatch"
    P_VALUE_NOT_VERBATIM = "p_value_not_verbatim"
    P_VALUE_NUMERIC_MISMATCH = "p_value_numeric_mismatch"
    SAMPLE_SIZE_NOT_VERBATIM = "sample_size_not_verbatim"
    SAMPLE_SIZE_NUMERIC_MISMATCH = "sample_size_numeric_mismatch"
    EFFECT_SIZE_NOT_VERBATIM = "effect_size_not_verbatim"
    # TODO-11(v): statistic raws must co-occur inside one sentence of the
    # evidence span — independent attestation anywhere in the span let a
    # multi-sentence quote recombine stats stated in different sentences.
    STAT_EVIDENCE_NOT_COLOCATED = "stat_evidence_not_colocated"
    # EXP-A strengthened tuple-field gate + provider span resolution.
    INTERVENTION_NOT_VERBATIM = "intervention_not_verbatim"
    CONDITION_NOT_VERBATIM = "condition_not_verbatim"
    OUTCOME_NOT_VERBATIM = "outcome_not_verbatim"
    DIRECTION_NOT_SUPPORTED = "direction_not_supported"
    COMPARATOR_NOT_VERBATIM = "comparator_not_verbatim"
    SPAN_NOT_FOUND = "span_not_found"
    SPAN_AMBIGUOUS = "span_ambiguous"


class ContradictionKind(StrEnum):
    DIRECT_DIRECTION_CONFLICT = "direct_direction_conflict"
    NULL_VS_SIGNIFICANT_CONFLICT = "null_vs_significant_conflict"
    CONDITION_DEPENDENT_DIVERGENCE = "condition_dependent_divergence"


class LayoutBlock(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    page_number: int = Field(ge=1)
    x0: float = Field(ge=0.0)
    y0: float = Field(ge=0.0)
    x1: float = Field(gt=0.0)
    y1: float = Field(gt=0.0)
    text: str = Field(min_length=1)

    @model_validator(mode="after")
    def _validate_coordinates(self) -> Self:
        if self.x1 <= self.x0 or self.y1 <= self.y0:
            raise ValueError("Block bounding box requires x1 > x0 and y1 > y0")
        return self


class StudyDesign(StrEnum):
    """Fine-grained study design emitted by extraction (EXP-E / TODO-12).

    Complements the coarse ``pub_types`` metadata tier: extraction can
    distinguish an RCT from a cohort study where connector labels only say
    "Journal Article". ``OTHER`` is an explicit abstention — it never
    upgrades a paper above the metadata-derived neutral tier.
    """

    RANDOMIZED_CONTROLLED_TRIAL = "randomized_controlled_trial"
    META_ANALYSIS = "meta_analysis"
    SYSTEMATIC_REVIEW = "systematic_review"
    COHORT = "cohort"
    CASE_CONTROL = "case_control"
    CROSS_SECTIONAL = "cross_sectional"
    CASE_SERIES = "case_series"
    OTHER = "other"


class RiskOfBias(StrEnum):
    """Coarse risk-of-bias judgment carried by extraction signals."""

    LOW = "low"
    SOME_CONCERNS = "some_concerns"
    HIGH = "high"


class StudyQualitySignals(BaseModel):
    """Extraction-emitted study-quality signals attached to a ``Paper``.

    Every populated signal MUST carry a verbatim evidence quote from the
    paper's ``full_text``. The ingest layer drops any signal whose evidence
    is not an exact substring of ``full_text`` (same attestation bar as
    stat raws, minus the sentence co-location requirement — quality
    evidence usually lives in Methods while claim evidence lives in
    Results). Signals merge by consensus: a field survives only when all
    reporting sources agree; disagreement resolves to absent, never to a
    guess.
    """

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    study_design: StudyDesign | None = None
    study_design_evidence: str | None = Field(default=None, min_length=8)
    risk_of_bias: RiskOfBias | None = None
    risk_of_bias_evidence: str | None = Field(default=None, min_length=8)

    @model_validator(mode="after")
    def _signals_require_evidence(self) -> Self:
        if (self.study_design is None) != (self.study_design_evidence is None):
            raise ValueError(
                "study_design and study_design_evidence must be set together"
            )
        if (self.risk_of_bias is None) != (self.risk_of_bias_evidence is None):
            raise ValueError(
                "risk_of_bias and risk_of_bias_evidence must be set together"
            )
        return self


class PaperSection(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    kind: SectionKind
    heading: str = Field(min_length=1)
    text: str = Field(min_length=1)
    start_char: int = Field(ge=0)
    end_char: int = Field(gt=0)

    @model_validator(mode="after")
    def _validate_offsets(self) -> Self:
        if self.end_char <= self.start_char:
            raise ValueError("Section end_char must be greater than start_char")
        return self


class Paper(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    paper_id: str = Field(min_length=1)
    doi: str = Field(min_length=5)
    doi_provenance: DoiProvenance = Field(
        default=DoiProvenance.PARSED, validate_default=True
    )
    title: str = Field(min_length=1)
    authors: tuple[str, ...] = Field(min_length=1)
    publication_year: int = Field(ge=1900, le=2100)
    venue: str = Field(min_length=1)
    full_text: str = Field(min_length=1)
    sections: tuple[PaperSection, ...] = Field(default=())
    # Connector-supplied publication-type labels (e.g. EuropePMC pubTypeList:
    # "Randomized Controlled Trial", "Review"; OpenAlex work type). Empty when
    # the source has no such metadata (arXiv, local corpora) — scoring treats
    # that as neutral.
    pub_types: tuple[str, ...] = Field(default=())
    # Citation count reported by the source index (EuropePMC citedByCount,
    # OpenAlex cited_by_count).
    # None means "source does not report citations" — neutral, not zero.
    cited_by_count: int | None = Field(default=None, ge=0)
    # DOIs extracted from the source's structured reference list (e.g. JATS
    # <ref> elements), when the connector supplies them. Empty means "source
    # reports no reference data" — citation edges are derived only by exact
    # DOI match against corpus papers (ADR-017); raw strings are kept
    # verbatim and unmatched entries simply produce no edge.
    reference_dois: tuple[str, ...] = Field(default=())
    # Study-quality signals (EXP-E / TODO-12): fine-grained design +
    # risk-of-bias with verbatim evidence, merged by consensus at ingest
    # from deterministic phrase detection and provider proposals. None
    # means "no quality signal survived attestation/consensus" — scoring
    # treats it as neutral.
    quality_signals: StudyQualitySignals | None = None

    @field_validator("doi")
    @classmethod
    def _validate_doi(cls, value: str) -> str:
        if not DOI_PATTERN.match(value):
            raise ValueError(f"Invalid DOI format: {value}")
        return value

    @field_validator("doi_provenance", mode="after")
    @classmethod
    def _coerce_fabricated_provenance(
        cls, value: DoiProvenance, info: ValidationInfo
    ) -> DoiProvenance:
        """The 10.0000/* namespace is reserved for synthesized placeholder DOIs;
        they are always FABRICATED regardless of what a producer claims."""
        doi = info.data.get("doi")
        if isinstance(doi, str) and doi.startswith("10.0000/"):
            return DoiProvenance.FABRICATED
        return value


class EvidenceSpan(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    section: SectionKind
    start_char: int = Field(ge=0)
    end_char: int = Field(gt=0)
    verbatim_text: str = Field(min_length=1)

    @model_validator(mode="after")
    def _validate_span_length(self) -> Self:
        if self.end_char - self.start_char != len(self.verbatim_text):
            raise ValueError("EvidenceSpan character offsets must match verbatim_text length")
        return self


class ClaimTuple(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    intervention: str = Field(min_length=1)
    condition: str = Field(min_length=1)
    outcome: str = Field(min_length=1)
    direction: EffectDirection
    comparator: str = Field(default="control", min_length=1)

    def normalized_key(self) -> tuple[str, str, str]:
        return (
            _normalize_entity(self.intervention),
            _normalize_entity(self.condition),
            _normalize_entity(self.outcome),
        )

    def intervention_outcome_key(self) -> tuple[str, str]:
        return (
            _normalize_entity(self.intervention),
            _normalize_entity(self.outcome),
        )


class StatisticalEvidence(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    p_operator: ComparisonOperator
    p_value: float = Field(gt=0.0, le=1.0)
    p_value_raw: str = Field(min_length=3)
    sample_size: int = Field(ge=1)
    sample_size_raw: str = Field(min_length=3)
    effect_size_raw: str | None = None


class ClaimProposal(BaseModel):
    """Unverified claim candidate emitted by a ``ClaimExtractor`` provider (EXP-A).

    A proposal is *not* a claim: ``verbatim_text`` must be located verbatim in
    the paper's ``full_text`` and the tuple fields must survive the lexical
    gate in ``verify_claim_verbatim`` before anything is admitted. The
    ``StatisticalEvidence`` bound is unchanged — only statistical claims are
    representable regardless of extractor.
    """

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    claim_tuple: ClaimTuple
    statistics: StatisticalEvidence
    verbatim_text: str = Field(min_length=1)
    # Optional paper-level quality signal emitted alongside the claim.
    # Proposals are aggregated by consensus in ``claims_from_proposals`` —
    # the same signal repeated across claims counts once; conflicting
    # values drop the field. Evidence must be a verbatim substring of the
    # paper's ``full_text``.
    quality: StudyQualitySignals | None = None


class ReviewStagingItem(BaseModel):
    """Staging record for a proposal the deterministic layer could not admit.

    Written to ``needs_review.jsonl`` in the workspace — an additive audit
    surface, deliberately NOT part of EXP-D's signature-keyed adjudication
    model (unadmitted candidates have no contradiction signature).
    """

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    paper_id: str = Field(min_length=1)
    claim_id: str = Field(min_length=1)
    reason: VerificationFailureReason
    verbatim_text: str = Field(min_length=1)
    detail: str = ""


class ReviewResolutionStatus(StrEnum):
    """Operator triage outcome for a staged review item."""

    ACCEPTED = "accepted"
    DISMISSED = "dismissed"


class ReviewResolution(BaseModel):
    """Triage decision for a staged :class:`ReviewStagingItem`.

    Appended to ``needs_review_resolutions.jsonl`` — the staging file stays
    append-only; effective resolution state is the newest record per
    ``(paper_id, claim_id)``. ``accepted`` means a human reviewed the
    proposal; it does NOT admit the claim into the graph — extraction must
    be fixed and the paper re-ingested for that.
    """

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    resolution_id: str = Field(min_length=1)
    timestamp_utc: str = Field(min_length=1)
    org_id: str = Field(min_length=1)
    workspace_id: str = Field(min_length=1)
    paper_id: str = Field(min_length=1)
    claim_id: str = Field(min_length=1)
    status: ReviewResolutionStatus
    note: str = ""
    actor: str | None = None


class ReviewResolutionRequest(BaseModel):
    """POST body for ``/api/v1/needs-review/resolve``."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    paper_id: str = Field(min_length=1)
    claim_id: str = Field(min_length=1)
    status: ReviewResolutionStatus
    note: str = ""


class ExperimentRunOutcome(StrEnum):
    """Human-recorded result of executing a proposed falsifiable experiment."""

    SUPPORTED = "supported"
    REFUTED = "refuted"
    INCONCLUSIVE = "inconclusive"


class ExperimentReplicationStatus(StrEnum):
    """Derived replication state for a proposed experiment.

    Computed from recorded :class:`ExperimentRun` rows — never stored.
    ``untested`` means no runs are on record; ``contested`` means recorded
    runs disagree (at least one supported and one refuted).
    """

    UNTESTED = "untested"
    REPLICATED = "replicated"
    CONTESTED = "contested"
    REFUTED = "refuted"
    INCONCLUSIVE = "inconclusive"


class ExperimentRun(BaseModel):
    """Recorded execution of a proposed falsifiable experiment.

    Appended to ``experiment_runs.jsonl``. Proposals are derived
    deterministically from contradictions, so ``experiment_id`` binds each
    run to the proposal it tested — if the contradiction set changes, ids
    may be reissued and older runs simply stop matching (fail-closed: an
    unmatched id can never be recorded through the API).
    """

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    run_id: str = Field(min_length=1)
    timestamp_utc: str = Field(min_length=1)
    org_id: str = Field(min_length=1)
    workspace_id: str = Field(min_length=1)
    experiment_id: str = Field(min_length=1)
    contradiction_id: str = Field(min_length=1)
    outcome: ExperimentRunOutcome
    note: str = ""
    evidence_ref: str = ""
    actor: str | None = None


class ExperimentReplication(BaseModel):
    """Per-experiment rollup of recorded runs (reproducibility tracking)."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    experiment_id: str = Field(min_length=1)
    runs: int = Field(ge=0)
    supported: int = Field(ge=0)
    refuted: int = Field(ge=0)
    inconclusive: int = Field(ge=0)
    status: ExperimentReplicationStatus


class ExperimentRunRequest(BaseModel):
    """POST body for ``/api/v1/experiments/runs``."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    experiment_id: str = Field(min_length=1)
    outcome: ExperimentRunOutcome
    note: str = ""
    evidence_ref: str = ""


class ScientificClaim(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    claim_id: str = Field(min_length=1)
    paper_id: str = Field(min_length=1)
    doi: str = Field(min_length=5)
    claim_tuple: ClaimTuple
    statistics: StatisticalEvidence
    evidence_span: EvidenceSpan

    @field_validator("doi")
    @classmethod
    def _validate_claim_doi(cls, value: str) -> str:
        if not DOI_PATTERN.match(value):
            raise ValueError(f"Invalid DOI format: {value}")
        return value


class EvidenceEdge(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    edge_id: str = Field(min_length=1)
    source_claim_id: str = Field(min_length=1)
    target_claim_id: str = Field(min_length=1)
    relation: EdgeRelation
    rationale: str = Field(min_length=1)
    shared_intervention: str = Field(min_length=1)
    shared_outcome: str = Field(min_length=1)

    @model_validator(mode="after")
    def _validate_distinct_claims(self) -> Self:
        if self.source_claim_id == self.target_claim_id:
            raise ValueError("EvidenceEdge cannot connect a claim to itself")
        return self


class Author(BaseModel):
    """Resolved author entity (ADR-017) — derived, never stored on Paper.

    ``author_id`` is a deterministic content hash of the normalized name
    signature, so resolution is reproducible across runs. Merging is
    conservative: only identical normalized token multisets merge;
    near-matches stay separate and are flagged ``ambiguous_candidate``.
    """

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    author_id: str = Field(min_length=1)
    display_name: str = Field(min_length=1)
    name_variants: tuple[str, ...] = Field(min_length=1)
    paper_ids: tuple[str, ...] = Field(default=())
    ambiguous_candidate: bool = False
    # Optional ORCID iD when a source supplies one — enrichment only,
    # never required for resolution (ADR-017).
    orcid: str | None = None


class CitationEdge(BaseModel):
    """Paper→paper citation edge derived from structured source data.

    Phase 1 (ADR-017): edges exist only where a paper's ``reference_dois``
    exactly matches another corpus paper's DOI (case-insensitive). No
    reference-list text parsing — ambiguous entries produce no edge.
    """

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    edge_id: str = Field(min_length=1)
    source_paper_id: str = Field(min_length=1)
    target_paper_id: str = Field(min_length=1)
    reference_doi: str = Field(min_length=1)

    @model_validator(mode="after")
    def _validate_distinct_papers(self) -> Self:
        if self.source_paper_id == self.target_paper_id:
            raise ValueError("CitationEdge cannot connect a paper to itself")
        return self


class ClaimVerificationResult(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    claim_id: str = Field(min_length=1)
    paper_id: str = Field(min_length=1)
    verified: bool
    failures: tuple[VerificationFailureReason, ...] = Field(default=())


class PaperVerificationReport(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    paper_id: str = Field(min_length=1)
    doi: str = Field(min_length=1)
    doi_provenance: DoiProvenance = Field(
        default=DoiProvenance.PARSED, validate_default=True
    )
    provenance_verified: bool
    claim_results: tuple[ClaimVerificationResult, ...]
    verified_claims: tuple[ScientificClaim, ...]
    rejected_claim_ids: tuple[str, ...]
    review_items: tuple[ReviewStagingItem, ...] = ()
    elapsed_ms: float = Field(ge=0.0)

    @property
    def admitted(self) -> bool:
        """Single admit-gate predicate shared by ingest, pipeline, workspace, watch."""
        return self.provenance_verified or bool(self.verified_claims)

    @field_validator("doi_provenance", mode="after")
    @classmethod
    def _coerce_fabricated_provenance(
        cls, value: DoiProvenance, info: ValidationInfo
    ) -> DoiProvenance:
        doi = info.data.get("doi")
        if isinstance(doi, str) and doi.startswith("10.0000/"):
            return DoiProvenance.FABRICATED
        return value


class ContradictionPair(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    contradiction_id: str = Field(min_length=1)
    claim_a: ScientificClaim
    claim_b: ScientificClaim
    kind: ContradictionKind
    unsat_constraints: tuple[str, ...] = Field(min_length=1)
    discriminating_factor: str = Field(min_length=1)


class FalsifiableExperiment(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    experiment_id: str = Field(min_length=1)
    contradiction_id: str = Field(min_length=1)
    hypothesis: str = Field(min_length=1)
    intervention: str = Field(min_length=1)
    stratified_conditions: tuple[str, ...] = Field(min_length=1)
    primary_outcome: str = Field(min_length=1)
    recommended_sample_size: int = Field(ge=10)
    alpha_threshold: float = Field(gt=0.0, lt=1.0)
    falsification_criterion: str = Field(min_length=1)


class BenchmarkMetrics(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    total_papers: int = Field(ge=1)
    true_positives: int = Field(ge=0)
    false_positives: int = Field(ge=0)
    false_negatives: int = Field(ge=0)
    precision: float = Field(ge=0.0, le=1.0)
    recall: float = Field(ge=0.0, le=1.0)
    f1_score: float = Field(ge=0.0, le=1.0)
    fabricated_dois_accepted: int = Field(ge=0)
    fabricated_p_values_accepted: int = Field(ge=0)
    adversarial_decoys_rejected: int = Field(ge=0)
    contradictions_detected: int = Field(ge=0)
    experiments_proposed: int = Field(ge=0)
    elapsed_ms: float = Field(ge=0.0)


def _normalize_entity(raw: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", " ", raw.lower()).strip()
    return re.sub(r"\s+", " ", cleaned)
