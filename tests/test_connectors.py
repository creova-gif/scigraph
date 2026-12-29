import io
import json
import socket
import urllib.request
from http.client import HTTPMessage
from types import TracebackType
from typing import Self

import pytest

from ingest import (
    fetch_arxiv_papers,
    fetch_europepmc_papers,
    fetch_openalex_papers,
    parse_arxiv_atom_xml,
    parse_europepmc_json,
    parse_openalex_json,
)
from ingest.connectors import (
    MAX_RESPONSE_BYTES,
    _NoRedirectHandler,
    _validate_https_url,
    default_https_fetcher,
    enrich_reference_dois,
    fetch_europepmc_references,
    parse_europepmc_fulltext_xml,
)
from scigraph.models import DoiProvenance, Paper, SectionKind

_SAMPLE_ARXIV_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"
      xmlns:arxiv="http://arxiv.org/schemas/atom">
  <entry>
    <id>http://arxiv.org/abs/2401.12345v2</id>
    <published>2024-01-15T12:00:00Z</published>
    <title>  Metformin   Reduces  Inflammation </title>
    <summary>  Metformin lowered IL-6 levels in adults (p = 0.002, n = 120). </summary>
    <author><name>Ada Lovelace</name></author>
    <author><name>Alan Turing</name></author>
    <arxiv:doi>10.1016/j.cell.2024.01.001</arxiv:doi>
    <arxiv:journal_ref>Cell 2024</arxiv:journal_ref>
  </entry>
  <entry>
    <id>http://arxiv.org/abs/2402.99999v1</id>
    <published>2023-11-01T00:00:00Z</published>
    <title>Fallback DOI Paper</title>
    <summary>No explicit DOI tag provided in this arXiv entry.</summary>
    <author><name>Grace Hopper</name></author>
  </entry>
  <entry>
    <id>http://arxiv.org/abs/2402.00000v1</id>
    <published>2024-02-01T00:00:00Z</published>
    <title>Missing Summary Entry</title>
  </entry>
