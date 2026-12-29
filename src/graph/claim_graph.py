from __future__ import annotations

import hashlib
from collections.abc import Sequence
from itertools import combinations
from typing import Any

from graph.canonicalizer import AliasRule, EntityCanonicalizer, EntityCategory
from ingest.verifier import verify_claim_verbatim
from scigraph.io_utils import strip_format_chars
from scigraph.models import (
    ClaimTuple,
    ClaimVerificationResult,
    DoiProvenance,
    EdgeRelation,
    EffectDirection,
    EvidenceEdge,
    Paper,
    ScientificClaim,
    _normalize_entity,
    doi_is_verbatim,
    rederive_untrusted_doi_provenance,
)

# Bound on claims per (intervention, outcome) topic group. Edge construction
# is O(k²) per group, so an unbounded group lets a crafted bundle pin load
# (TODO-11 q). Honest corpora stay far below this; exceeding it fails loud
# rather than silently dropping edges (which could hide contradictions).
MAX_TOPIC_GROUP_CLAIMS = 1024


def _paper_doi_key(doi: str) -> str:
    """DOI identity for replay detection — DOIs are case-insensitive."""
    return doi.casefold()


def paper_dedup_key(paper: Paper) -> str:
    """Corpus-ingest dedup key: canonical DOI, falling back to ``paper_id``.

    The ``10.0000/*`` reserved namespace holds fabricated placeholder DOIs
    derived from (not attesting) the paper's identity, so those papers dedup
    on ``paper_id`` only. Every other DOI — including the DataCite-registered
    ``10.48550/arXiv.*`` synthetic form — is a canonical cross-source
    identifier and dedups on the casefolded DOI.
    """
    if paper.doi.startswith("10.0000/"):
        return f"paper:{paper.paper_id}"
    return f"doi:{_paper_doi_key(paper.doi)}"


def paper_text_fingerprint(full_text: str) -> str:
    """SHA-256 of the normalized ``full_text`` replay fingerprint.

    Stored as the ``papers.text_key`` column so the ingest path can enforce
    the identical-text replay guard with an indexed lookup instead of
    hydrating every stored ``full_text``.
    """
    return _fingerprint_text_key(_paper_text_key(full_text))


def _fingerprint_text_key(text_key: str) -> str:
    """Fingerprint a precomputed ``_paper_text_key`` result."""
    return hashlib.sha256(text_key.encode("utf-8")).hexdigest()


def _edge_id_for(source_claim_id: str, target_claim_id: str) -> str:
    """Deterministic edge identity bound to the claim pair it connects.

    Content-derived (not positional) so a full ``build_edges`` rebuild and an
    incremental per-topic edge diff mint identical IDs for the same pair —
    edges are derived data and this keeps the two paths interchangeable.
    """
    digest = hashlib.sha256(
        f"{source_claim_id}|{target_claim_id}".encode()
    ).hexdigest()[:16]
    return f"edge-{digest}"


def _paper_text_key(full_text: str) -> str:
    """Normalized full_text fingerprint for replay detection.

    Invisible characters (format controls Cf, combining marks Mn/Me,
    non-printing C* categories, and the isspace-but-invisible
    FS/GS/RS/US separators) are stripped via strip_format_chars, then
    whitespace runs collapse — a replayed source padded with invisible
    chars or re-spaced text still matches."""
    return " ".join(strip_format_chars(full_text).split())


class TopicKeyer:
    """Canonical topic-key function without a populated graph.

    ``ClaimGraph.canonical_topic_key`` is exactly alias canonicalization
    followed by entity normalization; the incremental ingest path needs the
    same keys for claims that are not (yet) inside a ``ClaimGraph``.
    """

    def __init__(self, canonicalizer: EntityCanonicalizer | None = None) -> None:
        self._canonicalizer = canonicalizer or EntityCanonicalizer()

    def key(self, text: str, category: EntityCategory) -> str:
        return _normalize_entity(
            self._canonicalizer.canonicalize_text(text, category)
        )

    def claim_topic_key(self, claim_tuple: ClaimTuple) -> tuple[str, str]:
        return (
            self.key(claim_tuple.intervention, "intervention"),
            self.key(claim_tuple.outcome, "outcome"),
        )

    @property
    def rules(self) -> tuple[AliasRule, ...]:
        return self._canonicalizer.rules


def same_condition(
    cond_key_a: str,
    cond_key_b: str,
    raw_a: str,
    raw_b: str,
) -> bool:
    """Single same-condition predicate shared by edge building and
    contradiction detection.

    Canonical keys decide when both sides normalize; otherwise the raw
    surface forms compare case-insensitively on stripped text. Distinct
    un-normalizable conditions both map to ``""`` (TODO-10(b)) — the raw
    fallback keeps spellings like ``"  High  "`` vs ``"high"`` together.
    """
    if cond_key_a and cond_key_b:
        return cond_key_a == cond_key_b
    return raw_a.strip().casefold() == raw_b.strip().casefold()


