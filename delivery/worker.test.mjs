import assert from "node:assert";
import test from "node:test";
import { claimLicense, handleRequest } from "./worker.js";

function mockKv() {
  const store = new Map();
  return {
    store,
    async get(k) { return store.get(k) ?? null; },
    async put(k, v) { store.set(k, v); },
  };
}

function mockPaypal({ amount = "19.00", email = "buyer@example.com" } = {}) {
  return async (url) => {
    if (url.includes("/v1/oauth2/token")) {
      return Response.json({ access_token: "test-token" });
    }
    if (url.includes("/v2/checkout/orders/")) {
      return Response.json({
        status: "COMPLETED",
        payer: { email_address: email },
        purchase_units: [{
          payments: { captures: [{ status: "COMPLETED", amount: { value: amount, currency_code: "USD" } }] },
        }],
      });
    }
    return new Response("not found", { status: 404 });
  };
}

function makeEnv() {
  return {
    CLAIMS: mockKv(),
    PAYPAL_ENV: "sandbox",
    PAYPAL_CLIENT_ID: "id",
    PAYPAL_CLIENT_SECRET: "secret",
    LICENSE_POOL: JSON.stringify(["KEY-1", "KEY-2"]),
    DOWNLOAD_URL: "https://example.com/safe-router.zip",
    PAYPAL_PAYMENT_LINK: "https://www.paypal.com/ncp/payment/TEST",
  };
}

test("valid $19 payment claims first pool license", async () => {
  const env = makeEnv();
  const result = await claimLicense(env, "ORDER123", "buyer@example.com", mockPaypal());
  assert.equal(result.ok, true);
  assert.equal(result.license, "KEY-1");
  assert.equal(result.plan, "pro-launch");
});

test("repeat claim with same email returns same license", async () => {
  const env = makeEnv();
  await claimLicense(env, "ORDER123", "buyer@example.com", mockPaypal());
  const again = await claimLicense(env, "ORDER123", "buyer@example.com", mockPaypal());
  assert.equal(again.license, "KEY-1");
  assert.equal(again.repeat, true);
  assert.equal(env.CLAIMS.store.get("pool:next"), "1");
});

test("different email cannot steal a claimed license", async () => {
  const env = makeEnv();
  await claimLicense(env, "ORDER123", "buyer@example.com", mockPaypal());
  const stolen = await claimLicense(env, "ORDER123", "thief@example.com", mockPaypal());
  assert.equal(stolen.ok, false);
  assert.equal(stolen.status, 409);
});

test("payer email mismatch is rejected", async () => {
  const env = makeEnv();
  const result = await claimLicense(env, "ORDER123", "other@example.com", mockPaypal());
  assert.equal(result.ok, false);
  assert.equal(result.status, 403);
});

test("wrong amount is rejected", async () => {
  const env = makeEnv();
  const result = await claimLicense(env, "ORDER123", "buyer@example.com",
    mockPaypal({ amount: "1.00" }));
  assert.equal(result.ok, false);
  assert.equal(result.status, 422);
});

test("sales page and claim endpoint respond", async () => {
  const env = makeEnv();
  const page = await handleRequest(new Request("https://shop.example/"), env, mockPaypal());
  assert.equal(page.status, 200);
  assert.match(await page.text(), /\$19 launch/);

  const claim = await handleRequest(new Request("https://shop.example/claim", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ transaction_id: "ORDER123", email: "buyer@example.com" }),
  }), env, mockPaypal());
  assert.equal(claim.status, 200);
  assert.equal((await claim.json()).license, "KEY-1");
});
