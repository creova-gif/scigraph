"""EXP-A tests: injectable claim-extraction providers behind the verbatim gate.

Covers the provider seam (``ingest.providers``), deterministic span
resolution, budget enforcement, repair-retry parsing, the D12 fail-closed
data-egress opt-in, ``needs_review.jsonl`` staging, and gate reject-rate
telemetry. No test makes a live model call — providers are fixtures,
scripted transports, or classification-only instances.
"""

from __future__ import annotations

import importlib.util
import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from ingest import (
    ExtractionBudget,
    ExtractionBudgetError,
    FixtureClaimExtractor,
    JsonChatExtractor,
    LlmExtraMissingError,
    OpenAICompatExtractor,
    ProviderResponseError,
    ProviderTimeoutError,
    ProviderTransportError,
    RecordingClaimExtractor,
    collect_proposals,
    extract_claims,
    require_llm_sdk,
    verify_paper_claims,
)
from ingest.providers import EgressClass, _parse_proposals_payload
from scigraph.models import (
    ClaimProposal,
    ClaimTuple,
    ComparisonOperator,
    EffectDirection,
    Paper,
    ReviewStagingItem,
    RiskOfBias,
    StatisticalEvidence,
    StudyDesign,
    StudyQualitySignals,
    VerificationFailureReason,
)
from scigraph.pipeline import PipelineConfig, run_pipeline
from scigraph.workspace import WorkspaceManager

_SENTENCE = (
    "Treatment with DrugX under hypoxia increased BiomarkerY "
    "compared with placebo (n = 120, p < 0.01)."
)


def _paper(
    paper_id: str = "p-exp-a",
    doi: str = "10.5555/exp-a.001",
    sentence: str = _SENTENCE,
) -> Paper:
    return Paper(
        paper_id=paper_id,
        doi=doi,
        title="EXP-A fixture paper",
        authors=("Ada Lovelace",),
        publication_year=2025,
        venue="Journal of Deterministic Tests",
        full_text=f"DOI: {doi}\nResults: {sentence}",
        sections=(),
    )


def _proposal(
    verbatim_text: str = _SENTENCE,
    *,
    direction: EffectDirection = EffectDirection.INCREASES,
    comparator: str = "placebo",
) -> ClaimProposal:
    return ClaimProposal(
        claim_tuple=ClaimTuple(
            intervention="DrugX",
            condition="hypoxia",
            outcome="BiomarkerY",
            direction=direction,
            comparator=comparator,
        ),
        statistics=StatisticalEvidence(
            p_operator=ComparisonOperator.LT,
            p_value=0.01,
            p_value_raw="p < 0.01",
            sample_size=120,
            sample_size_raw="n = 120",
        ),
        verbatim_text=verbatim_text,
    )


class _ExternalExtractor:
    """Minimal external-egress provider double for workspace fail-closed tests."""

    egress_class: EgressClass = "external"

    def __init__(self, proposals: list[ClaimProposal] | None = None) -> None:
        self._proposals = proposals or []

    def propose(self, paper: Paper) -> list[ClaimProposal]:
        return list(self._proposals)


class _LocalExtractor:
    egress_class: EgressClass = "local"

    def __init__(self, proposals: list[ClaimProposal] | None = None) -> None:
        self._proposals = proposals or []

    def propose(self, paper: Paper) -> list[ClaimProposal]:
        return list(self._proposals)


# ---------------------------------------------------------------------------
# Provider seam: propose -> deterministic span resolution -> verbatim gate
# ---------------------------------------------------------------------------


def test_fixture_extractor_produces_gate_verified_claim() -> None:
    paper = _paper()
    extractor = FixtureClaimExtractor({paper.paper_id: [_proposal()]})

    outcome = extract_claims(paper, extractor=extractor)

    assert outcome.rejections == ()
    assert outcome.review_items == ()
    assert len(outcome.claims) == 1
    claim = outcome.claims[0]
    assert claim.evidence_span.verbatim_text == _SENTENCE
    span_slice = paper.full_text[
        claim.evidence_span.start_char : claim.evidence_span.end_char
    ]
    assert span_slice == _SENTENCE

    report = verify_paper_claims(
        paper,
        outcome.claims,
        additional_results=outcome.rejections,
        review_items=outcome.review_items,
    )
    assert report.admitted
    assert len(report.verified_claims) == 1
    assert report.rejected_claim_ids == ()


