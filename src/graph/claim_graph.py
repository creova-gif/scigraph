from __future__ import annotations

from collections.abc import Sequence
from itertools import combinations
from typing import Any

from graph.canonicalizer import EntityCanonicalizer, EntityCategory
from ingest.verifier import verify_claim_verbatim
from scigraph.io_utils import strip_format_chars
from scigraph.models import (
    ClaimVerificationResult,
    DoiProvenance,
    EdgeRelation,
    EffectDirection,
    EvidenceEdge,
    Paper,
    ScientificClaim,
    _normalize_entity,
    rederive_untrusted_doi_provenance,
)


def _paper_doi_key(doi: str) -> str:
    """DOI identity for replay detection — DOIs are case-insensitive."""
    return doi.casefold()


def _paper_text_key(full_text: str) -> str:
    """Normalized full_text fingerprint for replay detection.

    Invisible characters (format controls Cf, combining marks Mn/Me,
    non-printing C* categories, and the isspace-but-invisible
    FS/GS/RS/US separators) are stripped via strip_format_chars, then
    whitespace runs collapse — a replayed source padded with invisible
    chars or re-spaced text still matches."""
    return " ".join(strip_format_chars(full_text).split())


class ClaimGraph:
    def __init__(self, canonicalizer: EntityCanonicalizer | None = None) -> None:
        self._canonicalizer = canonicalizer or EntityCanonicalizer()
        self._papers: dict[str, Paper] = {}
        self._claims: dict[str, ScientificClaim] = {}
        self._edges: dict[str, EvidenceEdge] = {}

    def canonical_topic_key(self, text: str, category: EntityCategory) -> str:
        """Single canonical topic key: alias-canonicalized, then entity-normalized.

        All topic-level grouping (edges, consensus, contradictions) keys on this
        so alias surface forms merge into one topic."""
        return _normalize_entity(
            self._canonicalizer.canonicalize_text(text, category)
        )

    @property
    def papers(self) -> tuple[Paper, ...]:
        return tuple(self._papers.values())

    @property
    def claims(self) -> tuple[ScientificClaim, ...]:
        return tuple(self._claims.values())

    @property
    def edges(self) -> tuple[EvidenceEdge, ...]:
        return tuple(self._edges.values())

    def _admit_paper(self, paper: Paper) -> None:
        """Register a paper under the same replay guards ``from_dict``
        enforces on load — a write must never persist a state its own
        loader rejects (a poisoned store would fail every subsequent load).

        Replaces the paper in place when ``paper_id`` is already held: if
        the attestation-relevant bytes (``doi`` or ``full_text``) changed
        — byte-exact, since verification compares bytes — its old claims
        can no longer be guaranteed to verify against the new text, so
        they are evicted. A metadata-only rewrite (title, authors) keeps
        its claims.

        The ``paper`` argument is trusted: ``doi_provenance`` is stored
        as declared (the graph cannot re-adjudicate producer attestation
        without breaking the ``--trust-connector-provenance`` flow), so
        untrusted-byte boundaries must re-derive it before admission."""
        for other in self._papers.values():
            if other.paper_id == paper.paper_id:
                continue
            # Fabricated 10.0000/* DOIs are auto-generated identities
            # (stem-derived), not asserted source identity — sanitized-stem
            # collisions are legitimate, and identical text is caught by
            # the text-key guard below.
            if not paper.doi.startswith("10.0000/") and _paper_doi_key(
                other.doi
            ) == _paper_doi_key(paper.doi):
                raise ValueError(
                    f"DOI '{paper.doi}' is already held by paper "
                    f"'{other.paper_id}'"
                )
            if _paper_text_key(other.full_text) == _paper_text_key(
                paper.full_text
            ):
                raise ValueError(
                    f"Papers '{other.paper_id}' and '{paper.paper_id}' "
                    f"carry identical full text"
                )
        existing = self._papers.get(paper.paper_id)
        if existing is not None and (
            existing.doi != paper.doi
            or existing.full_text != paper.full_text
            or (existing.doi_provenance is DoiProvenance.PARSED)
            != (paper.doi_provenance is DoiProvenance.PARSED)
        ):
            stale_ids = [
                claim_id
                for claim_id, claim in self._claims.items()
                if claim.paper_id == paper.paper_id
            ]
            for claim_id in stale_ids:
                del self._claims[claim_id]
        self._papers[paper.paper_id] = paper

    def add_paper(self, paper: Paper) -> None:
        self._admit_paper(paper)

    def add_verified_claim(
        self,
        paper: Paper,
        claim: ScientificClaim,
    ) -> ClaimVerificationResult:
        result = verify_claim_verbatim(paper, claim)
        if not result.verified:
            reasons = ", ".join(r.value for r in result.failures)
            raise ValueError(
                f"Claim {claim.claim_id} failed verbatim verification: {reasons}"
            )
        existing = self._claims.get(claim.claim_id)
        if existing is not None and existing != claim:
            raise ValueError(
                f"Claim id '{claim.claim_id}' is already held by a different claim"
            )
        self._admit_paper(paper)
        self._claims[claim.claim_id] = claim
        return result

    def replace_paper_claims(
        self,
        paper: Paper,
        claims: Sequence[ScientificClaim],
    ) -> list[ClaimVerificationResult]:
        """Validate all incoming claims, then atomically replace existing claims for paper."""
        results: list[ClaimVerificationResult] = []
        for claim in claims:
            result = verify_claim_verbatim(paper, claim)
            if not result.verified:
                reasons = ", ".join(r.value for r in result.failures)
                raise ValueError(
                    f"Claim {claim.claim_id} failed verbatim verification: {reasons}"
                )
            results.append(result)

        incoming_ids: set[str] = set()
        for claim in claims:
            if claim.claim_id in incoming_ids:
                raise ValueError(
                    f"Duplicate claim_id '{claim.claim_id}' in replacement batch"
                )
            incoming_ids.add(claim.claim_id)
            existing = self._claims.get(claim.claim_id)
            if (
                existing is not None
                and existing.paper_id != paper.paper_id
                and existing != claim
            ):
                raise ValueError(
                    f"Claim id '{claim.claim_id}' is already held by a different claim"
                )

        self._admit_paper(paper)
        stale_ids = [
            claim_id
            for claim_id, existing in self._claims.items()
            if existing.paper_id == paper.paper_id
        ]
        for claim_id in stale_ids:
            del self._claims[claim_id]

        for claim in claims:
            self._claims[claim.claim_id] = claim
        return results

    def remove_paper(self, paper_id: str) -> int:
        """Remove a paper, its claims, and rebuild edges; return removed claim count."""
        if paper_id not in self._papers:
            raise KeyError(f"Unknown paper_id: {paper_id}")
        del self._papers[paper_id]
        claim_ids = [
            claim_id
            for claim_id, claim in self._claims.items()
            if claim.paper_id == paper_id
        ]
        for claim_id in claim_ids:
            del self._claims[claim_id]
        self.build_edges()
        return len(claim_ids)

    def build_edges(self) -> tuple[EvidenceEdge, ...]:
        self._edges.clear()
        groups: dict[tuple[str, str], list[ScientificClaim]] = {}
        for claim in self._claims.values():
            ct = claim.claim_tuple
            key = (
                self.canonical_topic_key(ct.intervention, "intervention"),
                self.canonical_topic_key(ct.outcome, "outcome"),
            )
            if not all(key):
                continue
            groups.setdefault(key, []).append(claim)

        edge_counter = 1
        for (norm_intervention, norm_outcome), group in sorted(groups.items()):
            ordered = sorted(group, key=lambda claim: claim.claim_id)
            for claim_a, claim_b in combinations(ordered, 2):
                cond_a = self.canonical_topic_key(
                    claim_a.claim_tuple.condition, "condition"
                )
                cond_b = self.canonical_topic_key(
                    claim_b.claim_tuple.condition, "condition"
                )
                dir_a = claim_a.claim_tuple.direction
                dir_b = claim_b.claim_tuple.direction

                same_condition = (
                    cond_a == cond_b
                    if cond_a and cond_b
                    else claim_a.claim_tuple.condition
                    == claim_b.claim_tuple.condition
                )
                if same_condition:
                    if dir_a == dir_b:
                        relation = (
                            EdgeRelation.REPLICATES
                            if claim_a.paper_id != claim_b.paper_id
                            else EdgeRelation.SUPPORTS
                        )
                        rationale = (
                            f"Matching direction ({dir_a.value}) under identical "
                            f"condition '{claim_a.claim_tuple.condition}'"
                        )
                    else:
                        relation = EdgeRelation.CONTRADICTS
                        rationale = (
                            f"Opposing directions ({dir_a.value} vs {dir_b.value}) "
                            f"under identical condition '{claim_a.claim_tuple.condition}'"
                        )
                else:
                    if dir_a == dir_b:
                        relation = EdgeRelation.SUPPORTS
                        rationale = (
                            f"Consistent direction ({dir_a.value}) across conditions "
                            f"'{claim_a.claim_tuple.condition}' and "
                            f"'{claim_b.claim_tuple.condition}'"
                        )
                    else:
                        relation = EdgeRelation.QUALIFIES
                        rationale = (
                            f"Condition-dependent divergence ({dir_a.value} under "
                            f"'{claim_a.claim_tuple.condition}' vs {dir_b.value} under "
                            f"'{claim_b.claim_tuple.condition}')"
                        )

                edge_id = f"edge-{edge_counter:04d}"
                edge_counter += 1
                self._edges[edge_id] = EvidenceEdge(
                    edge_id=edge_id,
                    source_claim_id=claim_a.claim_id,
                    target_claim_id=claim_b.claim_id,
                    relation=relation,
                    rationale=rationale,
                    shared_intervention=norm_intervention,
                    shared_outcome=norm_outcome,
                )

        return tuple(self._edges.values())

    def query_claims(
        self,
        *,
        intervention: str | None = None,
        condition: str | None = None,
        outcome: str | None = None,
        effect_direction: EffectDirection | None = None,
        paper_id: str | None = None,
    ) -> tuple[ScientificClaim, ...]:
        """Filter claims by case-insensitive substrings and exact direction/paper_id."""
        matched: list[ScientificClaim] = []
        needle_i = intervention.casefold() if intervention is not None else None
        needle_c = condition.casefold() if condition is not None else None
        needle_o = outcome.casefold() if outcome is not None else None

        for claim in self._claims.values():
            ct = claim.claim_tuple
            if needle_i is not None and needle_i not in ct.intervention.casefold():
                continue
            if needle_c is not None and needle_c not in ct.condition.casefold():
                continue
            if needle_o is not None and needle_o not in ct.outcome.casefold():
                continue
            if effect_direction is not None and ct.direction != effect_direction:
                continue
            if paper_id is not None and claim.paper_id != paper_id:
                continue
            matched.append(claim)

        return tuple(matched)

    def to_dict(self) -> dict[str, object]:
        """Serialize papers, claims, and edges into a JSON-compatible dictionary."""
        return {
            "papers": [paper.model_dump(mode="json") for paper in self._papers.values()],
            "claims": [claim.model_dump(mode="json") for claim in self._claims.values()],
            "edges": [edge.model_dump(mode="json") for edge in self._edges.values()],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ClaimGraph:
        """Reconstruct and validate a ClaimGraph from a serialized dictionary."""
        raw_papers = data.get("papers", [])
        raw_claims = data.get("claims", [])
        raw_edges = data.get("edges", [])
        if (
            not isinstance(raw_papers, list)
            or not isinstance(raw_claims, list)
            or not isinstance(raw_edges, list)
        ):
            raise ValueError(
                "ClaimGraph dictionary requires list values for 'papers', 'claims', and 'edges'"
            )

        graph = cls()
        # Reject replayed source material: two papers sharing a DOI or
        # identical normalized text would mint REPLICATES edges between
        # "independent" papers that are really one source.
        seen_dois: dict[str, str] = {}
        seen_texts: dict[str, str] = {}
        for raw_paper in raw_papers:
            paper = Paper.model_validate(raw_paper, strict=False)
            if paper.paper_id in graph._papers:
                raise ValueError(f"Duplicate paper_id '{paper.paper_id}' in payload")
            if not paper.doi.startswith("10.0000/"):
                doi_key = _paper_doi_key(paper.doi)
                prior = seen_dois.get(doi_key)
                if prior is not None:
                    raise ValueError(
                        f"DOI '{paper.doi}' shared by papers '{prior}' and "
                        f"'{paper.paper_id}' in payload"
                    )
                seen_dois[doi_key] = paper.paper_id
            text_key = _paper_text_key(paper.full_text)
            prior_text = seen_texts.get(text_key)
            if prior_text is not None:
                raise ValueError(
                    f"Papers '{prior_text}' and '{paper.paper_id}' carry "
                    f"identical full text in payload"
                )
            seen_texts[text_key] = paper.paper_id
            graph._papers[paper.paper_id] = rederive_untrusted_doi_provenance(paper)
        for raw_claim in raw_claims:
            claim = ScientificClaim.model_validate(raw_claim, strict=False)
            if claim.claim_id in graph._claims:
                raise ValueError(f"Duplicate claim_id '{claim.claim_id}' in payload")
            graph._claims[claim.claim_id] = claim
        for claim in graph._claims.values():
            joined_paper = graph._papers.get(claim.paper_id)
            if joined_paper is None:
                raise ValueError(
                    f"Claim '{claim.claim_id}' references unknown paper_id '{claim.paper_id}'"
                )
            result = verify_claim_verbatim(joined_paper, claim)
            if not result.verified:
                reasons = ", ".join(r.value for r in result.failures)
                raise ValueError(
                    f"Claim '{claim.claim_id}' failed verbatim re-verification "
                    f"on load: {reasons}"
                )

        # Edges are derived data — recompute from the verified claims rather
        # than trusting the payload's relation/rationale fields.
        graph.build_edges()
        return graph

    def edges_for_claim(self, claim_id: str) -> tuple[EvidenceEdge, ...]:
        return tuple(
            edge
            for edge in self._edges.values()
            if edge.source_claim_id == claim_id or edge.target_claim_id == claim_id
        )
