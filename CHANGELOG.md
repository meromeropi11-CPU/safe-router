# Changelog

## 0.2.0

- Pro license system: offline RSA-signed license keys, activation from the
  dashboard, plan display.
- Pro features: usage CSV export (`/api/pro/export.csv`) and provider health
  checks (`/api/pro/health`), gated with HTTP 402 for Free plan.
- English README, monetization plan, CI workflow, security policy.

## 0.1.0

- Initial release: loopback-only OpenAI-compatible router, combos with
  fallback, 429 cooldown, authenticated model list, metadata-only usage log,
  dashboard with zero external assets.
