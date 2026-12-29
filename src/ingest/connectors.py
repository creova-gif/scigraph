import json
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass

from scigraph.models import DOI_PATTERN, DoiProvenance, Paper, PaperSection, SectionKind
from scigraph.net_guard import (
    NoRedirectHandler,
    build_pinned_https_opener,
    validate_public_https_url,
)

MAX_RESPONSE_BYTES = 10 * 1024 * 1024

Fetcher = Callable[[str], bytes]


class ConnectorFetchError(RuntimeError):
    """Connector page fetch or feed-parse failure (HTTP error, timeout,
    malformed payload). The resume cursor is untouched on this error, so the
    pull can be retried/resumed from the last committed page."""


@dataclass(frozen=True)
class ConnectorPage:
    """One page of connector results plus the opaque resume cursor."""

    papers: tuple[Paper, ...]
    next_cursor: str | None
    total_results: int | None = None


@dataclass(frozen=True)
class SourcePullConfig:
    """Politeness/bounds for a paginated connector pull.

    ``min_interval_seconds`` is the per-source rate limit: the puller sleeps
    that long *between* page fetches (never before the first). ``sleeper``
    and ``fetcher`` are injectable seams so tests never sleep or touch the
    network.
    """

    page_size: int = 50
    max_pages: int | None = None
    min_interval_seconds: float = 1.0
    fetcher: Fetcher | None = None
    sleeper: Callable[[float], None] | None = None

_ATOM_NS = "http://www.w3.org/2005/Atom"
_ARXIV_NS = "http://arxiv.org/schemas/atom"
_FALLBACK_ID_SANITIZE = re.compile(r"[^-._;()/:A-Za-z0-9]")
_VERSION_SUFFIX_RE = re.compile(r"v\d+$")
_DEFAULT_PUB_YEAR = 2024
_MAX_PUB_TYPES = 32


def _parse_pub_types(raw: object) -> tuple[str, ...]:
    """Extract EuropePMC ``pubTypeList.pubType`` labels (bounded, normalized)."""
    if not isinstance(raw, dict):
        return ()
    entries = raw.get("pubType")
    if not isinstance(entries, list):
        return ()
    types: list[str] = []
    for entry in entries:
        if isinstance(entry, str) and entry.strip():
            cleaned = _normalize_whitespace(entry)
            if cleaned:
                types.append(cleaned)
        if len(types) >= _MAX_PUB_TYPES:
            break
    return tuple(types)


def _parse_cited_by_count(raw: object) -> int | None:
    """Parse a connector citation count; absent/invalid → None (unknown)."""
    if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0:
        return raw
    return None

_NoRedirectHandler = NoRedirectHandler
_validate_https_url = validate_public_https_url
_build_pinned_opener = build_pinned_https_opener


def default_https_fetcher(url: str, timeout: float = 15.0) -> bytes:
    """Fetch HTTPS response bytes with SSRF validation and bounded size.

    DNS is resolved once and the connection is pinned to the validated IPs,
    closing the DNS-rebind TOCTOU between check and connect.
    """
    opener, validated_url = _build_pinned_opener(url)
    with opener.open(validated_url, timeout=timeout) as response:
        data = response.read(MAX_RESPONSE_BYTES + 1)
    if not isinstance(data, bytes):
        raise ValueError("Expected bytes response from HTTPS fetcher")
    if len(data) > MAX_RESPONSE_BYTES:
        raise ValueError(f"Response exceeded maximum size of {MAX_RESPONSE_BYTES} bytes")
    return data


def _normalize_whitespace(text: str) -> str:
    return " ".join(text.split())


def _parse_year(raw: object, default: int = _DEFAULT_PUB_YEAR) -> int:
    if isinstance(raw, int) and not isinstance(raw, bool):
        year = raw
    elif isinstance(raw, str):
        stripped = raw.strip()
        if len(stripped) >= 4 and stripped[:4].isdigit():
            year = int(stripped[:4])
        else:
            return default
    else:
        return default
    return year if 1900 <= year <= 2100 else default


