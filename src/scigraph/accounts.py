"""Local account auth: operator-provisioned users issuing session tokens.

Accounts are *not* self-serve — per the AXIOM commercial model (ADR-016)
eval licenses are issued by sales, so an operator creates users with
``scigraph account add`` and hands out credentials out of band. Sessions
are bearer tokens that resolve through :class:`AuthGate`'s session
resolver, so every existing endpoint, the MCP HTTP transport, and the
AXIOM UI work unchanged.

Storage is a single JSON document (``accounts.json``) written atomically
via :func:`scigraph.io_utils.atomic_write_text`. Passwords are PBKDF2-
HMAC-SHA256; session tokens are stored only as SHA-256 digests, matching
the ``TokenPolicy`` hashing convention in :mod:`scigraph.security`.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, field_validator

from scigraph.io_utils import atomic_write_text
from scigraph.orcid import ORCID_ID_RE
from scigraph.security import (
    _ROLE_RANK,
    ApiRole,
    TokenPolicy,
    hash_bearer_token,
)

# OWASP PBKDF2-HMAC-SHA256 recommendation (2023). Stored per-password so the
# work factor can be raised later without invalidating existing hashes.
_PASSWORD_ITERATIONS = 600_000
_SESSION_TTL = timedelta(days=30)
_RESET_TOKEN_TTL = timedelta(hours=1)
_MIN_PASSWORD_LENGTH = 12
_MAX_PASSWORD_LENGTH = 1024
_MAX_EMAIL_LENGTH = 254
_SESSION_TOKEN_PREFIX = "sgsess_"
_RESET_TOKEN_PREFIX = "sgreset_"
_STORE_VERSION: Literal[1] = 1

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class _KeepWorkspace:
    """Sentinel type for ``update_account``'s tri-state workspace_id."""


_KEEP_WORKSPACE = _KeepWorkspace()


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _iso(dt: datetime) -> str:
    return dt.isoformat()


def _parse_iso(value: str) -> datetime:
    return datetime.fromisoformat(value)


def hash_password(password: str, *, iterations: int = _PASSWORD_ITERATIONS) -> str:
    """Return a ``pbkdf2_sha256$<iter>$<salt_hex>$<hash_hex>`` string."""
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, iterations
    )
    return (
        f"pbkdf2_sha256${iterations}${salt.hex()}${digest.hex()}"
    )


def verify_password(password: str, stored: str) -> bool:
    """Constant-time PBKDF2 verification; False on any malformed hash."""
    try:
        scheme, iter_s, salt_hex, hash_hex = stored.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        iterations = int(iter_s)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(hash_hex)
    except (ValueError, UnicodeDecodeError):
        return False
    if iterations < 1 or not salt or not expected:
        return False
    candidate = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, iterations
    )
    return hmac.compare_digest(candidate, expected)


def normalize_email(email: str) -> str:
    """Lowercase + strip; raises ValueError on malformed input."""
    normalized = email.strip().lower()
    if (
        not normalized
        or len(normalized) > _MAX_EMAIL_LENGTH
        or _EMAIL_RE.fullmatch(normalized) is None
    ):
        raise ValueError(f"Invalid email address: {email!r}")
    return normalized


class Account(BaseModel):
    """One operator-provisioned user."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    email: str
    password_hash: str
    role: ApiRole
    org_id: str
    label: str
    created_at: str
    disabled: bool = False
    workspace_id: str | None = None
    orcid_id: str | None = None

    @field_validator("email")
    @classmethod
    def _validate_email(cls, value: str) -> str:
        return normalize_email(value)


class SessionRecord(BaseModel):
    """A live or revoked session; only the token digest is persisted."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    token_sha256: str
    email: str
    created_at: str
    expires_at: str
    revoked: bool = False

    @field_validator("token_sha256")
    @classmethod
    def _validate_digest(cls, value: str) -> str:
        if re.fullmatch(r"[0-9a-f]{64}", value) is None:
            raise ValueError("token_sha256 must be a sha256 hex digest")
        return value


