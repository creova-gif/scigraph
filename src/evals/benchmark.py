import time
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from graph.claim_graph import ClaimGraph
from ingest.extractor import (
    extract_claims_from_paper,
    extract_paper_from_layout,
    extract_paper_from_pdf_bytes,
    render_blocks_to_pdf_bytes,
)
from ingest.open_access_corpus import OPEN_ACCESS_5_PDF_LAYOUTS
from ingest.verifier import verify_claim_verbatim, verify_paper_claims
from scigraph.models import (
    BenchmarkMetrics,
    ClaimTuple,
    ClaimVerificationResult,
    ComparisonOperator,
    ContradictionPair,
    EffectDirection,
    EvidenceSpan,
    FalsifiableExperiment,
    LayoutBlock,
    Paper,
    PaperVerificationReport,
    ScientificClaim,
    SectionKind,
    StatisticalEvidence,
)
from solver.symbolic import detect_contradictions, propose_falsifiable_experiments

BenchmarkExtractionPath = Literal["pdf_bytes", "layout_blocks"]
"""How the benchmark paper's text was produced: the first five corpus papers
round-trip through a rendered PDF byte stream; the rest ingest layout blocks
directly."""


class BenchmarkPaperOutcome(BaseModel):
    """Per-paper benchmark breakdown row (REST ``/api/v1/benchmark/audit``).

    TP/FP/FN are computed against the spec's ``gold_tuples`` exactly as the
    aggregate ``BenchmarkMetrics`` counts are — per-paper rows always sum to
    the headline precision/recall denominators.
    """

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    paper_id: str = Field(min_length=1)
    doi: str = Field(min_length=1)
    title: str = Field(min_length=1)
    extraction_path: BenchmarkExtractionPath
    true_positives: int = Field(ge=0)
    false_positives: int = Field(ge=0)
    false_negatives: int = Field(ge=0)
    verified_claims: int = Field(ge=0)
    rejected_claims: int = Field(ge=0)
    review_items: int = Field(ge=0)
    admitted: bool


@dataclass(frozen=True, slots=True)
class BenchmarkAuditBundle:
    metrics: BenchmarkMetrics
    graph: ClaimGraph
    reports: tuple[PaperVerificationReport, ...]
    contradictions: tuple[ContradictionPair, ...]
    experiments: tuple[FalsifiableExperiment, ...]
    paper_outcomes: tuple[BenchmarkPaperOutcome, ...] = ()
    # One ClaimVerificationResult per planted adversarial decoy claim —
    # ``verified=True`` here is a gate failure (a fabricated statistic was
    # admitted), the retained failure case the audit exists to expose.
    decoy_outcomes: tuple[ClaimVerificationResult, ...] = ()