def _sanitize_doi_suffix(raw: str) -> str:
    cleaned = _FALLBACK_ID_SANITIZE.sub("_", raw.strip())
    return cleaned or "unknown"


def _build_abstract_paper(
    *,
    paper_id: str,
    doi: str,
    title: str,
    authors: tuple[str, ...],
    publication_year: int,
    venue: str,
    abstract: str,
    pub_types: tuple[str, ...] = (),
    cited_by_count: int | None = None,
) -> Paper:
    section = PaperSection(
        kind=SectionKind.ABSTRACT,
        heading="Abstract",
        text=abstract,
        start_char=0,
        end_char=len(abstract),
    )
    full_text = f"{abstract}\n\nTitle: {title}"
    return Paper(
        paper_id=paper_id,
        doi=doi,
        doi_provenance=DoiProvenance.CONNECTOR_METADATA,
        title=title,
        authors=authors,
        publication_year=publication_year,
        venue=venue,
        full_text=full_text,
        sections=(section,),
        pub_types=pub_types,
        cited_by_count=cited_by_count,
    )


def parse_arxiv_atom_xml(xml_bytes: bytes) -> list[Paper]:
    """Parse an arXiv Atom XML feed payload into Paper models."""
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise ValueError(f"Invalid arXiv Atom XML: {exc}") from exc

    papers: list[Paper] = []
    for idx, entry in enumerate(root.findall(f"{{{_ATOM_NS}}}entry")):
        title_el = entry.find(f"{{{_ATOM_NS}}}title")
        summary_el = entry.find(f"{{{_ATOM_NS}}}summary")
        if title_el is None or summary_el is None:
            continue

        title = _normalize_whitespace(title_el.text or "")
        summary = _normalize_whitespace(summary_el.text or "")
        if not title or not summary:
            continue

        id_el = entry.find(f"{{{_ATOM_NS}}}id")
        raw_id = (id_el.text or "").strip() if id_el is not None else ""
        arxiv_id = raw_id.rsplit("/", 1)[-1].strip() if raw_id else f"arxiv-{idx}"
        base_id = _VERSION_SUFFIX_RE.sub("", arxiv_id) or arxiv_id

        doi_el = entry.find(f"{{{_ARXIV_NS}}}doi")
        raw_doi = (doi_el.text or "").strip() if doi_el is not None else ""
        if raw_doi and DOI_PATTERN.match(raw_doi):
            doi = raw_doi
        else:
            doi = f"10.48550/arXiv.{_sanitize_doi_suffix(base_id)}"

        author_names: list[str] = []
        for author_el in entry.findall(f"{{{_ATOM_NS}}}author"):
            name_el = author_el.find(f"{{{_ATOM_NS}}}name")
            if name_el is not None and name_el.text:
                cleaned_name = _normalize_whitespace(name_el.text)
                if cleaned_name:
                    author_names.append(cleaned_name)
        authors = tuple(author_names) if author_names else ("Unknown",)

        published_el = entry.find(f"{{{_ATOM_NS}}}published")
        pub_year = _parse_year(published_el.text if published_el is not None else None)

        journal_el = entry.find(f"{{{_ARXIV_NS}}}journal_ref")
        venue = (
            _normalize_whitespace(journal_el.text)
            if journal_el is not None and journal_el.text
            else ""
        ) or "arXiv"

        papers.append(
            _build_abstract_paper(
                paper_id=f"arxiv:{arxiv_id}",
                doi=doi,
                title=title,
                authors=authors,
                publication_year=pub_year,
                venue=venue,
                abstract=summary,
            )
        )
    return papers


