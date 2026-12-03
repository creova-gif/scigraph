"""Tests for operator-provisioned accounts and session auth (ADR-016)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scigraph.accounts import AccountStore, hash_password, verify_password
from scigraph.security import AuthGate
from scigraph.server import SciGraphApp

_PASSWORD = "correct-horse-battery"


def _store(tmp_path: Path) -> AccountStore:
    store = AccountStore(tmp_path / "accounts.json")
    store.add_account(
        "Alice@Example.EDU",
        _PASSWORD,
        role="reader",
        org_id="demo-org",
        iterations=1_000,
    )
    return store


class TestPasswordHashing:
    def test_round_trip(self) -> None:
        stored = hash_password(_PASSWORD, iterations=1_000)
        assert verify_password(_PASSWORD, stored)
        assert not verify_password("wrong-password", stored)

    def test_malformed_hash_rejected(self) -> None:
        assert not verify_password(_PASSWORD, "not-a-hash")
        assert not verify_password(_PASSWORD, "pbkdf2_sha256$abc$$")


class TestAccountStore:
    def test_add_and_authenticate(self, tmp_path: Path) -> None:
        store = _store(tmp_path)
        accounts = store.list_accounts()
        assert len(accounts) == 1
        assert accounts[0].email == "alice@example.edu"  # normalized
        assert store.authenticate("alice@example.edu", _PASSWORD) is not None
        # Email lookup is case-insensitive.
        assert store.authenticate("ALICE@example.edu", _PASSWORD) is not None

    def test_wrong_password_and_unknown_user(self, tmp_path: Path) -> None:
        store = _store(tmp_path)
        assert store.authenticate("alice@example.edu", "wrong-password") is None
        assert store.authenticate("nobody@example.edu", _PASSWORD) is None

    def test_disabled_account_cannot_authenticate(self, tmp_path: Path) -> None:
        store = _store(tmp_path)
        token = store.authenticate("alice@example.edu", _PASSWORD)
        assert token is not None
        store.set_disabled("alice@example.edu", True)
        assert store.authenticate("alice@example.edu", _PASSWORD) is None
        # Disabling revoked the live session.
        assert store.session_info(token) is None
        store.set_disabled("alice@example.edu", False)
        assert store.authenticate("alice@example.edu", _PASSWORD) is not None

    def test_change_password_revokes_sessions(self, tmp_path: Path) -> None:
        store = _store(tmp_path)
        token = store.authenticate("alice@example.edu", _PASSWORD)
        assert token is not None
        store.change_password("alice@example.edu", "new-correct-horse")
        assert store.session_info(token) is None
        assert store.authenticate("alice@example.edu", _PASSWORD) is None
        assert (
            store.authenticate("alice@example.edu", "new-correct-horse")
            is not None
        )

    def test_remove_account_revokes_sessions(self, tmp_path: Path) -> None:
        store = _store(tmp_path)
        token = store.authenticate("alice@example.edu", _PASSWORD)
        assert token is not None
        store.remove_account("alice@example.edu")
        assert store.session_info(token) is None
        assert store.authenticate("alice@example.edu", _PASSWORD) is None

    def test_duplicate_and_bad_input_rejected(self, tmp_path: Path) -> None:
        store = _store(tmp_path)
        with pytest.raises(ValueError, match="already exists"):
            store.add_account(
                "alice@example.edu", _PASSWORD, role="reader",
                org_id="demo-org", iterations=1_000,
            )
        with pytest.raises(ValueError, match="Password"):
            store.add_account(
                "short@example.edu", "short", role="reader",
                org_id="demo-org", iterations=1_000,
            )
        with pytest.raises(ValueError, match="Invalid email"):
            store.add_account(
                "not-an-email", _PASSWORD, role="reader",
                org_id="demo-org", iterations=1_000,
            )

    def test_session_info_and_policy_resolution(self, tmp_path: Path) -> None:
        store = _store(tmp_path)
        token = store.authenticate("alice@example.edu", _PASSWORD)
        assert token is not None
        assert token.startswith("sgsess_")
        info = store.session_info(token)
        assert info is not None
        assert info["kind"] == "account"
        assert info["email"] == "alice@example.edu"
        assert info["role"] == "reader"
        assert info["org_id"] == "demo-org"
        policy = store.resolve_session_policy(token)
        assert policy is not None
        assert policy.role == "reader"
        assert policy.org_id == "demo-org"
        assert policy.label == "user:alice@example.edu"
        # Raw token is never persisted — only its digest.
        raw = (tmp_path / "accounts.json").read_text(encoding="utf-8")
        assert token not in raw
        assert policy.token_sha256 in raw

    def test_revoked_session_stays_dead(self, tmp_path: Path) -> None:
        store = _store(tmp_path)
        token = store.authenticate("alice@example.edu", _PASSWORD)
        assert token is not None
        assert store.revoke_session(token)
        assert store.session_info(token) is None
        assert store.resolve_session_policy(token) is None
        # Re-revoking is idempotent; unknown tokens return False.
        assert store.revoke_session(token)
        assert not store.revoke_session("sgsess_not-a-real-token")

    def test_list_and_revoke_sessions_by_id(self, tmp_path: Path) -> None:
        store = _store(tmp_path)
        token = store.authenticate("alice@example.edu", _PASSWORD)
        assert token is not None
        sessions = store.list_sessions()
        assert len(sessions) == 1
        entry = sessions[0]
        assert entry["email"] == "alice@example.edu"
        assert entry["revoked"] is False
        # The exposed id is the digest — never the raw token.
        assert entry["session_id"] != token
        assert str(entry["session_id"]) in (tmp_path / "accounts.json").read_text()

        # Revoke by id kills the session; second revoke is a no-op.
        assert store.revoke_session_by_id(str(entry["session_id"]))
        assert store.session_info(token) is None
        assert not store.revoke_session_by_id(str(entry["session_id"]))
        assert not store.revoke_session_by_id("0" * 64)
        # Revoked sessions are hidden by default, visible on request.
        assert store.list_sessions() == []
        assert len(store.list_sessions(include_revoked=True)) == 1

    def test_persistence_round_trip(self, tmp_path: Path) -> None:
        path = tmp_path / "accounts.json"
        store = AccountStore(path)
        store.add_account(
            "bob@example.edu", _PASSWORD, role="admin",
            org_id="demo-org", iterations=1_000,
        )
        token = store.authenticate("bob@example.edu", _PASSWORD)
        assert token is not None
        reloaded = AccountStore(path)
        assert reloaded.authenticate("bob@example.edu", _PASSWORD) is not None
        assert reloaded.session_info(token) is not None


def _app_with_accounts(tmp_path: Path) -> tuple[SciGraphApp, AccountStore]:
    store = AccountStore(tmp_path / "accounts.json")
    store.add_account(
        "alice@example.edu", _PASSWORD, role="reader",
        org_id="demo-org", iterations=1_000,
    )
    gate = AuthGate((), session_resolver=store.resolve_session_policy)
    app = SciGraphApp(
        auth_gate=gate, org_id="demo-org", account_store=store
    )
    return app, store


def _login(app: SciGraphApp) -> str:
    status, _, body = app.handle_request(
        "POST",
        "/api/v1/auth/login",
        json.dumps(
            {"email": "alice@example.edu", "password": _PASSWORD}
        ).encode(),
    )
    assert status == 200
    return str(json.loads(body)["token"])


class TestAuthEndpoints:
    def test_login_me_logout_flow(self, tmp_path: Path) -> None:
        app, _ = _app_with_accounts(tmp_path)

        # Shell is served ungated so the browser can reach sign-in.
        status, _, body = app.handle_request("GET", "/")
        assert status == 200
        assert '"accounts_enabled":true' in body.replace(" ", "")

        # API stays gated without credentials.
        status, _, _ = app.handle_request("GET", "/api/v1/claims")
        assert status == 401

        token = _login(app)

        status, _, body = app.handle_request(
            "GET", "/api/v1/auth/me",
            incoming_header=f"Bearer {token}",
        )
        assert status == 200
        me = json.loads(body)
        assert me["kind"] == "account"
        assert me["email"] == "alice@example.edu"
        assert me["role"] == "reader"

        # The session token authorizes ordinary gated endpoints.
        status, _, _ = app.handle_request(
            "GET", "/api/v1/claims",
            incoming_header=f"Bearer {token}",
        )
        assert status == 200

        status, _, body = app.handle_request(
            "POST", "/api/v1/auth/logout",
            incoming_header=f"Bearer {token}",
        )
        assert status == 200
        assert json.loads(body)["revoked"] is True

        # After logout the token is dead everywhere.
        status, _, _ = app.handle_request(
            "GET", "/api/v1/auth/me",
            incoming_header=f"Bearer {token}",
        )
        assert status == 401
        status, _, _ = app.handle_request(
            "GET", "/api/v1/claims",
            incoming_header=f"Bearer {token}",
        )
        assert status == 401

    def test_login_failures(self, tmp_path: Path) -> None:
        app, _ = _app_with_accounts(tmp_path)

        # Disabled accounts get the same generic 401.
        status, _, body = app.handle_request(
            "POST",
            "/api/v1/auth/login",
            json.dumps(
                {"email": "alice@example.edu", "password": "wrong-password"}
            ).encode(),
        )
        assert status == 401
        assert "invalid credentials" in json.loads(body)["error"]

        for bad_body in (b"not json", b"[1,2]", b'{"email": 1}'):
            status, _, _ = app.handle_request(
                "POST", "/api/v1/auth/login", bad_body
            )
            assert status == 400

        # Unauthenticated GET is stopped by the auth gate before dispatch.
        status, _, _ = app.handle_request("GET", "/api/v1/auth/login")
        assert status == 401
        # An authenticated caller sees the real method check.
        token = _login(app)
        status, _, _ = app.handle_request(
            "GET", "/api/v1/auth/login",
            incoming_header=f"Bearer {token}",
        )
        assert status == 405

    def test_login_rate_limited(self, tmp_path: Path) -> None:
        app, _ = _app_with_accounts(tmp_path)
        body = json.dumps(
            {"email": "alice@example.edu", "password": "wrong-password"}
        ).encode()
        for _ in range(10):
            status, _, _ = app.handle_request(
                "POST", "/api/v1/auth/login", body, remote_addr="1.2.3.4"
            )
            assert status == 401
        status, _, _ = app.handle_request(
            "POST", "/api/v1/auth/login", body, remote_addr="1.2.3.4"
        )
        assert status == 429
        # Other clients unaffected.
        status, _, _ = app.handle_request(
            "POST", "/api/v1/auth/login", body, remote_addr="5.6.7.8"
        )
        assert status == 401

    def test_org_mismatch_rejected(self, tmp_path: Path) -> None:
        app, _ = _app_with_accounts(tmp_path)
        token = _login(app)
        # Rebind the app to a different org — session org no longer matches.
        app.org_id = "other-org"
        status, _, body = app.handle_request(
            "GET", "/api/v1/claims",
            incoming_header=f"Bearer {token}",
        )
        assert status == 403
        assert "org_id" in json.loads(body)["error"]

    def test_session_admin_endpoints(self, tmp_path: Path) -> None:
        store = AccountStore(tmp_path / "accounts.json")
        store.add_account(
            "admin@example.edu", _PASSWORD, role="admin",
            org_id="demo-org", iterations=1_000,
        )
        store.add_account(
            "alice@example.edu", _PASSWORD, role="reader",
            org_id="demo-org", iterations=1_000,
        )
        gate = AuthGate((), session_resolver=store.resolve_session_policy)
        app = SciGraphApp(auth_gate=gate, org_id="demo-org", account_store=store)

        def login(email: str) -> str:
            status, _, body = app.handle_request(
                "POST", "/api/v1/auth/login",
                json.dumps({"email": email, "password": _PASSWORD}).encode(),
            )
            assert status == 200
            return str(json.loads(body)["token"])

        admin_token = login("admin@example.edu")
        reader_token = login("alice@example.edu")

        # Admin lists sessions.
        status, _, body = app.handle_request(
            "GET", "/api/v1/auth/sessions",
            incoming_header=f"Bearer {admin_token}",
        )
        assert status == 200
        sessions = json.loads(body)["sessions"]
        assert len(sessions) == 2
        alice_session = next(s for s in sessions if s["email"] == "alice@example.edu")

        # Reader role is denied.
        status, _, _ = app.handle_request(
            "GET", "/api/v1/auth/sessions",
            incoming_header=f"Bearer {reader_token}",
        )
        assert status == 403

        # Admin revokes alice's session by id.
        status, _, body = app.handle_request(
            "POST", "/api/v1/auth/sessions/revoke",
            json.dumps({"session_id": alice_session["session_id"]}).encode(),
            incoming_header=f"Bearer {admin_token}",
        )
        assert status == 200
        assert json.loads(body)["revoked"] is True

        # Alice's token is dead; admin's still works.
        status, _, _ = app.handle_request(
            "GET", "/api/v1/auth/me",
            incoming_header=f"Bearer {reader_token}",
        )
        assert status == 401
        status, _, _ = app.handle_request(
            "GET", "/api/v1/auth/sessions",
            incoming_header=f"Bearer {admin_token}",
        )
        assert status == 200

        # Bad bodies and unknown ids fail closed.
        for bad in (b"not json", b"{}", b'{"session_id": 1}'):
            status, _, _ = app.handle_request(
                "POST", "/api/v1/auth/sessions/revoke", bad,
                incoming_header=f"Bearer {admin_token}",
            )
            assert status == 400
        status, _, _ = app.handle_request(
            "POST", "/api/v1/auth/sessions/revoke",
            json.dumps({"session_id": "0" * 64}).encode(),
            incoming_header=f"Bearer {admin_token}",
        )
        assert status == 400

        # GET on the revoke path is a method error, not a dispatch.
        status, _, _ = app.handle_request(
            "GET", "/api/v1/auth/sessions/revoke",
            incoming_header=f"Bearer {admin_token}",
        )
        assert status == 405

    def test_auth_endpoints_require_accounts(self) -> None:
        # Without an AccountStore the auth routes don't exist at all.
        app = SciGraphApp()
        for method, path in (
            ("GET", "/api/v1/auth/me"),
            ("POST", "/api/v1/auth/login"),
            ("POST", "/api/v1/auth/logout"),
        ):
            status, _, _ = app.handle_request(method, path, b"{}")
            assert status == 404


def test_account_store_rejects_corrupt_file(tmp_path: Path) -> None:
    path = tmp_path / "accounts.json"
    path.write_text("{corrupt", encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid accounts file"):
        AccountStore(path)