def test_claim_ids_are_content_hash_stable_across_runs() -> None:
    paper = _paper()
    extractor = FixtureClaimExtractor({paper.paper_id: [_proposal()]})
    first = extract_claims(paper, extractor=extractor).claims[0].claim_id
    second = extract_claims(paper, extractor=extractor).claims[0].claim_id
    assert first == second
    assert first.startswith("claim-")


# ---------------------------------------------------------------------------
# Golden fixtures: record a live provider once, replay deterministically
# ---------------------------------------------------------------------------


def test_recording_extractor_captures_proposals_per_paper() -> None:
    paper_a = _paper(paper_id="p-a")
    paper_b = _paper(paper_id="p-b")
    inner = FixtureClaimExtractor(
        {"p-a": [_proposal()], "p-b": [_proposal(), _proposal()]}
    )
    recorder = RecordingClaimExtractor(inner)

    assert recorder.egress_class == "local"
    assert len(recorder.propose(paper_a)) == 1
    assert len(recorder.propose(paper_b)) == 2
    assert len(recorder.propose(_paper(paper_id="p-unseen"))) == 0

    recorded = recorder.recorded
    # Papers with zero proposals are recorded too — the fixture pins
    # "processed, produced nothing" rather than leaving the paper absent.
    assert set(recorded) == {"p-a", "p-b", "p-unseen"}
    assert len(recorded["p-a"]) == 1
    assert len(recorded["p-b"]) == 2
    assert recorded["p-unseen"] == ()
    # Recording is additive: replaying the same paper accumulates.
    recorder.propose(paper_a)
    assert len(recorder.recorded["p-a"]) == 2


def test_fixture_json_round_trip_replays_identically(tmp_path: Path) -> None:
    paper = _paper()
    proposals = [_proposal(), _proposal(verbatim_text="not in the paper")]
    source = FixtureClaimExtractor({paper.paper_id: proposals})
    path = tmp_path / "golden.json"
    source.to_json(path)

    loaded = FixtureClaimExtractor.from_json(path)
    assert set(loaded._proposals) == {paper.paper_id}
    replayed = loaded.propose(paper)
    assert [p.verbatim_text for p in replayed] == [
        p.verbatim_text for p in proposals
    ]
    # Round-tripped proposals still flow through the deterministic gate.
    outcome = extract_claims(paper, extractor=loaded)
    assert len(outcome.claims) == 1
    assert len(outcome.rejections) == 1


def test_fixture_to_json_rejects_unkeyed_default(tmp_path: Path) -> None:
    fixture = FixtureClaimExtractor(default=[_proposal()])
    with pytest.raises(ValueError, match="default"):
        fixture.to_json(tmp_path / "x.json")


def test_recording_to_fixture_feeds_fixture_extractor() -> None:
    paper = _paper()
    recorder = RecordingClaimExtractor(
        FixtureClaimExtractor({paper.paper_id: [_proposal()]})
    )
    recorder.propose(paper)

    fixture = recorder.to_fixture()
    outcome = extract_claims(paper, extractor=fixture)
    assert len(outcome.claims) == 1
    assert outcome.rejections == ()


def test_missing_span_is_rejected_and_staged_not_admitted() -> None:
    paper = _paper()
    proposal = _proposal(verbatim_text="This sentence is not in the paper at all.")
    outcome = extract_claims(
        paper, extractor=FixtureClaimExtractor({paper.paper_id: [proposal]})
    )

    assert outcome.claims == ()
    assert len(outcome.rejections) == 1
    assert outcome.rejections[0].failures == (VerificationFailureReason.SPAN_NOT_FOUND,)
    assert len(outcome.review_items) == 1
    item = outcome.review_items[0]
    assert isinstance(item, ReviewStagingItem)
    assert item.paper_id == paper.paper_id
    assert item.reason == VerificationFailureReason.SPAN_NOT_FOUND

    report = verify_paper_claims(
        paper,
        outcome.claims,
        additional_results=outcome.rejections,
        review_items=outcome.review_items,
    )
    # ``admitted`` is paper-level; the claim-level outcome is what matters.
    assert report.verified_claims == ()
    assert report.rejected_claim_ids == (outcome.rejections[0].claim_id,)
    assert report.review_items == outcome.review_items


