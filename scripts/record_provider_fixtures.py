"""Record golden ``ClaimProposal`` fixtures from a live provider (TODO-13).

Runs the provider configured in ``scigraph.toml`` (``llm_model`` /
``llm_base_url`` / ``llm_api_key_env`` / ``llm_timeout_seconds`` — see
``scigraph.llm_config.build_claim_extractor``) over the pinned spike corpus
(``tests/fixtures/spike/``, the same payloads ``admit_rate_spike.py``
replays) and writes the captured proposals as a
:class:`ingest.providers.FixtureClaimExtractor`-compatible JSON file.

Replay the capture offline forever after:

    extractor = FixtureClaimExtractor.from_json("tests/fixtures/providers/<name>.json")

The fixture pins *provider output*, not admission — the deterministic
span-resolution + verbatim gate still runs on every replay, so gate
regressions stay visible.

Usage:

    PYTHONPATH=src python scripts/record_provider_fixtures.py \
        --config /path/to/scigraph.toml \
        --out tests/fixtures/providers/<name>.json \
        [--max-papers N] [--stat-sentences-only]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

from ingest.connectors import parse_arxiv_atom_xml, parse_europepmc_json
from ingest.providers import (
    ExtractionBudget,
    ExtractionBudgetError,
    ProviderResponseError,
    ProviderTimeoutError,
    ProviderTransportError,
    RecordingClaimExtractor,
    claims_from_proposals,
    collect_proposals,
)
from ingest.verifier import verify_paper_claims
from scigraph.config import load_scigraph_config
from scigraph.demo import demo_papers
from scigraph.llm_config import build_claim_extractor
from scigraph.models import Paper

FIXTURE_DIR = Path("tests/fixtures/spike")


def _load_corpus_papers(corpus: str) -> list[Paper]:
    if corpus == "demo":
        return list(demo_papers())
    papers: list[Paper] = []
    for path in sorted(FIXTURE_DIR.iterdir()):
        if path.suffix == ".xml":
            papers.extend(parse_arxiv_atom_xml(path.read_bytes()))
        elif path.suffix == ".json":
            papers.extend(parse_europepmc_json(path.read_bytes()))
    return papers

# Same co-located-statistics heuristic as admit_rate_spike.py: papers whose
# text reports p-values and sample sizes are where claims are representable.
_P_VALUE_RE = re.compile(r"\bp\s*[<≤≥=~≈]\s*0?\.\d+|\bp\s*=\s*\d", re.IGNORECASE)
_SAMPLE_SIZE_RE = re.compile(r"\bn\s*=\s*\d+", re.IGNORECASE)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


def _has_stat_sentence(full_text: str) -> bool:
    return any(
        _P_VALUE_RE.search(sentence) and _SAMPLE_SIZE_RE.search(sentence)
        for sentence in _SENTENCE_SPLIT_RE.split(full_text)
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("scigraph.toml"),
        help="scigraph.toml holding the llm_* provider settings.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        required=True,
        help="Destination golden-fixture JSON path.",
    )
    parser.add_argument(
        "--corpus",
        choices=("spike", "demo"),
        default="spike",
        help="'spike' replays tests/fixtures/spike connector payloads "
        "(abstracts); 'demo' uses the bundled showcase corpus whose papers "
        "carry full statistical prose.",
    )
    parser.add_argument(
        "--max-papers",
        type=int,
        default=None,
        help="Cap the number of papers sent to the provider (cost control).",
    )
    parser.add_argument(
        "--stat-sentences-only",
        action="store_true",
        help="Only send papers containing co-located p-value + sample-size "
        "sentences (the claims the schema can represent).",
    )
    args = parser.parse_args()

    papers = _load_corpus_papers(args.corpus)
    if not papers:
        print(f"no fixture papers found for corpus '{args.corpus}'", file=sys.stderr)
        return 2
    if args.stat_sentences_only:
        papers = [p for p in papers if _has_stat_sentence(p.full_text)]
    if args.max_papers is not None:
        papers = papers[: args.max_papers]
    print(f"recording over {len(papers)} spike papers", file=sys.stderr)

    config = load_scigraph_config(args.config)
    extractor = build_claim_extractor(config)
    if extractor is None:
        print(
            "no llm_model configured — set llm_model/llm_base_url in "
            f"{args.config} first",
            file=sys.stderr,
        )
        return 2

    recorder = RecordingClaimExtractor(extractor)
    budget = ExtractionBudget(timeout_seconds=config.llm_timeout_seconds)

    proposals_total = 0
    verified_total = 0
    reject_hist: Counter[str] = Counter()
    for idx, paper in enumerate(papers, start=1):
        try:
            proposals = collect_proposals(paper, recorder, budget)
        except (
            ProviderTimeoutError,
            ExtractionBudgetError,
            ProviderTransportError,
            ProviderResponseError,
        ) as exc:  # per-paper isolation, same as ingest_papers
            print(
                f"  [{idx}/{len(papers)}] {paper.paper_id}: provider failure: {exc}",
                file=sys.stderr,
            )
            continue
        outcome = claims_from_proposals(paper, proposals)
        report = verify_paper_claims(
            paper,
            outcome.claims,
            additional_results=outcome.rejections,
            review_items=outcome.review_items,
        )
        proposals_total += len(proposals)
        verified_total += len(report.verified_claims)
        for result in report.claim_results:
            if not result.verified:
                for failure in result.failures:
                    reject_hist[failure.value] += 1
        print(
            f"  [{idx}/{len(papers)}] {paper.paper_id}: "
            f"{len(proposals)} proposals, {len(report.verified_claims)} verified",
            file=sys.stderr,
        )

    fixture = recorder.to_fixture()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    fixture.to_json(args.out)

    summary = {
        "papers": len(papers),
        "fixture_papers": len(recorder.recorded),
        "proposals": proposals_total,
        "verified_claims": verified_total,
        "reject_reason_histogram": dict(reject_hist.most_common()),
        "out": str(args.out),
    }
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
