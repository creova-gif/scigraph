# Password-reset delivery bridge (operator runbook)

Self-serve password reset (`scigraph serve --accounts` +
`password_reset_webhook_url`) needs somewhere for the single-use token to
go. SciGraph deliberately has no mail dependency — it POSTs the token to a
public-HTTPS webhook and an operator-side bridge delivers it. This page
covers the reference bridge; any endpoint that can accept the JSON
envelope works (Slack/Discord incoming webhook for chatops delivery,
internal mail gateway, ticketing hook).

## What SciGraph sends

`POST password_reset_webhook_url` with
`Content-Type: application/json`:

```json
{
  "text": "SciGraph password reset for <email>: token sgreset_… (single-use, expires in 1 hour)",
  "scigraph": {
    "kind": "password_reset",
    "email": "user@example.edu",
    "reset_token": "sgreset_…",
    "expires_in_seconds": 3600
  }
}
```

The endpoint must answer 2xx. The request always succeeds from the user's
perspective — SciGraph returns a generic `accepted` even when delivery
fails (failures appear in the server log as
`password-reset delivery failed`).

## Reference bridge: `scripts/password_reset_bridge.py`

A stdlib-only SMTP relay. Run it on the SciGraph host or a small always-on
box; put TLS termination in front (the webhook URL must be **public
HTTPS** — `net_guard` rejects private/link-local targets).

### 1. Configure environment

```bash
export SCIGRAPH_BASE_URL="https://scigraph.example.com"   # public UI base
export BRIDGE_SECRET="$(openssl rand -hex 24)"            # path secret
export SMTP_HOST="smtp.example.com"
export SMTP_PORT=587            # 465-style implicit TLS: SMTP_SSL=1
export SMTP_USER="scigraph@example.com"
export SMTP_PASSWORD="…"        # env only — never on the command line
export SMTP_FROM="SciGraph <scigraph@example.com>"
# optional: BIND_HOST / BIND_PORT (defaults 127.0.0.1:8790)
```

Validate without serving: `python scripts/password_reset_bridge.py --check`.

### 2. Terminate TLS

Example with Caddy — the secret stays in the path, so the proxy just
forwards:

```
bridge.example.com {
    reverse_proxy /reset/* 127.0.0.1:8790
}
```

Any path under `/reset/<BRIDGE_SECRET>` reaches the bridge; everything
else 404s. `GET /healthz` is open for probes.

### 3. Point SciGraph at it

```toml
# scigraph.toml
password_reset_webhook_url = "https://bridge.example.com/reset/<BRIDGE_SECRET>"
```

The bridge builds the user-facing link as
`https://scigraph.example.com/?reset_token=sgreset_…` — the S26 sign-in
screen reads `?reset_token=` and opens the confirm pane.

## Security notes

- `BRIDGE_SECRET` is the only credential on the webhook URL — treat it as
  a password. Rotating it means updating both sides.
- The bridge validates `kind == "password_reset"` and the `sgreset_`
  token prefix; arbitrary payloads get 400.
- Tokens and reset links are never logged; only the account email is.
- SMTP credentials come from the environment only.
- The bridge binds loopback by default — do not expose it directly; let
  the TLS proxy be the only public surface.

## Alternatives

- **Chatops delivery:** point `password_reset_webhook_url` directly at a
  Slack/Discord/Teams incoming webhook — the `text` field is already
  human-readable. Fine for a single-operator deployment.
- **Mail gateway:** any HTTPS endpoint that accepts the envelope and
  sends mail works; the contract above is the whole API.
