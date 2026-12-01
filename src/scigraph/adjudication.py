"""Contradiction adjudication records, append-only log, and read model (EXP-D).

Adjudications are human decisions on detected contradictions, keyed on the
semantic ``_contradiction_signature`` — never on positional ``contra-NNNN``
IDs, which silently retarget on re-ingest. Records are append-only in
``adjudications.jsonl`` inside the workspace directory (same convention as
``audit.jsonl``); supersession is derived at read time so the full history is
always retained.

Verdicts:

- ``uphold`` — the contradiction stands (explicit confirmation).
- ``dismiss`` — the contradiction is rejected: excluded from the consensus
  read model, the scoring contradiction penalty, and contradiction listings.
- ``split`` — the pair holds differently per condition; writes one parent
  record plus per-condition child records keyed ``signature + condition``.
"""

from __future__ import annotations

import os
from collections.abc import Collection, Sequence
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from scigraph.models import ContradictionPair
from scigraph.signatures import (
    contradiction_signature_for_pair,
    pair_condition_keys,
)

if TYPE_CHECKING:
    from graph.claim_graph import ClaimGraph


class AdjudicationVerdict(StrEnum):
    """Decision recorded against a contradiction signature."""

    UPHOLD = "uphold"
    DISMISS = "dismiss"
    SPLIT = "split"


class AdjudicationRecord(BaseModel):
    """One immutable adjudication row in a workspace's adjudications.jsonl.

    Parent records (``condition``/``parent_record_id`` null) carry verdicts
    ``uphold``/``dismiss``/``split``. Split children carry ``uphold``/``dismiss``
    plus the canonical condition key they apply to and the ``record_id`` of
    their split parent.
    """

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    record_id: str = Field(min_length=1)
    org_id: str = Field(min_length=1)
    workspace_id: str = Field(min_length=1)
    signature: str = Field(min_length=1)
    verdict: AdjudicationVerdict
    condition: str | None = None
    parent_record_id: str | None = None
    note: str = ""
    actor: str = Field(min_length=1)
    created_at_utc: str = Field(min_length=1)

    @model_validator(mode="after")
    def _validate_scope(self) -> AdjudicationRecord:
        if self.verdict == AdjudicationVerdict.SPLIT:
            if self.condition is not None or self.parent_record_id is not None:
                raise ValueError(
                    "split records are parent-scoped: condition and "
                    "parent_record_id must be null"
                )
        else:
            if (self.condition is None) != (self.parent_record_id is None):
                raise ValueError(
                    "condition and parent_record_id must be set together "
                    "(split children) or both be null (parent records)"
                )
            if self.condition is not None and not self.condition.strip():
                raise ValueError("condition must be non-empty when set")
        return self


class AdjudicationSplitRequest(BaseModel):
    """One per-condition verdict inside a ``split`` adjudication submission."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    condition: str = Field(min_length=1)
    verdict: AdjudicationVerdict


class AdjudicationRequest(BaseModel):
    """Validated adjudication submission (REST body / CLI input)."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    signature: str = Field(min_length=1)
    verdict: AdjudicationVerdict
    splits: tuple[AdjudicationSplitRequest, ...] = ()
    note: str = ""

    @model_validator(mode="after")
    def _validate_verdict_scope(self) -> AdjudicationRequest:
        if self.verdict == AdjudicationVerdict.SPLIT:
            if not self.splits:
                raise ValueError("split verdict requires at least one condition verdict")
            for split in self.splits:
                if split.verdict == AdjudicationVerdict.SPLIT:
                    raise ValueError("split children cannot themselves be split")
        elif self.splits:
            raise ValueError("splits are only valid with the split verdict")
        conditions = [split.condition for split in self.splits]
        if len(set(conditions)) != len(conditions):
            raise ValueError("duplicate split conditions")
        return self


class AdjudicationView(BaseModel):
    """Read-model row: a record plus its derived lifecycle flags."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    record: AdjudicationRecord
    current: bool
    superseded: bool
    orphaned: bool
    effective: bool


class AdjudicationEffect(BaseModel):
    """An effective (current, non-orphaned) adjudication decision."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    signature: str = Field(min_length=1)
    verdict: AdjudicationVerdict
    condition: str | None = None
    record_id: str = Field(min_length=1)


