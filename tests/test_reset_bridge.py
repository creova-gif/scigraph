"""Tests for the operator-run password-reset delivery bridge."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from http.server import ThreadingHTTPServer
from typing import Any

import pytest

from scigraph.reset_bridge import (
    build_reset_link,
    load_config,
    make_handler,
    render_reset_email,
)

_SECRET = "s3cr3t-path-token"


def _config(**overrides: Any) -> dict[str, object]:
    config: dict[str, object] = {
        "base_url": "https://scigraph.example.com/",
        "secret": _SECRET,
        "smtp_host": "smtp.example.com",
        "smtp_port": 587,
        "smtp_user": "u",
        "smtp_password": "p",
        "smtp_from": "SciGraph <noreply@example.com>",
        "smtp_ssl": False,
        "bind_host": "127.0.0.1",
        "bind_port": 0,
    }
    config.update(overrides)
    return config


@pytest.fixture()
def bridge() -> Iterator[tuple[str, list[tuple[str, str, str]]]]:
    """Live bridge server on an ephemeral port; returns (base, sent)."""
    sent: list[tuple[str, str, str]] = []

    def fake_send(to: str, subject: str, body: str) -> None:
        sent.append((to, subject, body))

    server = ThreadingHTTPServer(
        ("127.0.0.1", 0), make_handler(_config(), fake_send)
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", sent
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _post(url: str, payload: object) -> tuple[int, dict[str, Any]]:
    body = (
        payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    )
    request = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def _envelope(email: str = "alice@example.edu", token: str = "sgreset_abc123") -> dict[str, object]:
    return {
        "text": "ignored by the bridge",
        "scigraph": {
            "kind": "password_reset",
            "email": email,
            "reset_token": token,
            "expires_in_seconds": 3600,
        },
    }


class TestBridgeEndpoint:
    def test_delivers_reset_email(self, bridge: Any) -> None:
        base, sent = bridge
        status, payload = _post(f"{base}/reset/{_SECRET}", _envelope())
        assert status == 200
        assert payload["delivered"] is True
        assert len(sent) == 1
        to, subject, body = sent[0]
        assert to == "alice@example.edu"
        assert "password reset" in subject.lower()
        assert "sgreset_abc123" in body
        # The deep link targets the sign-in screen's ?reset_token= param.
        assert "https://scigraph.example.com/?reset_token=sgreset_abc123" in body
        assert "1 hour" in body

    def test_wrong_secret_path_rejected(self, bridge: Any) -> None:
        base, sent = bridge
        for path in ("/reset/wrong", "/", "/reset/", f"/reset/{_SECRET}/extra"):
            status, _ = _post(f"{base}{path}", _envelope())
            assert status == 404
        assert sent == []

    def test_bad_payloads_rejected(self, bridge: Any) -> None:
        base, sent = bridge
        url = f"{base}/reset/{_SECRET}"
        for bad in (
            b"not json",
            b"[1,2]",
            json.dumps({"scigraph": {"kind": "other"}}).encode(),
            json.dumps({"scigraph": {"kind": "password_reset"}}).encode(),
            # Token must carry the sgreset_ prefix — no arbitrary strings.
            json.dumps(
                {
                    "scigraph": {
                        "kind": "password_reset",
                        "email": "a@b.co",
                        "reset_token": "not-a-reset-token",
                        "expires_in_seconds": 3600,
                    }
                }
            ).encode(),
        ):
            status, _ = _post(url, bad)
            assert status == 400
        assert sent == []

    def test_healthz_open(self, bridge: Any) -> None:
        base, _ = bridge
        with urllib.request.urlopen(f"{base}/healthz", timeout=5) as response:
            assert response.status == 200

    def test_delivery_failure_is_502_and_logs_no_token(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        def failing_send(to: str, subject: str, body: str) -> None:
            raise OSError("relay down")

        server = ThreadingHTTPServer(
            ("127.0.0.1", 0), make_handler(_config(), failing_send)
        )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{server.server_address[1]}"
            status, payload = _post(
                f"{base}/reset/{_SECRET}", _envelope(token="sgreset_secret99")
            )
            assert status == 502
            assert "secret99" not in json.dumps(payload)
            captured = capsys.readouterr()
            assert "secret99" not in captured.err
            assert "sgreset_" not in captured.err
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


class TestBridgeHelpers:
    def test_reset_link_quoting_and_trailing_slash(self) -> None:
        link = build_reset_link("https://h.example.com/", "sgreset_a b&c")
        assert link == "https://h.example.com/?reset_token=sgreset_a%20b%26c"

    def test_email_body_contains_link_and_expiry(self) -> None:
        subject, body = render_reset_email(
            email="a@b.co", link="https://h/?reset_token=t", expires_in_seconds=7200
        )
        assert "2 hours" in body
        assert "https://h/?reset_token=t" in body
        assert "single-use" in body
        subject, body = render_reset_email(
            email="a@b.co", link="l", expires_in_seconds=60
        )
        assert "1 hour" in body  # floor at 1 hour for sub-hour TTLs

    def test_load_config_requires_env(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for name in (
            "SCIGRAPH_BASE_URL",
            "BRIDGE_SECRET",
            "SMTP_HOST",
            "SMTP_FROM",
        ):
            monkeypatch.delenv(name, raising=False)
        with pytest.raises(ValueError, match="missing env"):
            load_config()
        monkeypatch.setenv("SCIGRAPH_BASE_URL", "https://h")
        monkeypatch.setenv("BRIDGE_SECRET", "s")
        monkeypatch.setenv("SMTP_HOST", "smtp.h")
        monkeypatch.setenv("SMTP_FROM", "f@h")
        config = load_config()
        assert config["bind_host"] == "127.0.0.1"
        assert config["smtp_port"] == 587
        assert config["smtp_ssl"] is False