def topic_edges_for_claims(
    claims: Sequence[ScientificClaim],
    topic_key: tuple[str, str],
    keyer: TopicKeyer,
) -> list[EvidenceEdge]:
    """Evidence edges for one (intervention, outcome) topic group.

    Shared by ``ClaimGraph.build_edges`` (full rebuild) and the incremental
    store path (per-topic diff) so both mint byte-identical edges — same
    ordering (claims sorted by ``claim_id``), same relation/rationale rules,
    same content-derived ``edge_id``.
    """
    if len(claims) > MAX_TOPIC_GROUP_CLAIMS:
        raise ValueError(
            f"Topic group {topic_key[0]!r}/{topic_key[1]!r} has {len(claims)} "
            f"claims (max {MAX_TOPIC_GROUP_CLAIMS}): edge construction is "
            "quadratic per group — split the corpus or raise the bound "
            "deliberately"
        )
    norm_intervention, norm_outcome = topic_key
    ordered = sorted(claims, key=lambda claim: claim.claim_id)
    edges: list[EvidenceEdge] = []
    for claim_a, claim_b in combinations(ordered, 2):
        cond_a = keyer.key(claim_a.claim_tuple.condition, "condition")
        cond_b = keyer.key(claim_b.claim_tuple.condition, "condition")
        dir_a = claim_a.claim_tuple.direction
        dir_b = claim_b.claim_tuple.direction

        if same_condition(
            cond_a,
            cond_b,
            claim_a.claim_tuple.condition,
            claim_b.claim_tuple.condition,
        ):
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

        edges.append(
            EvidenceEdge(
                edge_id=_edge_id_for(claim_a.claim_id, claim_b.claim_id),
                source_claim_id=claim_a.claim_id,
                target_claim_id=claim_b.claim_id,
                relation=relation,
                rationale=rationale,
                shared_intervention=norm_intervention,
                shared_outcome=norm_outcome,
            )
        )
    return edges


