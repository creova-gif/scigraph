"""Golden provider fixtures (TODO-13): recorded real-model outputs replayed
deterministically through the span-resolution + verbatim gate.

``tests/fixtures/providers/*.json`` are captured ``ClaimProposal`` sets from
live provider runs (``scripts/record_provider_fixtures.py``). Replaying them
pins the *provider output* so evals never depend on a live model — while the
deterministic gate still runs on every replay, so gate regressions and model
drift both stay visible. The snapshot numbers below are the pinned baseline;
update them only via a deliberate re-record, never to silence a failure.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from ingest.connectors import parse_arxiv_atom_xml, parse_europepmc_json
from ingest.providers import FixtureClaimExtractor, extract_claims
from ingest.verifier import verify_paper_claims
from scigraph.demo import demo_papers
from scigraph.models import Paper

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "providers"
SPIKE_DIR = Path(__file__).parent / "fixtures" / "spike"


def _load_spike_papers() -> list[Paper]:
    papers: list[Paper] = []
    for path in sorted(SPIKE_DIR.iterdir()):
        if path.suffix == ".xml":
            papers.extend(parse_arxiv_atom_xml(path.read_bytes()))
        elif path.suffix == ".json":
            papers.extend(parse_europepmc_json(path.read_bytes()))
    return papers


def _replay(papers: list[Paper], fixture_path: Path) -> tuple[int, int, Counter[str]]:
    extractor = FixtureClaimExtractor.from_json(fixture_path)
    claims_total = 0
    verified_total = 0
    histogram: Counter[str] = Counter()
    for paper in papers:
        outcome = extract_claims(paper, extractor=extractor)
        report = verify_paper_claims(
            paper,
            outcome.claims,
            additional_results=outcome.rejections,
            review_items=outcome.review_items,
        )
        claims_total += len(outcome.claims)
        verified_total += len(report.verified_claims)
        for result in report.claim_results:
            if not result.verified:
                for failure in result.failures:
                    histogram[failure.value] += 1
    return claims_total, verified_total, histogram


def test_medgemma_demo_fixture_replays_pinned_baseline() -> None:
    """Ollama medgemma:4b over the demo corpus (2026-12-28 recording).

    8 proposals across 4 papers -> 5 gate-verified claims; 2 papers failed
    at the provider (timeout / schema) and replay as zero proposals. The
    reject histogram is the moat working: tuple fields that do not appear
    verbatim inside the evidence span are refused.
    """
    claims, verified, histogram = _replay(
        list(demo_papers()), FIXTURE_DIR / "ollama-medgemma-4b-demo.json"
    )
    assert claims == 8
    assert verified == 5
    assert dict(histogram) == {
        "condition_not_verbatim": 3,
        "intervention_not_verbatim": 2,
    }


def test_medgemma_spike_fixture_replays_zero_yield() -> None:
    """Same model over the spike corpus (abstracts only): zero proposals.

    Spike papers carry abstracts without co-located p-value + sample-size
    statistics, so a well-behaved provider abstains entirely — the pinned
    baseline documents that abstention rather than a silent empty fixture.
    """
    extractor = FixtureClaimExtractor.from_json(
        FIXTURE_DIR / "ollama-medgemma-4b-spike.json"
    )
    assert extractor is not None
    papers = _load_spike_papers()
    assert papers  # corpus is committed; guard against an empty replay
    for paper in papers:
        assert extractor.propose(paper) == ()