</feed>
"""

_SAMPLE_EUROPEPMC_JSON = json.dumps(
    {
        "resultList": {
            "result": [
                {
                    "id": "38123456",
                    "pmcid": "PMC10987654",
                    "pmid": "38123456",
                    "doi": "10.1038/s41586-024-00001-1",
                    "title": "Sleep Deprivation Impairs Consolidation",
                    "authorString": "Rosalind Franklin, Maurice Wilkins",
                    "journalTitle": "Nature",
                    "pubYear": "2024",
                    "abstractText": "Acute sleep loss reduced recall accuracy (p < 0.01, n = 64).",
                },
                {
                    "id": "38123457",
                    "title": "Entry Without Abstract Should Be Skipped",
                    "authorString": "Jane Doe",
                    "pubYear": "2024",
                },
                {
                    "id": "38123458",
                    "title": "Fallback DOI EuropePMC Entry",
                    "abstractText": "Valid abstract without an explicit DOI field.",
                    "pubYear": "2022",
                },
            ]
        }
    }
).encode("utf-8")


class _FakeHttpResponse:
    def __init__(self, payload: bytes) -> None:
        self._payload = payload

    def read(self, amt: int | None = None) -> bytes:
        if amt is None:
            return self._payload
        return self._payload[:amt]

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        return None


def test_parse_arxiv_atom_xml_extracts_papers_and_fallback_doi() -> None:
    papers = parse_arxiv_atom_xml(_SAMPLE_ARXIV_XML)
    assert len(papers) == 2

    first = papers[0]
    assert first.paper_id == "arxiv:2401.12345v2"
    assert first.doi == "10.1016/j.cell.2024.01.001"
    assert first.title == "Metformin Reduces Inflammation"
    assert first.authors == ("Ada Lovelace", "Alan Turing")
    assert first.publication_year == 2024
    assert first.venue == "Cell 2024"
    assert len(first.sections) == 1
    sec = first.sections[0]
    assert sec.kind == SectionKind.ABSTRACT
    assert sec.heading == "Abstract"
    assert sec.start_char == 0
    assert sec.end_char == len(sec.text)
    assert first.full_text[sec.start_char : sec.end_char] == sec.text
    assert first.doi_provenance is DoiProvenance.CONNECTOR_METADATA
    assert first.doi not in first.full_text

    second = papers[1]
    assert second.doi == "10.48550/arXiv.2402.99999"
    assert second.publication_year == 2023
    assert second.venue == "arXiv"
    assert second.authors == ("Grace Hopper",)


def test_parse_arxiv_atom_xml_rejects_malformed_xml() -> None:
    with pytest.raises(ValueError, match="Invalid arXiv Atom XML"):
        parse_arxiv_atom_xml(b"<feed><unclosed></feed>")


def test_parse_europepmc_json_extracts_and_skips_incomplete() -> None:
    papers = parse_europepmc_json(_SAMPLE_EUROPEPMC_JSON)
    assert len(papers) == 2

    first = papers[0]
    assert first.paper_id == "PMC10987654"
    assert first.doi == "10.1038/s41586-024-00001-1"
    assert first.title == "Sleep Deprivation Impairs Consolidation"
    assert first.authors == ("Rosalind Franklin", "Maurice Wilkins")
    assert first.venue == "Nature"
    assert first.publication_year == 2024
    assert len(first.sections) == 1
    sec = first.sections[0]
    assert sec.kind == SectionKind.ABSTRACT
    assert first.full_text[sec.start_char : sec.end_char] == sec.text
    assert first.doi_provenance is DoiProvenance.CONNECTOR_METADATA
    assert first.doi not in first.full_text

    second = papers[1]
    assert second.paper_id == "38123458"
    assert second.doi == "10.0000/epmc.38123458"
    assert second.doi_provenance is DoiProvenance.FABRICATED
    assert second.publication_year == 2022
    assert second.authors == ("Unknown",)
    assert second.venue == "EuropePMC"


def test_parse_europepmc_json_captures_cited_by_count_and_pub_types() -> None:
    """EXP-E: EuropePMC citation count and pubType labels feed evidence weighting."""
    payload = json.dumps(
        {
            "resultList": {
                "result": [
                    {
                        "id": "99900001",
                        "doi": "10.1234/rct.1",
                        "title": "Trial Paper",
                        "authorString": "A. Author",
                        "journalTitle": "J Trials",
                        "pubYear": "2023",
                        "abstractText": "Randomized trial result (p < 0.01, n = 200).",
                        "citedByCount": 57,
                        "pubTypeList": {
                            "pubType": [
                                "Randomized Controlled Trial",
                                "Journal Article",
                            ]
                        },
                    },
                    {
                        "id": "99900002",
                        "doi": "10.1234/nocount.2",
                        "title": "Uncited Paper",
                        "abstractText": "Observation without citation metadata.",
                        "pubYear": "2022",
                        "citedByCount": "not-a-number",
                        "pubTypeList": {"pubType": "not-a-list"},
                    },
                ]
            }
        }
    ).encode("utf-8")

    papers = parse_europepmc_json(payload)
    assert len(papers) == 2

    trial = papers[0]
    assert trial.cited_by_count == 57
    assert trial.pub_types == (
        "Randomized Controlled Trial",
        "Journal Article",
    )

    uncited = papers[1]
    # Invalid citedByCount → unknown (None), not zero; malformed pubTypeList
    # → empty (neutral study-design signal).
    assert uncited.cited_by_count is None
    assert uncited.pub_types == ()

    # Missing fields entirely stay neutral too.
    bare = json.dumps(
        {
            "resultList": {
                "result": [
                    {
                        "id": "99900003",
                        "title": "Bare Paper",
                        "abstractText": "No metadata fields at all.",
                        "pubYear": "2021",
                    }
                ]
            }
        }
    ).encode("utf-8")
    bare_papers = parse_europepmc_json(bare)
    assert bare_papers[0].cited_by_count is None
    assert bare_papers[0].pub_types == ()


def test_parse_europepmc_json_rejects_invalid_json() -> None:
    with pytest.raises(ValueError, match="Invalid EuropePMC JSON"):
        parse_europepmc_json(b"{not-valid-json")


_SAMPLE_OPENALEX_JSON = json.dumps(
    {
        "meta": {"count": 2, "page": 1, "per_page": 25},
        "results": [
            {
                "id": "https://openalex.org/W123456789",
                "doi": "https://doi.org/10.1234/openalex.study",
                "display_name": "  Metformin   Reduces Inflammation  ",
                "publication_year": 2024,
                "type": "article",
                "cited_by_count": 17,
                "authorships": [
                    {"author": {"display_name": "Ada Lovelace"}},
                    {"author": {"display_name": "Alan Turing"}},
                ],
                "primary_location": {"source": {"display_name": "Nature"}},
                "abstract_inverted_index": {
                    "Metformin": [0],
                    "lowered": [1],
                    "IL-6": [2],
                    "levels": [3],
                    "(p": [4],
                    "=": [5, 8],
                    "0.002,": [6],
                    "n": [7],
                    "120).": [9],
                },
            },
            {
                "id": "https://openalex.org/W999",
                "display_name": "No abstract work",
                "publication_year": 2020,
            },
            {
                "id": "https://openalex.org/W555",
                "display_name": "Fallback DOI Work",
                "publication_year": 2022,
                "type": "review",
                "authorships": [{"author": {"display_name": "Grace Hopper"}}],
                "abstract_inverted_index": {"Valid": [0], "abstract.": [1]},
            },
        ],
    }
).encode("utf-8")


def test_parse_openalex_json_extracts_papers() -> None:
    papers = parse_openalex_json(_SAMPLE_OPENALEX_JSON)
    # The abstract-less work is skipped, matching the other connectors'
    # no-abstract rule.
    assert len(papers) == 2

    study = papers[0]
    assert study.paper_id == "openalex:W123456789"
    assert study.doi == "10.1234/openalex.study"
    assert study.doi_provenance == DoiProvenance.CONNECTOR_METADATA
    assert study.title == "Metformin Reduces Inflammation"
    assert study.authors == ("Ada Lovelace", "Alan Turing")
    assert study.publication_year == 2024
    assert study.venue == "Nature"
    assert study.sections[0].text == (
        "Metformin lowered IL-6 levels (p = 0.002, n = 120)."
    )
    assert study.full_text.startswith(study.sections[0].text)
    assert study.pub_types == ("article",)
    assert study.cited_by_count == 17

    fallback = papers[1]
    # Works without a usable DOI get a deterministic connector DOI derived
    # from the OpenAlex work key.
    assert fallback.doi == "10.0000/openalex.W555"
    assert fallback.authors == ("Grace Hopper",)
    assert fallback.venue == "OpenAlex"
    assert fallback.pub_types == ("review",)
    assert fallback.cited_by_count is None


def test_parse_openalex_json_tolerates_malformed_entries() -> None:
    payload = json.dumps(
        {
            "results": [
                "not-a-dict",
                {"id": "https://openalex.org/W1"},  # no display_name
                {
                    "id": "https://openalex.org/W2",
                    "display_name": "Title only, no abstract",
                },
                {
                    "id": "https://openalex.org/W3",
                    "display_name": "Abstract with bad index",
                    "abstract_inverted_index": {
                        "ok": "not-a-list",
                        "also-bad": {"nested": True},
                    },
                },
            ]
        }
    ).encode("utf-8")
    assert parse_openalex_json(payload) == []


def test_parse_openalex_json_rejects_invalid_json() -> None:
    with pytest.raises(ValueError, match="Invalid OpenAlex JSON"):
        parse_openalex_json(b"{not-valid-json")

    with pytest.raises(ValueError, match="must be a JSON object"):
        parse_openalex_json(b"[1, 2, 3]")

    with pytest.raises(ValueError, match="'results' must be a JSON list"):
        parse_openalex_json(b'{"results": {"not": "a list"}}')


def test_fetch_arxiv_papers_uses_mock_fetcher_and_encodes_query() -> None:
    seen_urls: list[str] = []

    def mock_fetcher(url: str) -> bytes:
        seen_urls.append(url)
        return _SAMPLE_ARXIV_XML

    papers = fetch_arxiv_papers("metformin & IL-6", max_results=5, fetcher=mock_fetcher)
    assert len(papers) == 2
    assert len(seen_urls) == 1
    assert seen_urls[0] == (
        "https://export.arxiv.org/api/query"
        "?search_query=all:metformin+%26+IL-6&start=0&max_results=5"
    )


def test_fetch_europepmc_papers_uses_mock_fetcher_and_encodes_query() -> None:
    seen_urls: list[str] = []

    def mock_fetcher(url: str) -> bytes:
        seen_urls.append(url)
        return _SAMPLE_EUROPEPMC_JSON

    papers = fetch_europepmc_papers("sleep deprivation", max_results=12, fetcher=mock_fetcher)
    assert len(papers) == 2
    assert len(seen_urls) == 1
    assert seen_urls[0] == (
        "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
        "?query=sleep+deprivation&resultType=core&format=json&pageSize=12"
    )


def test_fetch_openalex_papers_uses_mock_fetcher_and_encodes_query() -> None:
    seen_urls: list[str] = []

    def mock_fetcher(url: str) -> bytes:
        seen_urls.append(url)
        return _SAMPLE_OPENALEX_JSON

    papers = fetch_openalex_papers("sleep deprivation", max_results=12, fetcher=mock_fetcher)
    assert len(papers) == 2
    assert seen_urls == [
        "https://api.openalex.org/works"
        "?search=sleep+deprivation&per-page=12&page=1"
    ]


@pytest.mark.parametrize("bad_max", [0, -5, 101, True])
def test_fetch_rejects_out_of_bounds_max_results(bad_max: int) -> None:
    def unused_fetcher(url: str) -> bytes:
        raise AssertionError(f"Fetcher should not be called: {url}")

    with pytest.raises(ValueError, match="max_results"):
        fetch_arxiv_papers("metformin", max_results=bad_max, fetcher=unused_fetcher)
    with pytest.raises(ValueError, match="max_results"):
        fetch_europepmc_papers("metformin", max_results=bad_max, fetcher=unused_fetcher)
    with pytest.raises(ValueError, match="max_results"):
        fetch_openalex_papers("metformin", max_results=bad_max, fetcher=unused_fetcher)


def test_fetch_rejects_empty_query() -> None:
    def unused_fetcher(url: str) -> bytes:
        raise AssertionError(f"Fetcher should not be called: {url}")

    with pytest.raises(ValueError, match="query"):
        fetch_arxiv_papers("   ", fetcher=unused_fetcher)
    with pytest.raises(ValueError, match="query"):
        fetch_europepmc_papers("", fetcher=unused_fetcher)
    with pytest.raises(ValueError, match="query"):
        fetch_openalex_papers("  ", fetcher=unused_fetcher)


@pytest.mark.parametrize(
    "unsafe_url",
    [
        "http://export.arxiv.org/api/query",
        "file:///etc/passwd",
        "https://localhost/api",
        "https://127.0.0.1/api",
        "https://[::1]/api",
        "https://169.254.169.254/latest/meta-data",
        "https://10.0.0.1/internal",
        "https:///missing-host",
    ],
)
def test_validate_https_url_rejects_ssrf_targets(unsafe_url: str) -> None:
    with pytest.raises(ValueError):
        _validate_https_url(unsafe_url)


def test_validate_https_url_accepts_public_https() -> None:
    url = "https://export.arxiv.org/api/query?search_query=all:test"
    assert _validate_https_url(url) == url


type _AddrInfoList = list[
    tuple[socket.AddressFamily, socket.SocketKind, int, str, tuple[str, int]]
]


class _FakeOpener:
    def __init__(self, payload: bytes) -> None:
        self._payload = payload

    def open(
        self,
        fullurl: str | urllib.request.Request,
        timeout: float = 15.0,
    ) -> _FakeHttpResponse:
        return _FakeHttpResponse(self._payload)


def _fake_addrinfo(ip: str) -> _AddrInfoList:
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0))]


def test_default_https_fetcher_enforces_max_response_bytes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    oversized = b"x" * (MAX_RESPONSE_BYTES + 1)
    handlers_used: list[object] = []

    def fake_getaddrinfo(host: str, port: object) -> _AddrInfoList:
        return _fake_addrinfo("93.184.216.34")

    def fake_build_opener(*handlers: object) -> _FakeOpener:
        handlers_used.extend(handlers)
        return _FakeOpener(oversized)

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(urllib.request, "build_opener", fake_build_opener)

    with pytest.raises(ValueError, match="exceeded maximum size"):
        default_https_fetcher("https://export.arxiv.org/api/query")
    assert _NoRedirectHandler in handlers_used


def test_default_https_fetcher_returns_bounded_bytes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    expected = b"<feed/>"
    handlers_used: list[object] = []

    def fake_getaddrinfo(host: str, port: object) -> _AddrInfoList:
        return _fake_addrinfo("93.184.216.34")

    def fake_build_opener(*handlers: object) -> _FakeOpener:
        handlers_used.extend(handlers)
        return _FakeOpener(expected)

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(urllib.request, "build_opener", fake_build_opener)

    assert default_https_fetcher("https://export.arxiv.org/api/query") == expected
    assert _NoRedirectHandler in handlers_used


@pytest.mark.parametrize("resolved_ip", ["169.254.169.254", "127.0.0.1"])
def test_default_https_fetcher_blocks_private_dns_resolution(
    monkeypatch: pytest.MonkeyPatch,
    resolved_ip: str,
) -> None:
    def fake_getaddrinfo(host: str, port: object) -> _AddrInfoList:
        return _fake_addrinfo(resolved_ip)

    def fail_build_opener(*handlers: object) -> _FakeOpener:
        raise AssertionError("build_opener should not be called when DNS resolves to unsafe IP")

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(urllib.request, "build_opener", fail_build_opener)

    with pytest.raises(ValueError, match="non-public IP"):
        default_https_fetcher("https://public.example.org/api/query")


def test_default_https_fetcher_handles_dns_oserror_cleanly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def failing_getaddrinfo(host: str, port: object) -> _AddrInfoList:
        raise socket.gaierror("Name or service not known")

    monkeypatch.setattr(socket, "getaddrinfo", failing_getaddrinfo)

    with pytest.raises(ValueError, match="DNS resolution failed"):
        default_https_fetcher("https://nonexistent.example.org/api/query")


def test_no_redirect_handler_blocks_302_redirects() -> None:
    handler = _NoRedirectHandler()
    req = urllib.request.Request("https://export.arxiv.org/api/query")
    headers = HTTPMessage()
    headers["Location"] = "https://127.0.0.1/admin"

    with pytest.raises(ValueError, match="HTTP redirects are blocked by SSRF policy"):
        handler.http_error_302(req, io.BytesIO(b""), 302, "Found", headers)


def test_fetch_papers_propagate_transport_errors_unchanged() -> None:
    """Connector contract: transport failures (HTTP 429, unreachable host)
    propagate to the caller unchanged — rescue lives at the caller layer."""

    def rate_limited(url: str) -> bytes:
        raise urllib.error.HTTPError(
            url, 429, "Too Many Requests", HTTPMessage(), None
        )

    def unreachable(url: str) -> bytes:
        raise urllib.error.URLError("connection refused")

    for fetch in (fetch_arxiv_papers, fetch_europepmc_papers):
        with pytest.raises(urllib.error.HTTPError):
            fetch("metformin", fetcher=rate_limited)
        with pytest.raises(urllib.error.URLError):
            fetch("metformin", fetcher=unreachable)


def test_fetch_papers_malformed_feed_raises_value_error() -> None:
    """Malformed feed payloads surface as ValueError parse failures."""
    def garbage(url: str) -> bytes:
        return b"this is neither Atom XML nor JSON"

    with pytest.raises(ValueError, match="Invalid arXiv Atom XML"):
        fetch_arxiv_papers("metformin", fetcher=garbage)
    with pytest.raises(ValueError, match="Invalid EuropePMC JSON"):
        fetch_europepmc_papers("metformin", fetcher=garbage)


# ---------------------------------------------------------------------------
# ADR-017: reference-DOI enrichment (fullTextXML)
# ---------------------------------------------------------------------------

_SAMPLE_FULLTEXT_XML = b"""<?xml version="1.0"?>
<article xmlns="http://jats.nlm.nih.gov">
  <back>
    <ref-list>
      <ref id="r1">
        <element-citation publication-type="journal">
          <article-id pub-id-type="doi">10.1234/target.paper</article-id>
          <article-title>Target study</article-title>
        </element-citation>
      </ref>
      <ref id="r2">
        <mixed-citation>
          <named-content content-type="citation-string">
            A study. doi: 10.5678/other.work
          </named-content>
          <ext-link xmlns:xlink="http://www.w3.org/1999/xlink" ext-link-type="doi"
                    xlink:href="10.5678/other.work"/>
          <ext-link xmlns:xlink="http://www.w3.org/1999/xlink" ext-link-type="pmid"
                    xlink:href="987654"/>
        </mixed-citation>
      </ref>
      <ref id="r3">
        <element-citation publication-type="book">
          <article-title>No DOI here</article-title>
        </element-citation>
      </ref>
      <ref id="r4">
        <element-citation publication-type="journal">
          <article-id pub-id-type="doi">10.1234/target.paper</article-id>
        </element-citation>
      </ref>
      <ref id="r5">
        <element-citation publication-type="journal">
          <article-id pub-id-type="pmid">12345678</article-id>
        </element-citation>
      </ref>
    </ref-list>
  </back>
