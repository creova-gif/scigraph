import io
import socket
import ssl
import urllib.request
from http.client import HTTPMessage
from typing import Any, cast

import pytest

from scigraph.net_guard import (
    NoRedirectHandler,
    _PinnedHTTPSConnection,
    _PinnedHTTPSHandler,
    assert_public_dns_resolution,
    build_pinned_https_opener,
    is_non_public_ip,
    resolve_public_ips,
    validate_public_https_url,
)

type _AddrInfoList = list[
    tuple[socket.AddressFamily, socket.SocketKind, int, str, tuple[str, int]]
]


@pytest.mark.parametrize(
    ("ip_str", "expected"),
    [
        ("93.184.216.34", False),
        ("8.8.8.8", False),
        ("2606:2800:220:1:248:1893:25c8:1946", False),
        ("127.0.0.1", True),
        ("10.0.0.1", True),
        ("172.16.0.1", True),
        ("192.168.1.1", True),
        ("169.254.169.254", True),
        ("100.64.0.1", True),
        ("0.0.0.0", True),
        ("224.0.0.1", True),
        ("240.0.0.1", True),
        ("::1", True),
        ("::", True),
        ("fc00::1", True),
        ("fe80::1", True),
        ("fe80::1%eth0", True),
        ("fe80::1%en0", True),
        ("fec0::1", True),
        ("::1%lo0", True),
        ("::ffff:127.0.0.1", True),
    ],
)
def test_is_non_public_ip(ip_str: str, expected: bool) -> None:
    assert is_non_public_ip(ip_str) is expected


def test_is_non_public_ip_rejects_invalid_ip() -> None:
    with pytest.raises(ValueError):
        is_non_public_ip("not-an-ip")


@pytest.mark.parametrize(
    "unsafe_url",
    [
        "http://example.org/resource",
        "file:///etc/passwd",
        "ftp://example.org/file",
        "https:///missing-host",
        "https://",
        "https://localhost/api",
        "https://LOCALHOST./api",
        "https://sub.localhost/api",
        "https://sub.localhost./api",
        "https://127.0.0.1/api",
        "https://10.0.0.1/internal",
        "https://172.16.0.5/internal",
        "https://192.168.1.10/internal",
        "https://169.254.169.254/latest/meta-data",
        "https://100.64.0.1/internal",
        "https://0.0.0.0/",
        "https://224.0.0.1/",
        "https://[::1]/api",
        "https://[fe80::1]/api",
        "https://[fc00::1]/api",
        "https://[::ffff:127.0.0.1]/api",
    ],
)
def test_validate_public_https_url_rejects_ssrf_targets(unsafe_url: str) -> None:
    with pytest.raises(ValueError):
        validate_public_https_url(unsafe_url)


@pytest.mark.parametrize(
    "valid_url",
    [
        "https://export.arxiv.org/api/query?search_query=all:test",
        "https://hooks.slack.com/services/T000/B000/XXXX",
        "https://93.184.216.34/resource",
    ],
)
def test_validate_public_https_url_accepts_public_https(valid_url: str) -> None:
    assert validate_public_https_url(valid_url) == valid_url


def test_validate_public_https_url_uses_custom_label() -> None:
    with pytest.raises(ValueError, match="webhook URL"):
        validate_public_https_url("http://example.org/hook", label="webhook URL")
    with pytest.raises(ValueError, match="webhook URL"):
        validate_public_https_url("https://localhost/hook", label="webhook URL")


def test_assert_public_dns_resolution_accepts_public_ips(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_getaddrinfo(host: str, port: object) -> _AddrInfoList:
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0)),
            (
                socket.AF_INET6,
                socket.SOCK_STREAM,
                6,
                "",
                ("2606:2800:220:1:248:1893:25c8:1946", 0),
            ),
        ]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    assert_public_dns_resolution("example.org")


@pytest.mark.parametrize(
    "resolved_ips",
    [
        ["127.0.0.1"],
        ["169.254.169.254"],
        ["100.64.0.1"],
        ["10.0.0.1"],
        ["fe80::1%eth0"],
        ["93.184.216.34", "127.0.0.1"],
    ],
)
def test_assert_public_dns_resolution_blocks_non_public_ips(
    monkeypatch: pytest.MonkeyPatch,
    resolved_ips: list[str],
) -> None:
    def fake_getaddrinfo(host: str, port: object) -> _AddrInfoList:
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0))
            for ip in resolved_ips
        ]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    with pytest.raises(ValueError, match="non-public IP"):
        assert_public_dns_resolution("rebind.example.org")


