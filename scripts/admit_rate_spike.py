"""Admit-rate spike (plan task T0): measure the current regex extractor +
verbatim gate against real-world abstracts.

Two tiers:

- Fetch mode (--fetch): pulls abstracts via the connectors with a recording
  fetcher, dumping raw API payloads under tests/fixtures/spike/ so the spike
  is replayable offline. Politeness sleep between requests.
- Replay mode (default): parses the recorded fixtures and runs
  extract_claims_from_paper + verify_paper_claims on every paper, emitting an
  admit-rate number plus a reject-reason histogram to stdout and a JSON
  artifact alongside the markdown report.

The spike answers: on prose the pipeline did not shape, how much gets in?
The "stat-sentence" sub-measure isolates schema vs. template rigidity: papers
whose text contains co-located p/n statistical evidence are the ones an LLM
proposer could plausibly turn into StatisticalEvidence claims — if the current
pipeline admits ~0% even there, the bottleneck is upstream of the gate.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path

from ingest.connectors import Fetcher, parse_arxiv_atom_xml, parse_europepmc_json
from ingest.extractor import extract_claims_from_paper
from ingest.verifier import verify_paper_claims
from scigraph.models import Paper

FIXTURE_DIR = Path("tests/fixtures/spike")
REPORT_JSON = Path("docs/spikes/2026-11-28-admit-rate-spike.json")
POLITENESS_SECONDS = 0.34

_QUERIES: list[tuple[str, str]] = [
    ("europepmc", "metformin"),
    ("europepmc", "statin therapy"),
    ("europepmc", "sleep deprivation cognition"),
    ("europepmc", "omega-3 fatty acids"),
    ("europepmc", "vitamin D supplementation"),
    ("europepmc", "exercise blood pressure"),
    ("europepmc", "semaglutide"),
    ("europepmc", "probiotic gut microbiome"),
    ("europepmc", "caffeine cognitive performance"),
    ("europepmc", "antidepressant efficacy"),
    ("arxiv", "metformin"),
    ("arxiv", "gene expression"),
    ("arxiv", "protein folding"),
    ("arxiv", "single cell RNA"),
    ("arxiv", "drug discovery"),
]
_RESULTS_PER_QUERY = 5

# Co-located statistical evidence heuristic: sentence contains a p-value
# expression and a sample-size expression — the material a proposer could
# turn into StatisticalEvidence claims.
_P_VALUE_RE = re.compile(r"\bp\s*[<≤≥=~≈]\s*0?\.\d+|\bp\s*=\s*\d", re.IGNORECASE)
_SAMPLE_SIZE_RE = re.compile(r"\bn\s*=\s*\d+", re.IGNORECASE)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


def _recording_fetcher(path: Path, politeness: float) -> Fetcher:
    def fetch(url: str) -> bytes:
        import urllib.request

        time.sleep(politeness)
        with urllib.request.urlopen(url, timeout=20.0) as response:
            payload = response.read()
        path.write_bytes(payload)
        return payload

    return fetch


def _fetch_fixtures() -> None:
    from ingest.connectors import fetch_arxiv_papers, fetch_europepmc_papers

    FIXTURE_DIR.mkdir(parents=True, exist_ok=True)
    for idx, (source, query) in enumerate(_QUERIES):
        path = FIXTURE_DIR / f"{source}-{idx:02d}.{'xml' if source == 'arxiv' else 'json'}"
        if path.exists():
            print(f"  skip existing {path}", file=sys.stderr)
            continue
        if source == "arxiv":
            url = (
                "https://export.arxiv.org/api/query"
                f"?search_query=all:{query.replace(' ', '+')}&start=0"
                f"&max_results={_RESULTS_PER_QUERY}"
            )
            fetch = fetch_arxiv_papers
        else:
            url = (
                "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
                f"?query={query.replace(' ', '+')}&resultType=core&format=json"
                f"&pageSize={_RESULTS_PER_QUERY}"
            )
            fetch = fetch_europepmc_papers
        fetch(query, max_results=_RESULTS_PER_QUERY, fetcher=_recording_fetcher(path, POLITENESS_SECONDS))
        print(f"  recorded {path} ({url})", file=sys.stderr)


def _load_fixture_papers() -> list[Paper]:
    papers: list[Paper] = []
    for path in sorted(FIXTURE_DIR.iterdir()):
        if path.suffix == ".xml":
            papers.extend(parse_arxiv_atom_xml(path.read_bytes()))
        elif path.suffix == ".json":
            papers.extend(parse_europepmc_json(path.read_bytes()))
    return papers


def _stat_sentence_count(full_text: str) -> int:
    return sum(
        1
        for sentence in _SENTENCE_SPLIT_RE.split(full_text)
        if _P_VALUE_RE.search(sentence) and _SAMPLE_SIZE_RE.search(sentence)
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fetch",
        action="store_true",
        help="Fetch and record fixtures before measuring (requires network).",
    )
    args = parser.parse_args()

    if args.fetch:
        print("fetching fixtures...", file=sys.stderr)
        _fetch_fixtures()

    papers = _load_fixture_papers()
    if not papers:
        print("no fixture papers found — run with --fetch", file=sys.stderr)
        return 2

    total_extracted = 0
    total_verified = 0
    reason_histogram: Counter[str] = Counter()
    papers_with_claims = 0
    papers_with_admitted = 0
    stat_sentence_total = 0
    papers_with_stat_sentences = 0
    stat_papers_with_admitted = 0
    papers_with_p = 0
    papers_with_n = 0
    papers_with_p_and_n = 0

    for paper in papers:
        claims = extract_claims_from_paper(paper)
        report = verify_paper_claims(paper, claims)
        total_extracted += len(claims)
        total_verified += len(report.verified_claims)
        if claims:
            papers_with_claims += 1
        if report.verified_claims:
            papers_with_admitted += 1
        for result in report.claim_results:
            if not result.verified:
                for failure in result.failures:
                    reason_histogram[failure.value] += 1
        stat_count = _stat_sentence_count(paper.full_text)
        stat_sentence_total += stat_count
        if stat_count:
            papers_with_stat_sentences += 1
            if report.verified_claims:
                stat_papers_with_admitted += 1
        has_p = bool(_P_VALUE_RE.search(paper.full_text))
        has_n = bool(_SAMPLE_SIZE_RE.search(paper.full_text))
        papers_with_p += has_p
        papers_with_n += has_n
        papers_with_p_and_n += has_p and has_n

    total = len(papers)
    admit_rate = (total_verified / total_extracted) if total_extracted else 0.0
    stat_admit = (
        stat_papers_with_admitted / papers_with_stat_sentences
        if papers_with_stat_sentences
        else None
    )

    result = {
        "papers": total,
        "claims_extracted": total_extracted,
        "claims_admitted": total_verified,
        "admit_rate": round(admit_rate, 4),
        "papers_with_extracted_claims": papers_with_claims,
        "papers_with_admitted_claims": papers_with_admitted,
        "papers_with_p_values": papers_with_p,
        "papers_with_sample_sizes": papers_with_n,
        "papers_with_p_and_n_anywhere": papers_with_p_and_n,
        "stat_sentences_seen": stat_sentence_total,
        "papers_with_stat_sentences": papers_with_stat_sentences,
        "stat_papers_admitting": stat_papers_with_admitted,
        "stat_paper_admit_rate": None if stat_admit is None else round(stat_admit, 4),
        "reject_reason_histogram": dict(reason_histogram.most_common()),
    }

    REPORT_JSON.parent.mkdir(parents=True, exist_ok=True)
    REPORT_JSON.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2, sort_keys=True))
    print(f"\nartifact: {REPORT_JSON}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
