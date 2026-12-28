"""EXP-A: injectable claim-extraction providers behind the verbatim gate (D3/D10/D12).

A ``ClaimExtractor`` *proposes* :class:`ClaimProposal` candidates; it never
admits anything. Every proposal must survive deterministic span resolution
(``verbatim_text`` located verbatim in ``paper.full_text``) and the
strengthened ``verify_claim_verbatim`` lexical gate before it can enter the
graph — the LLM is upstream of the moat, not inside it.

Provider seam mirrors the connector ``fetcher=`` pattern: callers inject a
provider, tests inject recorded fixtures, and no test ever makes a live call.

Data-egress policy (D12, fail-closed opt-in): providers declare
``egress_class`` — ``"local"`` (on-device / loopback, e.g. Ollama) or
``"external"`` (third-party API). External providers additionally require a
per-workspace opt-in recorded via ``WorkspaceManager.set_llm_egress_opt_in``;
absent opt-in the workspace ingest path raises ``PermissionError`` and the
caller falls back to a local provider or the regex extractor. Regulated R&D
must never ship corpus text to third parties by default.

Dependency policy (D10): the interface, fixture provider, span resolution,
and prompt/parse/repair machinery are stdlib + pydantic only. The concrete
``OpenAICompatExtractor`` needs the optional ``openai`` SDK —
``pip install 'axiom-scigraph[llm]'`` — loaded lazily so core installs never pay
for it.
"""

from __future__ import annotations

import importlib
import json
import time
import urllib.parse
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import ModuleType
from typing import Any, Literal, Protocol

from ingest.extractor import claim_content_id, resolve_section_for_offset
from scigraph.models import (
    ClaimProposal,
    ClaimVerificationResult,
    EvidenceSpan,
    Paper,
    ReviewStagingItem,
    ScientificClaim,
    VerificationFailureReason,
)
from scigraph.net_guard import is_non_public_ip, validate_public_https_url

EgressClass = Literal["local", "external"]
"""Where proposal text flows: ``local`` stays on-device/loopback; ``external``
ships corpus spans to a third-party API and requires workspace opt-in (D12)."""

LLM_EXTRA_HINT = "pip install 'axiom-scigraph[llm]'"
"""Install hint embedded in the ImportError raised when the SDK is absent."""


class LlmExtraMissingError(ImportError):
    """Raised when the optional ``openai`` SDK (``axiom-scigraph[llm]``) is absent."""


def require_llm_sdk() -> ModuleType:
    """Import the ``openai`` SDK or raise ImportError naming ``axiom-scigraph[llm]``."""
    try:
        return importlib.import_module("openai")
    except ImportError as exc:
        raise LlmExtraMissingError(
            "The 'openai' optional dependency is not installed. "
            f"Install it with: {LLM_EXTRA_HINT}"
        ) from exc


class ProviderTimeoutError(ValueError):
    """A provider exceeded the per-run ``ExtractionBudget.timeout_seconds``."""


class ExtractionBudgetError(ValueError):
    """A provider violated the per-run ``ExtractionBudget`` (claim cap)."""


@dataclass(frozen=True)
class ExtractionBudget:
    """Per-run provider caps: max proposals accepted and wall-clock timeout.

    ``timeout_seconds`` is enforced two ways: concrete providers that accept a
    timeout (e.g. the OpenAI SDK) receive it directly, and
    :func:`collect_proposals` re-checks elapsed time after ``propose`` returns
    so a non-compliant provider cannot silently overrun the batch.
    """

    max_claims: int = 32
    timeout_seconds: float = 60.0


class ClaimExtractor(Protocol):
    """Provider seam (same pattern as connector ``fetcher=``).

    Implementations own prompt construction, transport, JSON parsing, and
    repair-retry — the seam is not a pass-through to provider internals.
    ``propose`` must be deterministic for a given ``paper`` when backed by
    recorded fixtures so benchmark/eval reruns never drift.
    """

    egress_class: EgressClass

    def propose(self, paper: Paper) -> Sequence[ClaimProposal]: ...


# ---------------------------------------------------------------------------
# Deterministic providers (stdlib-only; safe on every install)
# ---------------------------------------------------------------------------