def test_ambiguous_span_is_rejected_and_staged() -> None:
    sentence = f"{_SENTENCE} {_SENTENCE}"
    paper = _paper(sentence=sentence)
    outcome = extract_claims(
        paper, extractor=FixtureClaimExtractor({paper.paper_id: [_proposal()]})
    )

    assert outcome.claims == ()
    assert outcome.rejections[0].failures == (VerificationFailureReason.SPAN_AMBIGUOUS,)
    assert outcome.review_items[0].reason == VerificationFailureReason.SPAN_AMBIGUOUS


def test_duplicate_proposals_second_is_rejected_as_ambiguous() -> None:
    paper = _paper()
    outcome = extract_claims(
        paper,
        extractor=FixtureClaimExtractor(
            {paper.paper_id: [_proposal(), _proposal()]}
        ),
    )

    assert len(outcome.claims) == 1
    assert len(outcome.rejections) == 1
    assert outcome.rejections[0].failures == (VerificationFailureReason.SPAN_AMBIGUOUS,)


def test_gate_still_rejects_tuple_fields_absent_from_span() -> None:
    # The LLM may propose a span that resolves uniquely but whose tuple fields
    # are not verbatim inside it — the strengthened gate must still reject.
    bad_span = "Results were statistically significant overall."
    paper = _paper(sentence=f"{bad_span} {_SENTENCE}")
    proposal = _proposal(verbatim_text=bad_span)
    outcome = extract_claims(
        paper, extractor=FixtureClaimExtractor({paper.paper_id: [proposal]})
    )
    assert len(outcome.claims) == 1  # span resolved; the gate decides below
    report = verify_paper_claims(paper, outcome.claims)
    assert report.verified_claims == ()
    assert len(report.rejected_claim_ids) == 1
    reasons = {f.value for r in report.claim_results for f in r.failures}
    assert "intervention_not_verbatim" in reasons
    assert "direction_not_supported" in reasons


@pytest.mark.parametrize(
    ("sentence", "direction"),
    [
        (
            "Under hypoxia, DrugX boosted BiomarkerY versus placebo "
            "(n = 120, p < 0.01).",
            EffectDirection.INCREASES,
        ),
        (
            "DrugX significantly lowered BiomarkerY compared with placebo "
            "under hypoxia (n = 120, p < 0.01).",
            EffectDirection.DECREASES,
        ),
        (
            "DrugX showed no significant difference in BiomarkerY versus "
            "placebo under hypoxia (n = 120, p < 0.01).",
            EffectDirection.NO_EFFECT,
        ),
    ],
)
def test_extended_direction_cues_verify(
    sentence: str, direction: EffectDirection
) -> None:
    # TODO-13 lexicon extension: unambiguous cues outside the original
    # verb set must satisfy the direction gate for provider proposals.
    paper = _paper(sentence=sentence)
    proposal = _proposal(verbatim_text=sentence, direction=direction)
    outcome = extract_claims(
        paper, extractor=FixtureClaimExtractor({paper.paper_id: [proposal]})
    )
    assert outcome.rejections == ()
    report = verify_paper_claims(paper, outcome.claims)
    assert len(report.verified_claims) == 1


def test_ambiguous_direction_phrasing_still_rejected() -> None:
    # "associated with"/"led to" cannot say which way the outcome moved —
    # they must stay outside the lexicon (fail-closed).
    sentence = (
        "DrugX was associated with BiomarkerY under hypoxia versus placebo "
        "(n = 120, p < 0.01)."
    )
    paper = _paper(sentence=sentence)
    proposal = _proposal(verbatim_text=sentence)
    outcome = extract_claims(
        paper, extractor=FixtureClaimExtractor({paper.paper_id: [proposal]})
    )
    report = verify_paper_claims(paper, outcome.claims)
    reasons = {f.value for r in report.claim_results for f in r.failures}
    assert "direction_not_supported" in reasons


# ---------------------------------------------------------------------------
# Budget enforcement
# ---------------------------------------------------------------------------


def test_collect_proposals_enforces_max_claims() -> None:
    paper = _paper()
    extractor = FixtureClaimExtractor(default=[_proposal()] * 3)
    with pytest.raises(ExtractionBudgetError, match="max_claims"):
        collect_proposals(paper, extractor, ExtractionBudget(max_claims=2))


