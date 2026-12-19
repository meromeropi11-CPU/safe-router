# Monetization plan (overseas-first, PayPal)

## Model

Open-core, one-time licenses. No subscription, no phone-home.

| Plan | Price (USD) | What the buyer gets |
|---|---|---|
| Free | $0 | Full MIT core: routing, combos, fallback, dashboard |
| Pro (launch) | $19 one-time, first 50 licenses | CSV usage export, provider health checks, priority issue replies |
| Pro (regular) | $29 one-time | Same as above |
| Pro + Setup Support | $79 one-time | Pro license + configuration help for their tools/providers |

Rationale: the core competes with free routers, so the paid tier sells
convenience and support, not basic routing. $19 launch pricing lowers the
first-purchase barrier while the Pro feature set is still small; $29 is the
steady price once health checks/export prove useful. A monthly subscription
was rejected: manual PayPal renewals create friction and churn support work.

## PayPal mechanics

- Seller needs a PayPal **business** account (personal accounts must not be
  used for commercial sales). Identity verification (eKYC) is required before
  withdrawal.
- Japan business receiving fees: 3.60% + ¥40 domestic, +0.50% international
  (4.10% + ¥40). Currency conversion adds about 3% over the base rate.
- Price in USD for overseas buyers. Keep a USD balance if possible and
  convert in larger batches to reduce conversion drag.
- Bank withdrawal: free at ¥50,000+, otherwise ¥250 per withdrawal.
- Rough net per sale (international, before conversion):
  $19 → about $17.9 / $29 → about $27.5 / $79 → about $75.5.

## Fulfillment flow (automatic, zero fixed cost)

Implemented in `delivery/` (Cloudflare Workers + KV free tier):

1. Buyer pays via the PayPal payment link and returns to the delivery page.
2. Buyer enters the PayPal transaction/order ID + email. The worker verifies
   the payment server-side with the PayPal API (amount, currency, completed
   status, payer email).
3. The worker reveals one pre-issued license key from the pool plus the
   download link, and optionally emails the key (Resend free tier).
4. One key per transaction; re-claiming with the same email returns the same
   key. Claims are recorded in KV (never in this repository).

License keys are pre-issued offline with `tools/make_license_pool.py`
(50 launch keys generated 2026-12-19, stored outside the repository).
Manual issuing for support cases: `tools/issue_license.py`.

The private signing key lives outside the repository and must never be
published. Losing it means new licenses cannot be issued for existing
builds, so back it up offline.

## Funnel

GitHub README (English first) → Free download → dashboard plan card →
PayPal payment link → license by email.
Japanese buyers can also use the existing Coconala shop for setup support.

## Before first sale

- [ ] PayPal business account + eKYC + bank account linked
- [ ] Payment link/invoice template with product name and refund terms
- [ ] Sales page terms: digital product, license scope, refund policy,
      support scope, seller identity as required by local law
- [ ] Private key backed up offline
- [ ] Test purchase + license activation end to end