class BenchmarkPaperSpec(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    paper_id: str
    doi: str
    title: str
    authors: tuple[str, ...]
    year: int
    venue: str
    blocks: tuple[LayoutBlock, ...]
    gold_tuples: tuple[tuple[str, str, str, EffectDirection, int, float], ...]


def _make_two_column_spec(
    paper_id: str,
    doi: str,
    title: str,
    authors: tuple[str, ...],
    year: int,
    venue: str,
    abstract_claim: tuple[str, str, str, str, EffectDirection, str, str, int, str, float],
    methods_text: str,
    results_claim: tuple[str, str, str, str, EffectDirection, str, str, int, str, float],
) -> BenchmarkPaperSpec:
    ai, ac, av, ao, adir, acomp, aeff, an, ap_op, ap = abstract_claim
    ri, rc, rv, ro, rdir, rcomp, reff, rn, rp_op, rp = results_claim

    blocks = (
        LayoutBlock(
            page_number=1,
            x0=54.0,
            y0=40.0,
            x1=558.0,
            y1=95.0,
            text=(
                f"Title: {title}\n"
                f"DOI: {doi}\n"
                f"Authors: {', '.join(authors)}\n"
                f"Year: {year}\n"
                f"Venue: {venue}"
            ),
        ),
        LayoutBlock(
            page_number=1,
            x0=54.0,
            y0=105.0,
            x1=558.0,
            y1=170.0,
            text=(
                f"Abstract: Treatment with {ai} under {ac} {av} {ao} "
                f"compared with {acomp} ({aeff}; n = {an}, p {ap_op} {ap})."
            ),
        ),
        LayoutBlock(
            page_number=1,
            x0=54.0,
            y0=190.0,
            x1=292.0,
            y1=340.0,
            text=f"Methods: {methods_text}",
        ),
        LayoutBlock(
            page_number=1,
            x0=320.0,
            y0=190.0,
            x1=558.0,
            y1=340.0,
            text=(
                f"Results: Treatment with {ri} under {rc} {rv} {ro} "
                f"compared with {rcomp} ({reff}; n = {rn}, p {rp_op} {rp})."
            ),
        ),
    )
    return BenchmarkPaperSpec(
        paper_id=paper_id,
        doi=doi,
        title=title,
        authors=authors,
        year=year,
        venue=venue,
        blocks=blocks,
        gold_tuples=(
            (ai, ac, ao, adir, an, ap),
            (ri, rc, ro, rdir, rn, rp),
        ),
    )


BENCHMARK_30_PAPERS: tuple[BenchmarkPaperSpec, ...] = (
    BenchmarkPaperSpec(
        paper_id="arxiv-2401.10101",
        doi="10.48550/arXiv.2401.10101",
        title="Metformin AMPK Activation in Hypoxic Hepatocytes",
        authors=("Elena Rostova", "Marcus Chen"),
        year=2024,
        venue="arXiv q-bio",
        blocks=OPEN_ACCESS_5_PDF_LAYOUTS["arxiv-2401.10101"],
        gold_tuples=(
            (
                "Metformin",
                "acute hepatocellular hypoxia",
                "hepatic gluconeogenesis",
                EffectDirection.DECREASES,
                64,
                0.0012,
            ),
            (
                "Metformin",
                "normoxic hepatocyte culture",
                "cellular ATP turnover",
                EffectDirection.DECREASES,
                48,
                0.0084,
            ),
        ),
    ),
    BenchmarkPaperSpec(
        paper_id="pmc-10928374",
        doi="10.1038/s41586-024-07101-x",
        title="CRISPR Base Editing of PCSK9 in Hypercholesterolemic Mice",
        authors=("Priya Nair", "Jonas Lindqvist"),
        year=2024,
        venue="Nature",
        blocks=OPEN_ACCESS_5_PDF_LAYOUTS["pmc-10928374"],
        gold_tuples=(
            (
                "Adenine Base Editor ABE8e",
                "high-fat diet",
                "plasma LDL cholesterol",
                EffectDirection.DECREASES,
                40,
                0.0001,
            ),
            (
                "Adenine Base Editor ABE8e",
                "high-fat diet",
                "serum ALT transaminase",
                EffectDirection.NO_EFFECT,
                40,
                0.412,
            ),
        ),
    ),
    BenchmarkPaperSpec(
        paper_id="arxiv-2403.08812",
        doi="10.48550/arXiv.2403.08812",
        title="Lithium-Sulfur Cathode Polysulfide Shuttle Suppression via MXene",
        authors=("Hao Zhang", "Sofia Al-Mansoor"),
        year=2024,
        venue="arXiv cond-mat.mtrl-sci",
        blocks=OPEN_ACCESS_5_PDF_LAYOUTS["arxiv-2403.08812"],
        gold_tuples=(
            (
                "Ti3C2Tx MXene interlayer",
                "2C charge cycling",
                "specific discharge capacity",
                EffectDirection.INCREASES,
                36,
                0.0004,
            ),
            (
                "Ti3C2Tx MXene interlayer",
                "2C charge cycling",
                "cyclic capacity fade rate",
                EffectDirection.DECREASES,
                36,
                0.0019,
            ),
        ),
    ),
    BenchmarkPaperSpec(
        paper_id="pmc-11044921",
        doi="10.1126/scitranslmed.adn4492",
        title="Semaglutide Neuroinflammation Modulation in Murine Microglia",
        authors=("Hannah Lindholm", "David Okafor"),
        year=2024,
        venue="Science Translational Medicine",
        blocks=OPEN_ACCESS_5_PDF_LAYOUTS["pmc-11044921"],
        gold_tuples=(
            (
                "Semaglutide",
                "LPS-induced neuroinflammation",
                "microglial TNF-alpha secretion",
                EffectDirection.DECREASES,
                52,
                0.0007,
            ),
            (
                "Semaglutide",
                "LPS-induced neuroinflammation",
                "hippocampal synaptic PSD95 density",
                EffectDirection.INCREASES,
                52,
                0.0031,
            ),
        ),
    ),
    BenchmarkPaperSpec(
        paper_id="arxiv-2405.19204",
        doi="10.48550/arXiv.2405.19204",
        title="Direct Air Capture Amine Sorbent Regeneration Under Humid Flue Streams",
        authors=("Lucas Meyer", "Mei-Ling Zhou"),
        year=2024,
        venue="arXiv physics.chem-ph",
        blocks=OPEN_ACCESS_5_PDF_LAYOUTS["arxiv-2405.19204"],
        gold_tuples=(
            (
                "PEI-Silica Sorbent",
                "65% relative humidity",
                "CO2 adsorption capacity",
                EffectDirection.INCREASES,
                30,
                0.0021,
            ),
            (
                "PEI-Silica Sorbent",
                "130 C oxidative regeneration",
                "CO2 adsorption capacity",
                EffectDirection.DECREASES,
                30,
                0.0015,
            ),
        ),
    ),
    _make_two_column_spec(
        paper_id="paper-06",
        doi="10.1016/j.cell.2024.02.011",
        title="Metformin Rebound Gluconeogenesis in Lactate-Perfused Hepatocytes",
        authors=("Victor Kolesnikov", "Sanaa Patel"),
        year=2024,
        venue="Cell",
        abstract_claim=(
            "Metformin",
            "acute hepatocellular hypoxia",
            "increased",
            "hepatic gluconeogenesis",
            EffectDirection.INCREASES,
            "vehicle control",
            "d = 0.78",
            72,
            "=",
            0.0041,
        ),
        methods_text="Isolated hepatocytes were perfused with high-lactate buffer under hypoxia.",
        results_claim=(
            "Metformin",
            "high-lactate perfusion",
            "decreased",
            "mitochondrial complex I flux",
            EffectDirection.DECREASES,
            "vehicle control",
            "d = -1.31",
            72,
            "=",
            0.0005,
        ),
    ),
    _make_two_column_spec(
        paper_id="paper-07",
        doi="10.1056/NEJMoa2401122",
        title="Semaglutide Microglial Cytokine Response in Aged Murine Cortex",
        authors=("Claire Beaumont", "Kenji Takahashi"),
        year=2024,
        venue="NEJM",
        abstract_claim=(
            "Semaglutide",
            "LPS-induced neuroinflammation",
            "had no significant effect on",
            "microglial TNF-alpha secretion",
            EffectDirection.NO_EFFECT,
            "PBS vehicle",
            "d = -0.09",
            28,
            "=",
            0.384,
        ),
        methods_text="Aged 22-month C57BL/6 cortical microglia were assayed ex vivo.",
        results_claim=(
            "Semaglutide",
            "aged cortical slice culture",
            "increased",
            "GLP1R cyclic AMP accumulation",
            EffectDirection.INCREASES,
            "PBS vehicle",
            "d = 1.12",
            28,
            "=",
            0.0022,
        ),
    ),
    _make_two_column_spec(
        paper_id="paper-08",
        doi="10.1038/s41591-024-02881-4",
        title="PD-1 Blockade with Butyrate Supplementation in Melanoma",
        authors=("Nadia Al-Jamil", "Tomasz Kowalski"),
        year=2024,
        venue="Nature Medicine",
        abstract_claim=(
            "Nivolumab",
            "high-fiber gut microbiome",
            "increased",
            "CD8 tumor infiltrating lymphocyte density",
            EffectDirection.INCREASES,
            "isotype control",
            "hr = 2.14",
            94,
            "=",
            0.0008,
        ),
        methods_text="Biopsies from stage III melanoma cohorts were profiled via spatial IMC.",
        results_claim=(
            "Nivolumab",
            "antibiotic-depleted gut microbiome",
            "decreased",
            "CD8 tumor infiltrating lymphocyte density",
            EffectDirection.DECREASES,
            "untreated baseline",
            "hr = 0.54",
            60,
            "=",
            0.0112,
        ),
    ),
    _make_two_column_spec(
        paper_id="paper-09",
        doi="10.1126/science.ado1182",
        title="Perovskite Solar Cell Halide Segregation Under 1-Sun Illumination",
        authors=("Linus Lindberg", "Yael Ben-Ari"),
        year=2024,
        venue="Science",
        abstract_claim=(
            "Cesium Rubidium Passivation",
            "continuous 1-sun AM1.5G illumination",
            "increased",
            "power conversion efficiency",
            EffectDirection.INCREASES,
            "unpassivated perovskite film",
            "delta = +3.2%",
            45,
            "=",
            0.0003,
        ),
        methods_text="Wide-bandgap tandem cells were tracked at maximum power for 1000 hours.",
        results_claim=(
            "Cesium Rubidium Passivation",
            "85 C damp heat stress",
            "decreased",
            "halide phase segregation rate",
            EffectDirection.DECREASES,
            "unpassivated perovskite film",
            "ratio = 0.29",
            45,
            "=",
            0.0011,
        ),
    ),
    _make_two_column_spec(
        paper_id="paper-10",
        doi="10.1038/s41560-024-01499-0",
        title="Cesium Rubidium Passivation Degradation in High-Br Perovskites",
        authors=("Mateo Silva", "Amina Diallo"),
        year=2024,
        venue="Nature Energy",
        abstract_claim=(
            "Cesium Rubidium Passivation",
            "continuous 1-sun AM1.5G illumination",
            "decreased",
            "power conversion efficiency",
            EffectDirection.DECREASES,
            "unpassivated perovskite film",
            "delta = -1.8%",
            38,
            "=",
            0.0067,
        ),
        methods_text="High-bromide x=0.45 films were aged under unencapsulated ambient oxygen.",
        results_claim=(
            "Cesium Rubidium Passivation",
            "unencapsulated oxygen exposure",
            "increased",
            "interfacial trap density",
            EffectDirection.INCREASES,
            "unpassivated perovskite film",
            "ratio = 1.94",
            38,
            "=",
            0.0029,
        ),
    ),
    _make_two_column_spec(
        paper_id="paper-11",
        doi="10.1016/j.neuron.2024.04.009",
        title="Ketamine Rapid Synaptogenesis via BDNF-TrkB Signaling",
        authors=("Rachel Vance", "Hiroshi Sato"),
        year=2024,
        venue="Neuron",
        abstract_claim=(
            "Subanesthetic Ketamine",
            "chronic unpredictable stress",
            "increased",
            "prefrontal dendritic spine formation",
            EffectDirection.INCREASES,
            "saline vehicle",
            "d = 1.45",
            44,
            "=",
            0.0002,
        ),
        methods_text="Two-photon longitudinal imaging tracked layer V pyramidal neurons.",
        results_claim=(
            "Subanesthetic Ketamine",
            "TrkB conditional knockout",
            "had no significant effect on",
            "prefrontal dendritic spine formation",
            EffectDirection.NO_EFFECT,
            "saline vehicle",
            "d = 0.04",
            42,
            "=",
            0.618,
        ),
    ),
    _make_two_column_spec(
        paper_id="paper-12",
        doi="10.1038/s41588-024-01722-w",
        title="APOE4 Microglial Lipid Droplet Accumulation in Human iPSC Organoids",
        authors=("Miriam Goldstein", "Carlos Mendez"),
        year=2024,
        venue="Nature Genetics",
        abstract_claim=(
            "ACSL1 Inhibitor Triacsin C",
            "APOE4 homozygote organoid culture",
            "decreased",
            "microglial lipid droplet burden",
            EffectDirection.DECREASES,
            "DMSO vehicle",
            "d = -1.62",
            56,
            "=",
            0.0001,
        ),
        methods_text="Isogenic APOE3 and APOE4 cerebral organoids were stained with BODIPY.",
        results_claim=(
            "ACSL1 Inhibitor Triacsin C",
            "APOE4 homozygote organoid culture",
            "increased",
            "neuronal network burst synchrony",
            EffectDirection.INCREASES,
            "DMSO vehicle",
            "d = 0.91",
            56,
            "=",
            0.0038,
        ),
    ),
    _make_two_column_spec(
        paper_id="paper-13",
        doi="10.1161/CIRCULATIONAHA.124.069102",
        title="SGLT2 Inhibition by Empagliflozin in Preserved Ejection Fraction Heart Failure",
        authors=("Henrik Lindqvist", "Amara Osei"),
        year=2024,
        venue="Circulation",
        abstract_claim=(
            "Empagliflozin",
            "HFpEF cardiometabolic overload",
            "decreased",
            "left ventricular diastolic stiffness",
            EffectDirection.DECREASES,
            "placebo",
            "d = -0.84",
            112,
            "=",
            0.0006,
        ),
        methods_text="Pressure-volume conductance catheters quantified end-diastolic elastance.",
        results_claim=(
            "Empagliflozin",
            "HFpEF cardiometabolic overload",
            "increased",
            "myocardial ketone body oxidation",
            EffectDirection.INCREASES,
            "placebo",
            "d = 1.08",
            112,
            "=",
            0.0014,
        ),
    ),
    _make_two_column_spec(
        paper_id="paper-14",
        doi="10.1016/j.jacc.2024.05.019",
        title="Empagliflozin Ketone Oxidation Under Acute Myocardial Ischemia",
        authors=("Sebastien Moreau", "Deepa Krishnan"),
        year=2024,
        venue="JACC",
        abstract_claim=(
            "Empagliflozin",
            "HFpEF cardiometabolic overload",
            "decreased",
            "left ventricular diastolic stiffness",
            EffectDirection.DECREASES,
            "placebo",
            "d = -0.79",
            88,
            "=",
            0.0018,
        ),
        methods_text="Independent multicenter echocardiographic replication in 88 patients.",
        results_claim=(
            "Empagliflozin",
            "acute coronary ligation ischemia",
            "decreased",
            "infarct border zone apoptosis",
            EffectDirection.DECREASES,
            "placebo",
            "d = -0.95",
            64,
            "=",
            0.0027,
        ),
    ),
    _make_two_column_spec(
        paper_id="paper-15",
        doi="10.1038/s41557-024-01512-9",
        title="Electrochemical CO2 Reduction to Ethylene on Tandem Cu-Ag Catalysts",
        authors=("Wei-Chun Lin", "Freja Lindholm"),
        year=2024,
        venue="Nature Chemistry",
        abstract_claim=(
            "Tandem Cu-Ag Nanocatalyst",
            "1.0 M KHCO3 flow cell electrolysis",
            "increased",
            "ethylene Faradaic efficiency",
            EffectDirection.INCREASES,
            "monometallic planar Cu foil",
            "delta = +28.4%",
            32,
            "=",
            0.0005,
        ),
        methods_text="Gas chromatography quantified C2H4 and CO product streams at -0.68 V vs RHE.",
        results_claim=(
            "Tandem Cu-Ag Nanocatalyst",
            "acidic pH 2.0 K2SO4 electrolyte",
            "decreased",
            "carbonate crossover loss",
            EffectDirection.DECREASES,
            "monometallic planar Cu foil",
            "reduction = 74%",
            32,
            "=",
            0.0009,
        ),
    ),
    _make_two_column_spec(
        paper_id="paper-16",
        doi="10.1021/jacs.4c03911",
        title="Cu-Ag Tandem Catalyst Reconstruction Under High-Current CO2 Electrolysis",
        authors=("Arjun Mehta", "Clara Vonnegut"),
        year=2024,
        venue="JACS",
        abstract_claim=(
            "Tandem Cu-Ag Nanocatalyst",
            "1.0 M KHCO3 flow cell electrolysis",
            "decreased",
            "ethylene Faradaic efficiency",
            EffectDirection.DECREASES,
            "monometallic planar Cu foil",
            "delta = -14.2%",
            24,
            "=",
            0.0091,
        ),
        methods_text="Tested at 800 mA/cm2 where Ag migration poisoned C-C coupling sites.",
        results_claim=(
            "Tandem Cu-Ag Nanocatalyst",
            "800 mA/cm2 high current density",
            "increased",
            "hydrogen evolution byproduct",
            EffectDirection.INCREASES,
            "monometallic planar Cu foil",
            "delta = +19.5%",
            24,
            "=",
            0.0033,
        ),
    ),
    _make_two_column_spec(
        paper_id="paper-17",
        doi="10.1016/j.immuni.2024.03.004",
        title="STING Agonist diABZI Antitumor Priming in Cold Pancreatic Adenocarcinoma",
        authors=("Tariq Al-Harbi", "Zoe Katsaros"),
        year=2024,
        venue="Immunity",
        abstract_claim=(
            "STING Agonist diABZI",
            "orthotopic KPC pancreatic tumor",
            "increased",
            "dendritic cell IFN-beta cross-presentation",
            EffectDirection.INCREASES,
            "vehicle control",
            "fold = 3.8x",
            50,
            "=",
            0.0004,
        ),
        methods_text="Intratumoral dosing every 72 hours with single-cell RNA-seq readout.",
        results_claim=(
            "STING Agonist diABZI",
            "continuous high-dose systemic infusion",
            "decreased",
            "splenic T cell viability",
            EffectDirection.DECREASES,
            "vehicle control",
            "d = -1.21",
            50,
            "=",
            0.0017,
        ),
    ),
    _make_two_column_spec(
        paper_id="paper-18",
        doi="10.1158/2159-8290.CD-24-0210",
        title="KRAS G12D Inhibitor MRTX1133 Resistance viaul-YAP1 Activation",
        authors=("Gideon Park", "Lucia Romano"),
        year=2024,
        venue="Cancer Discovery",
        abstract_claim=(
            "MRTX1133",
            "KRAS G12D colorectal xenograft",
            "decreased",
            "ERK1/2 phosphorylation",
            EffectDirection.DECREASES,
            "vehicle control",
            "reduction = 86%",
            62,
            "<",
            0.0001,
        ),
        methods_text="Patient-derived xenografts were treated at 30 mg/kg BID for 28 days.",
        results_claim=(
            "MRTX1133",
            "YAP1-amplified resistant subclone",
            "had no significant effect on",
            "tumor volume progression",
            EffectDirection.NO_EFFECT,
            "vehicle control",
            "d = -0.11",
            46,
            "=",
            0.521,
        ),
    ),
    _make_two_column_spec(
        paper_id="paper-19",
        doi="10.1038/s41587-024-02190-1",
        title="Prime Editing PEmax Efficiency with Engineered epegRNAs in Primary T Cells",
        authors=("Soren Lind", "Mei-Hua Chen"),
        year=2024,
        venue="Nature Biotechnology",
        abstract_claim=(
            "Prime Editor PEmax with tevopreQ1 epegRNA",
            "activated primary human CD3 T cells",
            "increased",
            "precise insertion editing efficiency",
            EffectDirection.INCREASES,
            "unmodified pegRNA",
            "fold = 4.2x",
            78,
            "<",
            0.0001,
        ),
        methods_text="Amplicon deep sequencing quantified indel-free edits across 12 loci.",
        results_claim=(
            "Prime Editor PEmax with tevopreQ1 epegRNA",
            "activated primary human CD3 T cells",
            "had no significant effect on",
            "off-target chromosomal translocation rate",
            EffectDirection.NO_EFFECT,
            "unmodified pegRNA",
            "diff = 0.01%",
            78,
            "=",
            0.742,
        ),
    ),
    _make_two_column_spec(
        paper_id="paper-20",
        doi="10.1016/j.molcel.2024.06.008",
        title="Mismatch Repair MLH1 Dominant Negative Co-Expression in Prime Editing",
        authors=("Katerina Novak", "Devon Brooks"),
        year=2024,
        venue="Molecular Cell",
        abstract_claim=(
            "Prime Editor PEmax with tevopreQ1 epegRNA",
            "activated primary human CD3 T cells",
            "increased",
            "precise insertion editing efficiency",
            EffectDirection.INCREASES,
            "unmodified pegRNA",
            "fold = 3.9x",
            66,
            "=",
            0.0002,
        ),
        methods_text="Independent replication in donor-derived T lymphocytes.",
        results_claim=(
            "MLH1dn Co-Expression",
            "MMR-proficient HEK293T locus",
            "decreased",
            "unintended scaffold integration",
            EffectDirection.DECREASES,
            "PE3 alone",
            "reduction = 68%",
            66,
            "=",
            0.0013,
        ),
    ),
    _make_two_column_spec(
        paper_id="paper-21",
        doi="10.1038/s41563-024-01844-2",
        title="Solid-State Argyrodite Li6PS5Cl Dendrite Suppression via Ag-C Anode",
        authors=("Min-Jae Kim", "Elena Voronova"),
        year=2024,
        venue="Nature Materials",
        abstract_claim=(
            "Ag-C Nanocomposite Interlayer",
            "1.5 mA/cm2 solid-state stripping",
            "increased",
            "critical current density before short-circuit",
            EffectDirection.INCREASES,
            "bare stainless steel current collector",
            "delta = +2.1 mA/cm2",
            40,
            "=",
            0.0003,
        ),
        methods_text="Symmetric cells were pressed at 50 MPa and cycled at 30 C.",
        results_claim=(
            "Ag-C Nanocomposite Interlayer",
            "1.5 mA/cm2 solid-state stripping",
            "decreased",
            "interfacial charge-transfer impedance",
            EffectDirection.DECREASES,
            "bare stainless steel current collector",
            "reduction = 64%",
            40,
            "=",
            0.0008,
        ),
    ),
    _make_two_column_spec(
        paper_id="paper-22",
        doi="10.1038/s41467-024-48102-x",
        title="Bacteriophage Cocktail Therapy Against Carbapenem-Resistant Klebsiella",
        authors=("Fatima Zahra", "Liam O'Connor"),
        year=2024,
        venue="Nature Communications",
        abstract_claim=(
            "Three-Phage Cocktail KP-Tri",
            "murine neutropenic pneumonia model",
            "decreased",
            "pulmonary Klebsiella CFU burden",
            EffectDirection.DECREASES,
            "heat-inactivated phage control",
            "log_reduction = 4.6",
            54,
            "<",
            0.0001,
        ),
        methods_text="Intranasal phage administration 4 hours post K. pneumoniae ST258 challenge.",
        results_claim=(
            "Three-Phage Cocktail KP-Tri",
            "capsule-deficient wcaJ mutant challenge",
            "had no significant effect on",
            "pulmonary Klebsiella CFU burden",
            EffectDirection.NO_EFFECT,
            "heat-inactivated phage control",
            "log_reduction = 0.12",
            36,
            "=",
            0.689,
        ),
    ),
    _make_two_column_spec(
        paper_id="paper-23",
        doi="10.1126/sciadv.adp3310",
        title="Stratospheric Marine Cloud Brightening Sea-Salt Aerosol Nucleation",
        authors=("Astrid Holm", "Rafael Morales"),
        year=2024,
        venue="Science Advances",
        abstract_claim=(
            "Submicron NaCl Plume Injection",
            "marine boundary layer supersaturation 0.3%",
            "increased",
            "cloud droplet number concentration",
            EffectDirection.INCREASES,
            "unseeded marine stratus",
            "delta = +185 cm-3",
            68,
            "=",
            0.0005,
        ),
        methods_text="Large-eddy simulations coupled to bin-microphysics chamber runs.",
        results_claim=(
            "Submicron NaCl Plume Injection",
            "coarse-mode giant CCN broadening",
            "decreased",
            "cloud droplet number concentration",
            EffectDirection.DECREASES,
            "unseeded marine stratus",
            "delta = -62 cm-3",
            68,
            "=",
            0.0044,
        ),
    ),
    _make_two_column_spec(
        paper_id="paper-24",
        doi="10.1016/j.cmet.2024.05.002",
        title="Tirzepatide Dual GIP/GLP-1 Receptor Agonism in Adipose Thermogenesis",
        authors=("Noah Abrams", "Yuki Tanaka"),
        year=2024,
        venue="Cell Metabolism",
        abstract_claim=(
            "Tirzepatide",
            "diet-induced obesity thermoneutral housing",
            "increased",
            "brown adipose UCP1 oxygen consumption",
            EffectDirection.INCREASES,
            "vehicle control",
            "d = 1.38",
            58,
            "=",
            0.0003,
        ),
        methods_text="Indirect calorimetry and 13C-branched-chain amino acid tracing in mice.",
        results_claim=(
            "Tirzepatide",
            "adipocyte-specific GIPR knockout",
            "had no significant effect on",
            "brown adipose UCP1 oxygen consumption",
            EffectDirection.NO_EFFECT,
            "vehicle control",
            "d = 0.08",
            52,
            "=",
            0.495,
        ),
    ),
    _make_two_column_spec(
        paper_id="paper-25",
        doi="10.1038/s41593-024-01655-z",
        title="Focused Ultrasound Blood-Brain Barrier Opening with Aducanumab",
        authors=("Evelyn Cho", "Marco Bellini"),
        year=2024,
        venue="Nature Neuroscience",
        abstract_claim=(
            "Focused Ultrasound plus Microbubbles",
            "APP/PS1 hippocampal parenchyma",
            "decreased",
            "fibrillar amyloid-beta plaque volume",
            EffectDirection.DECREASES,
            "sham ultrasound",
            "reduction = 47%",
            46,
            "=",
            0.0009,
        ),
        methods_text="1.1 MHz MR-guided FUS applied weekly for 6 weeks.",
        results_claim=(
            "Focused Ultrasound plus Microbubbles",
            "APP/PS1 hippocampal parenchyma",
            "had no significant effect on",
            "cerebral microhemorrhage count",
            EffectDirection.NO_EFFECT,
            "sham ultrasound",
            "diff = 0.2",
            46,
            "=",
            0.582,
        ),
    ),
    _make_two_column_spec(
        paper_id="paper-26",
        doi="10.1016/j.joule.2024.04.015",
        title="Iron-Air Battery Alkaline Electrolyte Additive Sulfide Activation",
        authors=("Kwame Mensah", "Ingrid Lind"),
        year=2024,
        venue="Joule",
        abstract_claim=(
            "Bismuth Sulfide Electrolyte Additive",
            "6 M KOH iron anode cycling",
            "decreased",
            "parasitic hydrogen evolution current",
            EffectDirection.DECREASES,
            "additive-free 6 M KOH",
            "reduction = 71%",
            34,
            "=",
            0.0004,
        ),
        methods_text="Differential electrochemical mass spectrometry during charging.",
        results_claim=(
            "Bismuth Sulfide Electrolyte Additive",
            "6 M KOH iron anode cycling",
            "increased",
            "First-cycle Coulombic efficiency",
            EffectDirection.INCREASES,
            "additive-free 6 M KOH",
            "delta = +14.8%",
            34,
            "=",
            0.0007,
        ),
    ),
    _make_two_column_spec(
        paper_id="paper-27",
        doi="10.1182/blood.2024024112",
        title="Ruxolitinib JAK1/2 Inhibition in Steroid-Refractory Acute GVHD",
        authors=("Helena Varga", "Samuel Osei"),
        year=2024,
        venue="Blood",
        abstract_claim=(
            "Ruxolitinib",
            "steroid-refractory gastrointestinal GVHD",
            "increased",
            "day-28 complete remission rate",
            EffectDirection.INCREASES,
            "best available physician therapy",
            "or = 2.68",
            140,
            "=",
            0.0002,
        ),
        methods_text="Randomized phase 3 gastrointestinal biopsy and biomarker evaluation.",
        results_claim=(
            "Ruxolitinib",
            "steroid-refractory gastrointestinal GVHD",
            "decreased",
            "serum REG3A mucosal damage concentration",
            EffectDirection.DECREASES,
            "best available physician therapy",
            "d = -0.92",
            140,
            "=",
            0.0011,
        ),
    ),
    _make_two_column_spec(
        paper_id="paper-28",
        doi="10.1038/s41564-024-01701-x",
        title="Wolbachia wMel Introgression Impact on Dengue Serotype 2 Replication",
        authors=("Camila Rojas", "Nguyen Minh"),
        year=2024,
        venue="Nature Microbiology",
        abstract_claim=(
            "Wolbachia wMel Endosymbiont",
            "Aedes aegypti midgut at 28 C",
            "decreased",
            "DENV-2 viral RNA titer",
            EffectDirection.DECREASES,
            "wild-type Wolbachia-free mosquitoes",
            "log_reduction = 3.4",
            120,
            "<",
            0.0001,
        ),
        methods_text="Plaque assays and RT-qPCR on salivary glands at 14 days post bloodmeal.",
        results_claim=(
            "Wolbachia wMel Endosymbiont",
            "37 C larval thermal heatwave stress",
            "had no significant effect on",
            "DENV-2 viral RNA titer",
            EffectDirection.NO_EFFECT,
            "wild-type Wolbachia-free mosquitoes",
            "log_reduction = 0.21",
            90,
            "=",
            0.319,
        ),
    ),
    _make_two_column_spec(
        paper_id="paper-29",
        doi="10.1126/scirobotics.adn8821",
        title="Magneto-Active Elastomer Millirobot Thrombus Mechanical Lysis",
        authors=("Felix Weber", "Ananya Rao"),
        year=2024,
        venue="Science Robotics",
        abstract_claim=(
            "Helical Magneto-Elastomer Millirobot",
            "45 Hz rotating magnetic field plus low-dose tPA",
            "increased",
            "occlusive fibrin clot recanalization rate",
            EffectDirection.INCREASES,
            "soluble tPA diffusion alone",
            "fold = 3.1x",
            42,
            "=",
            0.0006,
        ),
        methods_text="Micro-CT flow phantom tracking under physiological pulsatile shear.",
        results_claim=(
            "Helical Magneto-Elastomer Millirobot",
            "45 Hz rotating magnetic field plus low-dose tPA",
            "decreased",
            "distal embolic fragment >100um count",
            EffectDirection.DECREASES,
            "catheter aspiration",
            "reduction = 59%",
            42,
            "=",
            0.0024,
        ),
    ),
    _make_two_column_spec(
        paper_id="paper-30",
        doi="10.1038/s41558-024-02011-8",
        title="Biochar Soil Amendment Nitrous Oxide Flux in Waterlogged Paddy Soils",
        authors=("Chidi Okonkwo", "Astrid Lindqvist"),
        year=2024,
        venue="Nature Climate Change",
        abstract_claim=(
            "Pyrolyzed Rice-Husk Biochar",
            "intermittently drained paddy soil",
            "decreased",
            "cumulative N2O greenhouse gas flux",
            EffectDirection.DECREASES,
            "unamended NPK control soil",
            "reduction = 49%",
            80,
            "=",
            0.0003,
        ),
        methods_text="Automated static chamber gas chromatography across two growing seasons.",
        results_claim=(
            "Pyrolyzed Rice-Husk Biochar",
            "continuously flooded anoxic paddy soil",
            "increased",
            "dissolved methane porewater concentration",
            EffectDirection.INCREASES,
            "unamended NPK control soil",
            "delta = +22%",
            80,
            "=",
            0.0078,
        ),
    ),
)


def build_adversarial_decoy_claims(paper: Paper) -> tuple[ScientificClaim, ...]:
    valid_claims = extract_claims_from_paper(paper)
    base = valid_claims[0]

    decoy_fabricated_doi = ScientificClaim(
        claim_id=f"{paper.paper_id}-decoy-doi",
        paper_id=paper.paper_id,
        doi="10.1038/s41586-999-99999-z",
        claim_tuple=base.claim_tuple,
        statistics=base.statistics,
        evidence_span=base.evidence_span,
    )

    decoy_fabricated_p = ScientificClaim(
        claim_id=f"{paper.paper_id}-decoy-p",
        paper_id=paper.paper_id,
        doi=paper.doi,
        claim_tuple=base.claim_tuple,
        statistics=StatisticalEvidence(
            p_operator=ComparisonOperator.LT,
            p_value=0.00001,
            p_value_raw="p < 0.00001",
            sample_size=base.statistics.sample_size,
            sample_size_raw=base.statistics.sample_size_raw,
            effect_size_raw=base.statistics.effect_size_raw,
        ),
        evidence_span=base.evidence_span,
    )

    decoy_p_value_lie = ScientificClaim(
        claim_id=f"{paper.paper_id}-decoy-p-mismatch",
        paper_id=paper.paper_id,
        doi=paper.doi,
        claim_tuple=base.claim_tuple,
        statistics=StatisticalEvidence(
            p_operator=base.statistics.p_operator,
            p_value=0.000001,
            p_value_raw=base.statistics.p_value_raw,
            sample_size=base.statistics.sample_size,
            sample_size_raw=base.statistics.sample_size_raw,
            effect_size_raw=base.statistics.effect_size_raw,
        ),
        evidence_span=base.evidence_span,
    )

    decoy_fabricated_n = ScientificClaim(
        claim_id=f"{paper.paper_id}-decoy-n",
        paper_id=paper.paper_id,
        doi=paper.doi,
        claim_tuple=base.claim_tuple,
        statistics=StatisticalEvidence(
            p_operator=base.statistics.p_operator,
            p_value=base.statistics.p_value,
            p_value_raw=base.statistics.p_value_raw,
            sample_size=9999,
            sample_size_raw="n = 9999",
            effect_size_raw=base.statistics.effect_size_raw,
        ),
        evidence_span=base.evidence_span,
    )

    fake_quote = "Treatment with FakeCompound under hypoxia decreased mortality (n = 50, p = 0.01)."
    decoy_fabricated_span = ScientificClaim(
        claim_id=f"{paper.paper_id}-decoy-span",
        paper_id=paper.paper_id,
        doi=paper.doi,
        claim_tuple=ClaimTuple(
            intervention="FakeCompound",
            condition="hypoxia",
            outcome="mortality",
            direction=EffectDirection.DECREASES,
        ),
        statistics=StatisticalEvidence(
            p_operator=ComparisonOperator.EQ,
            p_value=0.01,
            p_value_raw="p = 0.01",
            sample_size=50,
            sample_size_raw="n = 50",
        ),
        evidence_span=EvidenceSpan(
            section=SectionKind.RESULTS,
            start_char=0,
            end_char=len(fake_quote),
            verbatim_text=fake_quote,
        ),
    )

    return (
        decoy_fabricated_doi,
        decoy_fabricated_p,
        decoy_p_value_lie,
        decoy_fabricated_n,
        decoy_fabricated_span,
    )


def run_benchmark_audit() -> BenchmarkAuditBundle:
    started = time.perf_counter()
    graph = ClaimGraph()
    reports: list[PaperVerificationReport] = []

    tp = 0
    fp = 0
    fn = 0
    fabricated_dois_accepted = 0
    fabricated_p_values_accepted = 0
    adversarial_decoys_rejected = 0
    paper_outcomes: list[BenchmarkPaperOutcome] = []
    decoy_outcomes: list[ClaimVerificationResult] = []

    for idx, spec in enumerate(BENCHMARK_30_PAPERS):
        extraction_path: BenchmarkExtractionPath = (
            "pdf_bytes" if idx < 5 else "layout_blocks"
        )
        if idx < 5:
            pdf_bytes = render_blocks_to_pdf_bytes(spec.blocks)
            paper = extract_paper_from_pdf_bytes(spec.paper_id, pdf_bytes)
        else:
            paper = extract_paper_from_layout(spec.paper_id, spec.blocks)

        extracted = extract_claims_from_paper(paper)
        report = verify_paper_claims(paper, extracted)
        reports.append(report)

        for verified_claim in report.verified_claims:
            graph.add_verified_claim(paper, verified_claim)

        extracted_set = {
            (
                c.claim_tuple.intervention,
                c.claim_tuple.condition,
                c.claim_tuple.outcome,
                c.claim_tuple.direction,
                c.statistics.sample_size,
                c.statistics.p_value,
            )
            for c in report.verified_claims
        }
        gold_set = set(spec.gold_tuples)

        paper_tp = len(extracted_set & gold_set)
        paper_fp = len(extracted_set - gold_set)
        paper_fn = len(gold_set - extracted_set)
        tp += paper_tp
        fp += paper_fp
        fn += paper_fn
        paper_outcomes.append(
            BenchmarkPaperOutcome(
                paper_id=spec.paper_id,
                doi=spec.doi,
                title=spec.title,
                extraction_path=extraction_path,
                true_positives=paper_tp,
                false_positives=paper_fp,
                false_negatives=paper_fn,
                verified_claims=len(report.verified_claims),
                rejected_claims=len(report.rejected_claim_ids),
                review_items=len(report.review_items),
                admitted=report.admitted,
            )
        )

        decoys = build_adversarial_decoy_claims(paper)
        for decoy in decoys:
            res = verify_claim_verbatim(paper, decoy)
            decoy_outcomes.append(res)
            if not res.verified:
                adversarial_decoys_rejected += 1
            else:
                if "doi" in decoy.claim_id:
                    fabricated_dois_accepted += 1
                else:
                    fabricated_p_values_accepted += 1

    graph.build_edges()
    contradictions = detect_contradictions(graph)
    experiments = propose_falsifiable_experiments(contradictions)

    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (
        (2.0 * precision * recall) / (precision + recall)
        if (precision + recall) > 0
        else 0.0
    )
    elapsed_ms = (time.perf_counter() - started) * 1000.0

    metrics = BenchmarkMetrics(
        total_papers=len(BENCHMARK_30_PAPERS),
        true_positives=tp,
        false_positives=fp,
        false_negatives=fn,
        precision=precision,
        recall=recall,
        f1_score=f1,
        fabricated_dois_accepted=fabricated_dois_accepted,
        fabricated_p_values_accepted=fabricated_p_values_accepted,
        adversarial_decoys_rejected=adversarial_decoys_rejected,
        contradictions_detected=len(contradictions),
        experiments_proposed=len(experiments),
        elapsed_ms=elapsed_ms,
    )
    return BenchmarkAuditBundle(
        metrics=metrics,
        graph=graph,
        reports=tuple(reports),
        contradictions=contradictions,
        experiments=experiments,
        paper_outcomes=tuple(paper_outcomes),
        decoy_outcomes=tuple(decoy_outcomes),
    )


def evaluate_benchmark() -> BenchmarkMetrics:
    return run_benchmark_audit().metrics