def test_collect_proposals_enforces_timeout() -> None:
    class _SlowExtractor:
        egress_class: EgressClass = "local"

        def propose(self, paper: Paper) -> list[ClaimProposal]:
            time.sleep(0.05)
            return []

    with pytest.raises(ProviderTimeoutError, match="timeout_seconds"):
        collect_proposals(
            _paper(), _SlowExtractor(), ExtractionBudget(timeout_seconds=0.001)
        )


def test_collect_proposals_within_budget_returns_proposals() -> None:
    paper = _paper()
    proposals = collect_proposals(
        paper, FixtureClaimExtractor({paper.paper_id: [_proposal()]})
    )
    assert len(proposals) == 1


# ---------------------------------------------------------------------------
# JsonChatExtractor: prompt ownership, JSON parsing, repair-retry
# ---------------------------------------------------------------------------


class _ScriptedChat(JsonChatExtractor):
    egress_class = "local"

    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)
        self.prompts: list[str] = []

    def _complete(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return self._responses.pop(0)


def _proposal_payload() -> str:
    return json.dumps(
        {
            "claims": [
                {
                    "claim_tuple": {
                        "intervention": "DrugX",
                        "condition": "hypoxia",
                        "outcome": "BiomarkerY",
                        "direction": "increases",
                        "comparator": "placebo",
                    },
                    "statistics": {
                        "p_operator": "<",
                        "p_value": 0.01,
                        "p_value_raw": "p < 0.01",
                        "sample_size": 120,
                        "sample_size_raw": "n = 120",
                    },
                    "verbatim_text": _SENTENCE,
                }
            ]
        }
    )


def test_json_chat_parses_valid_payload() -> None:
    chat = _ScriptedChat([_proposal_payload()])
    proposals = chat.propose(_paper())
    assert len(proposals) == 1
    assert proposals[0].claim_tuple.intervention == "DrugX"
    assert len(chat.prompts) == 1


def test_json_chat_repair_retry_on_malformed_output() -> None:
    chat = _ScriptedChat(["this is not json", _proposal_payload()])
    proposals = chat.propose(_paper())
    assert len(proposals) == 1
    assert len(chat.prompts) == 2
    # Repair prompt embeds the failed output and the parse error.
    assert "not json" in chat.prompts[1]
    assert "Error:" in chat.prompts[1]


def test_json_chat_raises_after_failed_repair() -> None:
    chat = _ScriptedChat(["still bad", "also bad"])
    with pytest.raises(ProviderResponseError):
        chat.propose(_paper())
    assert len(chat.prompts) == 2


def test_parse_proposals_payload_rejects_non_claims_list() -> None:
    with pytest.raises(ProviderResponseError, match="claims"):
        _parse_proposals_payload(json.dumps({"results": []}), "p1")
    with pytest.raises(ProviderResponseError, match="valid JSON"):
        _parse_proposals_payload("not json at all", "p1")
    with pytest.raises(ProviderResponseError, match="validation"):
        _parse_proposals_payload(
            json.dumps({"claims": [{"bogus": True}]}), "p1"
        )


def test_parse_proposals_payload_accepts_flat_claim_shape() -> None:
    # Weaker local models (and the pre-fix prompt) emit tuple/statistics
    # fields flat; the parser nests them deterministically.
    flat = {
        "claims": [
            {
                "intervention": "DrugX",
                "condition": "hypoxia",
                "outcome": "BiomarkerY",
                "direction": "increases",
                "comparator": "placebo",
                "p_operator": "<",
                "p_value": 0.01,
                "p_value_raw": "p < 0.01",
                "sample_size": 120,
                "sample_size_raw": "n = 120",
                "verbatim_text": _SENTENCE,
            }
        ]
    }
    proposals = _parse_proposals_payload(json.dumps(flat), "p1")
    assert len(proposals) == 1
    assert proposals[0].claim_tuple.intervention == "DrugX"
    assert proposals[0].statistics.p_value == 0.01


def test_parse_proposals_payload_hoists_keys_nested_in_claim_tuple() -> None:
    # Weak models sometimes emit {"claim_tuple": {..., "statistics": ...,
    # "verbatim_text": ...}} — the stray keys are hoisted to top level.
    payload = {
        "claims": [
            {
                "claim_tuple": {
                    "intervention": "DrugX",
                    "condition": "hypoxia",
                    "outcome": "BiomarkerY",
                    "direction": "increases",
                    "comparator": "placebo",
                    "statistics": {
                        "p_operator": "<",
                        "p_value": 0.01,
                        "p_value_raw": "p < 0.01",
                        "sample_size": 120,
                        "sample_size_raw": "n = 120",
                    },
                    "verbatim_text": _SENTENCE,
                }
            }
        ]
    }
    proposals = _parse_proposals_payload(json.dumps(payload), "p1")
    assert len(proposals) == 1
    assert proposals[0].statistics.p_value == 0.01
    assert proposals[0].verbatim_text == _SENTENCE


def test_parse_proposals_payload_salvages_valid_claims() -> None:
    # Weak local models emit a few malformed claims inside an otherwise
    # usable payload; valid proposals must not be lost to one bad entry.
    payload = {
        "claims": [
            {"bogus": True},
            {
                "claim_tuple": {
                    "intervention": "DrugX",
                    "condition": "hypoxia",
                    "outcome": "BiomarkerY",
                    "direction": "increases",
                    "comparator": "placebo",
                },
                "statistics": {
                    "p_operator": "<",
                    "p_value": 0.01,
                    "p_value_raw": "p < 0.01",
                    "sample_size": 120,
                    "sample_size_raw": "n = 120",
                },
                "verbatim_text": _SENTENCE,
            },
        ]
    }
    proposals = _parse_proposals_payload(json.dumps(payload), "p1")
    assert len(proposals) == 1
    assert proposals[0].claim_tuple.intervention == "DrugX"


def test_parse_proposals_payload_reconciles_stats_with_raw_tokens() -> None:
    # Providers emit the right raw token with a wrong parsed field; the
    # parser derives operator/value/sample_size from the raw text using the
    # verifier's own token patterns.
    payload = {
        "claims": [
            {
                "claim_tuple": {
                    "intervention": "DrugX",
                    "condition": "hypoxia",
                    "outcome": "BiomarkerY",
                    "direction": "decreases",
                    "comparator": "placebo",
                },
                "statistics": {
                    "p_operator": "<",
                    "p_value": 0.02,
                    "p_value_raw": "p = 0.002",
                    "sample_size": 119,
                    "sample_size_raw": "n = 120",
                },
                "verbatim_text": _SENTENCE,
            }
        ]
    }
    proposals = _parse_proposals_payload(json.dumps(payload), "p1")
    stats = proposals[0].statistics
    assert stats.p_operator.value == "="
    assert stats.p_value == 0.002
    assert stats.sample_size == 120


# ---------------------------------------------------------------------------
# Optional-dependency seam (D10) and endpoint egress classification (D12)
# ---------------------------------------------------------------------------


def test_require_llm_sdk_names_llm_extra_when_absent() -> None:
    if importlib.util.find_spec("openai") is not None:
        pytest.skip("openai SDK installed; ImportError path not exercised")
    with pytest.raises(LlmExtraMissingError, match=r"scigraph\[llm\]"):
        require_llm_sdk()


def test_openai_compat_egress_classification() -> None:
    # No SDK needed: classification happens in __init__ before any client.
    external = OpenAICompatExtractor(api_key="k", model="m")
    assert external.egress_class == "external"

    local = OpenAICompatExtractor(
        api_key="k", model="m", base_url="http://localhost:11434/v1"
    )
    assert local.egress_class == "local"

    public = OpenAICompatExtractor(
        api_key="k", model="m", base_url="https://api.openai.com/v1"
    )
    assert public.egress_class == "external"

    # Private/LAN endpoints still count as egress (opt-in required).
    lan = OpenAICompatExtractor(
        api_key="k", model="m", base_url="https://10.0.0.5:8443/v1"
    )
    assert lan.egress_class == "external"

    with pytest.raises(ValueError):
        OpenAICompatExtractor(
            api_key="k", model="m", base_url="http://example.com/v1"
        )


# ---------------------------------------------------------------------------
# Workspace: D12 fail-closed opt-in, needs_review.jsonl staging, telemetry
# ---------------------------------------------------------------------------


def _init_workspace(manager: WorkspaceManager) -> None:
    manager.init_workspace("org-exp-a", "ws-exp-a", "EXP-A Workspace")


def test_external_provider_fails_closed_without_opt_in(tmp_path: Path) -> None:
    manager = WorkspaceManager(tmp_path)
    _init_workspace(manager)
    paper = _paper()

    with pytest.raises(PermissionError, match="opted in"):
        manager.ingest_papers(
            "org-exp-a",
            "ws-exp-a",
            [paper],
            claim_extractor=_ExternalExtractor([_proposal()]),
        )
    assert not manager.llm_egress_opted_in("org-exp-a", "ws-exp-a")


def test_external_provider_ingests_after_opt_in_and_audits(tmp_path: Path) -> None:
    manager = WorkspaceManager(tmp_path)
    _init_workspace(manager)
    paper = _paper()

    manager.set_llm_egress_opt_in(
        "org-exp-a", "ws-exp-a", enabled=True, actor="test-operator"
    )
    assert manager.llm_egress_opted_in("org-exp-a", "ws-exp-a")

    summary = manager.ingest_papers(
        "org-exp-a",
        "ws-exp-a",
        [paper],
        claim_extractor=_ExternalExtractor([_proposal()]),
    )
    assert summary.verified_claim_count == 1

    opt_in_events = manager.read_audit_log("org-exp-a", "ws-exp-a", action="egress_opt_in")
    assert len(opt_in_events) == 1
    assert "enabled" in opt_in_events[0].detail

    # Revocation is immediate: the next ingest fails closed again.
    manager.set_llm_egress_opt_in(
        "org-exp-a", "ws-exp-a", enabled=False, actor="test-operator"
    )
    assert not manager.llm_egress_opted_in("org-exp-a", "ws-exp-a")
    with pytest.raises(PermissionError):
        manager.ingest_papers(
            "org-exp-a",
            "ws-exp-a",
            [_paper(paper_id="p-exp-a-2", doi="10.5555/exp-a.002")],
            claim_extractor=_ExternalExtractor([_proposal()]),
        )


def test_corrupt_egress_state_fails_closed(tmp_path: Path) -> None:
    manager = WorkspaceManager(tmp_path)
    _init_workspace(manager)
    ws_dir = tmp_path / "org-exp-a" / "ws-exp-a"
    (ws_dir / "egress.json").write_text("{not json", encoding="utf-8")
    assert not manager.llm_egress_opted_in("org-exp-a", "ws-exp-a")


def test_local_provider_stages_needs_review_and_records_telemetry(
    tmp_path: Path,
) -> None:
    manager = WorkspaceManager(tmp_path)
    _init_workspace(manager)
    paper = _paper()
    good = _proposal()
    missing = _proposal(verbatim_text="verbatim text absent from the paper")

    summary = manager.ingest_papers(
        "org-exp-a",
        "ws-exp-a",
        [paper],
        claim_extractor=_LocalExtractor([good, missing]),
    )

    assert summary.verified_claim_count == 1
    assert summary.rejected_claim_count == 1
    assert summary.reject_reason_histogram.get("span_not_found") == 1

    review_path = tmp_path / "org-exp-a" / "ws-exp-a" / "needs_review.jsonl"
    lines = [
        json.loads(line)
        for line in review_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(lines) == 1
    assert lines[0]["reason"] == "span_not_found"
    assert lines[0]["paper_id"] == paper.paper_id
    assert lines[0]["verbatim_text"] == missing.verbatim_text

    review_events = manager.read_audit_log("org-exp-a", "ws-exp-a", action="needs_review")
    assert len(review_events) == 1
    assert "span_not_found=1" in review_events[0].detail

    ingest_events = manager.read_audit_log("org-exp-a", "ws-exp-a", action="ingest")
    assert any("span_not_found=1" in e.detail for e in ingest_events)


# ---------------------------------------------------------------------------
# Pipeline: external refusal + local provider path + reject histogram
# ---------------------------------------------------------------------------


def _write_corpus(tmp_path: Path) -> Path:
    corpus = {
        "papers": [
            {
                "paper_id": "p-exp-a",
                "doi": "10.5555/exp-a.001",
                "title": "EXP-A fixture paper",
                "authors": ["Ada Lovelace"],
                "publication_year": 2025,
                "venue": "Journal of Deterministic Tests",
                "full_text": f"DOI: 10.5555/exp-a.001\nResults: {_SENTENCE}",
                "sections": [],
            }
        ]
    }
    path = tmp_path / "corpus.json"
    path.write_text(json.dumps(corpus), encoding="utf-8")
    return path


def _pipeline_config(tmp_path: Path) -> PipelineConfig:
    return PipelineConfig(
        input_path=str(_write_corpus(tmp_path)),
        store_path=str(tmp_path / "store" / "graph.db"),
        report_dir=str(tmp_path / "reports"),
        formats=("json",),
        min_verified_papers=1,
    )


def test_pipeline_refuses_external_provider(tmp_path: Path) -> None:
    config = _pipeline_config(tmp_path)
    with pytest.raises(PermissionError, match="egress opt-in"):
        run_pipeline(config, claim_extractor=_ExternalExtractor([]))


def test_pipeline_local_provider_records_reject_histogram(tmp_path: Path) -> None:
    config = _pipeline_config(tmp_path)
    extractor = FixtureClaimExtractor(
        {"p-exp-a": [_proposal(), _proposal(verbatim_text="absent span text")]}
    )
    summary = run_pipeline(config, claim_extractor=extractor)
    # Existing pipeline semantics: any gate-rejected claim fails the batch;
    # the histogram still records the reject reason for telemetry (S8).
    assert not summary.passed
    assert summary.claims_verified == 1
    assert summary.reject_reason_histogram.get("span_not_found") == 1


# ---------------------------------------------------------------------------
# OpenAICompatExtractor transport seam (TODO-13 residual)
#
# The openai SDK is an optional extra and is NOT installed in CI, so these
# tests inject a stub ``_client`` — ``_ensure_client`` only builds a real
# ``sdk.OpenAI`` when ``_client`` is None. No network is touched.
# ---------------------------------------------------------------------------


class _StubCompletions:
    """Records create() calls; returns scripted contents or raises."""

    def __init__(self, contents: list[str] | None = None, error: Exception | None = None) -> None:
        self._contents = list(contents or [])
        self._error = error
        self.calls: list[dict[str, object]] = []

    def create(self, **kwargs: object) -> SimpleNamespace:
        self.calls.append(kwargs)
        if self._error is not None:
            raise self._error
        content = self._contents.pop(0)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))]
        )


