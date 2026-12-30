"""Reference password-reset delivery bridge (operator-run).

SciGraph posts reset tokens to ``password_reset_webhook_url`` — a public
HTTPS endpoint. This module is the smallest honest bridge that turns that
webhook into an actual email: a stdlib HTTP server that accepts the
envelope and relays it over SMTP. Operators run it beside SciGraph (or on
a small always-on host), terminate TLS in front of it (Caddy/nginc/cloud
flared — the webhook URL must be public HTTPS per ``net_guard``), and
point ``password_reset_webhook_url`` at ``https://<bridge-host>/<secret>``.

Configuration is environment-only — no secrets on the command line:

- ``SCIGRAPH_BASE_URL`` — public base URL of the SciGraph UI the reset
  link should open (e.g. ``https://scigraph.example.com``).
- ``BRIDGE_SECRET`` — path secret; the bridge only accepts POSTs under
  ``/<secret>``. Treat it like a password: it is the only thing stopping
  forged reset emails.
- ``SMTP_HOST`` / ``SMTP_PORT`` (default 587) / ``SMTP_USER`` /
  ``SMTP_PASSWORD`` / ``SMTP_FROM`` — relay credentials. ``SMTP_SSL=1``
  selects implicit TLS (port 465 style); otherwise STARTTLS is used when
  the server advertises it.
- ``BIND_HOST`` / ``BIND_PORT`` — listen address (defaults
  ``127.0.0.1:8790``; front it with your TLS proxy).

The reset token is a bearer credential: it is never logged, never placed
in error responses, and the email body carries it only inside the
single-use link.
"""

from __future__ import annotations

import json
import os
import smtplib
import ssl
from collections.abc import Callable
from email.message import EmailMessage
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote

_MAX_BODY_BYTES = 64 * 1024
_RESET_PATH_PREFIX = "/reset/"

SmtpSend = Callable[[str, str, str], None]


def _env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    if value is None or not value.strip():
        return default
    return value.strip()


def build_reset_link(base_url: str, token: str) -> str:
    """Deep link the S26 sign-in screen reads via ``?reset_token=``."""
    return f"{base_url.rstrip('/')}/?reset_token={quote(token, safe='')}"


def render_reset_email(
    *, email: str, link: str, expires_in_seconds: int
) -> tuple[str, str]:
    hours = max(1, round(expires_in_seconds / 3600))
    subject = "SciGraph password reset"
    body = (
        f"A password reset was requested for the SciGraph account "
        f"{email}.\n\n"
        f"Open this link within {hours} hour"
        f"{'s' if hours != 1 else ''} to choose a new password:\n\n"
        f"{link}\n\n"
        "The link is single-use and expires on first use or after the "
        "window above. If you did not request this reset, ignore this "
        "message — your password is unchanged.\n"
    )
    return subject, body


def smtp_sender_factory(
    *,
    host: str,
    port: int,
    user: str | None,
    password: str | None,
    sender: str,
    use_ssl: bool,
    timeout: float = 15.0,
) -> SmtpSend:
    """Build an SMTP ``SmtpSend`` callable for the operator's relay."""

    def send(to: str, subject: str, body: str) -> None:
        message = EmailMessage()
        message["From"] = sender
        message["To"] = to
        message["Subject"] = subject
        message.set_content(body)
        if use_ssl:
            with smtplib.SMTP_SSL(
                host, port, timeout=timeout, context=ssl.create_default_context()
            ) as smtp:
                if user:
                    smtp.login(user, password or "")
                smtp.send_message(message)
            return
        with smtplib.SMTP(host, port, timeout=timeout) as smtp:
            smtp.ehlo()
            if smtp.has_extn("starttls"):
                smtp.starttls(context=ssl.create_default_context())
                smtp.ehlo()
            if user:
                smtp.login(user, password or "")
            smtp.send_message(message)

    return send


