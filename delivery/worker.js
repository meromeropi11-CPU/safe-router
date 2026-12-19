// Safe Router auto-delivery worker (Cloudflare Workers, free tier).
//
// Flow: buyer pays via a PayPal payment link -> returns to this page ->
// enters the PayPal transaction/order ID + email -> the worker verifies the
// payment directly with the PayPal API -> reveals one pre-issued Pro license
// key from the pool + the download link. No manual sending.
//
// Secrets (wrangler secret put): PAYPAL_CLIENT_ID, PAYPAL_CLIENT_SECRET,
// LICENSE_POOL (JSON array of pre-issued license keys).
// Vars: PAYPAL_ENV ("live" | "sandbox"), PAYPAL_PAYMENT_LINK, DOWNLOAD_URL,
// SUPPORT_EMAIL. KV binding: CLAIMS.
// Optional secret RESEND_API_KEY + var MAIL_FROM to also email the key.
//
// The license signing private key never leaves the maintainer's machine:
// keys are pre-issued into a pool (tools/make_license_pool.py).

const PRICES = { "19.00": "pro-launch", "29.00": "pro", "79.00": "pro-support" };

function paypalBase(env) {
  return env.PAYPAL_ENV === "sandbox"
    ? "https://api-m.sandbox.paypal.com"
    : "https://api-m.paypal.com";
}

async function paypalToken(env, fetchImpl) {
  const res = await fetchImpl(`${paypalBase(env)}/v1/oauth2/token`, {
    method: "POST",
    headers: {
      Authorization: "Basic " + btoa(`${env.PAYPAL_CLIENT_ID}:${env.PAYPAL_CLIENT_SECRET}`),
      "Content-Type": "application/x-www-form-urlencoded",
    },
    body: "grant_type=client_credentials",
  });
  if (!res.ok) throw new Error("paypal auth failed");
  return (await res.json()).access_token;
}

// Verify a payment by order ID or capture/transaction ID.
// Returns {amount, currency, payerEmail} when completed, else null.
export async function verifyPayment(env, id, fetchImpl = fetch) {
  const token = await paypalToken(env, fetchImpl);
  const headers = { Authorization: `Bearer ${token}` };

  const orderRes = await fetchImpl(
    `${paypalBase(env)}/v2/checkout/orders/${encodeURIComponent(id)}`, { headers });
  if (orderRes.ok) {
    const order = await orderRes.json();
    const capture = order.purchase_units?.[0]?.payments?.captures?.[0];
    if (order.status === "COMPLETED" && capture?.status === "COMPLETED") {
      return {
        amount: capture.amount.value,
        currency: capture.amount.currency_code,
        payerEmail: order.payer?.email_address || null,
      };
    }
    return null;
  }

  const capRes = await fetchImpl(
    `${paypalBase(env)}/v2/payments/captures/${encodeURIComponent(id)}`, { headers });
  if (capRes.ok) {
    const capture = await capRes.json();
    if (capture.status === "COMPLETED") {
      return {
        amount: capture.amount.value,
        currency: capture.amount.currency_code,
        payerEmail: null,
      };
    }
  }
  return null;
}

async function sendLicenseEmail(env, email, license, fetchImpl) {
  if (!env.RESEND_API_KEY || !env.MAIL_FROM) return false;
  const res = await fetchImpl("https://api.resend.com/emails", {
    method: "POST",
    headers: {
      Authorization: `Bearer ${env.RESEND_API_KEY}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      from: env.MAIL_FROM,
      to: email,
      subject: "Your Safe Router Pro license key",
      text: `Thanks for buying Safe Router Pro.\n\nLicense key:\n${license}\n\n` +
        `Download: ${env.DOWNLOAD_URL}\n` +
        `Activate: run the router, open http://127.0.0.1:20129/dashboard and paste the key.\n`,
    }),
  });
  return res.ok;
}