</article>
"""


def test_parse_europepmc_fulltext_xml_extracts_unique_dois() -> None:
    dois = parse_europepmc_fulltext_xml(_SAMPLE_FULLTEXT_XML)
    assert dois == ("10.1234/target.paper", "10.5678/other.work")


def test_parse_europepmc_fulltext_xml_rejects_malformed() -> None:
    with pytest.raises(ValueError):
        parse_europepmc_fulltext_xml(b"<not-closed")


def test_fetch_europepmc_references_only_for_pmcid() -> None:
    non_pmc = Paper(
        paper_id="12345",
        doi="10.1234/x.1",
        title="T",
        authors=("A",),
        publication_year=2024,
        venue="V",
        full_text="body",
    )
    assert fetch_europepmc_references(non_pmc) == ()


def test_fetch_europepmc_references_fetches_and_parses() -> None:
    paper = Paper(
        paper_id="PMC123456",
        doi="10.1234/x.2",
        title="T",
        authors=("A",),
        publication_year=2024,
        venue="V",
        full_text="body",
    )
    urls: list[str] = []

    def mock_fetcher(url: str) -> bytes:
        urls.append(url)
        return _SAMPLE_FULLTEXT_XML

    refs = fetch_europepmc_references(paper, fetcher=mock_fetcher)
    assert refs == ("10.1234/target.paper", "10.5678/other.work")
    assert urls == [
        "https://www.ebi.ac.uk/europepmc/webservices/rest/PMC123456/fullTextXML"
    ]


def test_enrich_reference_dois_best_effort() -> None:
    pmc_paper = Paper(
        paper_id="PMC999",
        doi="10.1234/x.3",
        title="T",
        authors=("A",),
        publication_year=2024,
        venue="V",
        full_text="body",
    )
    plain_paper = Paper(
        paper_id="12345",
        doi="10.1234/x.4",
        title="T2",
        authors=("B",),
        publication_year=2024,
        venue="V",
        full_text="body",
    )

    def flaky_fetcher(url: str) -> bytes:
        raise OSError("network down")

    enriched = enrich_reference_dois([pmc_paper, plain_paper], fetcher=flaky_fetcher)
    assert enriched[0].reference_dois == ()
    assert enriched[1].reference_dois == ()

    def ok_fetcher(url: str) -> bytes:
        return _SAMPLE_FULLTEXT_XML

    enriched = enrich_reference_dois([pmc_paper], fetcher=ok_fetcher)
    assert enriched[0].reference_dois == (
        "10.1234/target.paper",
        "10.5678/other.work",
    )
