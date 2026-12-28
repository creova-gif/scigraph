"""ORCID OAuth sign-in: client parsing + server endpoints (fake transport)."""

from __future__ import annotations

import base64
import hashlib
import json
import re
from pathlib import Path

import pytest

from scigraph.accounts import AccountStore
from scigraph.orcid import (
    OrcidClient,
    OrcidConfig,
    OrcidError,
    OrcidTransport,
    _extract_orcid_id,
    generate_pkce_pair,
)
from scigraph.security import AuthGate
from scigraph.server import SciGraphApp


def _config(**overrides: object) -> OrcidConfig:
    base: dict[str, object] = {
        "client_id": "APP-123",
        "redirect_uri": "http://localhost:8765/api/v1/auth/orcid/callback",
    }
    base.update(overrides)
    return OrcidConfig.model_validate(base)


def _transport_record(
    calls: list[tuple[str, str]],
    *,
    bodies: list[bytes | None] | None = None,
    token_payload: dict[str, object] | None = None,
    record_payload: dict[str, object] | None = None,
    status: int = 200,
) -> OrcidTransport:
    def _transport(
        method: str, url: str, headers: dict[str, str], body: bytes | None
    ) -> tuple[int, bytes]:
        calls.append((method, url))
        if bodies is not None:
            bodies.append(body)
        if url.endswith("/oauth/token"):
            return status, json.dumps(
                token_payload
                if token_payload is not None
                else {
                    "access_token": "tok-123",
                    "orcid": "0000-0002-1825-0097",
                }
            ).encode()
        return status, json.dumps(
            record_payload
            if record_payload is not None
            else {
                "person": {
                    "emails": {
                        "email": [
                            {
                                "email": "ada@uni.edu",
                                "primary": True,
                                "verified": True,
                            },
                            {
                                "email": "unverified@uni.edu",
                                "primary": False,
                                "verified": False,
                            },
                        ]
                    }
                }
            }
        ).encode()

    return _transport


# ---------- OrcidClient ----------


def test_authorize_url_contains_required_params() -> None:
    client = OrcidClient(_config())
    url = client.authorize_url("state-xyz", "challenge-abc")
    assert url.startswith("https://orcid.org/oauth/authorize?")
    assert "client_id=APP-123" in url
    assert "response_type=code" in url
    assert "scope=%2Fauthenticate" in url
    assert "state=state-xyz" in url
    assert "redirect_uri=" in url
    assert "code_challenge=challenge-abc" in url
    assert "code_challenge_method=S256" in url


def test_generate_pkce_pair_challenge_matches_verifier() -> None:
    verifier, challenge = generate_pkce_pair()
    assert 43 <= len(verifier) <= 128
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    expected = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    assert challenge == expected


def test_exchange_code_returns_token_and_orcid_id() -> None:
    calls: list[tuple[str, str]] = []
    bodies: list[bytes | None] = []
    client = OrcidClient(
        _config(), transport=_transport_record(calls, bodies=bodies)
    )
    access_token, orcid_id = client.exchange_code("the-code", "verifier-xyz")
    assert access_token == "tok-123"
    assert orcid_id == "0000-0002-1825-0097"
    assert calls == [("POST", "https://orcid.org/oauth/token")]
    assert b"code_verifier=verifier-xyz" in (bodies[0] or b"")


def test_exchange_code_sends_secret_when_configured() -> None:
    bodies: list[bytes | None] = []

    def transport(
        method: str, url: str, headers: dict[str, str], body: bytes | None
    ) -> tuple[int, bytes]:
        bodies.append(body)
        return 200, json.dumps(
            {"access_token": "t", "orcid": {"path": "0000-0002-1825-0097"}}
        ).encode()

    client = OrcidClient(
        _config(client_secret="shh"), transport=transport
    )
    _, orcid_id = client.exchange_code("c", "v")
    assert orcid_id == "0000-0002-1825-0097"
    assert b"client_secret=shh" in (bodies[0] or b"")


def test_exchange_code_http_error_raises() -> None:
    client = OrcidClient(
        _config(),
        transport=lambda *a: (400, b'{"error":"invalid_grant"}'),
    )
    with pytest.raises(OrcidError):
        client.exchange_code("bad", "v")