export async function claimLicense(env, transactionId, email, fetchImpl = fetch) {
  const kv = env.CLAIMS;
  const existingRaw = await kv.get(`txn:${transactionId}`);
  if (existingRaw) {
    const existing = JSON.parse(existingRaw);
    if (existing.email.toLowerCase() === email.toLowerCase()) {
      return { ok: true, license: existing.license, plan: existing.plan, repeat: true };
    }
    return { ok: false, status: 409, error: "already claimed with a different email" };
  }

  const payment = await verifyPayment(env, transactionId, fetchImpl);
  if (!payment) return { ok: false, status: 404, error: "payment not found or not completed" };
  const plan = payment.currency === "USD" ? PRICES[payment.amount] : undefined;
  if (!plan) return { ok: false, status: 422, error: "amount does not match a Safe Router plan" };
  if (payment.payerEmail && payment.payerEmail.toLowerCase() !== email.toLowerCase()) {
    return { ok: false, status: 403, error: "email does not match the PayPal payer" };
  }

  const pool = JSON.parse(env.LICENSE_POOL || "[]");
  const next = parseInt((await kv.get("pool:next")) || "0", 10);
  if (next >= pool.length) {
    return { ok: false, status: 503, error: "license pool empty; contact support" };
  }
  const license = pool[next];
  await kv.put("pool:next", String(next + 1));
  await kv.put(`txn:${transactionId}`, JSON.stringify({
    license, plan, email, amount: payment.amount, claimed_at: new Date().toISOString(),
  }));
  await sendLicenseEmail(env, email, license, fetchImpl).catch(() => false);
  return { ok: true, license, plan, repeat: false };
}

function page(env) {
  return `<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Safe Router Pro</title>
<style>body{font-family:system-ui;background:#10131c;color:#e8ebf5;max-width:640px;margin:40px auto;padding:0 20px}
.card{background:#1a1f2e;border:1px solid #2c3350;border-radius:14px;padding:24px;margin:18px 0}
a.btn{display:inline-block;background:#5b5bd6;color:#fff;padding:14px 26px;border-radius:10px;text-decoration:none;font-size:18px;font-weight:700}
input{width:100%;box-sizing:border-box;padding:12px;margin:6px 0;border-radius:8px;border:1px solid #2c3350;background:#10131c;color:#e8ebf5;font-size:16px}
button{background:#5b5bd6;color:#fff;border:0;padding:12px 22px;border-radius:10px;font-size:16px;font-weight:700;cursor:pointer}
code{word-break:break-all;background:#10131c;padding:12px;display:block;border-radius:8px}
.muted{color:#9aa3bf}</style></head><body>
<h1>Safe Router Pro</h1>
<div class="card"><h2>Buy — instant delivery</h2>
<p>Pro license: <b>$19 launch</b> (first 50), then $29. One-time, PayPal.</p>
<p><a class="btn" href="${env.PAYPAL_PAYMENT_LINK || "#"}">Pay with PayPal</a></p>
<p class="muted">Free core download: <a href="${env.DOWNLOAD_URL || "#"}" style="color:#8ab4ff">latest release</a></p></div>
<div class="card"><h2>Already paid? Get your license key</h2>
<p class="muted">Enter the PayPal transaction / order ID from your receipt and the email you paid with.</p>
<input id="txn" placeholder="PayPal transaction ID">
<input id="email" placeholder="Email" type="email">
<button onclick="claim()">Reveal my license key</button>
<p id="out"></p></div>
<p class="muted">Support: ${env.SUPPORT_EMAIL || ""}</p>
<script>
async function claim(){
  const out=document.getElementById('out'); out.textContent='Verifying payment...';
  const r=await fetch('/claim',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({transaction_id:document.getElementById('txn').value.trim(),
                         email:document.getElementById('email').value.trim()})});
  const d=await r.json();
  out.innerHTML=r.ok?('Your license key:<code>'+d.license+'</code>Download: <a href="'+d.download_url+'" style="color:#8ab4ff">Safe Router</a><br>Paste the key into the dashboard to activate Pro.')
                    :('Error: '+d.error);
}
</script></body></html>`;
}

export async function handleRequest(request, env, fetchImpl = fetch) {
  const url = new URL(request.url);
  if (url.pathname === "/healthz") {
    return Response.json({ ok: true, service: "safe-router-delivery" });
  }
  if (url.pathname === "/claim" && request.method === "POST") {
    let body;
    try { body = await request.json(); } catch { body = {}; }
    const transactionId = String(body.transaction_id || "").trim();
    const email = String(body.email || "").trim();
    if (!/^[A-Za-z0-9-]{6,64}$/.test(transactionId) || !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) {
      return Response.json({ error: "invalid transaction id or email" }, { status: 400 });
    }
    try {
      const result = await claimLicense(env, transactionId, email, fetchImpl);
      if (!result.ok) return Response.json({ error: result.error }, { status: result.status });
      return Response.json({
        license: result.license, plan: result.plan, download_url: env.DOWNLOAD_URL,
      });
    } catch {
      return Response.json({ error: "verification failed, try again" }, { status: 502 });
    }
  }
  if (url.pathname === "/" && request.method === "GET") {
    return new Response(page(env), { headers: { "Content-Type": "text/html; charset=utf-8" } });
  }
  return new Response("not found", { status: 404 });
}

export default {
  fetch(request, env) {
    return handleRequest(request, env);
  },
};