class ClaimGraph:
    def __init__(self, canonicalizer: EntityCanonicalizer | None = None) -> None:
        self._keyer = TopicKeyer(canonicalizer)
        self._papers: dict[str, Paper] = {}
        self._claims: dict[str, ScientificClaim] = {}
        self._edges: dict[str, EvidenceEdge] = {}
        # Replay-guard indexes keyed to paper_id: casefolded DOI (real
        # DOIs only — fabricated 10.0000/* stems are exempt) and the
        # normalized-text fingerprint (same identity the store's
        # papers.text_key column enforces).
        self._doi_index: dict[str, str] = {}
        self._text_index: dict[str, str] = {}

    def canonical_topic_key(self, text: str, category: EntityCategory) -> str:
        """Single canonical topic key: alias-canonicalized, then entity-normalized.

        All topic-level grouping (edges, consensus, contradictions) keys on this
        so alias surface forms merge into one topic."""
        return self._keyer.key(text, category)

    @property
    def canonicalizer_rules(self) -> tuple[AliasRule, ...]:
        return self._keyer.rules

    def claim_topic_key(self, claim_tuple: ClaimTuple) -> tuple[str, str]:
        return self._keyer.claim_topic_key(claim_tuple)

    @property
    def papers(self) -> tuple[Paper, ...]:
        return tuple(self._papers.values())

    @property
    def claims(self) -> tuple[ScientificClaim, ...]:
        return tuple(self._claims.values())

    @property
    def edges(self) -> tuple[EvidenceEdge, ...]:
        return tuple(self._edges.values())

    def snapshot(self) -> ClaimGraph:
        """Consistent read snapshot for out-of-lock compute.

        All stored models are frozen and ``TopicKeyer``/``EntityCanonicalizer``
        are immutable after construction, so copying the three index dicts
        yields a stable view at O(n) cost — callers hold their own lock while
        taking the snapshot, then run O(claims²) analysis without blocking
        writers or liveness probes.
        """
        snap = ClaimGraph.__new__(ClaimGraph)
        snap._keyer = self._keyer
        snap._papers = dict(self._papers)
        snap._claims = dict(self._claims)
        snap._edges = dict(self._edges)
        snap._doi_index = dict(self._doi_index)
        snap._text_index = dict(self._text_index)
        return snap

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
        # Fabricated 10.0000/* DOIs are auto-generated identities
        # (stem-derived), not asserted source identity — sanitized-stem
        # collisions are legitimate, and identical text is caught by
        # the text-key guard below. They are also excluded from the DOI
        # index: a 10.0000/* key can never equal a real DOI key anyway.
        doi_key = (
            None
            if paper.doi.startswith("10.0000/")
            else _paper_doi_key(paper.doi)
        )
        text_fp = paper_text_fingerprint(paper.full_text)
        if doi_key is not None:
            holder = self._doi_index.get(doi_key)
            if holder is not None and holder != paper.paper_id:
                raise ValueError(
                    f"DOI '{paper.doi}' is already held by paper '{holder}'"
                )
        text_holder = self._text_index.get(text_fp)
        if text_holder is not None and text_holder != paper.paper_id:
            raise ValueError(
                f"Papers '{text_holder}' and '{paper.paper_id}' "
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
        if existing is not None:
            self._unindex_paper(existing)
        if doi_key is not None:
            self._doi_index[doi_key] = paper.paper_id
        self._text_index[text_fp] = paper.paper_id
        self._papers[paper.paper_id] = paper

    def _unindex_paper(self, paper: Paper) -> None:
        """Drop ``paper``'s replay-guard index entries (replace/remove)."""
        if not paper.doi.startswith("10.0000/"):
            doi_key = _paper_doi_key(paper.doi)
            if self._doi_index.get(doi_key) == paper.paper_id:
                del self._doi_index[doi_key]
        text_fp = paper_text_fingerprint(paper.full_text)
        if self._text_index.get(text_fp) == paper.paper_id:
            del self._text_index[text_fp]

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
        paper = self._papers.pop(paper_id)
        self._unindex_paper(paper)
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
            key = self._keyer.claim_topic_key(claim.claim_tuple)
            if not all(key):
                continue
            groups.setdefault(key, []).append(claim)

        for topic_key in sorted(groups):
            for edge in topic_edges_for_claims(
                groups[topic_key], topic_key, self._keyer
            ):
                self._edges[edge.edge_id] = edge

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
            "canonicalizer_rules": [
                rule.model_dump(mode="json") for rule in self._keyer.rules
            ],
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

        # Payloads written before canonicalizer serialization omit the key
        # and load under the default alias table; an explicit empty list
        # means "no alias rules" and is honored as such.
        canonicalizer: EntityCanonicalizer | None = None
        if "canonicalizer_rules" in data:
            raw_rules = data["canonicalizer_rules"]
            if not isinstance(raw_rules, list):
                raise ValueError("'canonicalizer_rules' must be a list")
            rules = tuple(
                AliasRule.model_validate(rule, strict=False) for rule in raw_rules
            )
            canonicalizer = EntityCanonicalizer(rules=rules)

        graph = cls(canonicalizer)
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
            stored = rederive_untrusted_doi_provenance(paper)
            graph._papers[paper.paper_id] = stored
            if not stored.doi.startswith("10.0000/"):
                graph._doi_index[_paper_doi_key(stored.doi)] = stored.paper_id
            graph._text_index[_fingerprint_text_key(text_key)] = stored.paper_id
        for raw_claim in raw_claims:
            claim = ScientificClaim.model_validate(raw_claim, strict=False)
            if claim.claim_id in graph._claims:
                raise ValueError(f"Duplicate claim_id '{claim.claim_id}' in payload")
            graph._claims[claim.claim_id] = claim
        # The DOI attestation scan is O(full_text) per call but identical
        # for every claim on a paper (claim.doi == paper.doi is required to
        # reach the attestation branch), so attest once per paper.
        doi_attested: dict[str, bool] = {}
        for claim in graph._claims.values():
            joined_paper = graph._papers.get(claim.paper_id)
            if joined_paper is None:
                raise ValueError(
                    f"Claim '{claim.claim_id}' references unknown paper_id '{claim.paper_id}'"
                )
            attested = doi_attested.get(joined_paper.paper_id)
            if attested is None and joined_paper.doi_provenance is DoiProvenance.PARSED:
                attested = doi_is_verbatim(joined_paper.doi, joined_paper.full_text)
            doi_attested[joined_paper.paper_id] = attested if attested is not None else False
            result = verify_claim_verbatim(
                joined_paper, claim, paper_doi_verbatim=attested
            )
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

    @classmethod
    def trusted_projection(
        cls,
        papers: Sequence[Paper],
        claims: Sequence[ScientificClaim],
        edges: Sequence[EvidenceEdge],
        canonicalizer: EntityCanonicalizer | None = None,
    ) -> ClaimGraph:
        """Build a read-only view over already-trusted store projections.

        Internal seam for the incremental ingest path: the SQLite store only
        ever contains claims that passed ``verify_claim_verbatim`` at write
        time, so re-running the admit guards and verbatim re-verification
        (``from_dict``) would be redundant work — and would force
        ``full_text`` hydration the projection exists to avoid. Callers must
        treat the result as read-only; it is never persisted back through
        ``to_dict``/``save_graph``.
        """
        graph = cls(canonicalizer)
        graph._papers = {paper.paper_id: paper for paper in papers}
        graph._claims = {claim.claim_id: claim for claim in claims}
        graph._edges = {edge.edge_id: edge for edge in edges}
        for paper in graph._papers.values():
            if not paper.doi.startswith("10.0000/"):
                graph._doi_index[_paper_doi_key(paper.doi)] = paper.paper_id
            graph._text_index[paper_text_fingerprint(paper.full_text)] = (
                paper.paper_id
            )
        return graph

    def edges_for_claim(self, claim_id: str) -> tuple[EvidenceEdge, ...]:
        return tuple(
            edge
            for edge in self._edges.values()
            if edge.source_claim_id == claim_id or edge.target_claim_id == claim_id
        )