class PasswordResetToken(BaseModel):
    """A single-use password-reset credential; only the digest persists."""

    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    token_sha256: str
    email: str
    created_at: str
    expires_at: str
    used: bool = False

    @field_validator("token_sha256")
    @classmethod
    def _validate_digest(cls, value: str) -> str:
        if re.fullmatch(r"[0-9a-f]{64}", value) is None:
            raise ValueError("token_sha256 must be a sha256 hex digest")
        return value


class _StoreFile(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    version: Literal[1] = _STORE_VERSION
    accounts: list[Account] = []
    sessions: list[SessionRecord] = []
    resets: list[PasswordResetToken] = []


class AccountStore:
    """Thread-safe account + session store persisted as one JSON document."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = threading.RLock()
        self._accounts: dict[str, Account] = {}
        self._sessions: dict[str, SessionRecord] = {}
        self._resets: dict[str, PasswordResetToken] = {}
        self._load()

    # ---------- persistence ----------

    def _load(self) -> None:
        if not self._path.exists():
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            store = _StoreFile.model_validate(raw)
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            raise ValueError(
                f"Invalid accounts file {self._path}: {exc}"
            ) from exc
        now = _utcnow()
        for account in store.accounts:
            self._accounts[account.email] = account
        for session in store.sessions:
            if session.revoked:
                continue
            try:
                if _parse_iso(session.expires_at) <= now:
                    continue
            except ValueError:
                continue
            self._sessions[session.token_sha256] = session
        for reset in store.resets:
            if reset.used:
                continue
            try:
                if _parse_iso(reset.expires_at) <= now:
                    continue
            except ValueError:
                continue
            self._resets[reset.token_sha256] = reset

    def _persist_locked(self) -> None:
        payload = _StoreFile(
            accounts=sorted(self._accounts.values(), key=lambda a: a.email),
            sessions=sorted(
                self._sessions.values(), key=lambda s: s.created_at
            ),
            resets=sorted(
                self._resets.values(), key=lambda r: r.created_at
            ),
        )
        atomic_write_text(
            self._path,
            json.dumps(payload.model_dump(mode="json"), indent=2, sort_keys=True)
            + "\n",
            create_parents=True,
        )
        if os.name == "posix":
            # The store holds password hashes and session digests; enforce
            # owner-only reads regardless of umask/tempfile defaults.
            os.chmod(self._path, 0o600)

    # ---------- account management ----------

    def add_account(
        self,
        email: str,
        password: str,
        *,
        role: ApiRole,
        org_id: str,
        label: str | None = None,
        workspace_id: str | None = None,
        orcid_id: str | None = None,
        iterations: int = _PASSWORD_ITERATIONS,
    ) -> Account:
        """Create a user. Raises ValueError on bad input or duplicate email."""
        normalized = normalize_email(email)
        if not (_MIN_PASSWORD_LENGTH <= len(password) <= _MAX_PASSWORD_LENGTH):
            raise ValueError(
                f"Password must be {_MIN_PASSWORD_LENGTH}-"
                f"{_MAX_PASSWORD_LENGTH} characters"
            )
        if not org_id.strip():
            raise ValueError("org_id must be a non-empty string")
        if workspace_id is not None and not workspace_id.strip():
            raise ValueError("workspace_id must be a non-empty slug or null")
        if orcid_id is not None and not ORCID_ID_RE.fullmatch(orcid_id):
            raise ValueError(f"Invalid ORCID iD: {orcid_id}")
        account = Account(
            email=normalized,
            password_hash=hash_password(password, iterations=iterations),
            role=role,
            org_id=org_id.strip(),
            label=(label or normalized)[:200],
            created_at=_iso(_utcnow()),
            workspace_id=(
                workspace_id.strip() if workspace_id is not None else None
            ),
            orcid_id=orcid_id,
        )
        with self._lock:
            if normalized in self._accounts:
                raise ValueError(f"Account already exists: {normalized}")
            self._accounts[normalized] = account
            self._persist_locked()
        return account

    def list_accounts(self) -> list[Account]:
        with self._lock:
            return sorted(self._accounts.values(), key=lambda a: a.email)

    def get_account(self, email: str) -> Account | None:
        with self._lock:
            return self._accounts.get(normalize_email(email))

    def set_disabled(self, email: str, disabled: bool) -> Account:
        """Enable/disable a user; disabling revokes all live sessions."""
        normalized = normalize_email(email)
        with self._lock:
            account = self._accounts.get(normalized)
            if account is None:
                raise ValueError(f"Unknown account: {normalized}")
            updated = account.model_copy(update={"disabled": disabled})
            self._accounts[normalized] = updated
            if disabled:
                self._revoke_sessions_for_locked(normalized)
            self._persist_locked()
            return updated

    def change_password(self, email: str, password: str) -> None:
        """Rotate a password; all existing sessions for the user are revoked."""
        normalized = normalize_email(email)
        if not (_MIN_PASSWORD_LENGTH <= len(password) <= _MAX_PASSWORD_LENGTH):
            raise ValueError(
                f"Password must be {_MIN_PASSWORD_LENGTH}-"
                f"{_MAX_PASSWORD_LENGTH} characters"
            )
        with self._lock:
            account = self._accounts.get(normalized)
            if account is None:
                raise ValueError(f"Unknown account: {normalized}")
            updated = account.model_copy(
                update={
                    "password_hash": hash_password(password),
                }
            )
            self._accounts[normalized] = updated
            self._revoke_sessions_for_locked(normalized)
            self._persist_locked()

    def remove_account(self, email: str) -> None:
        normalized = normalize_email(email)
        with self._lock:
            if normalized not in self._accounts:
                raise ValueError(f"Unknown account: {normalized}")
            del self._accounts[normalized]
            self._revoke_sessions_for_locked(normalized)
            self._persist_locked()

    def update_account(
        self,
        email: str,
        *,
        role: ApiRole | None = None,
        org_id: str | None = None,
        label: str | None = None,
        workspace_id: str | None | _KeepWorkspace = _KEEP_WORKSPACE,
    ) -> Account:
        """Update role/org/label/workspace without recreating the account.

        Sessions resolve role and scope live from the account record, so a
        change takes effect on the next request — no revocation needed.
        ``workspace_id`` is tri-state: ``_KEEP_WORKSPACE`` (default) leaves
        it unchanged, ``None`` clears the workspace scope, a slug sets it.
        """
        normalized = normalize_email(email)
        if org_id is not None and not org_id.strip():
            raise ValueError("org_id must be a non-empty string")
        if isinstance(workspace_id, str) and not workspace_id.strip():
            raise ValueError("workspace_id must be a non-empty slug or null")
        if label is not None and not label.strip():
            raise ValueError("label must be a non-empty string")
        if role is not None and role not in _ROLE_RANK:
            raise ValueError(f"Unknown role: {role}")
        with self._lock:
            account = self._accounts.get(normalized)
            if account is None:
                raise ValueError(f"Unknown account: {normalized}")
            updates: dict[str, object] = {}
            if role is not None:
                updates["role"] = role
            if org_id is not None:
                updates["org_id"] = org_id.strip()
            if label is not None:
                updates["label"] = label.strip()[:200]
            if not isinstance(workspace_id, _KeepWorkspace):
                updates["workspace_id"] = (
                    workspace_id.strip()
                    if isinstance(workspace_id, str)
                    else None
                )
            if not updates:
                return account
            updated = account.model_copy(update=updates)
            self._accounts[normalized] = updated
            self._persist_locked()
            return updated

    # ---------- password reset ----------

    def request_password_reset(self, email: str) -> str | None:
        """Mint a single-use reset token for an enabled account.

        Returns the raw ``sgreset_…`` token — the caller MUST deliver it
        out-of-band (only its SHA-256 digest persists). Returns ``None``
        for unknown, disabled, or malformed emails so callers can answer
        generically without revealing whether the account exists. A new
        request invalidates any prior unused token for the same account,
        so at most one live reset credential exists per user.
        """
        try:
            normalized = normalize_email(email)
        except ValueError:
            return None
        with self._lock:
            account = self._accounts.get(normalized)
            if account is None or account.disabled:
                return None
            now = _utcnow()
            for digest, token in list(self._resets.items()):
                # Drop dead tokens globally and any prior live token for
                # this account — at most one live reset per user.
                try:
                    dead = _parse_iso(token.expires_at) <= now
                except ValueError:
                    dead = True
                if token.used or dead or token.email == normalized:
                    del self._resets[digest]
            raw_token = _RESET_TOKEN_PREFIX + secrets.token_urlsafe(32)
            digest = hash_bearer_token(raw_token)
            self._resets[digest] = PasswordResetToken(
                token_sha256=digest,
                email=normalized,
                created_at=_iso(now),
                expires_at=_iso(now + _RESET_TOKEN_TTL),
            )
            self._persist_locked()
            return raw_token

    def confirm_password_reset(self, raw_token: str, password: str) -> bool:
        """Consume a reset token and rotate the account password.

        Single-use: the token is marked ``used`` before the password write
        so a replayed token can never rotate twice. Success revokes all
        sessions for the account (same contract as ``change_password``).
        Returns False for unknown, used, expired, or malformed tokens and
        for accounts that no longer exist or are disabled.
        """
        digest = hash_bearer_token(raw_token)
        with self._lock:
            token = self._resets.get(digest)
            if token is None or token.used:
                return False
            try:
                if _parse_iso(token.expires_at) <= _utcnow():
                    return False
            except ValueError:
                return False
            account = self._accounts.get(token.email)
            if account is None or account.disabled:
                return False
            if not (_MIN_PASSWORD_LENGTH <= len(password) <= _MAX_PASSWORD_LENGTH):
                return False
            self._accounts[token.email] = account.model_copy(
                update={"password_hash": hash_password(password)}
            )
            self._resets[digest] = token.model_copy(update={"used": True})
            self._revoke_sessions_for_locked(token.email)
            self._persist_locked()
            return True

    # ---------- sessions ----------

    def authenticate(self, email: str, password: str) -> str | None:
        """Verify credentials and mint a session token, or return None.

        The PBKDF2 verify always runs — against the account's hash when the
        account exists, or a fixed dummy hash otherwise — so response timing
        does not reveal whether an email is registered.
        """
        try:
            normalized = normalize_email(email)
        except ValueError:
            normalized = ""
        with self._lock:
            account = self._accounts.get(normalized)
            stored_hash = (
                account.password_hash
                if account is not None and not account.disabled
                else _dummy_password_hash()
            )
            password_ok = verify_password(password, stored_hash)
            if account is None or account.disabled or not password_ok:
                return None
            return self._mint_session_locked(normalized)

    def _mint_session_locked(self, normalized: str) -> str:
        """Create a session record for an already-validated account email."""
        now = _utcnow()
        # Prune expired sessions so the store stays bounded.
        for digest, session in list(self._sessions.items()):
            try:
                if _parse_iso(session.expires_at) <= now:
                    del self._sessions[digest]
            except ValueError:
                del self._sessions[digest]
        raw_token = _SESSION_TOKEN_PREFIX + secrets.token_urlsafe(32)
        digest = hash_bearer_token(raw_token)
        self._sessions[digest] = SessionRecord(
            token_sha256=digest,
            email=normalized,
            created_at=_iso(now),
            expires_at=_iso(now + _SESSION_TTL),
        )
        self._persist_locked()
        return raw_token

    def issue_session_for_email(self, email: str) -> str | None:
        """Mint a session for an existing enabled account, or None.

        Used after an external identity provider (ORCID) has verified the
        email; the caller is responsible for having verified it upstream.
        """
        try:
            normalized = normalize_email(email)
        except ValueError:
            return None
        with self._lock:
            account = self._accounts.get(normalized)
            if account is None or account.disabled:
                return None
            return self._mint_session_locked(normalized)

    def issue_session_for_orcid_id(self, orcid_id: str) -> str | None:
        """Mint a session for the enabled account linked to ``orcid_id``.

        Primary ORCID sign-in match: the iD comes back in ORCID's own token
        response, so it is verified upstream and needs no email visibility.
        """
        with self._lock:
            for account in self._accounts.values():
                if (
                    account.orcid_id == orcid_id
                    and not account.disabled
                ):
                    return self._mint_session_locked(account.email)
            return None

    def link_orcid_id(self, email: str, orcid_id: str) -> bool:
        """Record the ORCID iD on an account; first link wins. Returns success."""
        try:
            normalized = normalize_email(email)
        except ValueError:
            return False
        with self._lock:
            account = self._accounts.get(normalized)
            if account is None:
                return False
            if account.orcid_id is not None and account.orcid_id != orcid_id:
                return False
            if account.orcid_id == orcid_id:
                return True
            self._accounts[normalized] = account.model_copy(
                update={"orcid_id": orcid_id}
            )
            self._persist_locked()
            return True

    def session_info(self, raw_token: str) -> dict[str, object] | None:
        """Public session details for ``/auth/me``, or None if not a session."""
        digest = hash_bearer_token(raw_token)
        with self._lock:
            session = self._sessions.get(digest)
            if session is None or session.revoked:
                return None
            account = self._accounts.get(session.email)
            if account is None or account.disabled:
                return None
            try:
                expires = _parse_iso(session.expires_at)
            except ValueError:
                return None
            if expires <= _utcnow():
                return None
            return {
                "kind": "account",
                "email": account.email,
                "role": account.role,
                "org_id": account.org_id,
                "workspace_id": account.workspace_id,
                "label": account.label,
                "orcid_id": account.orcid_id,
                "expires_at": session.expires_at,
            }

    def resolve_session_policy(self, raw_token: str) -> TokenPolicy | None:
        """AuthGate resolver: live session → TokenPolicy, else None."""
        info = self.session_info(raw_token)
        if info is None:
            return None
        return TokenPolicy(
            token_sha256=hash_bearer_token(raw_token),
            org_id=str(info["org_id"]),
            role=info["role"],  # type: ignore[arg-type]
            label=f"user:{info['email']}",
            workspace_id=(
                str(info["workspace_id"])
                if info.get("workspace_id") is not None
                else None
            ),
        )

    def revoke_session(self, raw_token: str) -> bool:
        digest = hash_bearer_token(raw_token)
        with self._lock:
            session = self._sessions.get(digest)
            if session is None:
                return False
            self._sessions[digest] = session.model_copy(update={"revoked": True})
            self._persist_locked()
            return True

    def list_sessions(self, *, include_revoked: bool = False) -> list[dict[str, object]]:
        """Public session metadata for admin listing.

        ``session_id`` is the token's SHA-256 digest — safe to expose
        because the digest is one-way and cannot authenticate. The raw
        token is never stored or returned.
        """
        with self._lock:
            sessions = [
                s for s in self._sessions.values() if include_revoked or not s.revoked
            ]
        return [
            {
                "session_id": s.token_sha256,
                "email": s.email,
                "created_at": s.created_at,
                "expires_at": s.expires_at,
                "revoked": s.revoked,
            }
            for s in sorted(sessions, key=lambda s: s.created_at)
        ]

    def revoke_session_by_id(self, session_id: str) -> bool:
        """Revoke a session by its digest id; False if unknown/already revoked."""
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None or session.revoked:
                return False
            self._sessions[session_id] = session.model_copy(update={"revoked": True})
            self._persist_locked()
            return True

    def _revoke_sessions_for_locked(self, email: str) -> None:
        for digest, session in list(self._sessions.items()):
            if session.email == email and not session.revoked:
                self._sessions[digest] = session.model_copy(
                    update={"revoked": True}
                )


_dummy_hash_cache: str | None = None


def _dummy_password_hash() -> str:
    """A real PBKDF2 hash of a random unknown password, for timing parity."""
    global _dummy_hash_cache
    if _dummy_hash_cache is None:
        _dummy_hash_cache = hash_password(
            secrets.token_urlsafe(24), iterations=_PASSWORD_ITERATIONS
        )
    return _dummy_hash_cache