class FixtureClaimExtractor:
    """Recorded-fixture provider: proposals keyed by ``paper_id``.

    This is the deterministic eval/benchmark seam — it replays captured
    provider output verbatim and never touches the network. ``egress_class``
    is ``local``: fixture replay sends nothing anywhere.
    """

    egress_class: EgressClass = "local"

    def __init__(
        self,
        proposals: Mapping[str, Sequence[ClaimProposal]] | None = None,
        *,
        default: Sequence[ClaimProposal] = (),
    ) -> None:
        self._proposals = dict(proposals or {})
        self._default = tuple(default)

    def propose(self, paper: Paper) -> Sequence[ClaimProposal]:
        return self._proposals.get(paper.paper_id, self._default)


# ---------------------------------------------------------------------------
# Proposal -> claim resolution (deterministic span offsets + content-hash IDs)
# ---------------------------------------------------------------------------


# (proposal index, proposal, resolved span start or None, pre-gate reject
# reason or None when the span resolved uniquely)
_ProposalEntry = tuple[int, ClaimProposal, int | None, VerificationFailureReason | None]


def _proposal_signature(proposal: ClaimProposal) -> tuple[str, ...]:
    ct = proposal.claim_tuple
    return (
        *ct.normalized_key(),
        ct.direction.value,
        ct.comparator.strip().casefold(),
    )


def _locate_verbatim(paper: Paper, verbatim_text: str) -> tuple[int, ...]:
    """All start offsets of ``verbatim_text`` in ``paper.full_text``."""
    starts: list[int] = []
    pos = paper.full_text.find(verbatim_text)
    while pos != -1:
        starts.append(pos)
        pos = paper.full_text.find(verbatim_text, pos + 1)
    return tuple(starts)


@dataclass(frozen=True)
class ExtractionOutcome:
    """Result of running a provider over one paper: admissible claims plus
    pre-gate rejections and staging items for the workspace review queue."""

    claims: tuple[ScientificClaim, ...]
    rejections: tuple[ClaimVerificationResult, ...]
    review_items: tuple[ReviewStagingItem, ...]


def _reject_result(
    paper: Paper, claim_id: str, reason: VerificationFailureReason
) -> ClaimVerificationResult:
    return ClaimVerificationResult(
        claim_id=claim_id,
        paper_id=paper.paper_id,
        verified=False,
        failures=(reason,),
    )


