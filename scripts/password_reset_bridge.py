#!/usr/bin/env python3
"""Run the SciGraph password-reset delivery bridge.

Receives ``password_reset_webhook_url`` POSTs and relays the single-use
reset token to the account's email address over SMTP. See
``scigraph.reset_bridge`` for the full configuration contract — everything
is environment variables, nothing secret goes on the command line.

Quickstart (operator host):

    export SCIGRAPH_BASE_URL="https://scigraph.example.com"
    export BRIDGE_SECRET="$(openssl rand -hex 24)"
    export SMTP_HOST="smtp.example.com" SMTP_PORT=587 \\
        SMTP_USER="scigraph@example.com" SMTP_PASSWORD="…" \\
        SMTP_FROM="SciGraph <scigraph@example.com>"

    # terminate TLS in front (the webhook URL must be public HTTPS):
    #   https://bridge.example.com/reset/$BRIDGE_SECRET -> 127.0.0.1:8790
    python scripts/password_reset_bridge.py --port 8790

Then in ``scigraph.toml``:

    password_reset_webhook_url = "https://bridge.example.com/reset/<BRIDGE_SECRET>"
"""

from __future__ import annotations

import argparse
import sys

from scigraph.reset_bridge import load_config, serve


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="Validate environment configuration and exit (no server).",
    )
    args = parser.parse_args()
    try:
        config = load_config()
    except ValueError as exc:
        sys.stderr.write(f"{exc}\n")
        return 2
    if args.check:
        sys.stdout.write("password-reset bridge config OK\n")
        return 0
    serve(config)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
