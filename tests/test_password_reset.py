"""Tests for webhook password-reset delivery (local-first, no mail dep)."""

from __future__ import annotations

import json

import pytest

from scigraph.password_reset import deliver_reset_token


class TestDeliverResetToken:
    def test_sender_seam_receives_envelope(self) -> None:
        captured: list[tuple[str, bytes]] = []

        def sender(url: str, body: bytes) -> int:
            captured.append((url, body))
            return 200

        ok, status, _ = deliver_reset_token(
            "https://hooks.example.com/reset",
            email="alice@example.edu",
            token="sgreset_abc",
            sender=sender,
        )
        assert ok and status == 200
        assert len(captured) == 1
        url, body = captured[0]
        assert url.startswith("https://hooks.example.com")
        envelope = json.loads(body)
        assert envelope["scigraph"]["kind"] == "password_reset"
        assert envelope["scigraph"]["reset_token"] == "sgreset_abc"
        assert envelope["scigraph"]["email"] == "alice@example.edu"

    def test_non_2xx_is_failure_not_exception(self) -> None:
        ok, status, _ = deliver_reset_token(
            "https://hooks.example.com/reset",
            email="a@b.co",
            token="sgreset_x",
            sender=lambda url, body: 503,
        )
        assert not ok and status == 503

    @pytest.mark.parametrize(
        "url",
        [
            "http://hooks.example.com/reset",
            "https://169.254.169.254/latest/meta-data",
            "https://localhost/reset",
            "not-a-url",
        ],
    )
    def test_invalid_or_private_url_rejected(self, url: str) -> None:
        ok, status, detail = deliver_reset_token(
            url,
            email="a@b.co",
            token="sgreset_x",
            sender=lambda u, b: 200,
        )
        assert not ok
        assert status == 0
        assert "rejected" in detail
