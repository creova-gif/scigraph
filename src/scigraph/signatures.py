"""Semantic contradiction signatures keyed on normalized claim content.

Signatures identify a contradiction by what it says — never by positional
claim or contradiction IDs — so they survive re-extraction and claim-ID
re-keying (ADR-009 decision 1, CEO plan EXP-D amended scope).

Format::

    norm(intervention)|norm(condition)|norm(outcome)|directions|kind

where ``norm`` is ``ClaimGraph.canonical_topic_key`` (alias canonicalization
followed by ``_normalize_entity``). The condition and direction components
are order-insensitive sorted sets joined by ``+`` so the signature does not
depend on which claim of the pair sorts first.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from scigraph.models import (
    ContradictionKind,
    ContradictionPair,
    EffectDirection,
    ScientificClaim,
)

if TYPE_CHECKING:
    from graph.claim_graph import ClaimGraph


def _condition_key(graph: ClaimGraph, claim: ScientificClaim) -> str:
    return graph.canonical_topic_key(claim.claim_tuple.condition, "condition")


def contradiction_signature_for_claims(
    graph: ClaimGraph,
    claim_a: ScientificClaim,
    claim_b: ScientificClaim,
    kind: ContradictionKind,
) -> str:
    """Return the canonical content signature for a contradicting claim pair."""
    intervention_keys = sorted(
        {
            graph.canonical_topic_key(c.claim_tuple.intervention, "intervention")
            for c in (claim_a, claim_b)
        }
    )
    outcome_keys = sorted(
        {
            graph.canonical_topic_key(c.claim_tuple.outcome, "outcome")
            for c in (claim_a, claim_b)
        }
    )
    condition_keys = sorted({_condition_key(graph, claim_a), _condition_key(graph, claim_b)})
    direction_keys = sorted(
        {claim_a.claim_tuple.direction.value, claim_b.claim_tuple.direction.value}
    )
    return "|".join(
        (
            "+".join(intervention_keys),
            "+".join(condition_keys),
            "+".join(outcome_keys),
            "+".join(direction_keys),
            kind.value,
        )
    )


def contradiction_signature_for_pair(
    graph: ClaimGraph, pair: ContradictionPair
) -> str:
    """Return the canonical content signature for a detected ContradictionPair."""
    return contradiction_signature_for_claims(
        graph, pair.claim_a, pair.claim_b, pair.kind
    )


def edge_contradiction_kind(
    claim_a: ScientificClaim, claim_b: ScientificClaim
) -> ContradictionKind:
    """Kind a CONTRADICTS evidence edge maps to in ``detect_contradictions``.

    CONTRADICTS edges only exist for same-condition pairs with opposing
    directions, so the kind reduces to the symbolic zero/non-zero check the
    detector applies (``DIRECT_DIRECTION_CONFLICT`` when both directions are
    non-null, else ``NULL_VS_SIGNIFICANT_CONFLICT``).
    """
    non_null_directions = {
        EffectDirection.INCREASES,
        EffectDirection.DECREASES,
    }
    if (
        claim_a.claim_tuple.direction in non_null_directions
        and claim_b.claim_tuple.direction in non_null_directions
    ):
        return ContradictionKind.DIRECT_DIRECTION_CONFLICT
    return ContradictionKind.NULL_VS_SIGNIFICANT_CONFLICT


def contradiction_signature_for_edge_claims(
    graph: ClaimGraph,
    claim_a: ScientificClaim,
    claim_b: ScientificClaim,
) -> str:
    """Signature for the contradiction a CONTRADICTS edge instantiates.

    Lets scoring map a persisted edge back to the same signature the
    adjudication records key on, independent of generated artifact
    identifiers (``contra-``/``exp-``/``edge-`` digests).
    """
    return contradiction_signature_for_claims(
        graph, claim_a, claim_b, edge_contradiction_kind(claim_a, claim_b)
    )


def pair_condition_keys(graph: ClaimGraph, pair: ContradictionPair) -> frozenset[str]:
    """Distinct canonical condition keys appearing in a contradiction pair."""
    return frozenset(
        {_condition_key(graph, pair.claim_a), _condition_key(graph, pair.claim_b)}
    )
