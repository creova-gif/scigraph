"""Bundled open-access showcase corpus for ``scigraph demo``.

The demo ingests the five open-access two-column PDF layouts from
``ingest.open_access_corpus`` plus one curated "challenge" paper that
contradicts the Metformin/hypoxia/gluconeogenesis claim, so consensus and
contradiction surfaces have something to show on a first run. Everything is
derived from bundled layout blocks — deterministic, stdlib-only, no network.
"""

from ingest.extractor import extract_paper_from_layout
from ingest.open_access_corpus import OPEN_ACCESS_5_PDF_LAYOUTS
from scigraph.models import LayoutBlock, Paper

DEMO_ORG_ID = "demo"
DEMO_WORKSPACE_ID = "showcase"
DEMO_CHALLENGE_PAPER_ID = "demo-metformin-hypoxia-rebound"

# Curated contradiction: same (intervention, condition, outcome) as the
# arxiv-2401.10101 Metformin claim but the opposite direction, producing a
# DIRECT_DIRECTION_CONFLICT on the first demo ingest.
_DEMO_CHALLENGE_BLOCKS: tuple[LayoutBlock, ...] = (
    LayoutBlock(
        page_number=1,
        x0=54.0,
        y0=40.0,
        x1=558.0,
        y1=95.0,
        text=(
            "Title: Metformin Rebound on Hepatic Gluconeogenesis in Hypoxic Hepatocytes\n"
            "DOI: 10.1101/2024.05.17.demo0001\n"
            "Authors: Aiko Tanaka, Rafael Duarte\n"
            "Year: 2024\n"
            "Venue: bioRxiv preprint (scigraph demo)"
        ),
    ),
    LayoutBlock(
        page_number=1,
        x0=54.0,
        y0=105.0,
        x1=558.0,
        y1=170.0,
        text=(
            "Abstract: In a replicate cohort of primary hepatocytes under acute "
            "hepatocellular hypoxia, Treatment with Metformin under acute "
            "hepatocellular hypoxia increased hepatic gluconeogenesis compared "
            "with vehicle control (d = 0.98; n = 58, p = 0.004)."
        ),
    ),
)


def demo_papers() -> tuple[Paper, ...]:
    """Return the deterministic showcase corpus: 5 open-access papers + 1
    curated contradiction-bearing challenge paper."""
    papers = [
        extract_paper_from_layout(paper_id, blocks)
        for paper_id, blocks in OPEN_ACCESS_5_PDF_LAYOUTS.items()
    ]
    papers.append(
        extract_paper_from_layout(DEMO_CHALLENGE_PAPER_ID, _DEMO_CHALLENGE_BLOCKS)
    )
    return tuple(papers)