class AdjudicationReadModel(BaseModel):
    """Derived read model over an append-only adjudication log.

    ``dismissed_signatures`` holds signatures whose current parent verdict is
    ``dismiss``; ``dismissed_conditions`` holds ``(signature, condition)`` pairs
    dismissed by current split children. Orphaned records (signature absent
    from the graph) contribute to neither set.
    """

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    dismissed_signatures: frozenset[str]
    dismissed_conditions: frozenset[tuple[str, str]]
    effects: tuple[AdjudicationEffect, ...]
    views: tuple[AdjudicationView, ...]

    def dismisses_edge(self, signature: str, condition_key: str) -> bool:
        """Whether a CONTRADICTS edge with this signature/condition is dismissed."""
        return signature in self.dismissed_signatures or (
            signature,
            condition_key,
        ) in self.dismissed_conditions


PairAdjudicationStatus = Literal["none", "upheld", "dismissed", "split"]


def pair_adjudication_status(
    read_model: AdjudicationReadModel,
    signature: str,
    condition_keys: Collection[str],
) -> PairAdjudicationStatus:
    """Pair-level adjudication status for explorer/API surfacing.

    ``split`` resolves to ``dismissed`` only when every distinct condition key
    of the pair is dismissed by a current split child; partial coverage stays
    ``split`` (the contradiction still stands somewhere).
    """
    parent = next(
        (
            effect
            for effect in read_model.effects
            if effect.signature == signature and effect.condition is None
        ),
        None,
    )
    if parent is None:
        return "none"
    if parent.verdict == AdjudicationVerdict.DISMISS:
        return "dismissed"
    if parent.verdict == AdjudicationVerdict.UPHOLD:
        return "upheld"

    children = [
        effect
        for effect in read_model.effects
        if effect.signature == signature and effect.condition is not None
    ]
    keys = set(condition_keys)
    dismissed = {
        effect.condition for effect in children if effect.verdict == AdjudicationVerdict.DISMISS
    }
    upheld = {
        effect.condition for effect in children if effect.verdict == AdjudicationVerdict.UPHOLD
    }
    if keys and keys <= dismissed:
        return "dismissed"
    if keys and keys <= upheld:
        return "upheld"
    return "split"


def pair_is_dismissed(
    read_model: AdjudicationReadModel,
    signature: str,
    condition_keys: Collection[str],
) -> bool:
    """Whether a contradiction pair is excluded from the read model."""
    return pair_adjudication_status(read_model, signature, condition_keys) == "dismissed"


def visible_contradiction_pairs(
    graph: ClaimGraph,
    pairs: Sequence[ContradictionPair],
    read_model: AdjudicationReadModel,
) -> tuple[ContradictionPair, ...]:
    """Filter out contradiction pairs whose signature is dismissed."""
    visible: list[ContradictionPair] = []
    for pair in pairs:
        signature = contradiction_signature_for_pair(graph, pair)
        if not pair_is_dismissed(
            read_model, signature, pair_condition_keys(graph, pair)
        ):
            visible.append(pair)
    return tuple(visible)


def adjudication_submission_key(
    records: Sequence[AdjudicationRecord],
) -> tuple[object, ...]:
    """Semantic identity of a submission for idempotent-duplicate detection."""
    parent = next((r for r in records if r.condition is None), None)
    children = tuple(
        sorted(
            (r.condition, r.verdict.value)
            for r in records
            if r.condition is not None
        )
    )
    return (
        parent.verdict.value if parent is not None else None,
        children,
        parent.note if parent is not None else "",
    )


