# Security Policy

Safe Router is designed to run only on your own machine:

- It binds to `127.0.0.1` only. There is no supported way to expose it to a
  LAN or the internet, and doing so through a tunnel/proxy is at your own risk.
- All API endpoints require the local token, including the model list.
- Provider API keys are read from environment variables and are never stored,
  logged, or shown in the dashboard.
- Usage logs contain metadata only (time, provider, status, latency, token
  counts). Prompt and response content is never written to disk.

## Reporting a vulnerability

Please open a GitHub issue with the label `security`, or contact the
maintainer through the support link in the README. Do not include real API
keys or license keys in reports.

## Supported versions

Only the latest release is supported.