def parse_europepmc_json(payload_bytes: bytes) -> list[Paper]:
    """Parse a EuropePMC REST search JSON payload into Paper models."""
    try:
        payload: object = json.loads(payload_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid EuropePMC JSON payload: {exc}") from exc

    if not isinstance(payload, dict):
        raise ValueError("EuropePMC payload must be a JSON object")

    result_list = payload.get("resultList")
    if result_list is None:
        return []
    if not isinstance(result_list, dict):
        raise ValueError("EuropePMC 'resultList' must be a JSON object")

    entries = result_list.get("result", [])
    if not isinstance(entries, list):
        raise ValueError("EuropePMC 'resultList.result' must be a JSON list")

    papers: list[Paper] = []
    for idx, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue

        raw_title = entry.get("title")
        raw_abstract = entry.get("abstractText")
        if not isinstance(raw_title, str) or not isinstance(raw_abstract, str):
            continue

        title = _normalize_whitespace(raw_title)
        abstract = _normalize_whitespace(raw_abstract)
        if not title or not abstract:
            continue

        raw_id = entry.get("pmcid") or entry.get("id") or entry.get("pmid")
        paper_id = str(raw_id).strip() if raw_id else f"epmc-{idx}"
        if not paper_id:
            paper_id = f"epmc-{idx}"

        raw_doi = entry.get("doi")
        if isinstance(raw_doi, str) and DOI_PATTERN.match(raw_doi.strip()):
            doi = raw_doi.strip()
        else:
            doi = f"10.0000/epmc.{_sanitize_doi_suffix(paper_id)}"

        raw_authors = entry.get("authorString")
        if isinstance(raw_authors, str) and raw_authors.strip():
            parsed_authors = tuple(
                _normalize_whitespace(part)
                for part in raw_authors.split(",")
                if _normalize_whitespace(part)
            )
            authors = parsed_authors if parsed_authors else ("Unknown",)
        else:
            authors = ("Unknown",)

        raw_journal = entry.get("journalTitle")
        venue = (
            _normalize_whitespace(raw_journal)
            if isinstance(raw_journal, str) and raw_journal.strip()
            else "EuropePMC"
        )

        pub_year = _parse_year(entry.get("pubYear"))

        papers.append(
            _build_abstract_paper(
                paper_id=paper_id,
                doi=doi,
                title=title,
                authors=authors,
                publication_year=pub_year,
                venue=venue,
                abstract=abstract,
                pub_types=_parse_pub_types(entry.get("pubTypeList")),
                cited_by_count=_parse_cited_by_count(entry.get("citedByCount")),
            )
        )
    return papers


_OPENALEX_WORKS_URL = "https://api.openalex.org/works"
_MAX_OPENALEX_AUTHORS = 50


def _openalex_work_key(raw_id: object, fallback: str) -> str:
    """Extract the ``W…`` work key from an OpenAlex id URL (or use fallback)."""
    if isinstance(raw_id, str):
        tail = raw_id.rstrip("/").rsplit("/", 1)[-1].strip()
        if tail:
            return tail
    return fallback


def _openalex_abstract(inverted_index: object) -> str:
    """Reconstruct abstract prose from OpenAlex ``abstract_inverted_index``.

    The index maps each word to its positions; sorting placements restores
    reading order. Missing/malformed index → ``""`` (caller skips the work,
    matching the other connectors' no-abstract rule).
    """
    if not isinstance(inverted_index, dict):
        return ""
    placed: list[tuple[int, str]] = []
    for word, positions in inverted_index.items():
        if not isinstance(word, str) or not word or not isinstance(positions, list):
            continue
        for pos in positions:
            if isinstance(pos, int) and not isinstance(pos, bool) and pos >= 0:
                placed.append((pos, word))
    if not placed:
        return ""
    placed.sort(key=lambda item: item[0])
    return _normalize_whitespace(" ".join(word for _, word in placed))


def _openalex_doi(raw_doi: object) -> str:
    """Normalize an OpenAlex ``doi`` field (a DOI URL or bare DOI) to a DOI."""
    if not isinstance(raw_doi, str):
        return ""
    candidate = raw_doi.strip()
    lowered = candidate.lower()
    for prefix in ("https://doi.org/", "http://doi.org/", "doi:"):
        if lowered.startswith(prefix):
            candidate = candidate[len(prefix):].strip()
            break
    return candidate if DOI_PATTERN.match(candidate) else ""


def _openalex_pub_types(raw_type: object) -> tuple[str, ...]:
    """Map the OpenAlex work ``type`` to a pubType-style label.

    Only the coarse work-type label is emitted — OpenAlex does not expose
    trial-design metadata, so finer study-design signals stay absent
    (neutral in ``study_design_tier``) rather than invented. Recognized
    labels still flow through: ``review``/``editorial``/``letter`` classify
    low, matching the EuropePMC treatment.
    """
    if isinstance(raw_type, str) and raw_type.strip():
        return (_normalize_whitespace(raw_type),)
    return ()


def parse_openalex_json(payload_bytes: bytes) -> list[Paper]:
    """Parse an OpenAlex ``/works`` JSON payload into Paper models."""
    try:
        payload: object = json.loads(payload_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid OpenAlex JSON payload: {exc}") from exc

    if not isinstance(payload, dict):
        raise ValueError("OpenAlex payload must be a JSON object")

    results = payload.get("results")
    if results is None:
        return []
    if not isinstance(results, list):
        raise ValueError("OpenAlex 'results' must be a JSON list")

    papers: list[Paper] = []
    for idx, entry in enumerate(results):
        if not isinstance(entry, dict):
            continue

        raw_title = entry.get("display_name")
        if not isinstance(raw_title, str):
            continue
        title = _normalize_whitespace(raw_title)
        abstract = _openalex_abstract(entry.get("abstract_inverted_index"))
        if not title or not abstract:
            continue

        work_key = _openalex_work_key(entry.get("id"), f"w-{idx}")
        paper_id = f"openalex:{work_key}"
        doi = _openalex_doi(entry.get("doi"))
        if not doi:
            doi = f"10.0000/openalex.{_sanitize_doi_suffix(work_key)}"

        authors: list[str] = []
        authorships = entry.get("authorships")
        if isinstance(authorships, list):
            for authorship in authorships:
                if not isinstance(authorship, dict):
                    continue
                author = authorship.get("author")
                if not isinstance(author, dict):
                    continue
                raw_name = author.get("display_name")
                if isinstance(raw_name, str):
                    cleaned_name = _normalize_whitespace(raw_name)
                    if cleaned_name:
                        authors.append(cleaned_name)
                if len(authors) >= _MAX_OPENALEX_AUTHORS:
                    break
        author_tuple = tuple(authors) if authors else ("Unknown",)

        venue = "OpenAlex"
        location = entry.get("primary_location")
        if isinstance(location, dict):
            source = location.get("source")
            if isinstance(source, dict):
                raw_venue = source.get("display_name")
                if isinstance(raw_venue, str) and raw_venue.strip():
                    venue = _normalize_whitespace(raw_venue)

        papers.append(
            _build_abstract_paper(
                paper_id=paper_id,
                doi=doi,
                title=title,
                authors=author_tuple,
                publication_year=_parse_year(entry.get("publication_year")),
                venue=venue,
                abstract=abstract,
                pub_types=_openalex_pub_types(entry.get("type")),
                cited_by_count=_parse_cited_by_count(entry.get("cited_by_count")),
            )
        )
    return papers


def _validate_query_and_limit(query: str, max_results: int) -> tuple[str, int]:
    cleaned_query = query.strip()
    if not cleaned_query:
        raise ValueError("query must be a non-empty string")
    if isinstance(max_results, bool) or not (1 <= max_results <= 100):
        raise ValueError(f"max_results must be between 1 and 100, got {max_results!r}")
    return cleaned_query, max_results


def fetch_arxiv_papers(
    query: str,
    max_results: int = 10,
    fetcher: Fetcher | None = None,
) -> list[Paper]:
    """Query the arXiv Atom API and parse results into Paper models."""
    cleaned_query, limit = _validate_query_and_limit(query, max_results)
    encoded_query = urllib.parse.quote_plus(cleaned_query)
    url = (
        "https://export.arxiv.org/api/query"
        f"?search_query=all:{encoded_query}&start=0&max_results={limit}"
    )
    active_fetcher = fetcher if fetcher is not None else default_https_fetcher
    return parse_arxiv_atom_xml(active_fetcher(url))


def fetch_europepmc_papers(
    query: str,
    max_results: int = 10,
    fetcher: Fetcher | None = None,
) -> list[Paper]:
    """Query the EuropePMC REST JSON API and parse results into Paper models."""
    cleaned_query, limit = _validate_query_and_limit(query, max_results)
    encoded_query = urllib.parse.quote_plus(cleaned_query)
    url = (
        "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
        f"?query={encoded_query}&resultType=core&format=json&pageSize={limit}"
    )
    active_fetcher = fetcher if fetcher is not None else default_https_fetcher
    return parse_europepmc_json(active_fetcher(url))


def fetch_openalex_papers(
    query: str,
    max_results: int = 10,
    fetcher: Fetcher | None = None,
) -> list[Paper]:
    """Query the OpenAlex ``/works`` API and parse results into Paper models."""
    cleaned_query, limit = _validate_query_and_limit(query, max_results)
    encoded_query = urllib.parse.quote_plus(cleaned_query)
    url = (
        f"{_OPENALEX_WORKS_URL}"
        f"?search={encoded_query}&per-page={limit}&page=1"
    )
    active_fetcher = fetcher if fetcher is not None else default_https_fetcher
    return parse_openalex_json(active_fetcher(url))


# ---------------------------------------------------------------------------
# EXP-C: paginated connector pulls with opaque resume cursors
# ---------------------------------------------------------------------------

_OPENSEARCH_NS = "http://a9.com/-/spec/opensearch/1.1/"


def _fetch_page_bytes(url: str, fetcher: Fetcher | None) -> bytes:
    active_fetcher = fetcher if fetcher is not None else default_https_fetcher
    try:
        return active_fetcher(url)
    except Exception as exc:
        raise ConnectorFetchError(
            f"Connector fetch failed: {type(exc).__name__}: {exc}"
        ) from exc


def _decode_cursor(cursor: str | None) -> int | None:
    """Decode an opaque non-negative integer page cursor (None → first page)."""
    if cursor is None:
        return None
    try:
        value = int(cursor.strip())
    except (AttributeError, ValueError) as exc:
        raise ValueError(f"Invalid connector cursor: {cursor!r}") from exc
    if value < 0:
        raise ValueError(f"Invalid connector cursor: {cursor!r}")
    return value


def _encode_cursor(value: int) -> str:
    return str(value)


def fetch_arxiv_page(
    query: str,
    *,
    cursor: str | None = None,
    page_size: int = 50,
    fetcher: Fetcher | None = None,
) -> ConnectorPage:
    """Fetch one arXiv Atom API page; ``cursor`` is the result offset."""
    cleaned_query, limit = _validate_query_and_limit(query, page_size)
    start = _decode_cursor(cursor)
    offset = start if start is not None else 0
    encoded_query = urllib.parse.quote_plus(cleaned_query)
    url = (
        "https://export.arxiv.org/api/query"
        f"?search_query=all:{encoded_query}&start={offset}&max_results={limit}"
    )
    payload = _fetch_page_bytes(url, fetcher)
    try:
        papers = parse_arxiv_atom_xml(payload)
    except ValueError as exc:
        raise ConnectorFetchError(f"Malformed arXiv feed: {exc}") from exc

    total_results: int | None = None
    try:
        root = ET.fromstring(payload)
        total_el = root.find(f"{{{_OPENSEARCH_NS}}}totalResults")
        if total_el is not None and total_el.text and total_el.text.strip().isdigit():
            total_results = int(total_el.text.strip())
    except ET.ParseError:
        total_results = None

    # The server paginates by entry offset: a full page means more may follow.
    # totalResults (when present) is authoritative; the short-page rule is the
    # fallback for feeds that omit it.
    if total_results is not None:
        has_more = offset + limit < total_results
    else:
        has_more = len(papers) == limit
    next_cursor = _encode_cursor(offset + limit) if has_more else None
    return ConnectorPage(papers=tuple(papers), next_cursor=next_cursor,
                         total_results=total_results)


def fetch_europepmc_page(
    query: str,
    *,
    cursor: str | None = None,
    page_size: int = 50,
    fetcher: Fetcher | None = None,
) -> ConnectorPage:
    """Fetch one EuropePMC REST page; ``cursor`` is the 1-based page number."""
    cleaned_query, limit = _validate_query_and_limit(query, page_size)
    page = _decode_cursor(cursor)
    page_number = (page if page is not None else 0) + 1
    encoded_query = urllib.parse.quote_plus(cleaned_query)
    url = (
        "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
        f"?query={encoded_query}&resultType=core&format=json"
        f"&pageSize={limit}&page={page_number}"
    )
    payload = _fetch_page_bytes(url, fetcher)
    try:
        papers = parse_europepmc_json(payload)
    except ValueError as exc:
        raise ConnectorFetchError(f"Malformed EuropePMC feed: {exc}") from exc

    total_results: int | None = None
    try:
        decoded: object = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        decoded = None
    if isinstance(decoded, dict):
        hit_count = decoded.get("hitCount")
        if isinstance(hit_count, int) and not isinstance(hit_count, bool):
            total_results = hit_count

    if total_results is not None:
        has_more = page_number * limit < total_results
    else:
        has_more = len(papers) == limit
    next_cursor = (
        _encode_cursor(page_number) if has_more else None
    )
    return ConnectorPage(papers=tuple(papers), next_cursor=next_cursor,
                         total_results=total_results)


def fetch_openalex_page(
    query: str,
    *,
    cursor: str | None = None,
    page_size: int = 50,
    fetcher: Fetcher | None = None,
) -> ConnectorPage:
    """Fetch one OpenAlex ``/works`` page; ``cursor`` is the 0-based page index."""
    cleaned_query, limit = _validate_query_and_limit(query, page_size)
    page_index = _decode_cursor(cursor)
    page_number = (page_index if page_index is not None else 0) + 1
    encoded_query = urllib.parse.quote_plus(cleaned_query)
    url = (
        f"{_OPENALEX_WORKS_URL}"
        f"?search={encoded_query}&per-page={limit}&page={page_number}"
    )
    payload = _fetch_page_bytes(url, fetcher)
    try:
        papers = parse_openalex_json(payload)
    except ValueError as exc:
        raise ConnectorFetchError(f"Malformed OpenAlex feed: {exc}") from exc

    total_results: int | None = None
    try:
        decoded: object = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        decoded = None
    if isinstance(decoded, dict):
        meta = decoded.get("meta")
        if isinstance(meta, dict):
            count = meta.get("count")
            if isinstance(count, int) and not isinstance(count, bool):
                total_results = count

    if total_results is not None:
        has_more = page_number * limit < total_results
    else:
        has_more = len(papers) == limit
    next_cursor = (
        _encode_cursor(page_number) if has_more else None
    )
    return ConnectorPage(papers=tuple(papers), next_cursor=next_cursor,
                         total_results=total_results)


_PAGE_FETCHERS: dict[str, Callable[..., ConnectorPage]] = {
    "arxiv": fetch_arxiv_page,
    "europepmc": fetch_europepmc_page,
    "openalex": fetch_openalex_page,
}


def iter_source_pages(
    source: str,
    query: str,
    *,
    resume_cursor: str | None = None,
    config: SourcePullConfig | None = None,
) -> Iterator[ConnectorPage]:
    """Yield connector pages for ``source``, honoring resume cursor, page
    bounds, and per-source rate politeness (sleep between fetches)."""
    fetch_page = _PAGE_FETCHERS.get(source)
    if fetch_page is None:
        raise ValueError(
            f"Unsupported connector source: {source!r}; "
            f"expected one of {sorted(_PAGE_FETCHERS)}"
        )
    cfg = config if config is not None else SourcePullConfig()
    sleeper = cfg.sleeper if cfg.sleeper is not None else time.sleep
    cursor = resume_cursor
    pages_fetched = 0
    first = True
    while True:
        if cfg.max_pages is not None and pages_fetched >= cfg.max_pages:
            return
        if not first and cfg.min_interval_seconds > 0:
            sleeper(cfg.min_interval_seconds)
        first = False
        page = fetch_page(
            query, cursor=cursor, page_size=cfg.page_size, fetcher=cfg.fetcher
        )
        pages_fetched += 1
        yield page
        if page.next_cursor is None:
            return
        cursor = page.next_cursor


# ---------------------------------------------------------------------------
# ADR-017: structured reference-DOI enrichment (EuropePMC fullTextXML)
# ---------------------------------------------------------------------------

_DOI_ID_TYPES = {"article-id", "pub-id"}
_DOI_PREFIX_RE = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", re.IGNORECASE)


def _localname(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


_XLink = "{http://www.w3.org/1999/xlink}href"


def _ref_doi_candidates(ref_el: ET.Element) -> Iterator[str]:
    """Yield DOI strings from structured citation identifiers in a <ref>.

    Two JATS forms appear in the wild: ``<article-id>``/``<pub-id>`` with
    ``pub-id-type="doi"`` text, and ``<ext-link ext-link-type="doi">``
    whose ``xlink:href`` carries the DOI. Both are structured fields —
    citation-string prose is deliberately not parsed.
    """
    for el in ref_el.iter():
        if el is ref_el:
            continue
        local = _localname(el.tag)
        if local in _DOI_ID_TYPES and el.get("pub-id-type") == "doi":
            yield (el.text or "").strip()
        elif local == "ext-link" and el.get("ext-link-type") == "doi":
            href = el.get(_XLink)
            if href:
                yield href.strip()


def parse_europepmc_fulltext_xml(xml_bytes: bytes) -> tuple[str, ...]:
    """Extract reference DOIs from a JATS fullTextXML payload.

    Only structured DOI identifiers inside ``<ref>`` entries count —
    ``article-id``/``pub-id`` text and ``ext-link-type="doi"`` hrefs, never
    citation-string prose. Returns deduplicated DOIs in document order;
    entries that don't match the DOI pattern are dropped.
    """
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise ValueError(f"Invalid EuropePMC fullTextXML: {exc}") from exc

    dois: list[str] = []
    seen: set[str] = set()
    for ref_el in root.iter():
        if _localname(ref_el.tag) != "ref":
            continue
        for raw in _ref_doi_candidates(ref_el):
            text = _DOI_PREFIX_RE.sub("", raw).strip()
            if DOI_PATTERN.match(text) and text.casefold() not in seen:
                seen.add(text.casefold())
                dois.append(text)
    return tuple(dois)


def fetch_europepmc_references(
    paper: Paper,
    fetcher: Fetcher | None = None,
) -> tuple[str, ...]:
    """Fetch a EuropePMC paper's structured reference DOIs via fullTextXML.

    Only papers with a PMCID identifier (``PMC…`` paper_id) have full text
    in EuropePMC; everything else returns empty — abstention, not guessing.
    """
    if not paper.paper_id.upper().startswith("PMC"):
        return ()
    url = (
        "https://www.ebi.ac.uk/europepmc/webservices/rest/"
        f"{paper.paper_id}/fullTextXML"
    )
    payload = _fetch_page_bytes(url, fetcher)
    try:
        return parse_europepmc_fulltext_xml(payload)
    except ValueError as exc:
        raise ConnectorFetchError(f"Malformed EuropePMC fullTextXML: {exc}") from exc


def enrich_reference_dois(
    papers: Sequence[Paper],
    fetcher: Fetcher | None = None,
) -> list[Paper]:
    """Return papers with ``reference_dois`` populated where available.

    Enrichment is best-effort per paper: a fetch/parse failure leaves the
    paper unchanged (empty ``reference_dois`` = source reports none), so a
    flaky full-text endpoint never blocks ingest. Non-PMCID papers pass
    through untouched.
    """
    enriched: list[Paper] = []
    for paper in papers:
        try:
            refs = fetch_europepmc_references(paper, fetcher)
        except ConnectorFetchError:
            refs = ()
        if refs:
            enriched.append(paper.model_copy(update={"reference_dois": refs}))
        else:
            enriched.append(paper)
    return enriched