def test_fetch_verified_emails_only_verified_primary_first() -> None:
    calls: list[tuple[str, str]] = []
    client = OrcidClient(_config(), transport=_transport_record(calls))
    emails = client.fetch_verified_emails("tok-123", "0000-0002-1825-0097")
    assert emails == ["ada@uni.edu"]
    method, url = calls[0]
    assert method == "GET"
    assert url == "https://pub.orcid.org/v3.0/0000-0002-1825-0097/record"


def test_fetch_verified_emails_primary_sorts_first() -> None:
    payload = {
        "person": {
            "emails": {
                "email": [
                    {"email": "second@x.edu", "primary": False, "verified": True},
                    {"email": "first@x.edu", "primary": True, "verified": True},
                ]
            }
        }
    }
    client = OrcidClient(
        _config(),
        transport=lambda *a: (200, json.dumps(payload).encode()),
    )
    assert client.fetch_verified_emails("t", "0000-0002-1825-0097") == [
        "first@x.edu",
        "second@x.edu",
    ]


def test_extract_orcid_id_forms() -> None:
    assert _extract_orcid_id("0000-0002-1825-0097") == "0000-0002-1825-0097"
    assert _extract_orcid_id({"path": "0000-0002-1825-0097"}) == "0000-0002-1825-0097"
    assert _extract_orcid_id({"uri": "https://orcid.org/0000-0002-1825-0097"}) == (
        "0000-0002-1825-0097"
    )
    assert _extract_orcid_id("not-an-id") is None
    assert _extract_orcid_id(None) is None


# ---------- AccountStore session helpers ----------


def _store(tmp_path: Path) -> AccountStore:
    store = AccountStore(tmp_path / "accounts.json")
    store.add_account(
        email="ada@uni.edu",
        password="correct horse",
        role="reader",
        org_id="org-1",
        label="Ada",
    )
    return store


def test_issue_session_for_email_requires_existing_account(tmp_path: Path) -> None:
    store = _store(tmp_path)
    assert store.issue_session_for_email("nobody@uni.edu") is None
    token = store.issue_session_for_email("ADA@UNI.EDU")
    assert token is not None
    info = store.session_info(token)
    assert info is not None and info["email"] == "ada@uni.edu"


def test_link_orcid_id_first_link_wins(tmp_path: Path) -> None:
    store = _store(tmp_path)
    assert store.link_orcid_id("ada@uni.edu", "0000-0002-1825-0097")
    assert store.link_orcid_id("ada@uni.edu", "0000-0002-1825-0097")
    assert not store.link_orcid_id("ada@uni.edu", "0000-0003-0000-0001")
    accounts = {a.email: a for a in store.list_accounts()}
    assert accounts["ada@uni.edu"].orcid_id == "0000-0002-1825-0097"


# ---------- Server endpoints ----------


def _app(
    tmp_path: Path,
    calls: list[tuple[str, str]],
    bodies: list[bytes | None] | None = None,
) -> SciGraphApp:
    store = _store(tmp_path)
    client = OrcidClient(
        _config(), transport=_transport_record(calls, bodies=bodies)
    )
    gate = AuthGate((), session_resolver=store.resolve_session_policy)
    return SciGraphApp(auth_gate=gate, account_store=store, orcid_client=client)


def test_orcid_start_redirects_to_authorize(tmp_path: Path) -> None:
    calls: list[tuple[str, str]] = []
    app = _app(tmp_path, calls)
    resp = app._dispatch("GET", "/api/v1/auth/orcid/start", b"", None, "test")
    assert resp.status == 302
    assert resp.location is not None
    assert resp.location.startswith("https://orcid.org/oauth/authorize?")
    assert "state=" in resp.location
    assert "code_challenge=" in resp.location
    assert "code_challenge_method=S256" in resp.location


def test_orcid_endpoints_404_when_not_configured(tmp_path: Path) -> None:
    store = _store(tmp_path)
    app = SciGraphApp(account_store=store)
    resp = app._dispatch("GET", "/api/v1/auth/orcid/start", b"", None, "test")
    assert resp.status == 404


def _callback_state(app: SciGraphApp) -> str:
    resp = app._dispatch("GET", "/api/v1/auth/orcid/start", b"", None, "test")
    assert resp.location is not None
    return resp.location.split("state=")[1].split("&")[0]