def _stubbed_openai_compat(
    completions: _StubCompletions,
) -> OpenAICompatExtractor:
    extractor = OpenAICompatExtractor(
        api_key="test-key",
        model="test-model",
        base_url="http://localhost:11434/v1",
    )
    extractor._client = SimpleNamespace(
        chat=SimpleNamespace(completions=completions)
    )
    return extractor


def test_openai_compat_complete_returns_message_content() -> None:
    completions = _StubCompletions(contents=[_proposal_payload()])
    extractor = _stubbed_openai_compat(completions)

    proposals = extractor.propose(_paper())

    assert len(proposals) == 1
    assert proposals[0].claim_tuple.intervention == "DrugX"
    assert len(completions.calls) == 1
    call = completions.calls[0]
    assert call["model"] == "test-model"
    assert call["temperature"] == 0
    assert call["response_format"] == {"type": "json_object"}
    messages = call["messages"]
    assert isinstance(messages, list) and messages[0]["role"] == "user"


def test_openai_compat_transport_error_is_not_a_response_error() -> None:
    completions = _StubCompletions(error=RuntimeError("connection refused"))
    extractor = _stubbed_openai_compat(completions)

    with pytest.raises(ProviderTransportError, match="connection refused"):
        extractor.propose(_paper())

    # A transport failure must NOT burn the JSON repair-retry: exactly one
    # create() call, and the error is not a ProviderResponseError.
    assert len(completions.calls) == 1
    assert not issubclass(ProviderTransportError, ProviderResponseError)


