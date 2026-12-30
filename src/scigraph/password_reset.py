"""Password-reset token delivery over an operator-configured webhook.

SciGraph is local-first and has no mail dependency, so self-serve reset
delivery rides the same webhook seam as pipeline alerts: the operator
points ``password_reset_webhook_url`` at an HTTPS endpoint (Slack/
Discord bridge, internal mail gateway, ticketing hook) that receives the
single-use token and forwards it to the user. The webhook URL is
configuration, not user input, but it still passes the public-HTTPS +
connect-time DNS-pinning guard so a poisoned config cannot exfiltrate
tokens to link-local or metadata addresses.
"""

from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.request
from collections.abc import Callable

from scigraph.net_guard import (
    build_pinned_https_opener,
    validate_public_https_url,
)

PasswordResetSender = Callable[[str, bytes], int]

_build_pinned_opener = build_pinned_https_opener


def deliver_reset_token(
    webhook_url: str,
    *,
    email: str,
    token: str,
    sender: PasswordResetSender | None = None,
    timeout: float = 10.0,
) -> tuple[bool, int, str]:
    """POST a password-reset notification to the configured webhook.

    Never raises: URL validation, DNS resolution, and transport failures
    all return ``(False, status, message)`` so the auth endpoint can stay
    generic. ``sender`` is a test seam only — an injected sender receives
    the validated URL and skips DNS pinning; production callers must
    leave it ``None``.
    """
    try:
        validated_url = validate_public_https_url(
            webhook_url, label="password reset webhook URL"
        )
        envelope = {
            "text": (
                f"SciGraph password reset for {email}: "
                f"token {token} (single-use, expires in 1 hour)"
            ),
            "scigraph": {
                "kind": "password_reset",
                "email": email,
                "reset_token": token,
                "expires_in_seconds": 3600,
            },
        }
        body = json.dumps(
            envelope, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")

        if sender is not None:
            status = sender(validated_url, body)
            ok = 200 <= status < 300
            return (ok, status, f"Webhook returned HTTP {status}")

        opener, pinned_url = _build_pinned_opener(
            validated_url, label="password reset webhook URL"
        )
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
            return (
                False,
                int(exc.code),
                f"Webhook returned HTTP {exc.code}: {exc.reason}",
            )
    except ValueError as exc:
        return (False, 0, f"Webhook URL rejected: {exc}")
    except (OSError, http.client.HTTPException) as exc:
        return (False, 0, f"Webhook dispatch failed: {exc}")