def load_config() -> dict[str, object]:
    """Read bridge configuration from the environment; raises on gaps."""
    base_url = _env("SCIGRAPH_BASE_URL")
    secret = _env("BRIDGE_SECRET")
    smtp_host = _env("SMTP_HOST")
    smtp_from = _env("SMTP_FROM")
    missing = [
        name
        for name, value in (
            ("SCIGRAPH_BASE_URL", base_url),
            ("BRIDGE_SECRET", secret),
            ("SMTP_HOST", smtp_host),
            ("SMTP_FROM", smtp_from),
        )
        if value is None
    ]
    if missing:
        raise ValueError(
            "password-reset bridge missing env: " + ", ".join(missing)
        )
    return {
        "base_url": base_url,
        "secret": secret,
        "smtp_host": smtp_host,
        "smtp_port": int(_env("SMTP_PORT", "587") or "587"),
        "smtp_user": _env("SMTP_USER"),
        "smtp_password": _env("SMTP_PASSWORD"),
        "smtp_from": smtp_from,
        "smtp_ssl": (_env("SMTP_SSL", "") or "").lower() in {"1", "true", "yes"},
        "bind_host": _env("BIND_HOST", "127.0.0.1") or "127.0.0.1",
        "bind_port": int(_env("BIND_PORT", "8790") or "8790"),
    }


def make_handler(
    config: dict[str, object],
    send: SmtpSend,
) -> type[BaseHTTPRequestHandler]:
    """Build the request handler bound to one config + sender."""
    secret = str(config["secret"])
    base_url = str(config["base_url"])
    expected_path = f"{_RESET_PATH_PREFIX}{secret}"

    class ResetBridgeHandler(BaseHTTPRequestHandler):
        server_version = "scigraph-reset-bridge/1.0"

        def _respond(self, status: int, payload: dict[str, object]) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802 - http.server API
            if self.path == "/healthz":
                self._respond(200, {"ok": True})
            else:
                self._respond(404, {"error": "not found"})

        def do_POST(self) -> None:  # noqa: N802 - http.server API
            if self.path != expected_path:
                self._respond(404, {"error": "not found"})
                return
            length = int(self.headers.get("Content-Length") or "0")
            if length <= 0 or length > _MAX_BODY_BYTES:
                self._respond(400, {"error": "bad request"})
                return
            try:
                decoded = json.loads(self.rfile.read(length).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._respond(400, {"error": "bad request"})
                return
            if not isinstance(decoded, dict):
                self._respond(400, {"error": "bad request"})
                return
            meta = decoded.get("scigraph")
            if (
                not isinstance(meta, dict)
                or meta.get("kind") != "password_reset"
            ):
                self._respond(400, {"error": "bad request"})
                return
            email = meta.get("email")
            token = meta.get("reset_token")
            ttl = meta.get("expires_in_seconds", 3600)
            if (
                not isinstance(email, str)
                or not isinstance(token, str)
                or not token.startswith("sgreset_")
                or not isinstance(ttl, int)
            ):
                self._respond(400, {"error": "bad request"})
                return
            link = build_reset_link(base_url, token)
            subject, body = render_reset_email(
                email=email, link=link, expires_in_seconds=ttl
            )
            try:
                send(email, subject, body)
            except Exception as exc:  # relay failure must not leak detail
                # The token stays valid for its TTL; the operator sees the
                # failure here and in SciGraph's webhook-failure log line.
                self.log_error("reset email delivery failed: %s", type(exc).__name__)
                self._respond(502, {"error": "delivery failed"})
                return
            # Log the account, never the token or link.
            self.log_message("delivered password reset for %s", email)
            self._respond(200, {"delivered": True})

    return ResetBridgeHandler


def serve(config: dict[str, object] | None = None) -> None:
    """Entry point: load env config, build sender, serve forever."""
    cfg = config if config is not None else load_config()
    send = smtp_sender_factory(
        host=str(cfg["smtp_host"]),
        port=int(str(cfg["smtp_port"])),
        user=cfg["smtp_user"] if isinstance(cfg["smtp_user"], str) else None,
        password=(
            cfg["smtp_password"] if isinstance(cfg["smtp_password"], str) else None
        ),
        sender=str(cfg["smtp_from"]),
        use_ssl=bool(cfg["smtp_ssl"]),
    )
    handler = make_handler(cfg, send)
    server = ThreadingHTTPServer(
        (str(cfg["bind_host"]), int(str(cfg["bind_port"]))), handler
    )
    server.serve_forever()
