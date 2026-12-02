import http.client
import json
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

from scigraph.models import ContradictionPair, EffectDirection
from scigraph.net_guard import (
    NoRedirectHandler,
    build_pinned_https_opener,
    validate_public_https_url,
)
from scigraph.watch import ConsensusFlip, TopicWatch

AlertSeverity = Literal["critical", "warning", "info"]
AlertEventType = Literal[
    "contradiction_detected",
    "verification_failed",
    "pipeline_passed",
    "consensus_flip",
]
WebhookSender = Callable[[str, bytes], int]

_NoRedirectHandler = NoRedirectHandler
_build_pinned_opener = build_pinned_https_opener


class AlertPayload(BaseModel):
    """Structured webhook/Slack alert payload for SciGraph pipeline events."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    event_type: AlertEventType
    severity: AlertSeverity
    title: str
    summary: str
    contradiction_ids: tuple[str, ...]
    rejected_claim_ids: tuple[str, ...]
    timestamp_utc: str
    # EXP-B consensus_flip fields (additive; None for other event types).
    watch_id: str | None = None
    topic_intervention: str | None = None
    topic_outcome: str | None = None
    explorer_path: str | None = None


def _validate_https_webhook_url(url: str) -> str:
    """Validate that a webhook URL is a safe public HTTPS URL (SSRF guard)."""
    return validate_public_https_url(url, label="webhook URL")


def build_alert_payload(
    contradictions: Sequence[ContradictionPair],
    rejected_claim_ids: Sequence[str] = (),
) -> AlertPayload:
    """Build a structured AlertPayload from detected contradictions and rejected claims."""
    contradiction_ids = tuple(pair.contradiction_id for pair in contradictions)
    rejected_ids = tuple(rejected_claim_ids)
    timestamp_utc = datetime.now(UTC).isoformat()

    if rejected_ids:
        event_type: AlertEventType = "verification_failed"
        severity: AlertSeverity = "critical"
        title = "SciGraph verification failed"
        summary = (
            f"{len(rejected_ids)} claim(s) failed deterministic verification; "
            f"{len(contradiction_ids)} contradiction(s) detected."
        )
    elif contradiction_ids:
        event_type = "contradiction_detected"
        severity = "warning"
        title = "SciGraph contradictions detected"
        summary = f"Detected {len(contradiction_ids)} contradiction(s) across verified claims."
    else:
        event_type = "pipeline_passed"
        severity = "info"
        title = "SciGraph pipeline passed"
        summary = "All claims verified with 0 contradictions detected."

    return AlertPayload(
        event_type=event_type,
        severity=severity,
        title=title,
        summary=summary,
        contradiction_ids=contradiction_ids,
        rejected_claim_ids=rejected_ids,
        timestamp_utc=timestamp_utc,
    )


def _direction_label(direction: EffectDirection | None) -> str:
    return direction.value if direction is not None else "none"


def build_consensus_flip_payload(
    watch: TopicWatch,
    flip: ConsensusFlip,
    *,
    explorer_path: str,
    timestamp_utc: str,
) -> AlertPayload:
    """Build the ``consensus_flip`` webhook payload for one fired watch."""
    intervention = flip.intervention_key
    outcome = flip.outcome_key
    return AlertPayload(
        event_type="consensus_flip",
        severity="warning",
        title="SciGraph consensus flip",
        summary=(
            f"Watch '{watch.watch_id}': consensus on '{intervention}' → "
            f"'{outcome}' flipped "
            f"{_direction_label(flip.before_direction)} → "
            f"{_direction_label(flip.after_direction)} "
            f"(score {flip.before_score:.2f} → {flip.after_score:.2f}"
            + (
                ", contested"
                if flip.after_contested and not flip.before_contested
                else ""
            )
            + (
                ", no longer contested"
                if flip.before_contested and not flip.after_contested
                else ""
            )
            + ")"
        ),
        contradiction_ids=(),
        rejected_claim_ids=(),
        timestamp_utc=timestamp_utc,
        watch_id=watch.watch_id,
        topic_intervention=intervention,
        topic_outcome=outcome,
        explorer_path=explorer_path,
    )


def dispatch_webhook_alert(
    webhook_url: str,
    payload: AlertPayload,
    *,
    sender: WebhookSender | None = None,
    timeout: float = 10.0,
) -> tuple[bool, int, str]:
    """Validate webhook_url against SSRF and POST compact JSON alert payload.

    Never raises: URL validation, DNS resolution, and transport failures all
    return ``(False, status, message)`` so callers can dispatch post-commit
    without exception risk. Non-2xx HTTP responses return ``(False, code, ...)``.

    ``sender`` is a test seam only: an injected sender receives the validated
    URL and skips the DNS layer entirely. Production callers must leave it
    ``None`` so the default path applies connect-time DNS pinning.
    """
    try:
        validated_url = _validate_https_webhook_url(webhook_url)
        envelope = {
            "text": f"[{payload.severity.upper()}] {payload.title}: {payload.summary}",
            "scigraph": payload.model_dump(mode="json"),
        }
        body = json.dumps(envelope, separators=(",", ":"), ensure_ascii=False).encode(
            "utf-8"
        )

        if sender is not None:
            status = sender(validated_url, body)
            ok = 200 <= status < 300
            message = f"Webhook returned HTTP {status}"
            return (ok, status, message)

        # Connect-time DNS pinning: the opener dials only the IPs validated
        # above, so a rebind between check and connect cannot redirect us.
        opener, pinned_url = _build_pinned_opener(validated_url, label="webhook URL")
        request = urllib.request.Request(
            pinned_url,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with opener.open(request, timeout=timeout) as response:
                status = int(getattr(response, "status", 200))
                ok = 200 <= status < 300
                return (ok, status, f"Webhook returned HTTP {status}")
        except urllib.error.HTTPError as exc:
            return (False, int(exc.code), f"Webhook returned HTTP {exc.code}: {exc.reason}")
    except ValueError as exc:
        return (False, 0, f"Webhook URL rejected: {exc}")
    except (OSError, http.client.HTTPException) as exc:
        return (False, 0, f"Webhook dispatch failed: {exc}")