def build_read_model(
    records: Sequence[AdjudicationRecord],
    *,
    live_signatures: Collection[str] | None = None,
) -> AdjudicationReadModel:
    """Derive the adjudication read model from append-only records.

    Supersession: within each signature, the latest parent record is current
    and supersedes all earlier parents; split children are current only while
    their ``parent_record_id`` matches the current split parent, latest per
    condition. When ``live_signatures`` is provided, records whose signature
    no longer appears in the graph are flagged ``orphaned`` and excluded from
    the effective sets (they remain visible in ``views``).
    """
    live = set(live_signatures) if live_signatures is not None else None

    indices_by_signature: dict[str, list[int]] = {}
    for index, record in enumerate(records):
        indices_by_signature.setdefault(record.signature, []).append(index)

    superseded: set[int] = set()
    current_parent: dict[str, int] = {}
    current_children: dict[tuple[str, str], int] = {}

    for signature, indices in indices_by_signature.items():
        parents = [i for i in indices if records[i].condition is None]
        children = [i for i in indices if records[i].condition is not None]
        if not parents:
            # Children without a parent record cannot be effective.
            superseded.update(children)
            continue
        latest_parent_idx = parents[-1]
        superseded.update(parents[:-1])
        current_parent[signature] = latest_parent_idx
        parent_record = records[latest_parent_idx]
        if parent_record.verdict != AdjudicationVerdict.SPLIT:
            superseded.update(children)
            continue
        best_by_condition: dict[str, int] = {}
        for index in children:
            child = records[index]
            if child.parent_record_id != parent_record.record_id:
                continue
            condition = child.condition
            if condition is None:
                continue
            previous = best_by_condition.get(condition)
            if previous is None or index > previous:
                best_by_condition[condition] = index
        current_children.update(
            {(signature, condition): index for condition, index in best_by_condition.items()}
        )
        current_child_indices = set(best_by_condition.values())
        superseded.update(i for i in children if i not in current_child_indices)

    current_indices = set(current_parent.values()) | set(current_children.values())

    views: list[AdjudicationView] = []
    effects: list[AdjudicationEffect] = []
    dismissed_signatures: set[str] = set()
    dismissed_conditions: set[tuple[str, str]] = set()

    for index, record in enumerate(records):
        is_current = index in current_indices
        orphaned = live is not None and record.signature not in live
        effective = is_current and not orphaned
        views.append(
            AdjudicationView(
                record=record,
                current=is_current,
                superseded=index in superseded,
                orphaned=orphaned,
                effective=effective,
            )
        )
        if not effective:
            continue
        effects.append(
            AdjudicationEffect(
                signature=record.signature,
                verdict=record.verdict,
                condition=record.condition,
                record_id=record.record_id,
            )
        )
        if record.verdict != AdjudicationVerdict.DISMISS:
            continue
        if record.condition is None:
            dismissed_signatures.add(record.signature)
        else:
            dismissed_conditions.add((record.signature, record.condition))

    return AdjudicationReadModel(
        dismissed_signatures=frozenset(dismissed_signatures),
        dismissed_conditions=frozenset(dismissed_conditions),
        effects=tuple(effects),
        views=tuple(views),
    )


class AdjudicationLog:
    """Append-only ``adjudications.jsonl`` store inside a workspace directory.

    Follows the ``audit.jsonl`` convention: one JSON object per line,
    appended under the workspace lock with fsync. All records are retained;
    supersession is derived by :func:`build_read_model`.
    """

    def __init__(self, path: Path) -> None:
        self._path = path

    @property
    def path(self) -> Path:
        return self._path

    def append(self, record: AdjudicationRecord) -> None:
        """Append one record to the log (caller holds the workspace lock)."""
        self.append_many((record,))

    def append_many(self, records: Sequence[AdjudicationRecord]) -> None:
        """Append a batch as one durable write (caller holds the workspace lock).

        A split verdict produces a parent plus per-condition children that must
        land together: a crash between per-record appends would leave a partial
        split that a later resubmission supersedes rather than repairs. Writing
        all lines in a single ``write`` + ``fsync`` keeps the batch atomic with
        respect to the log's append order.
        """
        payload = "".join(
            record.model_dump_json() + "\n" for record in records
        ).encode("utf-8")
        with self._path.open("ab") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())

    def load_all(self) -> tuple[AdjudicationRecord, ...]:
        """Load every record in append order; missing file yields empty."""
        if not self._path.exists():
            return ()
        records: list[AdjudicationRecord] = []
        for line in self._path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped:
                records.append(AdjudicationRecord.model_validate_json(stripped))
        return tuple(records)