def claims_from_proposals(
    paper: Paper,
    proposals: Sequence[ClaimProposal],
) -> ExtractionOutcome:
    """Resolve provider proposals into claims + pre-gate rejections.

    Span resolution is deterministic: ``verbatim_text`` must occur exactly
    once in ``full_text``. Zero occurrences -> ``span_not_found``; more than
    one -> ``span_ambiguous``. Both are staged to ``needs_review`` — an
    ambiguous span means the deterministic layer cannot prove *which*
    occurrence the proposal meant, so nothing is admitted. Proposals that
    resolve to an identical (signature, span) as an earlier proposal are
    rejected ``span_ambiguous`` as duplicates. Claim IDs reuse the EXP-C/T2
    content-hash scheme (``paper_id + normalized tuple + ordinal``); the
    ordinal ranks identical-signature claims by span start so IDs are stable
    across re-extraction and independent of provider ordering.
    """
    rejections: list[ClaimVerificationResult] = []
    review_items: list[ReviewStagingItem] = []
    seen_spans: set[tuple[tuple[str, ...], int]] = set()

    # (proposal index, proposal, resolved start or None, pre-gate reason)
    entries: list[_ProposalEntry] = []
    for idx, proposal in enumerate(proposals):
        starts = _locate_verbatim(paper, proposal.verbatim_text)
        if len(starts) == 0:
            entries.append((idx, proposal, None, VerificationFailureReason.SPAN_NOT_FOUND))
        elif len(starts) > 1:
            entries.append((idx, proposal, None, VerificationFailureReason.SPAN_AMBIGUOUS))
        else:
            start = starts[0]
            span_key = (_proposal_signature(proposal), start)
            if span_key in seen_spans:
                entries.append(
                    (idx, proposal, None, VerificationFailureReason.SPAN_AMBIGUOUS)
                )
            else:
                seen_spans.add(span_key)
                entries.append((idx, proposal, start, None))

    # Ordinal assignment: within each normalized-signature group, rank by
    # (span start or +inf, proposal index) so IDs never depend on provider
    # ordering and unresolved duplicates still get deterministic IDs.
    groups: dict[tuple[str, ...], list[_ProposalEntry]] = {}
    for entry in entries:
        groups.setdefault(_proposal_signature(entry[1]), []).append(entry)

    claims: list[ScientificClaim] = []
    for group in groups.values():
        ranked = sorted(
            group,
            key=lambda e: (
                e[2] if e[2] is not None else 1 << 62,
                e[0],
            ),
        )
        for ordinal, (_idx, proposal, span_start, pre_reason) in enumerate(ranked):
            claim_id = claim_content_id(
                paper.paper_id, proposal.claim_tuple, ordinal
            )
            if pre_reason is not None or span_start is None:
                reason = pre_reason or VerificationFailureReason.SPAN_NOT_FOUND
                rejections.append(_reject_result(paper, claim_id, reason))
                detail = (
                    "verbatim_text not found in paper.full_text"
                    if reason is VerificationFailureReason.SPAN_NOT_FOUND
                    else "verbatim_text matches multiple offsets or a duplicate proposal"
                )
                review_items.append(
                    ReviewStagingItem(
                        paper_id=paper.paper_id,
                        claim_id=claim_id,
                        reason=reason,
                        verbatim_text=proposal.verbatim_text,
                        detail=detail,
                    )
                )
                continue
            end = span_start + len(proposal.verbatim_text)
            claims.append(
                ScientificClaim(
                    claim_id=claim_id,
                    paper_id=paper.paper_id,
                    doi=paper.doi,
                    claim_tuple=proposal.claim_tuple,
                    statistics=proposal.statistics,
                    evidence_span=EvidenceSpan(
                        section=resolve_section_for_offset(paper, start),
                        start_char=span_start,
                        end_char=end,
                        verbatim_text=proposal.verbatim_text,
                    ),
                )
            )

    claims.sort(key=lambda c: c.evidence_span.start_char)
    return ExtractionOutcome(
        claims=tuple(claims),
        rejections=tuple(rejections),
        review_items=tuple(review_items),
    )


def collect_proposals(
    paper: Paper,
    extractor: ClaimExtractor,
    budget: ExtractionBudget | None = None,
) -> tuple[ClaimProposal, ...]:
    """Run a provider under the per-run budget and return its proposals."""
    cap = budget or ExtractionBudget()
    started = time.monotonic()
    proposals = tuple(extractor.propose(paper))
    elapsed = time.monotonic() - started
    if cap.timeout_seconds is not None and elapsed > cap.timeout_seconds:
        raise ProviderTimeoutError(
            f"Claim extractor for paper '{paper.paper_id}' exceeded "
            f"timeout_seconds={cap.timeout_seconds} ({elapsed:.3f}s elapsed)"
        )
    if len(proposals) > cap.max_claims:
        raise ExtractionBudgetError(
            f"Claim extractor for paper '{paper.paper_id}' returned "
            f"{len(proposals)} proposals; budget max_claims={cap.max_claims}"
        )
    return proposals


def extract_claims(
    paper: Paper,
    *,
    extractor: ClaimExtractor,
    budget: ExtractionBudget | None = None,
) -> ExtractionOutcome:
    """Provider path: propose -> resolve spans -> return claims + pre-gate
    rejections. Feed ``outcome.claims``/``outcome.rejections``/
    ``outcome.review_items`` into :func:`ingest.verifier.verify_paper_claims`."""
    proposals = collect_proposals(paper, extractor, budget)
    return claims_from_proposals(paper, proposals)


# ---------------------------------------------------------------------------
# JSON chat provider base + OpenAI-compatible concrete provider (D10 extra)
# ---------------------------------------------------------------------------

