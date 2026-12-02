import json
import re
from pathlib import Path

from pydantic import ValidationError

from ingest.extractor import extract_text_from_pdf_bytes
from ingest.tabular import load_papers_from_csv, parse_pubmed_efetch_xml
from scigraph.io_utils import safe_warn, strip_format_chars
from scigraph.models import (
    DOI_PATTERN,
    DOI_SEARCH_PATTERN,
    DoiProvenance,
    Paper,
    clean_doi_token,
    derive_doi_provenance,
)

_FALLBACK_STEM_SANITIZE = re.compile(r"[^-._;()/:A-Za-z0-9]")

# A DOI introduced by an explicit label (``DOI: 10.x/y``, ``doi.org/10.x/y``)
# is the paper's self-identity; a bare first-match may be a cited work.
_DOI_LABEL_PATTERN = re.compile(
    r"(?i)\bdoi\b[\s:：.\-–—]{0,8}"
    r"(?:https?://(?:dx\.)?doi\.org/)?"
    r"(?P<doi>10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)"
)


def _extract_self_doi(full_text: str) -> str:
    """Prefer a ``DOI:``-labeled occurrence over the first DOI token found."""
    stripped = strip_format_chars(full_text)
    labeled = _DOI_LABEL_PATTERN.search(stripped)
    if labeled is not None:
        return clean_doi_token(labeled.group("doi"))
    match = DOI_SEARCH_PATTERN.search(stripped)
    return clean_doi_token(match.group(0)) if match is not None else ""


def _load_papers_from_json(
    path: Path, *, trust_connector_provenance: bool = False
) -> list[Paper]:
    try:
        raw_text = path.read_text(encoding="utf-8")
        payload: object = json.loads(raw_text)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid JSON corpus file {path}: {exc}") from exc

    if isinstance(payload, dict) and "papers" in payload:
        items = payload["papers"]
    elif isinstance(payload, list):
        items = payload
    else:
        raise ValueError(
            f"Expected JSON list or {{'papers': [...]}} object in {path}"
        )

    if not isinstance(items, list):
        raise ValueError(f"Expected 'papers' to be a JSON list in {path}")

    papers: list[Paper] = []
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            raise ValueError(f"Paper entry {idx} in {path} must be a JSON object")
        try:
            paper = Paper.model_validate_json(json.dumps(item))
        except ValidationError as exc:
            raise ValueError(
                f"Invalid Paper schema at index {idx} in {path}: {exc}"
            ) from exc
        # doi_provenance is derived, never trusted from the record: a DOI
        # attested verbatim in full_text is PARSED; a record-supplied DOI
        # absent from the text is RECORD_DECLARED (unverified tier). The
        # 10.0000/* reserved namespace always stays FABRICATED. Only an
        # explicit operator flag honors a declared CONNECTOR_METADATA tier —
        # a file cannot self-assert connector trust.
        if not (
            trust_connector_provenance
            and paper.doi_provenance is DoiProvenance.CONNECTOR_METADATA
        ):
            paper = paper.model_copy(
                update={
                    "doi_provenance": derive_doi_provenance(
                        paper.doi, paper.full_text
                    )
                }
            )
        papers.append(paper)
    return papers


def _load_paper_from_pdf(path: Path) -> Paper:
    pdf_bytes = path.read_bytes()
    full_text = extract_text_from_pdf_bytes(pdf_bytes)

    doi = _extract_self_doi(full_text)
    if DOI_PATTERN.match(doi):
        doi_provenance = DoiProvenance.PARSED
    else:
        safe_stem = _FALLBACK_STEM_SANITIZE.sub("_", path.stem) or "paper"
        doi = f"10.0000/local.{safe_stem}"
        doi_provenance = DoiProvenance.FABRICATED

    paper_id = path.stem or "local-paper"
    first_line = next(
        (line.strip() for line in full_text.splitlines() if line.strip()),
        paper_id,
    )
    title = first_line[:200] if first_line else paper_id

    return Paper(
        paper_id=paper_id,
        doi=doi,
        doi_provenance=doi_provenance,
        title=title,
        authors=("Unknown",),
        publication_year=2026,
        venue="local-pdf",
        full_text=full_text,
        sections=(),
    )


def _load_papers_from_supported_file(
    file_path: Path, *, trust_connector_provenance: bool = False
) -> list[Paper] | None:
    suffix = file_path.suffix.lower()
    if suffix == ".json":
        return _load_papers_from_json(
            file_path, trust_connector_provenance=trust_connector_provenance
        )
    if suffix == ".pdf":
        return [_load_paper_from_pdf(file_path)]
    if suffix in {".csv", ".tsv"}:
        return load_papers_from_csv(file_path)
    if suffix == ".xml":
        return parse_pubmed_efetch_xml(file_path.read_bytes())
    return None


def load_papers_from_path(
    path: Path, *, trust_connector_provenance: bool = False
) -> list[Paper]:
    """Load Paper records from a corpus file or top-level directory.

    Supports ``.json``, ``.pdf``, ``.csv``, ``.tsv``, and PubMed ``.xml`` files.
    When ``path`` is a directory, iterates top-level entries via
    ``sorted(path.iterdir())`` and loads all supported files.
    ``trust_connector_provenance`` honors declared ``connector_metadata``
    provenance in JSON corpora — pass it only for corpora the operator
    produced via trusted connectors (e.g., a ``scigraph fetch`` snapshot);
    an arbitrary file cannot self-assert connector trust.
    """
    if not path.exists():
        raise ValueError(f"Corpus path does not exist: {path}")

    if path.is_dir():
        papers: list[Paper] = []
        matched_files = 0
        errors: list[str] = []
        for entry in sorted(path.iterdir()):
            if not entry.is_file():
                continue
            try:
                loaded = _load_papers_from_supported_file(
                    entry,
                    trust_connector_provenance=trust_connector_provenance,
                )
            except (OSError, ValueError) as exc:
                errors.append(f"{entry.name}: {exc}")
                continue
            if loaded is None:
                continue
            matched_files += 1
            papers.extend(loaded)
        if errors:
            safe_warn(
                f"Skipped {len(errors)} corpus file(s) in {path}: "
                + "; ".join(errors)
            )
        if matched_files == 0 or not papers:
            raise ValueError(
                "No supported .json, .pdf, .csv, .tsv, or .xml papers found in "
                f"directory: {path}"
            )
        return papers

    if path.is_file():
        loaded = _load_papers_from_supported_file(
            path, trust_connector_provenance=trust_connector_provenance
        )
        if loaded is not None:
            return loaded
        raise ValueError(f"Unsupported corpus file extension {path.suffix!r} for {path}")

    raise ValueError(f"Unsupported corpus path: {path}")
