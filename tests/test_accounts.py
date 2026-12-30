"""Tests for operator-provisioned accounts and session auth (ADR-016)."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import pytest

import scigraph.accounts as accounts_mod
from scigraph.accounts import AccountStore, hash_password, verify_password
from scigraph.security import AuthGate, TokenPolicy, hash_bearer_token
from scigraph.server import _REQUEST_SCOPE, SciGraphApp
from scigraph.workspace import WorkspaceManager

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


def _routed_app(tmp_path: Path) -> tuple[SciGraphApp, AccountStore]:
    """Two-tenant routed server: org-a/ws-1 and org-b/ws-2 (ADR-018)."""
    wm = WorkspaceManager(tmp_path / "wsroot")
    wm.init_workspace("org-a", "ws-1", "A one")
    wm.init_workspace("org-b", "ws-2", "B two")
    store = AccountStore(tmp_path / "accounts.json")
    store.add_account(
        "a@x.edu", _PASSWORD, role="adjudicator",
        org_id="org-a", workspace_id="ws-1", iterations=1_000,
    )
    store.add_account(
        "b@x.edu", _PASSWORD, role="adjudicator",
        org_id="org-b", workspace_id="ws-2", iterations=1_000,
    )
    store.add_account(
        "orgonly@x.edu", _PASSWORD, role="admin",
        org_id="org-a", iterations=1_000,
    )
    gate = AuthGate((), session_resolver=store.resolve_session_policy)
    app = SciGraphApp(auth_gate=gate, workspace_manager=wm, account_store=store)
    return app, store


def _login_as(app: SciGraphApp, email: str) -> str:
    status, _, body = app.handle_request(
        "POST", "/api/v1/auth/login",
        json.dumps({"email": email, "password": _PASSWORD}).encode(),
    )
    assert status == 200
    return str(json.loads(body)["token"])


class TestRoutedMode:
    """ADR-018: per-request (org_id, workspace_id) scope from token claims."""

    def test_routed_mode_without_auth_is_fail_closed(self, tmp_path: Path) -> None:
        # No auth mechanism → no token claims → no scope → empty graph.
        # The serve CLI rejects this configuration; the app itself
        # degrades to an empty view rather than guessing a tenant.
        wm = WorkspaceManager(tmp_path / "wsroot")
        wm.init_workspace("org-a", "ws-1", "A one")
        app = SciGraphApp(workspace_manager=wm)
        assert app.routed_mode
        status, _, body = app.handle_request("GET", "/api/v1/papers")
        assert status == 200
        assert json.loads(body)["count"] == 0

    def test_login_reports_workspace_id(self, tmp_path: Path) -> None:
        app, _ = _routed_app(tmp_path)
        status, _, body = app.handle_request(
            "POST", "/api/v1/auth/login",
            json.dumps({"email": "a@x.edu", "password": _PASSWORD}).encode(),
        )
        assert status == 200
        payload = json.loads(body)
        assert payload["workspace_id"] == "ws-1"
        assert payload["org_id"] == "org-a"

    def test_scoped_tokens_resolve_own_workspace(self, tmp_path: Path) -> None:
        app, _ = _routed_app(tmp_path)
        ta = _login_as(app, "a@x.edu")
        tb = _login_as(app, "b@x.edu")

        # Audit log is workspace-scoped: each tenant sees only its own events.
        status, _, body = app.handle_request(
            "GET", "/api/v1/audit", incoming_header=f"Bearer {ta}"
        )
        assert status == 200
        orgs = {e["org_id"] for e in json.loads(body)["events"]}
        assert orgs == {"org-a"}

        status, _, body = app.handle_request(
            "GET", "/api/v1/audit", incoming_header=f"Bearer {tb}"
        )
        assert status == 200
        orgs = {e["org_id"] for e in json.loads(body)["events"]}
        assert orgs == {"org-b"}

    def test_org_scoped_token_rejected_in_routed_mode(self, tmp_path: Path) -> None:
        app, _ = _routed_app(tmp_path)
        token = _login_as(app, "orgonly@x.edu")
        status, _, body = app.handle_request(
            "GET", "/api/v1/papers", incoming_header=f"Bearer {token}"
        )
        assert status == 403
        assert "workspace_scope_required" in json.loads(body)["error"]

    def test_unknown_workspace_fails_closed(self, tmp_path: Path) -> None:
        app, store = _routed_app(tmp_path)
        store.add_account(
            "ghost@x.edu", _PASSWORD, role="reader",
            org_id="org-a", workspace_id="nope", iterations=1_000,
        )
        token = _login_as(app, "ghost@x.edu")
        status, _, body = app.handle_request(
            "GET", "/api/v1/papers", incoming_header=f"Bearer {token}"
        )
        assert status == 404
        assert "Workspace not found" in json.loads(body)["error"]

    def test_static_token_workspace_claim(self, tmp_path: Path) -> None:
        wm = WorkspaceManager(tmp_path / "wsroot")
        wm.init_workspace("org-b", "ws-2", "B two")
        raw = "sgstat_routedtoken123"
        gate = AuthGate(
            [
                TokenPolicy(
                    token_sha256=hash_bearer_token(raw),
                    org_id="org-b",
                    role="reader",
                    label="static",
                    workspace_id="ws-2",
                )
            ]
        )
        app = SciGraphApp(auth_gate=gate, workspace_manager=wm)
        status, _, body = app.handle_request(
            "GET", "/api/v1/papers", incoming_header=f"Bearer {raw}"
        )
        assert status == 200
        # Org-scoped static token (no workspace_id) is rejected.
        raw2 = "sgstat_orgtoken123456"
        app2 = SciGraphApp(
            auth_gate=AuthGate(
                [
                    TokenPolicy(
                        token_sha256=hash_bearer_token(raw2),
                        org_id="org-b",
                        role="reader",
                        label="static2",
                    )
                ]
            ),
            workspace_manager=wm,
        )
        status, _, body = app2.handle_request(
            "GET", "/api/v1/papers", incoming_header=f"Bearer {raw2}"
        )
        assert status == 403

    def test_scope_does_not_leak_between_requests(self, tmp_path: Path) -> None:
        app, _ = _routed_app(tmp_path)
        ta = _login_as(app, "a@x.edu")
        app.handle_request(
            "GET", "/api/v1/papers", incoming_header=f"Bearer {ta}"
        )
        # The request-scoped contextvar is restored after dispatch.
        assert _REQUEST_SCOPE.get() is None


def test_account_store_rejects_corrupt_file(tmp_path: Path) -> None:
    path = tmp_path / "accounts.json"
    path.write_text("{corrupt", encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid accounts file"):
        AccountStore(path)


class TestOrcidIdMatching:
    def test_add_account_with_orcid_id(self, tmp_path: Path) -> None:
        store = AccountStore(tmp_path / "accounts.json")
        account = store.add_account(
            "ada@uni.edu",
            _PASSWORD,
            role="reader",
            org_id="org-1",
            orcid_id="0000-0002-1825-0097",
            iterations=1_000,
        )
        assert account.orcid_id == "0000-0002-1825-0097"

    def test_add_account_rejects_bad_orcid_id(self, tmp_path: Path) -> None:
        store = AccountStore(tmp_path / "accounts.json")
        with pytest.raises(ValueError, match="Invalid ORCID iD"):
            store.add_account(
                "ada@uni.edu",
                _PASSWORD,
                role="reader",
                org_id="org-1",
                orcid_id="not-an-orcid-id",
                iterations=1_000,
            )

    def test_issue_session_for_orcid_id(self, tmp_path: Path) -> None:
        store = AccountStore(tmp_path / "accounts.json")
        store.add_account(
            "ada@uni.edu",
            _PASSWORD,
            role="reader",
            org_id="org-1",
            orcid_id="0000-0002-1825-0097",
            iterations=1_000,
        )
        token = store.issue_session_for_orcid_id("0000-0002-1825-0097")
        assert token is not None
        info = store.session_info(token)
        assert info is not None and info["email"] == "ada@uni.edu"
        assert store.issue_session_for_orcid_id("0000-0000-0000-0001") is None

    def test_issue_session_for_orcid_id_disabled_account(
        self, tmp_path: Path
    ) -> None:
        store = AccountStore(tmp_path / "accounts.json")
        store.add_account(
            "ada@uni.edu",
            _PASSWORD,
            role="reader",
            org_id="org-1",
            orcid_id="0000-0002-1825-0097",
            iterations=1_000,
        )
        store.set_disabled("ada@uni.edu", True)
        assert store.issue_session_for_orcid_id("0000-0002-1825-0097") is None


class TestPasswordResetStore:
    def test_request_confirm_rotates_password(self, tmp_path: Path) -> None:
        store = _store(tmp_path)
        token = store.request_password_reset("alice@example.edu")
        assert token is not None
        assert token.startswith("sgreset_")

        assert store.confirm_password_reset(token, "new-password-12345") is True
        # Old password dead, new password works.
        assert store.authenticate("alice@example.edu", _PASSWORD) is None
        assert (
            store.authenticate("alice@example.edu", "new-password-12345")
            is not None
        )

    def test_token_is_single_use(self, tmp_path: Path) -> None:
        store = _store(tmp_path)
        token = store.request_password_reset("alice@example.edu")
        assert token is not None
        assert store.confirm_password_reset(token, "new-password-12345")
        assert not store.confirm_password_reset(token, "another-password")

    def test_unknown_disabled_and_malformed_email(self, tmp_path: Path) -> None:
        store = _store(tmp_path)
        assert store.request_password_reset("nobody@example.edu") is None
        assert store.request_password_reset("not-an-email") is None
        store.set_disabled("alice@example.edu", True)
        assert store.request_password_reset("alice@example.edu") is None

    def test_rerequest_invalidates_prior_token(self, tmp_path: Path) -> None:
        store = _store(tmp_path)
        first = store.request_password_reset("alice@example.edu")
        second = store.request_password_reset("alice@example.edu")
        assert first is not None and second is not None
        assert first != second
        assert not store.confirm_password_reset(first, "new-password-12345")
        assert store.confirm_password_reset(second, "new-password-12345")

    def test_expired_token_rejected(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store = _store(tmp_path)
        monkeypatch.setattr(
            accounts_mod, "_RESET_TOKEN_TTL", timedelta(seconds=-1)
        )
        token = store.request_password_reset("alice@example.edu")
        assert token is not None
        assert not store.confirm_password_reset(token, "new-password-12345")

    def test_weak_password_rejected_and_token_survives(self, tmp_path: Path) -> None:
        store = _store(tmp_path)
        token = store.request_password_reset("alice@example.edu")
        assert token is not None
        assert not store.confirm_password_reset(token, "short")
        # A failed confirm does not consume the token.
        assert store.confirm_password_reset(token, "new-password-12345")

    def test_confirm_revokes_sessions(self, tmp_path: Path) -> None:
        store = _store(tmp_path)
        session = store.authenticate("alice@example.edu", _PASSWORD)
        assert session is not None
        token = store.request_password_reset("alice@example.edu")
        assert token is not None
        assert store.confirm_password_reset(token, "new-password-12345")
        assert store.session_info(session) is None

    def test_persistence_round_trip(self, tmp_path: Path) -> None:
        path = tmp_path / "accounts.json"
        store = AccountStore(path)
        store.add_account(
            "alice@example.edu", _PASSWORD, role="reader",
            org_id="demo-org", iterations=1_000,
        )
        token = store.request_password_reset("alice@example.edu")
        assert token is not None
        reloaded = AccountStore(path)
        assert reloaded.confirm_password_reset(token, "new-password-12345")

    def test_used_tokens_not_persisted(self, tmp_path: Path) -> None:
        path = tmp_path / "accounts.json"
        store = AccountStore(path)
        store.add_account(
            "alice@example.edu", _PASSWORD, role="reader",
            org_id="demo-org", iterations=1_000,
        )
        token = store.request_password_reset("alice@example.edu")
        assert token is not None
        assert store.confirm_password_reset(token, "new-password-12345")
        # Used/expired tokens are filtered on load, so the consumed token
        # stays dead across a store reload.
        reloaded = AccountStore(path)
        assert not reloaded.confirm_password_reset(token, "another-password")


class TestPasswordResetEndpoints:
    _WEBHOOK = "https://hooks.example.com/reset"

    def _app(
        self,
        tmp_path: Path,
        *,
        webhook: bool = True,
        sender: Callable[[str, bytes], int] | None = None,
    ) -> tuple[SciGraphApp, AccountStore]:
        store = AccountStore(tmp_path / "accounts.json")
        store.add_account(
            "alice@example.edu", _PASSWORD, role="reader",
            org_id="demo-org", iterations=1_000,
        )
        gate = AuthGate((), session_resolver=store.resolve_session_policy)
        app = SciGraphApp(
            auth_gate=gate,
            org_id="demo-org",
            account_store=store,
            password_reset_webhook_url=self._WEBHOOK if webhook else None,
            password_reset_sender=sender,
        )
        return app, store

    def test_request_delivers_token_and_confirm_rotates(
        self, tmp_path: Path
    ) -> None:
        captured: list[tuple[str, bytes]] = []

        def sender(url: str, body: bytes) -> int:
            captured.append((url, body))
            return 200

        app, store = self._app(tmp_path, sender=sender)

        status, _, body = app.handle_request(
            "POST",
            "/api/v1/auth/password-reset/request",
            json.dumps({"email": "alice@example.edu"}).encode(),
            remote_addr="9.9.9.9",
        )
        assert status == 200
        payload = json.loads(body)
        assert payload["accepted"] is True
        assert "sgreset_" not in body

        assert len(captured) == 1
        envelope = json.loads(captured[0][1])
        token = envelope["scigraph"]["reset_token"]
        assert token.startswith("sgreset_")

        status, _, _ = app.handle_request(
            "POST",
            "/api/v1/auth/password-reset/confirm",
            json.dumps(
                {"token": token, "password": "new-password-12345"}
            ).encode(),
            remote_addr="9.9.9.9",
        )
        assert status == 200
        assert store.authenticate("alice@example.edu", _PASSWORD) is None
        assert (
            store.authenticate("alice@example.edu", "new-password-12345")
            is not None
        )

    def test_request_is_generic_for_unknown_email(
        self, tmp_path: Path
    ) -> None:
        calls: list[str] = []

        def sender(url: str, body: bytes) -> int:
            calls.append(url)
            return 200

        app, _ = self._app(tmp_path, sender=sender)
        status, _, body = app.handle_request(
            "POST",
            "/api/v1/auth/password-reset/request",
            json.dumps({"email": "ghost@example.edu"}).encode(),
        )
        assert status == 200
        assert json.loads(body)["accepted"] is True
        assert calls == []

    def test_request_without_webhook_still_generic(
        self, tmp_path: Path
    ) -> None:
        app, _ = self._app(tmp_path, webhook=False)
        status, _, body = app.handle_request(
            "POST",
            "/api/v1/auth/password-reset/request",
            json.dumps({"email": "alice@example.edu"}).encode(),
        )
        assert status == 200
        assert json.loads(body)["accepted"] is True
        # Confirm still works against a token minted directly.
        status, _, _ = app.handle_request(
            "POST",
            "/api/v1/auth/password-reset/confirm",
            json.dumps({"token": "sgreset_bogus", "password": "x" * 12}).encode(),
        )
        assert status == 400

    def test_delivery_failure_stays_generic(
        self, tmp_path: Path
    ) -> None:
        def sender(url: str, body: bytes) -> int:
            return 500

        app, _ = self._app(tmp_path, sender=sender)
        status, _, body = app.handle_request(
            "POST",
            "/api/v1/auth/password-reset/request",
            json.dumps({"email": "alice@example.edu"}).encode(),
        )
        assert status == 200
        assert json.loads(body)["accepted"] is True

    def test_reset_rate_limited(self, tmp_path: Path) -> None:
        app, _ = self._app(tmp_path, sender=lambda u, b: 200)
        body = json.dumps({"email": "alice@example.edu"}).encode()
        for _ in range(10):
            status, _, _ = app.handle_request(
                "POST",
                "/api/v1/auth/password-reset/request",
                body,
                remote_addr="1.1.1.1",
            )
            assert status == 200
        status, _, _ = app.handle_request(
            "POST",
            "/api/v1/auth/password-reset/request",
            body,
            remote_addr="1.1.1.1",
        )
        assert status == 429
        # Confirm shares the limiter.
        status, _, _ = app.handle_request(
            "POST",
            "/api/v1/auth/password-reset/confirm",
            json.dumps({"token": "sgreset_x", "password": "x" * 12}).encode(),
            remote_addr="1.1.1.1",
        )
        assert status == 429

    def test_bad_payloads(self, tmp_path: Path) -> None:
        app, _ = self._app(tmp_path, sender=lambda u, b: 200)
        for bad in (b"not json", b"[1]", b'{"email": 1}', b'{"email": ""}'):
            status, _, _ = app.handle_request(
                "POST",
                "/api/v1/auth/password-reset/request",
                bad,
            )
            assert status == 400
        status, _, _ = app.handle_request(
            "POST",
            "/api/v1/auth/password-reset/confirm",
            json.dumps({"token": "sgreset_x"}).encode(),
        )
        assert status == 400

    def test_reset_requires_accounts(self) -> None:
        app = SciGraphApp()
        status, _, _ = app.handle_request(
            "POST",
            "/api/v1/auth/password-reset/request",
            json.dumps({"email": "a@b.co"}).encode(),
        )
        assert status == 404


class TestUpdateAccount:
    def test_update_role_org_label_workspace(self, tmp_path: Path) -> None:
        store = _store(tmp_path)
        updated = store.update_account(
            "alice@example.edu",
            role="adjudicator",
            org_id="other-org",
            label="Alice A.",
            workspace_id="ws-9",
        )
        assert updated.role == "adjudicator"
        assert updated.org_id == "other-org"
        assert updated.label == "Alice A."
        assert updated.workspace_id == "ws-9"
        # Persisted and visible to policy resolution.
        reloaded = AccountStore(tmp_path / "accounts.json")
        account = reloaded.get_account("alice@example.edu")
        assert account is not None
        assert account.role == "adjudicator"
        assert account.workspace_id == "ws-9"

    def test_workspace_tri_state(self, tmp_path: Path) -> None:
        store = _store(tmp_path)
        store.update_account("alice@example.edu", workspace_id="ws-1")
        # Default sentinel keeps the value untouched.
        kept = store.update_account("alice@example.edu", role="ingestor")
        assert kept.workspace_id == "ws-1"
        # Explicit None clears it.
        cleared = store.update_account("alice@example.edu", workspace_id=None)
        assert cleared.workspace_id is None

    def test_noop_returns_account_unchanged(self, tmp_path: Path) -> None:
        store = _store(tmp_path)
        before = store.get_account("alice@example.edu")
        after = store.update_account("alice@example.edu")
        assert after == before

    def test_unknown_account_and_bad_values(self, tmp_path: Path) -> None:
        store = _store(tmp_path)
        with pytest.raises(ValueError, match="Unknown account"):
            store.update_account("nobody@example.edu", role="admin")
        with pytest.raises(ValueError, match="Unknown role"):
            store.update_account("alice@example.edu", role="superuser")  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="org_id"):
            store.update_account("alice@example.edu", org_id="  ")
        with pytest.raises(ValueError, match="workspace_id"):
            store.update_account("alice@example.edu", workspace_id=" ")
        with pytest.raises(ValueError, match="label"):
            store.update_account("alice@example.edu", label="")

    def test_sessions_pick_up_role_change_live(self, tmp_path: Path) -> None:
        store = _store(tmp_path)
        token = store.authenticate("alice@example.edu", _PASSWORD)
        assert token is not None
        policy = store.resolve_session_policy(token)
        assert policy is not None and policy.role == "reader"
        store.update_account("alice@example.edu", role="admin")
        policy = store.resolve_session_policy(token)
        assert policy is not None and policy.role == "admin"
        # The session itself is not revoked by an account update.
        assert store.session_info(token) is not None

    def test_update_does_not_disturb_orcid_link(self, tmp_path: Path) -> None:
        store = _store(tmp_path)
        store.link_orcid_id("alice@example.edu", "0000-0002-1825-0097")
        store.update_account("alice@example.edu", role="admin")
        account = store.get_account("alice@example.edu")
        assert account is not None
        assert account.orcid_id == "0000-0002-1825-0097"


class TestAccountAdminEndpoints:
    def _admin_app(self, tmp_path: Path) -> tuple[SciGraphApp, AccountStore, str, str]:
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

        return app, store, login("admin@example.edu"), login("alice@example.edu")

    def test_list_accounts_sanitized(self, tmp_path: Path) -> None:
        app, _, admin_token, reader_token = self._admin_app(tmp_path)

        status, _, body = app.handle_request(
            "GET", "/api/v1/auth/accounts",
            incoming_header=f"Bearer {admin_token}",
        )
        assert status == 200
        accounts = json.loads(body)["accounts"]
        assert len(accounts) == 2
        for entry in accounts:
            assert "password_hash" not in entry
        alice = next(a for a in accounts if a["email"] == "alice@example.edu")
        assert alice["role"] == "reader"
        assert alice["org_id"] == "demo-org"

        # Reader role is denied; unauthenticated is gated.
        status, _, _ = app.handle_request(
            "GET", "/api/v1/auth/accounts",
            incoming_header=f"Bearer {reader_token}",
        )
        assert status == 403
        status, _, _ = app.handle_request("GET", "/api/v1/auth/accounts")
        assert status == 401

    def test_update_via_endpoint(self, tmp_path: Path) -> None:
        app, store, admin_token, _ = self._admin_app(tmp_path)

        status, _, body = app.handle_request(
            "POST", "/api/v1/auth/accounts/update",
            json.dumps(
                {
                    "email": "alice@example.edu",
                    "role": "ingestor",
                    "org_id": "other-org",
                    "workspace_id": "ws-3",
                    "label": "Alice",
                }
            ).encode(),
            incoming_header=f"Bearer {admin_token}",
        )
        assert status == 200
        account = json.loads(body)["account"]
        assert account["role"] == "ingestor"
        assert account["workspace_id"] == "ws-3"
        assert "password_hash" not in account
        stored = store.get_account("alice@example.edu")
        assert stored is not None and stored.role == "ingestor"

        # workspace_id:null clears; absent key keeps.
        status, _, body = app.handle_request(
            "POST", "/api/v1/auth/accounts/update",
            json.dumps({"email": "alice@example.edu", "workspace_id": None}).encode(),
            incoming_header=f"Bearer {admin_token}",
        )
        assert status == 200
        assert json.loads(body)["account"]["workspace_id"] is None

        # Bad payloads and unknown accounts fail closed.
        for bad in (
            b"not json",
            b"[1]",
            b"{}",
            b'{"email": 1}',
            b'{"email": "alice@example.edu", "role": 1}',
            b'{"email": "alice@example.edu", "workspace_id": 1}',
        ):
            status, _, _ = app.handle_request(
                "POST", "/api/v1/auth/accounts/update", bad,
                incoming_header=f"Bearer {admin_token}",
            )
            assert status == 400
        status, _, _ = app.handle_request(
            "POST", "/api/v1/auth/accounts/update",
            json.dumps({"email": "alice@example.edu", "role": "superuser"}).encode(),
            incoming_header=f"Bearer {admin_token}",
        )
        assert status == 400
        status, _, _ = app.handle_request(
            "POST", "/api/v1/auth/accounts/update",
            json.dumps({"email": "ghost@example.edu", "role": "admin"}).encode(),
            incoming_header=f"Bearer {admin_token}",
        )
        assert status == 400

        # Method check.
        status, _, _ = app.handle_request(
            "GET", "/api/v1/auth/accounts/update",
            incoming_header=f"Bearer {admin_token}",
        )
        assert status == 405

    def test_update_requires_accounts(self) -> None:
        app = SciGraphApp()
        status, _, _ = app.handle_request("GET", "/api/v1/auth/accounts")
        assert status == 404
        status, _, _ = app.handle_request(
            "POST", "/api/v1/auth/accounts/update", b"{}"
        )
        assert status == 404
