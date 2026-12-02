import functools
import http.client
import ipaddress
import socket
import urllib.parse
import urllib.request
from http.client import HTTPMessage
from typing import IO, Any, cast

__all__ = [
    "NoRedirectHandler",
    "assert_public_dns_resolution",
    "build_pinned_https_opener",
    "is_non_public_ip",
    "resolve_public_ips",
    "validate_public_https_url",
]


class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """HTTP redirect handler that blocks all redirects to prevent SSRF bypasses."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: HTTPMessage,
        newurl: str,
    ) -> urllib.request.Request | None:
        raise ValueError("HTTP redirects are blocked by SSRF policy")


def is_non_public_ip(ip_str: str) -> bool:
    """Return True if the IP string (with optional IPv6 scope suffix) is non-public."""
    clean_ip = ip_str.split("%", 1)[0]
    ip = ipaddress.ip_address(clean_ip)
    return (
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
        or (isinstance(ip, ipaddress.IPv6Address) and ip.is_site_local)
    )


def resolve_public_ips(hostname: str) -> tuple[str, ...]:
    """Resolve ``hostname`` and return its deduplicated IPs.

    Raises ``ValueError`` if resolution fails, yields no addresses, or any
    returned address is non-public. Callers that connect to the result close
    the DNS-rebind TOCTOU between validation and connect.
    """
    try:
        addr_infos = socket.getaddrinfo(hostname, None)
    except OSError as exc:
        raise ValueError(f"DNS resolution failed for hostname {hostname!r}: {exc}") from exc

    if not addr_infos:
        raise ValueError(f"DNS resolution returned no addresses for hostname {hostname!r}")

    ips: list[str] = []
    seen: set[str] = set()
    for info in addr_infos:
        raw_ip = str(info[4][0]).split("%", 1)[0]
        if is_non_public_ip(raw_ip):
            raise ValueError(
                f"Refusing hostname {hostname!r} resolving to non-public IP {raw_ip!r}"
            )
        if raw_ip not in seen:
            seen.add(raw_ip)
            ips.append(raw_ip)
    return tuple(ips)


def assert_public_dns_resolution(hostname: str) -> None:
    """Resolve hostname via DNS and verify every returned IP address is public."""
    resolve_public_ips(hostname)


def validate_public_https_url(url: str, *, label: str = "URL") -> str:
    """Validate that a URL is a safe public HTTPS URL (SSRF guard)."""
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme.lower() != "https":
        raise ValueError(
            f"Only https:// {label}s are allowed, got scheme {parsed.scheme!r}"
        )

    hostname = parsed.hostname
    if not hostname:
        raise ValueError(f"{label} must include a non-empty hostname")

    normalized_host = hostname.lower().rstrip(".")
    if normalized_host == "localhost" or normalized_host.endswith(".localhost"):
        raise ValueError(f"Refusing localhost {label}: {hostname!r}")

    try:
        non_public = is_non_public_ip(hostname)
    except ValueError:
        non_public = False

    if non_public:
        raise ValueError(f"Refusing non-public IP literal in {label}: {hostname!r}")

    return url


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS connection that dials pre-validated IPs while preserving the
    original hostname for the ``Host`` header, TLS SNI, and certificate
    hostname verification — closing the DNS-rebind TOCTOU window."""

    def __init__(self, *args: Any, pinned_ips: tuple[str, ...], **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._pinned_ips = pinned_ips

    def connect(self) -> None:
        # stdlib internals (source_address/_tunnel_*/_context) are private in
        # typeshed but stable across CPython 3.12+.
        raw = cast(Any, self)
        sock: socket.socket | None = None
        last_exc: OSError | None = None
        for ip in self._pinned_ips:
            try:
                sock = socket.create_connection(
                    (ip, self.port), self.timeout, raw.source_address
                )
                break
            except OSError as exc:
                last_exc = exc
        if sock is None:
            if last_exc is not None:
                raise last_exc
            raise OSError("no pinned IP addresses available")
        if raw._tunnel_host:
            self.sock = sock
            raw._tunnel()
            server_hostname = raw._tunnel_host
        else:
            server_hostname = self.host
        self.sock = raw._context.wrap_socket(sock, server_hostname=server_hostname)


class _PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    """HTTPS handler whose connections dial only the resolved, validated IPs."""

    def __init__(self, pinned_ips: tuple[str, ...], **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._pinned_ips = pinned_ips

    def https_open(self, req: urllib.request.Request) -> http.client.HTTPResponse:
        return self.do_open(
            functools.partial(_PinnedHTTPSConnection, pinned_ips=self._pinned_ips),
            req,
            context=cast(Any, self)._context,
        )


def build_pinned_https_opener(
    url: str, *, label: str = "URL"
) -> tuple[urllib.request.OpenerDirector, str]:
    """Validate ``url``, resolve its host once, and return ``(opener, url)``.

    The opener's HTTPS connections dial only the IPs returned by that single
    resolution (all verified public), so a DNS answer cannot change between
    validation and connect. Proxies stay disabled and redirects stay blocked.
    """
    validated_url = validate_public_https_url(url, label=label)
    hostname = urllib.parse.urlsplit(validated_url).hostname
    if not hostname:
        raise ValueError(f"{label} must include a non-empty hostname")
    pinned_ips = resolve_public_ips(hostname)
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        NoRedirectHandler,
        _PinnedHTTPSHandler(pinned_ips),
    )
    return opener, validated_url