def test_openai_compat_malformed_json_retries_repair_prompt() -> None:
    completions = _StubCompletions(contents=["not json at all", _proposal_payload()])
    extractor = _stubbed_openai_compat(completions)

    proposals = extractor.propose(_paper())

    assert len(proposals) == 1
    # Parse failure -> ProviderResponseError -> repair prompt -> second call.
    assert len(completions.calls) == 2
    repair_messages = completions.calls[1]["messages"]
    assert isinstance(repair_messages, list)
    assert "Previous response" in str(repair_messages[0]["content"])


def test_openai_compat_empty_completion_is_response_error_no_retry() -> None:
    completions = _StubCompletions(contents=["   "])
    extractor = _stubbed_openai_compat(completions)

    with pytest.raises(ProviderResponseError, match="empty completion"):
        extractor.propose(_paper())
    # _complete-level response errors surface immediately; the repair-retry
    # only covers payloads that were returned but failed to parse.
    assert len(completions.calls) == 1


# ---------------------------------------------------------------------------
# EXP-E: provider-emitted study-quality signals (attestation + consensus)
# ---------------------------------------------------------------------------

_METHODS = (
    "Methods: This randomized controlled trial enrolled 120 adults. "
    "Overall risk of bias was assessed as low."
)


def _quality_paper() -> Paper:
    return Paper(
        paper_id="p-quality",
        doi="10.5555/quality.001",
        title="Quality signals fixture",
        authors=("Ada Lovelace",),
        publication_year=2025,
        venue="Journal of Deterministic Tests",
        full_text=f"{_METHODS}\nResults: {_SENTENCE}",
        sections=(),
    )


