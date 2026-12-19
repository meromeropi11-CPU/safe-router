# Safe Router

A local-only, OpenAI-compatible AI router with the risky defaults removed.
One Python file, zero dependencies, no telemetry, no cloud sync.

[日本語README](README.ja.md)

## Why

Popular local routers route your coding tools to many AI providers, but some
ship with a default password, listen on all interfaces, embed analytics in
the dashboard, or reuse subscription OAuth tokens outside the official apps
(which can get accounts banned). Safe Router is the opposite:

| | Typical router | Safe Router |
|---|---|---|
| Listen address | `0.0.0.0` by default | **`127.0.0.1` only, hard-coded** |
| First password | well-known default | random local token, always required |
| Model list | sometimes unauthenticated | authentication required |
| Provider access | subscription OAuth reuse, account rotation | **official API keys only** (env vars) |
| Telemetry | analytics in dashboard | none, zero external assets |
| Cloud sync | optional | does not exist |
| Logs | full request logging available | metadata only, never prompt content |
| Size | 100+ MB with runtime downloads | one ~30 KB Python file |

## Features

- OpenAI-compatible `POST /v1/chat/completions` (streaming supported)
- `GET /v1/models` (authenticated)
- **Combos**: one model name that falls back across providers in order
- 429 handling with `Retry-After` cooldown, then automatic fallback
- Dashboard at `http://127.0.0.1:20129/dashboard`
- Presets: Gemini, Groq, OpenRouter, Cerebras, Ollama, LM Studio
  (any OpenAI-compatible endpoint can be added in `config.json`)

Not included, on purpose: subscription OAuth reuse, multi-account rotation,
LAN/internet exposure, cloud sync.

## Quick start

Requires Python 3.10+. No packages to install.

```bash
python router.py            # serve on http://127.0.0.1:20129
python router.py token      # print your local API token
python router.py check      # validate config, show which keys are present
python router.py init       # write a starter config.json
```

API keys come from environment variables only — never from files:

```bash
export GEMINI_API_KEY="..."   # Google AI Studio key
python router.py
```

Providers without a key are skipped automatically.

### Use from your coding tool

Point any OpenAI-compatible client (Cline, Continue, Roo Code, ...) at:

- Base URL: `http://127.0.0.1:20129/v1`
- API key: the local token from `python router.py token`
- Model: `free-auto` (combo) or e.g. `gemini/gemini-3-flash-preview`

### Combos

```json
"combos": {
  "free-auto": ["gemini/gemini-3-flash-preview", "groq/llama-3.3-70b-versatile", "ollama/llama3.1"]
}
```

If the first route is rate-limited or down, the next one is tried.

## Pricing

The core router is free and MIT-licensed, forever. Paid options fund
development and add convenience features:

| Plan | Price | Includes |
|---|---|---|
| Free | $0 | Full router, combos, fallback, dashboard |
| **Pro** | **$19 launch** (first 50 licenses), then $29, one-time | Usage CSV export, provider health checks, priority issue replies |
| Pro + Setup Support | $79 one-time | Pro license plus help configuring providers/combos for your tools |

Payment is via PayPal with instant delivery: after paying, enter your
PayPal transaction ID on the delivery page to reveal your license key and
download link. Paste the key into the dashboard to activate. Licenses
verify offline — the router never phones home.

See [docs/MONETIZATION.md](docs/MONETIZATION.md) for the full plan.

## Security design

- Binds `127.0.0.1` only; there is no LAN mode to misconfigure
- Random local token (`data/token.txt`, mode 600), constant-time comparison
- Provider keys read from environment, never written to disk or logs
- Plain-`http://` provider URLs are rejected except loopback (key safety)
- Cloud metadata endpoints (169.254.169.254, etc.) are blocked
- Usage log keeps timestamp/provider/status/latency/token counts only

## Tests

```bash
python -m unittest -v test_router
```

13 tests with local mock providers: auth required everywhere, 429 fallback
with cooldown, streaming, missing-key skip, no prompt content in logs,
license issue/verify/tamper/expiry, Pro gating.

## License

MIT. See [LICENSE](LICENSE). Pro license keys are verified offline with a
public key embedded in `router.py`; the signing key is never published.
