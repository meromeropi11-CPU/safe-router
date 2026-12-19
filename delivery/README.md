# Auto-delivery (PayPal -> license key + download)

Zero fixed cost: Cloudflare Workers + KV free tier, PayPal payment link.
The buyer pays, returns to the delivery page, enters the PayPal transaction
ID and email, and instantly gets a Pro license key and the download link.
No manual sending. The license signing private key never leaves the
maintainer's machine; keys are pre-issued into a pool.

## One-time setup (maintainer)

1. **PayPal business account** with identity verification done.
2. **PayPal payment link** ($19 launch; create a $29 link later):
   PayPal dashboard -> Pay & Get Paid -> Payment Links. Set the return /
   thank-you URL to the worker URL once deployed.
3. **PayPal developer app** (developer.paypal.com -> Apps & Credentials,
   Live): copy Client ID and Secret. These let the worker verify payments.
4. **Cloudflare account** (free) + Wrangler:
   ```bash
   cd delivery
   npx wrangler kv namespace create CLAIMS   # paste the id into wrangler.toml
   # fill PAYPAL_PAYMENT_LINK / DOWNLOAD_URL / SUPPORT_EMAIL in wrangler.toml
   npx wrangler secret put PAYPAL_CLIENT_ID
   npx wrangler secret put PAYPAL_CLIENT_SECRET
   npx wrangler secret put LICENSE_POOL < ~/private/license-pool.json
   npx wrangler deploy
   ```
5. **License pool** (before step 4):
   ```bash
   python tools/make_license_pool.py \
       --private-key ~/private/license-private.pem --count 50 \
       --out ~/private/license-pool.json
   ```
   When the pool runs low, generate more keys and update the secret
   (append to the existing array; the worker tracks how many were issued).
6. Optional email copy of the key: set `RESEND_API_KEY` secret and
   `MAIL_FROM` var (Resend free tier). Without it, the key is shown on the
   page only, and buyers can re-reveal it with the same transaction ID.

## Safety properties

- Payment is verified server-side against the PayPal API (amount, currency,
  completed status, payer email). A guessed transaction ID alone is not
  enough: the email must match the payer.
- One license per transaction. Re-claiming with the same email returns the
  same key; a different email is refused.
- Prices accepted: $19.00 / $29.00 / $79.00 USD only.

## Tests

```bash
node --test delivery/worker.test.mjs
```