def _quality(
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


def _proposal_with_quality(quality: StudyQualitySignals) -> ClaimProposal:
    return ClaimProposal(
        claim_tuple=ClaimTuple(
            intervention="DrugX",
            condition="hypoxia",
            outcome="BiomarkerY",
            direction=EffectDirection.INCREASES,
            comparator="placebo",
        ),
        statistics=StatisticalEvidence(
            p_operator=ComparisonOperator.LT,
            p_value=0.01,
            p_value_raw="p < 0.01",
            sample_size=120,
            sample_size_raw="n = 120",
        ),
        verbatim_text=_SENTENCE,
        quality=quality,
    )


def test_proposal_quality_aggregates_when_evidence_attests() -> None:
    paper = _quality_paper()
    quality = _quality(
        design=StudyDesign.RANDOMIZED_CONTROLLED_TRIAL,
        design_evidence="randomized controlled trial",
        rob=RiskOfBias.LOW,
        rob_evidence="risk of bias was assessed as low",
    )
    outcome = extract_claims(
        paper,
        extractor=FixtureClaimExtractor(
            {paper.paper_id: [_proposal_with_quality(quality)]}
        ),
    )
    signals = outcome.quality_signals
    assert signals is not None
    assert signals.study_design == StudyDesign.RANDOMIZED_CONTROLLED_TRIAL
    assert signals.study_design_evidence == "randomized controlled trial"
    assert signals.risk_of_bias == RiskOfBias.LOW


def test_proposal_quality_dropped_when_evidence_not_verbatim() -> None:
    paper = _quality_paper()
    quality = _quality(
        design=StudyDesign.RANDOMIZED_CONTROLLED_TRIAL,
        design_evidence="a phrase that is not in the paper",
    )
    outcome = extract_claims(
        paper,
        extractor=FixtureClaimExtractor(
            {paper.paper_id: [_proposal_with_quality(quality)]}
        ),
    )
    assert outcome.quality_signals is None


def test_proposal_quality_conflict_across_claims_drops_field() -> None:
    paper = _quality_paper()
    cohort = _quality(
        design=StudyDesign.COHORT,
        design_evidence="randomized controlled trial",
        rob=RiskOfBias.LOW,
        rob_evidence="risk of bias was assessed as low",
    )
    rct = _quality(
        design=StudyDesign.RANDOMIZED_CONTROLLED_TRIAL,
        design_evidence="randomized controlled trial",
        rob=RiskOfBias.LOW,
        rob_evidence="risk of bias was assessed as low",
    )
    outcome = extract_claims(
        paper,
        extractor=FixtureClaimExtractor(
            {paper.paper_id: [_proposal_with_quality(cohort), _proposal_with_quality(rct)]}
        ),
    )
    signals = outcome.quality_signals
    assert signals is not None
    # Conflicting design votes resolve to absent; agreeing RoB survives.
    assert signals.study_design is None
    assert signals.risk_of_bias == RiskOfBias.LOW


def test_proposal_without_quality_yields_no_signals() -> None:
    paper = _quality_paper()
    outcome = extract_claims(
        paper,
        extractor=FixtureClaimExtractor({paper.paper_id: [_proposal()]}),
    )
    assert outcome.quality_signals is None
