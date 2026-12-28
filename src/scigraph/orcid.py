"""ORCID OAuth2 authorization-code client for SciGraph sign-in.

Scope is deliberately minimal: ``/authenticate`` only. ORCID proves the
auditor controls a verified ORCID iD and a verified email; SciGraph then
email-matches against operator-provisioned accounts (ADR-016). ORCID
never provisions accounts itself.

The HTTP transport is injectable so tests never touch the network.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

# (method, url, headers, body_bytes) -> (status, response_bytes)
OrcidTransport = Callable[[str, str, dict[str, str], bytes | None], tuple[int, bytes]]

ORCID_ID_RE = re.compile(r"^\d{4}-\d{4}-\d{4}-\d{3}[\dX]$")
_REQUEST_TIMEOUT = 15.0


class OrcidConfig(BaseModel):
    """Static ORCID client registration."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    client_id: str = Field(min_length=1)
    client_secret: str | None = None
    redirect_uri: str = Field(min_length=1)
    # Member API base — https://orcid.org in production,
    # https://sandbox.orcid.org for the ORCID sandbox.
    member_base_url: str = "https://orcid.org"
    # Public record API base — https://pub.orcid.org, or
    # https://pub.sandbox.orcid.org for the sandbox.
    public_api_url: str = "https://pub.orcid.org"


class OrcidError(Exception):
    """ORCID exchange/record fetch failed or returned an unusable payload."""


def _default_transport(
    method: str, url: str, headers: dict[str, str], body: bytes | None
) -> tuple[int, bytes]:
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=_REQUEST_TIMEOUT) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def generate_pkce_pair() -> tuple[str, str]:
    """Return ``(code_verifier, code_challenge)`` for an S256 PKCE flow.

    ORCID requires PKCE for public clients; confidential clients accept it
    too, so callers always send it.
    """
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def _extract_orcid_id(value: object) -> str | None:
    """ORCID token responses carry the iD as a bare string or a path object."""
    if isinstance(value, str) and ORCID_ID_RE.fullmatch(value):
        return value
    if isinstance(value, dict):
        for key in ("path", "value", "uri"):
            candidate = value.get(key)
            if isinstance(candidate, str):
                tail = candidate.rstrip("/").rsplit("/", 1)[-1]
                if ORCID_ID_RE.fullmatch(tail):
                    return tail
    return None


class OrcidClient:
    """Thin ORCID OAuth2 client; all network I/O goes through ``transport``."""

    def __init__(
        self,
        config: OrcidConfig,
        *,
        transport: OrcidTransport | None = None,
    ) -> None:
        self._config = config
        self._transport = transport if transport is not None else _default_transport

    @property
    def config(self) -> OrcidConfig:
        return self._config

    def authorize_url(self, state: str, code_challenge: str) -> str:
        """Build the ORCID authorize redirect for the ``/authenticate`` scope."""
        query = urllib.parse.urlencode(
            {
                "client_id": self._config.client_id,
                "response_type": "code",
                "scope": "/authenticate",
                "redirect_uri": self._config.redirect_uri,
                "state": state,
                "code_challenge": code_challenge,
                "code_challenge_method": "S256",
            }
        )
        return f"{self._config.member_base_url}/oauth/authorize?{query}"

    def _request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str],
        body: bytes | None = None,
    ) -> tuple[int, dict[str, Any]]:
        status, raw = self._transport(method, url, headers, body)
        try:
            parsed = json.loads(raw.decode("utf-8")) if raw else {}
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise OrcidError(f"ORCID returned invalid JSON (HTTP {status})") from exc
        if not isinstance(parsed, dict):
            raise OrcidError(f"ORCID returned non-object JSON (HTTP {status})")
        return status, parsed

    def exchange_code(self, code: str, code_verifier: str) -> tuple[str, str]:
        """Exchange an authorization code; returns ``(access_token, orcid_id)``."""
        form = {
            "grant_type": "authorization_code",
            "client_id": self._config.client_id,
            "redirect_uri": self._config.redirect_uri,
            "code": code,
            "code_verifier": code_verifier,
        }
        if self._config.client_secret:
            form["client_secret"] = self._config.client_secret
        status, payload = self._request(
            "POST",
            f"{self._config.member_base_url}/oauth/token",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            body=urllib.parse.urlencode(form).encode("utf-8"),
        )
        if status != 200:
            detail = json.dumps(payload)[:200]
            raise OrcidError(
                f"ORCID token exchange failed (HTTP {status}): {detail}"
            )
        access_token = payload.get("access_token")
        orcid_id = _extract_orcid_id(payload.get("orcid"))
        if not isinstance(access_token, str) or not access_token or orcid_id is None:
            raise OrcidError("ORCID token response missing access_token or orcid iD")
        return access_token, orcid_id

    def fetch_verified_emails(self, access_token: str, orcid_id: str) -> list[str]:
        """Return ORCID-verified emails from the member's public record."""
        status, payload = self._request(
            "GET",
            f"{self._config.public_api_url}/v3.0/{orcid_id}/record",
            headers={"Accept": "application/json", "Authorization": f"Bearer {access_token}"},
        )
        if status != 200:
            detail = json.dumps(payload)[:200]
            raise OrcidError(f"ORCID record fetch failed (HTTP {status}): {detail}")
        person = payload.get("person")
        emails_obj = person.get("emails") if isinstance(person, dict) else None
        # ORCID v3 record JSON nests the array under "email" (singular).
        entries = (
            emails_obj.get("email")
            if isinstance(emails_obj, dict)
            else None
        )
        if not isinstance(entries, list):
            raise OrcidError("ORCID record has no email section")
        verified: list[tuple[bool, str]] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            email = entry.get("email")
            if (
                isinstance(email, str)
                and entry.get("verified") is True
                and "@" in email
            ):
                verified.append((entry.get("primary") is True, email.strip().lower()))
        verified.sort(key=lambda item: not item[0])
        return [email for _, email in verified]