_EXTRACTION_PROMPT = """\
Extract every statistical claim from the paper text below as JSON.

Return ONLY a JSON object of the form:
{{"claims": [{{"claim_tuple": {{"intervention": str, "condition": str,
  "outcome": str, "direction": "increases"|"decreases"|"no_effect",
  "comparator": str}},
  "statistics": {{"p_operator": "<"|"<="|"="|">=", "p_value": float,
  "p_value_raw": str, "sample_size": int, "sample_size_raw": str,
  "effect_size_raw": str|null}},
  "verbatim_text": str}}]}}

Rules (a deterministic verifier will reject anything that violates them):
- verbatim_text MUST be an exact substring of the paper text, copied
  character-for-character, long enough to contain the intervention,
  condition, outcome, direction cue, comparator, and the p/n statistics.
- p_value_raw / sample_size_raw MUST be the exact raw tokens from the text
  INCLUDING their labels (e.g. "p < 0.05", "n = 120", "P = 0.032");
  p_value/sample_size are their parsed values. Never emit a bare number
  like "13" for sample_size_raw — copy the full token as written.
- direction MUST be exactly one of "increases", "decreases", "no_effect"
  — never "associated with", "higher", or any other phrasing.
- comparator MUST be a non-empty string naming the comparison arm
  (e.g. "placebo", "control"); omit the key entirely if the paper does
  not name one — never emit null.
- statistics are REQUIRED for every claim: only emit a claim when the
  text reports BOTH a p-value (or equivalent test statistic with its
  operator) AND a sample size verbatim. Claims without reported
  statistics are not representable — omit them entirely.
- Only emit claims backed by reported statistics; omit narrative-only
  statements. If no statistical claims exist, return {{"claims": []}}.

Paper text:
{paper_text}
"""


class ProviderResponseError(ValueError):
    """A provider returned output that could not be parsed into proposals."""


class ProviderTransportError(ValueError):
    """The provider transport/request itself failed (network, HTTP, SDK).

    Distinct from :class:`ProviderResponseError` on purpose: a transport
    failure must NOT trigger ``JsonChatExtractor``'s JSON repair-retry —
    resending a "fix your JSON" prompt cannot fix a dead endpoint, and the
    error is not a response-parsing problem.
    """


_CLAIM_TUPLE_FIELDS = frozenset(
    {"intervention", "condition", "outcome", "direction", "comparator"}
)
_STATISTICS_FIELDS = frozenset(
    {
        "p_operator",
        "p_value",
        "p_value_raw",
        "sample_size",
        "sample_size_raw",
        "effect_size_raw",
    }
)


def _nest_flat_proposal(raw: dict[str, Any]) -> dict[str, Any]:
    """Map the flat claim shape onto ``ClaimProposal``'s nested schema.

    Tolerated because weaker local models (and the pre-fix prompt) emit
    ``{"intervention": ..., "p_value": ..., "verbatim_text": ...}`` flat.
    Nested payloads pass through untouched; anything else still fails
    pydantic validation with the same error surface.
    """
    if "claim_tuple" in raw or "statistics" in raw:
        return raw
    return {
        "claim_tuple": {
            key: raw[key] for key in _CLAIM_TUPLE_FIELDS if key in raw
        },
        "statistics": {
            key: raw[key] for key in _STATISTICS_FIELDS if key in raw
        },
        "verbatim_text": raw.get("verbatim_text"),
    }


def _parse_proposals_payload(payload: str, paper_id: str) -> tuple[ClaimProposal, ...]:
    try:
        data = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise ProviderResponseError(
            f"Provider output for paper '{paper_id}' is not valid JSON: {exc}"
        ) from exc
    raw_claims = data.get("claims") if isinstance(data, dict) else None
    if not isinstance(raw_claims, list):
        raise ProviderResponseError(
            f"Provider output for paper '{paper_id}' lacks a 'claims' list"
        )
    proposals: list[ClaimProposal] = []
    first_error: Exception | None = None
    for raw in raw_claims:
        try:
            # strict=False: provider JSON carries enum values as strings;
            # the verbatim gate — not pydantic strictness — is the moat.
            if isinstance(raw, dict):
                raw = _nest_flat_proposal(raw)
            proposals.append(ClaimProposal.model_validate(raw, strict=False))
        except Exception as exc:
            # Weak local models routinely emit a few malformed claims inside
            # an otherwise usable payload. Salvage the valid proposals; only
            # fail the paper (triggering repair-retry) when nothing parses.
            if first_error is None:
                first_error = exc
    if raw_claims and not proposals and first_error is not None:
        raise ProviderResponseError(
            f"Provider proposal for paper '{paper_id}' failed validation: {first_error}"
        )
    return tuple(proposals)