def test_assert_public_dns_resolution_rejects_empty_results(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def empty_getaddrinfo(host: str, port: object) -> _AddrInfoList:
        return []

    monkeypatch.setattr(socket, "getaddrinfo", empty_getaddrinfo)
    with pytest.raises(ValueError, match="returned no addresses"):
        assert_public_dns_resolution("empty.example.org")


def test_assert_public_dns_resolution_handles_oserror(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def failing_getaddrinfo(host: str, port: object) -> _AddrInfoList:
        raise socket.gaierror("Name or service not known")

    monkeypatch.setattr(socket, "getaddrinfo", failing_getaddrinfo)
    with pytest.raises(ValueError, match="DNS resolution failed"):
        assert_public_dns_resolution("missing.example.org")


def test_resolve_public_ips_dedupes_and_preserves_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_getaddrinfo(host: str, port: object) -> _AddrInfoList:
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 0)),
        ]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    assert resolve_public_ips("example.org") == ("93.184.216.34", "8.8.8.8")


def test_build_pinned_https_opener_pins_validated_ips(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_getaddrinfo(host: str, port: object) -> _AddrInfoList:
        assert host == "example.org"
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 0)),
        ]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    opener, validated_url = build_pinned_https_opener(
        "https://example.org/path?q=1"
    )
    assert validated_url == "https://example.org/path?q=1"
    pinned_handlers = [
        h
        for h in cast(Any, opener).handlers
        if isinstance(h, _PinnedHTTPSHandler)
    ]
    assert len(pinned_handlers) == 1
    assert pinned_handlers[0]._pinned_ips == ("93.184.216.34", "8.8.8.8")


def test_build_pinned_https_opener_rejects_private_resolution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_getaddrinfo(host: str, port: object) -> _AddrInfoList:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    with pytest.raises(ValueError, match="non-public IP"):
        build_pinned_https_opener("https://rebind.example.org/")


class _RecordingSSLContext:
    """Duck-typed SSLContext stand-in that records wrap_socket calls."""

    def __init__(self) -> None:
        self.server_hostname: str | None = None
        self.sock: object | None = None

    def wrap_socket(self, sock: socket.socket, server_hostname: str | None = None) -> object:
        self.server_hostname = server_hostname
        self.sock = sock
        return sock


def test_pinned_https_connection_dials_ip_but_keeps_hostname_sni(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dialed: list[tuple[object, ...]] = []
    fake_sock = object()

    def fake_create_connection(
        address: object, timeout: object, source_address: object
    ) -> object:
        dialed.append((address, timeout, source_address))
        return fake_sock

    monkeypatch.setattr(socket, "create_connection", fake_create_connection)
    ctx = _RecordingSSLContext()
    conn = _PinnedHTTPSConnection(
        "pinned-test.example",
        443,
        timeout=5.0,
        context=cast(ssl.SSLContext, ctx),
        pinned_ips=("93.184.216.34", "8.8.8.8"),
    )
    conn.connect()

    assert dialed == [(("93.184.216.34", 443), 5.0, None)]
    assert ctx.server_hostname == "pinned-test.example"
    assert conn.sock is fake_sock
    assert conn.host == "pinned-test.example"


def test_pinned_https_connection_falls_back_to_next_pinned_ip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dialed: list[object] = []

    def fake_create_connection(
        address: object, timeout: object, source_address: object
    ) -> object:
        dialed.append(address)
        if address[0] == "93.184.216.34":  # type: ignore[index]
            raise OSError("connect failed")
        return object()

    monkeypatch.setattr(socket, "create_connection", fake_create_connection)
    conn = _PinnedHTTPSConnection(
        "fallback.example",
        443,
        timeout=5.0,
        context=cast(ssl.SSLContext, _RecordingSSLContext()),
        pinned_ips=("93.184.216.34", "8.8.8.8"),
    )
    conn.connect()
    assert dialed == [("93.184.216.34", 443), ("8.8.8.8", 443)]


def test_pinned_https_connection_raises_last_error_when_all_fail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_create_connection(
        address: object, timeout: object, source_address: object
    ) -> object:
        raise OSError(f"cannot reach {address}")

    monkeypatch.setattr(socket, "create_connection", fake_create_connection)
    conn = _PinnedHTTPSConnection(
        "dead.example",
        443,
        timeout=5.0,
        context=cast(ssl.SSLContext, _RecordingSSLContext()),
        pinned_ips=("93.184.216.34",),
    )
    with pytest.raises(OSError, match="cannot reach"):
        conn.connect()


@pytest.mark.parametrize("status_code", [301, 302, 307, 308])
def test_no_redirect_handler_blocks_redirects(status_code: int) -> None:
    handler = NoRedirectHandler()
    req = urllib.request.Request("https://example.org/resource")
    headers = HTTPMessage()
    headers["Location"] = "https://127.0.0.1/admin"

    method = getattr(handler, f"http_error_{status_code}")
    with pytest.raises(ValueError, match="HTTP redirects are blocked by SSRF policy"):
        method(req, io.BytesIO(b""), status_code, "Redirect", headers)