def test_orcid_callback_success_returns_session_page(tmp_path: Path) -> None:
    calls: list[tuple[str, str]] = []
    bodies: list[bytes | None] = []
    app = _app(tmp_path, calls, bodies=bodies)
    state = _callback_state(app)
    resp = app._dispatch(
        "GET",
        f"/api/v1/auth/orcid/callback?code=abc&state={state}",
        b"",
        None,
        "test",
    )
    assert resp.status == 200
    assert "localStorage.setItem" in resp.body
    assert "ada@uni.edu" in resp.body
    assert "0000-0002-1825-0097" in resp.body
    # token exchange + record fetch both happened
    assert ("POST", "https://orcid.org/oauth/token") in calls
    assert b"code_verifier=" in (bodies[0] or b"")
    assert (
        "GET",
        "https://pub.orcid.org/v3.0/0000-0002-1825-0097/record",
    ) in calls
    # session works
    token = re.search(r"setItem\('scigraph\.bearer_token',\"([^\"]+)\"\)", resp.body)
    assert token is not None
    _, _, me_body = app.handle_request(
        "GET", "/api/v1/auth/me", incoming_header=f"Bearer {token.group(1)}"
    )
    me = json.loads(me_body)
    assert me["email"] == "ada@uni.edu"
    assert me["orcid_id"] == "0000-0002-1825-0097"


def test_orcid_callback_state_is_single_use(tmp_path: Path) -> None:
    calls: list[tuple[str, str]] = []
    app = _app(tmp_path, calls)
    state = _callback_state(app)
    url = f"/api/v1/auth/orcid/callback?code=abc&state={state}"
    first = app._dispatch("GET", url, b"", None, "test")
    assert first.status == 200
    second = app._dispatch("GET", url, b"", None, "test")
    assert second.status == 403


def test_orcid_callback_unknown_state_rejected(tmp_path: Path) -> None:
    calls: list[tuple[str, str]] = []
    app = _app(tmp_path, calls)
    resp = app._dispatch(
        "GET", "/api/v1/auth/orcid/callback?code=abc&state=bogus", b"", None, "test"
    )
    assert resp.status == 403
    assert calls == []  # never reached ORCID


def test_orcid_callback_no_matching_account(tmp_path: Path) -> None:
    store = _store(tmp_path)
    payload = {
        "person": {
            "emails": {
                "email": [
                    {"email": "stranger@else.edu", "primary": True, "verified": True}
                ]
            }
        }
    }

    def transport(
        method: str, url: str, headers: dict[str, str], body: bytes | None
    ) -> tuple[int, bytes]:
        if url.endswith("/oauth/token"):
            return 200, json.dumps(
                {"access_token": "t", "orcid": "0000-0002-1825-0097"}
            ).encode()
        return 200, json.dumps(payload).encode()

    client = OrcidClient(_config(), transport=transport)
    gate = AuthGate((), session_resolver=store.resolve_session_policy)
    app = SciGraphApp(auth_gate=gate, account_store=store, orcid_client=client)
    state = _callback_state(app)
    resp = app._dispatch(
        "GET", f"/api/v1/auth/orcid/callback?code=c&state={state}", b"", None, "test"
    )
    assert resp.status == 403
    assert "no SciGraph account" in resp.body


def test_orcid_callback_orcid_id_match_skips_record_fetch(
    tmp_path: Path,
) -> None:
    """Pre-linked iD signs in without reading the member record."""
    calls: list[tuple[str, str]] = []
    app = _app(tmp_path, calls)
    store = app.account_store
    assert store is not None
    assert store.link_orcid_id("ada@uni.edu", "0000-0002-1825-0097")
    state = _callback_state(app)
    resp = app._dispatch(
        "GET",
        f"/api/v1/auth/orcid/callback?code=abc&state={state}",
        b"",
        None,
        "test",
    )
    assert resp.status == 200
    assert "ada@uni.edu" in resp.body
    # Only the token exchange ran — no /record fetch needed.
    assert calls == [("POST", "https://orcid.org/oauth/token")]


def test_orcid_callback_orcid_error_param(tmp_path: Path) -> None:
    calls: list[tuple[str, str]] = []
    app = _app(tmp_path, calls)
    resp = app._dispatch(
        "GET", "/api/v1/auth/orcid/callback?error=access_denied", b"", None, "test"
    )
    assert resp.status == 403
    assert calls == []