class JsonChatExtractor:
    """Provider base owning prompt construction, JSON parsing, and one
    repair-retry (eng-review requirement: the seam must not be a pass-through).

    Subclasses implement :meth:`_complete` (transport). ``egress_class`` must
    be set by the concrete provider — fixture/local transports are ``local``,
    third-party APIs are ``external``.
    """

    egress_class: EgressClass = "local"

    def _complete(self, prompt: str) -> str:
        raise NotImplementedError

    def propose(self, paper: Paper) -> Sequence[ClaimProposal]:
        prompt = _EXTRACTION_PROMPT.format(paper_text=paper.full_text)
        raw = self._complete(prompt)
        try:
            return _parse_proposals_payload(raw, paper.paper_id)
        except ProviderResponseError as first:
            repair = (
                prompt
                + "\n\nYour previous response was invalid. Return ONLY the "
                "corrected JSON object.\nPrevious response:\n"
                + raw[:4000]
                + "\nError: "
                + str(first)
            )
            repaired = self._complete(repair)
            return _parse_proposals_payload(repaired, paper.paper_id)


_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "0.0.0.0"})


def _egress_class_for_base_url(base_url: str | None) -> EgressClass:
    """Classify a provider endpoint: loopback stays ``local``; anything else
    is ``external`` and must pass the public-HTTPS SSRF guard."""
    if base_url is None:
        return "external"
    host = (urllib.parse.urlsplit(base_url).hostname or "").lower().rstrip(".")
    if host in _LOOPBACK_HOSTS or host.endswith(".localhost"):
        return "local"
    try:
        ip_literal = is_non_public_ip(host)
    except ValueError:
        ip_literal = False
    if ip_literal:
        # Non-loopback private/LAN endpoints are still off-device egress in
        # spirit; treat them as external so the workspace opt-in applies.
        return "external"
    validate_public_https_url(base_url, label="LLM provider base_url")
    return "external"


def egress_class_for_base_url(base_url: str | None) -> EgressClass:
    """Public wrapper around :func:`_egress_class_for_base_url` for config
    resolution that needs the same classification without constructing a
    provider."""
    return _egress_class_for_base_url(base_url)


class OpenAICompatExtractor(JsonChatExtractor):
    """OpenAI-compatible chat-completions provider (works with hosted APIs and
    local servers such as Ollama/LM Studio via ``base_url``).

    ``base_url`` unset or non-loopback -> ``egress_class="external"`` and the
    URL must pass ``net_guard.validate_public_https_url``; a loopback
    ``base_url`` (e.g. ``http://localhost:11434/v1``) is ``local`` and needs
    no opt-in. Requires the ``axiom-scigraph[llm]`` extra (``openai`` SDK).
    """

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        base_url: str | None = None,
        timeout_seconds: float = 60.0,
        max_output_tokens: int = 4096,
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._base_url = base_url
        self._timeout_seconds = timeout_seconds
        self._max_output_tokens = max_output_tokens
        self.egress_class = _egress_class_for_base_url(base_url)
        self._client: Any | None = None

    def _ensure_client(self) -> Any:
        if self._client is None:
            sdk = require_llm_sdk()
            kwargs: dict[str, Any] = {
                "api_key": self._api_key,
                "timeout": self._timeout_seconds,
            }
            if self._base_url is not None:
                kwargs["base_url"] = self._base_url
            self._client = sdk.OpenAI(**kwargs)
        return self._client

    def _complete(self, prompt: str) -> str:
        client = self._ensure_client()
        try:
            response = client.chat.completions.create(
                model=self._model,
                messages=[{"role": "user", "content": prompt}],
                temperature=0,
                max_tokens=self._max_output_tokens,
                response_format={"type": "json_object"},
            )
        except ProviderResponseError:
            raise
        except Exception as exc:
            # Transport/SDK failures map to a deterministic error type so
            # callers see one provider-error vocabulary regardless of which
            # SDK exception subclass fired. ProviderTransportError is not a
            # ProviderResponseError, so propose() will not burn a repair
            # retry on a request that never produced output.
            raise ProviderTransportError(
                f"Provider request failed for model '{self._model}': {exc}"
            ) from exc
        content = response.choices[0].message.content
        if not isinstance(content, str) or not content.strip():
            raise ProviderResponseError("Provider returned an empty completion")
        return content
