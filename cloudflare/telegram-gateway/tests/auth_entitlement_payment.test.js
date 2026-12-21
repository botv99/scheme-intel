/**
 * Comprehensive Test Suite for Scheme Intel:
 * Payment + Authorization + Entitlement System (Cloudflare Worker + Supabase).
 * Verifies all 20 test specifications from Section 20.
 */

import { test, describe, beforeEach } from "node:test";
import assert from "node:assert/strict";

import worker from "../src/index.js";
import { resetMockStore, getMockStore } from "../src/supabase.js";
import { generateAccessKey, activateAccessKey, hashAccessKey, revokeAccessKey } from "../src/keys.js";
import { getTelegramAuth, checkSchemeAccess, filterSnapshotForUser, getStockScheme } from "../src/authorization.js";
import { grantEntitlement, revokeEntitlement, getUserEntitlements } from "../src/entitlements.js";
import { createPaymentOrder, findOrder, completeOrderAndGrantEntitlements, OrderStatus } from "../src/orders.js";
import { RazorpayProvider } from "../src/payments/razorpay.js";
import { handlePaymentWebhook } from "../src/payments/webhook.js";
import { handleAdminCommand } from "../src/admin.js";
import { resolveIntent, IntentType, ExecutionPath } from "../src/resolver.js";
import {
  renderMoatCard,
  renderTimelineCard,
  renderBlockersCard,
  renderWatchlistCard,
  renderSchemesCard,
  renderSchemesSelectMenu,
  getSchemesInlineKeyboard,
  renderSchemeHeaderMenu,
  getSchemeInlineKeyboard,
  getActivationSuccessKeyboard,
} from "../src/snapshot.js";

// Helper to construct test environment
function makeTestEnv(overrides = {}) {
  const store = getMockStore();
  return {
    TELEGRAM_BOT_TOKEN: "mock_bot_token_123",
    TELEGRAM_WEBHOOK_SECRET: "mock_webhook_secret_xyz",
    RAZORPAY_KEY_ID: "rzp_test_12345",
    RAZORPAY_KEY_SECRET: "rzp_test_secret_67890",
    RAZORPAY_WEBHOOK_SECRET: "rzp_webhook_secret_abc",
    ADMIN_USER_IDS: "admin_user_1,platform_admin_999",
    GITHUB_OWNER: "botv99",
    GITHUB_REPO: "scheme-intel",
    GITHUB_BRANCH: "main",
    SNAPSHOT_PATH: "data/intelligence/latest.json",
    __MOCK_SUPABASE__: true,
    __MOCK_STORE__: store,
    MOCK_PAYMENTS: "true",
    ...overrides,
  };
}

// Sample snapshot containing both Gobardhan and Samudra Manthan data
function makeTestSnapshot() {
  return {
    snapshot_id: "SNAP-TEST-20261004",
    generated_at: new Date().toISOString(),
    total_companies_monitored: 4,
    companies: {
      "TRUALT.NS": {
        symbol: "TRUALT.NS",
        short_symbol: "TRUALT",
        name: "TruAlt Bioenergy",
        scheme_id: "gobardhan",
        price: 450.0,
        change_pct: 2.5,
        status: "QUALIFIED_SETUP",
        archetype: "Breakout",
      },
      "PRAJIND.NS": {
        symbol: "PRAJIND.NS",
        short_symbol: "PRAJIND",
        name: "Praj Industries",
        scheme_id: "gobardhan",
        price: 560.0,
        change_pct: 1.2,
        status: "QUALIFIED_SETUP",
        archetype: "Pullback",
      },
      "ONGC.NS": {
        symbol: "ONGC.NS",
        short_symbol: "ONGC",
        name: "Oil and Natural Gas Corporation",
        scheme_id: "samudra_manthan",
        price: 265.0,
        change_pct: 1.8,
        status: "QUALIFIED_SETUP",
        archetype: "DeepValue",
      },
      "OIL.NS": {
        symbol: "OIL.NS",
        short_symbol: "OIL",
        name: "Oil India Limited",
        scheme_id: "samudra_manthan",
        price: 435.0,
        change_pct: 0.5,
        status: "WAIT",
        archetype: "Momentum",
      },
    },
    schemes: {
      gobardhan: { name: "GOBARdhan", scheme_id: "gobardhan" },
      samudra_manthan: { name: "Samudra Manthan", scheme_id: "samudra_manthan" },
    },
    qualified_setups: ["TRUALT.NS", "PRAJIND.NS", "ONGC.NS"],
    waiting_setups: ["OIL.NS"],
  };
}

describe("Scheme Intel — Payment, Authorization & Entitlement System", () => {
  let env;

  beforeEach(() => {
    resetMockStore();
    env = makeTestEnv();
  });

  // -------------------------------------------------------------------------
  // 1. NEW USER & LOCKING TESTS
  // -------------------------------------------------------------------------
  test("1. New user /start returns locked welcome card with unlock buttons", async () => {
    const sentMessages = [];
    const executionCtx = { waitUntil: (p) => Promise.resolve(p) };

    const update = {
      update_id: 1001,
      message: {
        message_id: 501,
        from: { id: 888123, username: "new_trader", first_name: "John" },
        chat: { id: 888123, type: "private" },
        text: "/start",
      },
    };

    // Mock global fetch for Telegram API call
    const originalFetch = globalThis.fetch;
    globalThis.fetch = async (url, opts) => {
      if (typeof url === "string" && url.includes("/sendMessage")) {
        const payload = JSON.parse(opts.body);
        sentMessages.push(payload);
        return new Response(JSON.stringify({ ok: true, result: { message_id: 999 } }), { status: 200 });
      }
      return originalFetch(url, opts);
    };

    try {
      const req = new Request("https://gateway.internal/", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Telegram-Bot-Api-Secret-Token": env.TELEGRAM_WEBHOOK_SECRET,
        },
        body: JSON.stringify(update),
      });

      const res = await worker.fetch(req, env, executionCtx);
      assert.equal(res.status, 200);

      // Verify user record created in locked state
      const auth = await getTelegramAuth(env, { userId: "888123" });
      assert.equal(auth.isLocked, true);
      assert.equal(auth.isAuthorized, false);
      assert.equal(auth.user.status, "LOCKED");

      // Verify Telegram response
      assert.equal(sentMessages.length, 1);
      const msg = sentMessages[0];
      assert.match(msg.text, /Your account is currently locked/i);
      assert.match(msg.text, /Enter an authorization key/i);

      // Verify buttons
      const buttons = msg.reply_markup.inline_keyboard.flat().map((b) => b.text);
      assert.ok(buttons.some((t) => t.includes("Enter Access Key")));
      assert.ok(buttons.some((t) => t.includes("Purchase Access")));
      assert.ok(buttons.some((t) => t.includes("Available Schemes")));
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  test("2. Locked user cannot access /watchlist, /stock, or protected commands", async () => {
    const sentMessages = [];
    const executionCtx = { waitUntil: (p) => Promise.resolve(p) };

    const originalFetch = globalThis.fetch;
    globalThis.fetch = async (url, opts) => {
      if (typeof url === "string" && url.includes("/sendMessage")) {
        sentMessages.push(JSON.parse(opts.body));
        return new Response(JSON.stringify({ ok: true, result: { message_id: 999 } }), { status: 200 });
      }
      return originalFetch(url, opts);
    };

    try {
      // Attempt 1: /watchlist
      const reqWatchlist = new Request("https://gateway.internal/", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Telegram-Bot-Api-Secret-Token": env.TELEGRAM_WEBHOOK_SECRET,
        },
        body: JSON.stringify({
          update_id: 1002,
          message: { from: { id: 777001 }, chat: { id: 777001, type: "private" }, text: "/watchlist" },
        }),
      });
      await worker.fetch(reqWatchlist, env, executionCtx);

      assert.equal(sentMessages.length, 1);
      assert.match(sentMessages[0].text, /Your account is currently locked/i);

      // Attempt 2: /stock TRUALT
      const reqStock = new Request("https://gateway.internal/", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Telegram-Bot-Api-Secret-Token": env.TELEGRAM_WEBHOOK_SECRET,
        },
        body: JSON.stringify({
          update_id: 1003,
          message: { from: { id: 777001 }, chat: { id: 777001, type: "private" }, text: "/stock TRUALT" },
        }),
      });
      await worker.fetch(reqStock, env, executionCtx);

      assert.equal(sentMessages.length, 2);
      assert.match(sentMessages[1].text, /Your account is currently locked/i);
      // Ensure no stock intelligence was revealed
      assert.ok(!sentMessages[1].text.includes("Breakout"));
      assert.ok(!sentMessages[1].text.includes("450"));
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  // -------------------------------------------------------------------------
  // 2. AUTHORIZATION KEY LIFECYCLE TESTS
  // -------------------------------------------------------------------------
  test("3. Valid authorization key unlocks user and grants scheme entitlements", async () => {
    // Admin creates key for GOBARdhan
    const generated = await generateAccessKey(env, {
      prefix: "GOB",
      schemeIds: ["gobardhan"],
      maxUses: 1,
      durationDays: 365,
      createdBy: "admin_test",
    });

    assert.ok(generated.plaintextKey.startsWith("GOB-"));
    assert.equal(generated.schemes[0], "gobardhan");

    // Plaintext key is NOT stored in database; only hash is stored
    const store = getMockStore();
    const storedKey = store.tables.access_keys.find((k) => k.key_prefix === generated.keyPrefix);
    assert.ok(storedKey);
    assert.equal(storedKey.key_hash, generated.keyHash);
    assert.notEqual(storedKey.key_hash, generated.plaintextKey);

    // User activates key via activateAccessKey
    const actRes = await activateAccessKey(env, {
      telegramUserId: "654321",
      rawKey: generated.plaintextKey,
      telegramChatId: "654321",
      username: "authorized_user",
    });

    assert.equal(actRes.success, true);
    assert.deepEqual(actRes.grantedSchemes, ["gobardhan"]);

    // User account now ACTIVE
    const auth = await getTelegramAuth(env, { userId: "654321" });
    assert.equal(auth.isAuthorized, true);
    assert.equal(auth.isLocked, false);
    assert.ok(auth.allowedSchemes.includes("gobardhan"));

    // Key used_count incremented and status changed to EXPIRED (max_uses reached)
    const updatedKey = store.tables.access_keys.find((k) => k.key_prefix === generated.keyPrefix);
    assert.equal(updatedKey.used_count, 1);
    assert.equal(updatedKey.status, "EXPIRED");
  });

  test("4. Invalid authorization key is rejected with audit logging", async () => {
    const actRes = await activateAccessKey(env, {
      telegramUserId: "999888",
      rawKey: "FAKE-KEY-XXXX-YYYY",
    });

    assert.equal(actRes.success, false);
    assert.equal(actRes.reason, "INVALID_KEY");

    // User remains LOCKED
    const auth = await getTelegramAuth(env, { userId: "999888" });
    assert.equal(auth.isLocked, true);

    // Audit event recorded
    const store = getMockStore();
    const auditLogs = store.tables.audit_events.filter((e) => e.telegram_user_id === "999888");
    assert.ok(auditLogs.some((e) => e.event_type === "KEY_REJECTED"));
  });

  test("5. Expired key is rejected and cannot be activated", async () => {
    const yesterday = new Date(Date.now() - 86400000).toISOString();
    const generated = await generateAccessKey(env, {
      prefix: "EXP",
      schemeIds: ["gobardhan"],
      expiresAt: yesterday,
    });

    const actRes = await activateAccessKey(env, {
      telegramUserId: "111222",
      rawKey: generated.plaintextKey,
    });

    assert.equal(actRes.success, false);
    assert.equal(actRes.reason, "KEY_EXPIRED");
  });

  test("6. Single-use key cannot be reused by another user", async () => {
    const key = await generateAccessKey(env, {
      prefix: "ONE",
      schemeIds: ["gobardhan"],
      maxUses: 1,
    });

    // User 1 activates successfully
    const res1 = await activateAccessKey(env, { telegramUserId: "user_one", rawKey: key.plaintextKey });
    assert.equal(res1.success, true);

    // User 2 attempts to use same key
    const res2 = await activateAccessKey(env, { telegramUserId: "user_two", rawKey: key.plaintextKey });
    assert.equal(res2.success, false);
    assert.equal(res2.reason, "MAX_USES_REACHED");
  });

  // -------------------------------------------------------------------------
  // 3. SCHEME ISOLATION & SERVER-SIDE FILTERING TESTS
  // -------------------------------------------------------------------------
  test("7. Scheme isolation: GOBARdhan user can access TRUALT/PRAJ, denied ONGC", () => {
    const fullSnapshot = makeTestSnapshot();
    const gobOnlySchemes = ["gobardhan"];

    // Mandatory Server-Side Snapshot Filtering
    const filtered = filterSnapshotForUser(fullSnapshot, gobOnlySchemes);

    // Allowed stocks present
    assert.ok(filtered.companies["TRUALT.NS"]);
    assert.ok(filtered.companies["PRAJIND.NS"]);

    // Unauthorized stocks strictly stripped
    assert.equal(filtered.companies["ONGC.NS"], undefined);
    assert.equal(filtered.companies["OIL.NS"], undefined);
    assert.equal(filtered.total_companies_monitored, 2);

    // Setups filtered
    assert.ok(filtered.qualified_setups.includes("TRUALT.NS"));
    assert.ok(filtered.qualified_setups.includes("PRAJIND.NS"));
    assert.ok(!filtered.qualified_setups.includes("ONGC.NS"));
    assert.equal(filtered.waiting_setups.length, 0);

    // Schemes object filtered
    assert.ok(filtered.schemes["gobardhan"]);
    assert.equal(filtered.schemes["samudra_manthan"], undefined);
  });

  test("8. Stock bypass: /stock ONGC by GOBARdhan user returns ACCESS RESTRICTED", async () => {
    // Register user with GOBARdhan entitlement only
    const key = await generateAccessKey(env, { schemeIds: ["gobardhan"] });
    await activateAccessKey(env, { telegramUserId: "gob_user_1", rawKey: key.plaintextKey });

    const sentMessages = [];
    const executionCtx = { waitUntil: (p) => Promise.resolve(p) };

    const originalFetch = globalThis.fetch;
    globalThis.fetch = async (url, opts) => {
      if (typeof url === "string" && url.includes("/sendMessage")) {
        sentMessages.push(JSON.parse(opts.body));
        return new Response(JSON.stringify({ ok: true, result: { message_id: 101 } }), { status: 200 });
      }
      return originalFetch(url, opts);
    };

    try {
      const req = new Request("https://gateway.internal/", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Telegram-Bot-Api-Secret-Token": env.TELEGRAM_WEBHOOK_SECRET,
        },
        body: JSON.stringify({
          update_id: 2001,
          message: { from: { id: "gob_user_1" }, chat: { id: "gob_user_1", type: "private" }, text: "/stock ONGC" },
        }),
      });

      await worker.fetch(req, env, executionCtx);

      assert.equal(sentMessages.length, 1);
      const msg = sentMessages[0];
      assert.match(msg.text, /ACCESS RESTRICTED/i);
      assert.match(msg.text, /\*?ONGC\*? belongs to a scheme you are not authorized to access/i);
      assert.match(msg.text, /You can access:\s*🌱 GOBARdhan/i);
      // Confidential oil & gas data must not leak
      assert.ok(!msg.text.includes("DeepValue"));
      assert.ok(!msg.text.includes("265"));
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  test("9. Callback bypass: scheme_select:samudra_manthan by GOBARdhan user is denied", async () => {
    const key = await generateAccessKey(env, { schemeIds: ["gobardhan"] });
    await activateAccessKey(env, { telegramUserId: "gob_user_2", rawKey: key.plaintextKey });

    const sentMessages = [];
    const executionCtx = { waitUntil: (p) => Promise.resolve(p) };

    const originalFetch = globalThis.fetch;
    globalThis.fetch = async (url, opts) => {
      if (typeof url === "string" && url.includes("/sendMessage")) {
        sentMessages.push(JSON.parse(opts.body));
        return new Response(JSON.stringify({ ok: true, result: { message_id: 102 } }), { status: 200 });
      }
      return originalFetch(url, opts);
    };

    try {
      const req = new Request("https://gateway.internal/", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Telegram-Bot-Api-Secret-Token": env.TELEGRAM_WEBHOOK_SECRET,
        },
        body: JSON.stringify({
          update_id: 2002,
          callback_query: {
            id: "cb_bypass_1",
            from: { id: "gob_user_2" },
            message: { chat: { id: "gob_user_2", type: "private" }, message_id: 50 },
            data: "scheme_select:samudra_manthan",
          },
        }),
      });

      await worker.fetch(req, env, executionCtx);

      assert.equal(sentMessages.length, 1);
      const msg = sentMessages[0];
      assert.match(msg.text, /SCHEME LOCKED/i);
      assert.match(msg.text, /You do not have access to this scheme/i);

      // Verify user's active scheme was NOT switched to samudra_manthan
      const auth = await getTelegramAuth(env, { userId: "gob_user_2" });
      assert.equal(auth.activeScheme, "gobardhan");
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  // -------------------------------------------------------------------------
  // 4. MULTI-SCHEME ACCESS & REVOCATION TESTS
  // -------------------------------------------------------------------------
  test("10. Multi-scheme user with GOBARdhan and Samudra Manthan can access both", async () => {
    // Generate all-access key
    const allKey = await generateAccessKey(env, {
      prefix: "ALL",
      schemeIds: ["gobardhan", "samudra_manthan"],
    });

    await activateAccessKey(env, { telegramUserId: "dual_trader", rawKey: allKey.plaintextKey });

    const auth = await getTelegramAuth(env, { userId: "dual_trader" });
    assert.equal(checkSchemeAccess(auth, "gobardhan"), true);
    assert.equal(checkSchemeAccess(auth, "samudra_manthan"), true);

    const fullSnapshot = makeTestSnapshot();
    const filtered = filterSnapshotForUser(fullSnapshot, auth.allowedSchemes);

    // Both Gobardhan and Samudra stocks accessible
    assert.ok(filtered.companies["TRUALT.NS"]);
    assert.ok(filtered.companies["ONGC.NS"]);
    assert.equal(filtered.total_companies_monitored, 4);
  });

  test("11. Revocation: Admin revoking scheme immediately terminates access", async () => {
    const key = await generateAccessKey(env, { schemeIds: ["gobardhan", "samudra_manthan"] });
    await activateAccessKey(env, { telegramUserId: "revokable_user", rawKey: key.plaintextKey });

    const authBefore = await getTelegramAuth(env, { userId: "revokable_user" });
    assert.equal(checkSchemeAccess(authBefore, "samudra_manthan"), true);

    // Revoke Samudra Manthan
    await revokeEntitlement(env, {
      userId: authBefore.user.id,
      schemeId: "samudra_manthan",
      reason: "subscription_cancelled",
    });

    // Check immediate status
    const authAfter = await getTelegramAuth(env, { userId: "revokable_user" });
    assert.equal(checkSchemeAccess(authAfter, "samudra_manthan"), false);
    assert.equal(checkSchemeAccess(authAfter, "gobardhan"), true);
  });

  test("12. Entitlement expiry denies access when expires_at < now", async () => {
    const yesterday = new Date(Date.now() - 86400000).toISOString();

    // Create user and grant expired entitlement
    const userAuth = await getTelegramAuth(env, { userId: "expired_user_99" });
    await grantEntitlement(env, {
      userId: userAuth.user.id,
      schemeId: "gobardhan",
      expiresAt: yesterday,
    });

    // User entitlements query ignores expired records
    const entitlements = await getUserEntitlements(env, userAuth.user.id);
    assert.equal(entitlements.length, 0);

    const auth = await getTelegramAuth(env, { userId: "expired_user_99" });
    assert.equal(auth.isAuthorized, false);
    assert.equal(auth.isLocked, true);
  });

  // -------------------------------------------------------------------------
  // 5. PAYMENT SUBSYSTEM TESTS
  // -------------------------------------------------------------------------
  test("13. Payment order creation from database product catalog", async () => {
    const userAuth = await getTelegramAuth(env, { userId: "paying_customer_1" });

    const orderRes = await createPaymentOrder(env, {
      user: userAuth.user,
      productCode: "GOBARDHAN_MONTHLY",
      providerName: "razorpay",
    });

    assert.ok(orderRes.orderCode.startsWith("SI-"));
    assert.equal(orderRes.product.price_inr, 499);
    assert.equal(orderRes.order.status, OrderStatus.CREATED);
    assert.ok(orderRes.paymentUrl);

    // Order stored in DB
    const found = await findOrder(env, { orderCode: orderRes.orderCode });
    assert.ok(found);
    assert.equal(found.amount, 499);
  });

  test("14. Payment webhook with valid HMAC signature activates order and entitlements", async () => {
    const userAuth = await getTelegramAuth(env, {
      userId: "paying_customer_2",
      chatId: "998877",
    });

    // Create order
    const orderRes = await createPaymentOrder(env, {
      user: userAuth.user,
      productCode: "SAMUDRA_MONTHLY",
      providerName: "razorpay",
    });

    // Build Razorpay webhook payload
    const eventId = `evt_test_${Date.now()}`;
    const payload = {
      event: "payment_link.paid",
      event_id: eventId,
      payload: {
        payment_link: {
          entity: {
            id: orderRes.order.provider_order_id,
            reference_id: orderRes.orderCode,
            amount: 49900,
          },
        },
        payment: {
          entity: {
            id: "pay_test_9999",
            amount: 49900,
          },
        },
      },
    };

    const rawBody = JSON.stringify(payload);

    // Compute valid HMAC signature
    const provider = new RazorpayProvider();
    const encoder = new TextEncoder();
    const cryptoKey = await crypto.subtle.importKey(
      "raw",
      encoder.encode(env.RAZORPAY_WEBHOOK_SECRET),
      { name: "HMAC", hash: "SHA-256" },
      false,
      ["sign"]
    );
    const sigBuffer = await crypto.subtle.sign("HMAC", cryptoKey, encoder.encode(rawBody));
    const validSignature = Array.from(new Uint8Array(sigBuffer))
      .map((b) => b.toString(16).padStart(2, "0"))
      .join("");

    // Send to webhook endpoint
    const req = new Request("https://gateway.internal/webhooks/razorpay", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "x-razorpay-signature": validSignature,
      },
      body: rawBody,
    });

    const executionCtx = { waitUntil: (p) => Promise.resolve(p) };
    const res = await handlePaymentWebhook(req, env, executionCtx);
    assert.equal(res.status, 200);

    // Order status now PAID
    const paidOrder = await findOrder(env, { orderCode: orderRes.orderCode });
    assert.equal(paidOrder.status, OrderStatus.PAID);
    assert.ok(paidOrder.paid_at);

    // User now has active entitlement for Samudra Manthan
    const customerAuth = await getTelegramAuth(env, { userId: "paying_customer_2" });
    assert.equal(customerAuth.isAuthorized, true);
    assert.ok(customerAuth.allowedSchemes.includes("samudra_manthan"));
  });

  test("15. Duplicate payment webhook is handled idempotently without duplicate grant", async () => {
    const userAuth = await getTelegramAuth(env, { userId: "paying_customer_3" });
    const orderRes = await createPaymentOrder(env, {
      user: userAuth.user,
      productCode: "GOBARDHAN_MONTHLY",
    });

    const eventId = `evt_dup_${Date.now()}`;
    const payload = {
      event: "payment_link.paid",
      event_id: eventId,
      payload: {
        payment_link: {
          entity: {
            id: orderRes.order.provider_order_id,
            reference_id: orderRes.orderCode,
            amount: 49900,
          },
        },
      },
    };

    const rawBody = JSON.stringify(payload);
    const encoder = new TextEncoder();
    const cryptoKey = await crypto.subtle.importKey(
      "raw",
      encoder.encode(env.RAZORPAY_WEBHOOK_SECRET),
      { name: "HMAC", hash: "SHA-256" },
      false,
      ["sign"]
    );
    const sigBuffer = await crypto.subtle.sign("HMAC", cryptoKey, encoder.encode(rawBody));
    const validSignature = Array.from(new Uint8Array(sigBuffer))
      .map((b) => b.toString(16).padStart(2, "0"))
      .join("");

    const req1 = new Request("https://gateway.internal/webhooks/razorpay", {
      method: "POST",
      headers: { "Content-Type": "application/json", "x-razorpay-signature": validSignature },
      body: rawBody,
    });
    const res1 = await handlePaymentWebhook(req1, env, { waitUntil: () => {} });
    assert.equal(res1.status, 200);

    // Second duplicate request
    const req2 = new Request("https://gateway.internal/webhooks/razorpay", {
      method: "POST",
      headers: { "Content-Type": "application/json", "x-razorpay-signature": validSignature },
      body: rawBody,
    });
    const res2 = await handlePaymentWebhook(req2, env, { waitUntil: () => {} });
    assert.equal(res2.status, 200);

    const data2 = await res2.json();
    assert.equal(data2.message, "Event already processed");
  });

  test("16. Forged payment webhook signature is rejected with HTTP 401", async () => {
    const req = new Request("https://gateway.internal/webhooks/razorpay", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "x-razorpay-signature": "forged_malicious_signature_12345",
      },
      body: JSON.stringify({ event: "order.paid", id: "evt_attack" }),
    });

    const res = await handlePaymentWebhook(req, env, { waitUntil: () => {} });
    assert.equal(res.status, 401);
  });

  // -------------------------------------------------------------------------
  // 6. ADMIN SECURITY & PRIVILEGE TESTS
  // -------------------------------------------------------------------------
  test("17. Non-admin user cannot execute /admin commands", async () => {
    const res = await handleAdminCommand("/admin genkey gobardhan", "regular_user_77", "regular_user_77", env);
    assert.match(res.replyText, /You do not have administrator privileges/i);
  });

  test("18. Admin user can generate keys and grant/revoke entitlements via /admin", async () => {
    // 1. Admin generates key
    const genRes = await handleAdminCommand("/admin genkey samudra_manthan 180 2", "admin_user_1", "admin_user_1", env);
    assert.match(genRes.replyText, /NEW AUTHORIZATION KEY GENERATED/i);
    assert.match(genRes.replyText, /samudra_manthan/i);

    // 2. Admin grants scheme directly to user
    const userAuth = await getTelegramAuth(env, { userId: "target_user_55" });
    const grantRes = await handleAdminCommand("/admin grant target_user_55 gobardhan 90", "admin_user_1", "admin_user_1", env);
    assert.match(grantRes.replyText, /ENTITLEMENT GRANTED/i);

    const authAfterGrant = await getTelegramAuth(env, { userId: "target_user_55" });
    assert.equal(checkSchemeAccess(authAfterGrant, "gobardhan"), true);

    // 3. Admin revokes scheme from user
    const revokeRes = await handleAdminCommand("/admin revokegrant target_user_55 gobardhan", "admin_user_1", "admin_user_1", env);
    assert.match(revokeRes.replyText, /Revoked scheme \*gobardhan\*/i);

    const authAfterRevoke = await getTelegramAuth(env, { userId: "target_user_55" });
    assert.equal(checkSchemeAccess(authAfterRevoke, "gobardhan"), false);
  });

  // -------------------------------------------------------------------------
  // 7. HARDENING PASS: RENEWAL, REFUND, EXPIRY & CONCURRENCY
  // -------------------------------------------------------------------------
  test("19. Subscription renewal preserves existing time (Math.max(now, expiry) + duration)", async () => {
    const userAuth = await getTelegramAuth(env, { userId: "renewal_user_1" });
    const now = new Date();
    // Pre-grant entitlement expiring 20 days in the future
    const initialExpiry = new Date(now.getTime() + 20 * 86400 * 1000);
    await grantEntitlement(env, {
      userId: userAuth.user.id,
      schemeId: "gobardhan",
      expiresAt: initialExpiry.toISOString(),
      telegramUserId: "renewal_user_1",
    });

    // Renew for 30 days
    const renewed = await grantEntitlement(env, {
      userId: userAuth.user.id,
      schemeId: "gobardhan",
      durationDays: 30,
      telegramUserId: "renewal_user_1",
    });

    const newExpiry = new Date(renewed.expires_at).getTime();
    const expectedExpiry = initialExpiry.getTime() + 30 * 86400 * 1000;
    assert.ok(Math.abs(newExpiry - expectedExpiry) < 2000, `Expected ~50 days, got ${newExpiry}`);
  });

  test("20. Refund webhook transitions order to REFUNDED, revokes entitlement, preserves history", async () => {
    const userAuth = await getTelegramAuth(env, { userId: "refund_customer" });
    const orderRes = await createPaymentOrder(env, {
      user: userAuth.user,
      productCode: "SAMUDRA_MONTHLY",
    });

    // Pay order
    await completeOrderAndGrantEntitlements(env, {
      order: orderRes.order,
      providerPaymentId: "pay_refund_123",
      eventId: "evt_pay_refund",
    });

    let auth = await getTelegramAuth(env, { userId: "refund_customer" });
    assert.equal(checkSchemeAccess(auth, "samudra_manthan"), true);

    // Send refund webhook
    const payload = {
      event: "refund.processed",
      event_id: "evt_refund_999",
      payload: {
        payment_link: {
          entity: {
            id: orderRes.order.provider_order_id,
            reference_id: orderRes.orderCode,
          },
        },
      },
    };

    const rawBody = JSON.stringify(payload);
    const encoder = new TextEncoder();
    const cryptoKey = await crypto.subtle.importKey(
      "raw",
      encoder.encode(env.RAZORPAY_WEBHOOK_SECRET),
      { name: "HMAC", hash: "SHA-256" },
      false,
      ["sign"]
    );
    const sigBuffer = await crypto.subtle.sign("HMAC", cryptoKey, encoder.encode(rawBody));
    const validSignature = Array.from(new Uint8Array(sigBuffer))
      .map((b) => b.toString(16).padStart(2, "0"))
      .join("");

    const req = new Request("https://gateway.internal/webhooks/razorpay", {
      method: "POST",
      headers: { "Content-Type": "application/json", "x-razorpay-signature": validSignature },
      body: rawBody,
    });
    const res = await handlePaymentWebhook(req, env, { waitUntil: () => {} });
    assert.equal(res.status, 200);

    // Verify order is REFUNDED
    const updatedOrder = await findOrder(env, { orderCode: orderRes.orderCode });
    assert.equal(updatedOrder.status, OrderStatus.REFUNDED);

    // Verify entitlement is revoked
    auth = await getTelegramAuth(env, { userId: "refund_customer" });
    assert.equal(checkSchemeAccess(auth, "samudra_manthan"), false);

    // Verify history preserved: order and audit events exist
    const client = env.__MOCK_STORE__;
    assert.ok(client.tables.orders.some((o) => o.order_code === orderRes.orderCode));
    assert.ok(client.tables.audit_events.some((a) => a.event_type === "PAYMENT_REFUNDED"));
    assert.ok(client.tables.audit_events.some((a) => a.event_type === "ENTITLEMENT_REVOKED"));
  });

  test("21. Expired payment link transitions order to EXPIRED and logs audit", async () => {
    const userAuth = await getTelegramAuth(env, { userId: "expired_link_customer" });
    const orderRes = await createPaymentOrder(env, {
      user: userAuth.user,
      productCode: "GOBARDHAN_MONTHLY",
    });

    const payload = {
      event: "payment_link.expired",
      event_id: "evt_exp_123",
      payload: {
        payment_link: {
          entity: {
            id: orderRes.order.provider_order_id,
            reference_id: orderRes.orderCode,
          },
        },
      },
    };

    const rawBody = JSON.stringify(payload);
    const encoder = new TextEncoder();
    const cryptoKey = await crypto.subtle.importKey(
      "raw",
      encoder.encode(env.RAZORPAY_WEBHOOK_SECRET),
      { name: "HMAC", hash: "SHA-256" },
      false,
      ["sign"]
    );
    const sigBuffer = await crypto.subtle.sign("HMAC", cryptoKey, encoder.encode(rawBody));
    const validSignature = Array.from(new Uint8Array(sigBuffer))
      .map((b) => b.toString(16).padStart(2, "0"))
      .join("");

    const req = new Request("https://gateway.internal/webhooks/razorpay", {
      method: "POST",
      headers: { "Content-Type": "application/json", "x-razorpay-signature": validSignature },
      body: rawBody,
    });
    const res = await handlePaymentWebhook(req, env, { waitUntil: () => {} });
    assert.equal(res.status, 200);

    const updatedOrder = await findOrder(env, { orderCode: orderRes.orderCode });
    assert.equal(updatedOrder.status, OrderStatus.EXPIRED);
  });

  test("22. Concurrent key activation cannot exceed max_uses", async () => {
    // Generate key with max_uses = 1
    const generated = await generateAccessKey(env, {
      schemeIds: ["gobardhan"],
      maxUses: 1,
      durationDays: 30,
    });

    // Attempt concurrent activation with two different users
    const [resA, resB] = await Promise.all([
      activateAccessKey(env, { telegramUserId: "race_user_A", rawKey: generated.plaintextKey }),
      activateAccessKey(env, { telegramUserId: "race_user_B", rawKey: generated.plaintextKey }),
    ]);

    const successes = [resA, resB].filter((r) => r.success);
    const failures = [resA, resB].filter((r) => !r.success);

    assert.equal(successes.length, 1, "Exactly one activation should succeed");
    assert.equal(failures.length, 1, "Exactly one activation should fail");
    assert.equal(failures[0].reason, "MAX_USES_REACHED");
  });

  test("23. Entitled user receives replies for /setups, /watchlist, /stock with object performance/benchmark", async () => {
    // Register user with GOBARdhan access
    const key = await generateAccessKey(env, { schemeIds: ["gobardhan"] });
    await activateAccessKey(env, { telegramUserId: "user_fast_cmds", rawKey: key.plaintextKey });

    const sentMessages = [];
    const executionCtx = { waitUntil: (p) => Promise.resolve(p) };

    const originalFetch = globalThis.fetch;
    globalThis.fetch = async (url, opts) => {
      if (typeof url === "string" && url.includes("/sendMessage")) {
        sentMessages.push(JSON.parse(opts.body));
        return new Response(JSON.stringify({ ok: true, result: { message_id: 111 } }), { status: 200 });
      }
      if (typeof url === "string" && url.includes("raw.githubusercontent.com")) {
        return new Response(
          JSON.stringify({
            snapshot_id: "SNAP-TEST-20261004",
            generated_at: new Date().toISOString(),
            companies: {
              "GAIL.NS": {
                symbol: "GAIL.NS",
                short_symbol: "GAIL",
                name: "GAIL (India)",
                scheme_id: "gobardhan",
                price: 215.0,
                status: "QUALIFIED_SETUP",
                archetype: "Breakout",
                trigger_price: 215.0,
                stop_loss: 205.0,
                target: 235.0,
                score: 80,
              },
            },
            qualified_setups: ["GAIL.NS"],
            waiting_setups: [],
            // performance and benchmark as real objects, not arrays
            performance: { completed_trades: 0, validation_status: "INSUFFICIENT_SAMPLE" },
            benchmark: { status: "ACTIVE", benchmark_id: "NIFTY50" },
          }),
          { status: 200 }
        );
      }
      return originalFetch(url, opts);
    };

    try {
      // 1. /setups
      sentMessages.length = 0;
      const reqSetups = new Request("https://gateway.internal/", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Telegram-Bot-Api-Secret-Token": env.TELEGRAM_WEBHOOK_SECRET },
        body: JSON.stringify({
          update_id: 5001,
          message: { from: { id: "user_fast_cmds" }, chat: { id: "user_fast_cmds", type: "private" }, text: "/setups" },
        }),
      });
      await worker.fetch(reqSetups, env, executionCtx);
      assert.equal(sentMessages.length, 1);
      assert.match(sentMessages[0].text, /research has replaced trade setups/i);
      assert.ok(!sentMessages[0].text.includes("undefined"));

      // 2. /watchlist
      sentMessages.length = 0;
      const reqWatchlist = new Request("https://gateway.internal/", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Telegram-Bot-Api-Secret-Token": env.TELEGRAM_WEBHOOK_SECRET },
        body: JSON.stringify({
          update_id: 5002,
          message: { from: { id: "user_fast_cmds" }, chat: { id: "user_fast_cmds", type: "private" }, text: "/watchlist" },
        }),
      });
      await worker.fetch(reqWatchlist, env, executionCtx);
      assert.equal(sentMessages.length, 1);
      assert.match(sentMessages[0].text, /scheme watchlist/i);
      assert.match(sentMessages[0].text, /No research records/);

      // 3. /stock (prompt)
      sentMessages.length = 0;
      const reqStockPrompt = new Request("https://gateway.internal/", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Telegram-Bot-Api-Secret-Token": env.TELEGRAM_WEBHOOK_SECRET },
        body: JSON.stringify({
          update_id: 5003,
          message: { from: { id: "user_fast_cmds" }, chat: { id: "user_fast_cmds", type: "private" }, text: "/stock" },
        }),
      });
      await worker.fetch(reqStockPrompt, env, executionCtx);
      assert.equal(sentMessages.length, 1);
      assert.match(sentMessages[0].text, /Usage: \/stock/i);
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  test("24. Research dispatch strictly enforces <= 10 client_payload properties for GitHub limit", async () => {
    const key = await generateAccessKey(env, { schemeIds: ["gobardhan"] });
    await activateAccessKey(env, { telegramUserId: "user_research", rawKey: key.plaintextKey });

    let dispatchedPayload = null;
    const executionCtx = { waitUntil: (p) => Promise.resolve(p) };

    const originalFetch = globalThis.fetch;
    globalThis.fetch = async (url, opts) => {
      if (typeof url === "string" && url.includes("/sendMessage")) {
        return new Response(JSON.stringify({ ok: true, result: { message_id: 112 } }), { status: 200 });
      }
      if (typeof url === "string" && url.includes("/dispatches")) {
        dispatchedPayload = JSON.parse(opts.body);
        const propsCount = Object.keys(dispatchedPayload.client_payload || {}).length;
        if (propsCount > 10) {
          return new Response(
            JSON.stringify({
              message: `Invalid request.\n\nNo more than 10 properties are allowed; ${propsCount} were supplied.`,
            }),
            { status: 422 }
          );
        }
        return new Response(null, { status: 204 });
      }
      return originalFetch(url, opts);
    };

    try {
      const req = new Request("https://gateway.internal/", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Telegram-Bot-Api-Secret-Token": env.TELEGRAM_WEBHOOK_SECRET },
        body: JSON.stringify({
          update_id: 6001,
          message: {
            from: { id: "user_research" },
            chat: { id: "user_research", type: "private" },
            text: "/research how is the Indian market nifty 50 on comparison with us markets",
          },
        }),
      });

      const res = await worker.fetch(req, { ...env, GITHUB_TOKEN: "mock_gh_token" }, executionCtx);
      assert.equal(res.status, 200);
      assert.ok(dispatchedPayload, "Workflow must be dispatched");
      const propCount = Object.keys(dispatchedPayload.client_payload || {}).length;
      assert.ok(propCount <= 10, `client_payload must have <= 10 properties, got ${propCount}`);
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  test("25. Admin special keys: Admin can view bot users, subscription plans per scheme, and schemes breakdown", async () => {
    const adminId = "admin_user_1"; // in env.ADMIN_USER_IDS
    const regularId = "regular_user_99";
    const sentMessages = [];
    const executionCtx = { waitUntil: (p) => Promise.resolve(p) };

    const originalFetch = globalThis.fetch;
    globalThis.fetch = async (url, opts) => {
      if (typeof url === "string" && url.includes("/sendMessage")) {
        const payload = JSON.parse(opts.body);
        sentMessages.push(payload);
        return new Response(JSON.stringify({ ok: true, result: { message_id: 200 } }), { status: 200 });
      }
      if (typeof url === "string" && url.includes("/answerCallbackQuery")) {
        return new Response(JSON.stringify({ ok: true }), { status: 200 });
      }
      return originalFetch(url, opts);
    };

    try {
      // Step A: Admin /start includes special admin console key
      sentMessages.length = 0;
      const reqAdminStart = new Request("https://gateway.internal/", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Telegram-Bot-Api-Secret-Token": env.TELEGRAM_WEBHOOK_SECRET },
        body: JSON.stringify({
          update_id: 7001,
          message: { from: { id: adminId }, chat: { id: adminId, type: "private" }, text: "/start" },
        }),
      });
      await worker.fetch(reqAdminStart, env, executionCtx);
      assert.equal(sentMessages.length, 1);
      const adminStartKeyboard = sentMessages[0].reply_markup?.inline_keyboard || [];
      const hasAdminKey = adminStartKeyboard.some((row) =>
        row.some((btn) => btn.callback_data === "admin:menu" && btn.text.includes("Admin Console"))
      );
      assert.ok(hasAdminKey, "Admin /start menu must contain Admin Console special key");

      // Step B: Regular user /start does NOT contain admin key
      sentMessages.length = 0;
      // Grant regular user key so they are not locked
      const regKey = await generateAccessKey(env, { schemeIds: ["gobardhan"] });
      await activateAccessKey(env, { telegramUserId: regularId, rawKey: regKey.plaintextKey });

      const reqUserStart = new Request("https://gateway.internal/", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Telegram-Bot-Api-Secret-Token": env.TELEGRAM_WEBHOOK_SECRET },
        body: JSON.stringify({
          update_id: 7002,
          message: { from: { id: regularId }, chat: { id: regularId, type: "private" }, text: "/start" },
        }),
      });
      await worker.fetch(reqUserStart, env, executionCtx);
      assert.equal(sentMessages.length, 1);
      const userStartKeyboard = sentMessages[0].reply_markup?.inline_keyboard || [];
      const userHasAdminKey = userStartKeyboard.some((row) =>
        row.some((btn) => btn.callback_data === "admin:menu")
      );
      assert.equal(userHasAdminKey, false, "Regular user must never see admin console key");

      // Step C: Admin clicks callback_data: "admin:menu"
      sentMessages.length = 0;
      const reqAdminMenu = new Request("https://gateway.internal/", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Telegram-Bot-Api-Secret-Token": env.TELEGRAM_WEBHOOK_SECRET },
        body: JSON.stringify({
          update_id: 7003,
          callback_query: {
            id: "cb_1",
            from: { id: adminId },
            message: { chat: { id: adminId, type: "private" }, message_id: 50 },
            data: "admin:menu",
          },
        }),
      });
      await worker.fetch(reqAdminMenu, env, executionCtx);
      assert.equal(sentMessages.length, 1);
      assert.match(sentMessages[0].text, /SCHEME INTEL — ADMIN CONSOLE/i);
      assert.match(sentMessages[0].text, /Total Users/i);
      const menuKeyboard = sentMessages[0].reply_markup?.inline_keyboard || [];
      const hasUsersBtn = menuKeyboard.some((r) => r.some((b) => b.callback_data === "admin:users"));
      const hasSubsBtn = menuKeyboard.some((r) => r.some((b) => b.callback_data === "admin:subs"));
      assert.ok(hasUsersBtn, "Admin console must have Users & Subscriptions button");
      assert.ok(hasSubsBtn, "Admin console must have Schemes Breakdown button");

      // Step D: Admin clicks callback_data: "admin:users" to see users and subscriptions
      sentMessages.length = 0;
      const reqAdminUsers = new Request("https://gateway.internal/", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Telegram-Bot-Api-Secret-Token": env.TELEGRAM_WEBHOOK_SECRET },
        body: JSON.stringify({
          update_id: 7004,
          callback_query: {
            id: "cb_2",
            from: { id: adminId },
            message: { chat: { id: adminId, type: "private" }, message_id: 51 },
            data: "admin:users",
          },
        }),
      });
      await worker.fetch(reqAdminUsers, env, executionCtx);
      assert.equal(sentMessages.length, 1);
      const usersText = sentMessages[0].text;
      assert.match(usersText, /ALL TELEGRAM USERS/i);
      // Confirms subscription details and schemes are listed
      assert.match(usersText, /Active Scheme/i);
      assert.match(usersText, /Subscriptions/i);
      assert.ok(usersText.includes(regularId), "Must show regular user's Telegram ID");
      assert.match(usersText, /GOBARDHAN/);

      // Verify users keyboard has filters
      const usersKeyboard = sentMessages[0].reply_markup?.inline_keyboard || [];
      const hasActiveFilter = usersKeyboard.some((r) => r.some((b) => b.callback_data === "admin:users:active"));
      const hasLockedFilter = usersKeyboard.some((r) => r.some((b) => b.callback_data === "admin:users:locked"));
      assert.ok(hasActiveFilter, "Users card must have Active filter key");
      assert.ok(hasLockedFilter, "Users card must have Locked filter key");

      // Step E: Admin clicks callback_data: "admin:subs" to see scheme breakdown
      sentMessages.length = 0;
      const reqAdminSubs = new Request("https://gateway.internal/", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Telegram-Bot-Api-Secret-Token": env.TELEGRAM_WEBHOOK_SECRET },
        body: JSON.stringify({
          update_id: 7005,
          callback_query: {
            id: "cb_3",
            from: { id: adminId },
            message: { chat: { id: adminId, type: "private" }, message_id: 52 },
            data: "admin:subs",
          },
        }),
      });
      await worker.fetch(reqAdminSubs, env, executionCtx);
      assert.equal(sentMessages.length, 1);
      const subsText = sentMessages[0].text;
      assert.match(subsText, /SCHEME SUBSCRIPTION BREAKDOWN/i);
      assert.match(subsText, /Total Subscribers/i);
      assert.match(subsText, /GOBARdhan/i);

      // Step F: Regular non-admin user trying to click admin:users is blocked
      sentMessages.length = 0;
      const reqUnauthorized = new Request("https://gateway.internal/", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Telegram-Bot-Api-Secret-Token": env.TELEGRAM_WEBHOOK_SECRET },
        body: JSON.stringify({
          update_id: 7006,
          callback_query: {
            id: "cb_4",
            from: { id: regularId },
            message: { chat: { id: regularId, type: "private" }, message_id: 53 },
            data: "admin:users",
          },
        }),
      });
      await worker.fetch(reqUnauthorized, env, executionCtx);
      assert.equal(sentMessages.length, 1);
      assert.match(sentMessages[0].text, /Access Restricted/i);
      assert.ok(!sentMessages[0].text.includes("ALL TELEGRAM USERS"));
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  function makePharmaSnapshot() {
    return {
      snapshot_id: "SNAP-TEST-PHARMA",
      generated_at: new Date().toISOString(),
      scheme_ids: ["gobardhan", "pharma_cdmo"],
      schemes: {
        gobardhan: { scheme_id: "gobardhan", name: "GOBARdhan", watchlist_count: 7 },
        pharma_cdmo: {
          scheme_id: "pharma_cdmo",
          name: "Pharma CDMO, CRDMO & CMO",
          watchlist_count: 14,
          pharma_cdmo_meta: {
            scheme_id: "pharma_cdmo",
            stocks: {
              BLUEJET: {
                name: "Blue Jet Healthcare",
                symbol: "BLUEJET.NS",
                tier: "GREEN",
                action: "Concentrate",
                segment: "CDMO",
                ttm_pe: 32.7,
                ttm_pe_note: "~32.7",
                valuation: "Undervalued/Fair",
                roce: 26.1,
                guidance: "25-30% (1yr)",
                niches: "2/5",
                niches_detail: "2B: Peptides, GLP-1",
                usfda_status: "USFDA Clean",
                ksm_risk: "Low (Strong BI)",
                concentration_risk: "Very high GE Healthcare (~63% hist.) concentration",
                upgrade_blocker: null,
              },
              SENORES: {
                name: "Senores Pharmaceuticals",
                symbol: "SENORES.NS",
                tier: "YELLOW",
                action: "Watch",
                segment: "CDMO",
                ttm_pe: 40.6,
                ttm_pe_note: "~40.6",
                valuation: "Fairly Valued",
                roce: 15.1,
                guidance: "30-40% (1yr)",
                niches: "2/5",
                niches_detail: "2B: Peptides, GLP-1",
                usfda_status: "US Atlanta USFDA plant",
                ksm_risk: "Moderate",
                concentration_risk: "Elevated debtor days (187)",
                upgrade_blocker: "Debtor days (187) must drop below 120.",
              },
            },
            timeline_events: [
              { month: "2027-01", fiscal_quarter: "Q4 FY27", events: ["OMB BIOSECURE BCC list fallout."] },
              { month: "2027-02", fiscal_quarter: "Q4 FY27", events: ["Union Budget FY28 (Feb 1)."] },
            ],
            excluded_orange_watchlist: [
              { name: "Cohance Lifesciences", pledge_pct: 94.6, reason: "94.6% promoter pledge." },
            ],
          },
        },
      },
      companies: {},
    };
  }

  test("26. /moat BLUEJET resolves FAST, renders card from pharma_cdmo_meta, and blocks gobardhan-only user", async () => {
    const resolved = resolveIntent("/moat BLUEJET", "pharma_cdmo");
    assert.equal(resolved.intentType, IntentType.MOAT_LOOKUP);
    assert.equal(resolved.executionPath, ExecutionPath.FAST);
    assert.equal(resolved.schemeId, "pharma_cdmo");
    assert.equal(resolved.shortSymbol, "BLUEJET");

    const card = renderMoatCard(makePharmaSnapshot(), "BLUEJET");
    assert.match(card, /BLUEJET/);
    assert.match(card, /GREEN/);
    assert.match(card, /~32\.7/);
    assert.match(card, /GE Healthcare/);

    // Scheme isolation: gobardhan-only user hitting /moat BLUEJET is blocked
    const gobAuth = { isAdmin: false, allowedSchemes: ["gobardhan"] };
    assert.equal(checkSchemeAccess(gobAuth, "pharma_cdmo"), false);
    const adminAuth = { isAdmin: true, allowedSchemes: ["gobardhan", "samudra_manthan", "pharma_cdmo"] };
    assert.equal(checkSchemeAccess(adminAuth, "pharma_cdmo"), true);
    assert.equal(getStockScheme("ACUTAAS"), "pharma_cdmo");
    assert.equal(getStockScheme("AMIORG"), "pharma_cdmo");
  });

  test("27. /timeline resolves FAST, renders current+next-2-month events, and enforces scheme isolation", async () => {
    const resolved = resolveIntent("/timeline", "pharma_cdmo");
    assert.equal(resolved.intentType, IntentType.TIMELINE_LOOKUP);
    assert.equal(resolved.executionPath, ExecutionPath.FAST);
    assert.equal(resolved.schemeId, "pharma_cdmo");

    const snap = makePharmaSnapshot();
    const card = renderTimelineCard(snap, new Date("2026-12-20T00:00:00Z"));
    assert.match(card, /2027-01/);
    assert.match(card, /BIOSECURE/);
    assert.match(card, /2027-02/);

    // Filtered snapshot for gobardhan-only user strips pharma_cdmo_meta
    const filtered = filterSnapshotForUser(snap, ["gobardhan"], false);
    assert.equal(filtered.schemes.pharma_cdmo, undefined);
    assert.match(renderTimelineCard(filtered), /Pending/i);
  });

  test("28. /blockers resolves FAST, lists YELLOW upgrade blockers, and enforces scheme isolation", async () => {
    const resolved = resolveIntent("/blockers", "pharma_cdmo");
    assert.equal(resolved.intentType, IntentType.BLOCKERS_LOOKUP);
    assert.equal(resolved.executionPath, ExecutionPath.FAST);
    assert.equal(resolved.schemeId, "pharma_cdmo");

    const snap = makePharmaSnapshot();
    const card = renderBlockersCard(snap);
    assert.match(card, /YELLOW WATCH UPGRADE BLOCKERS/i);
    assert.match(card, /SENORES/);
    assert.match(card, /Debtor days \(187\) must drop below 120/);

    // Worker-level scheme isolation check: gobardhan-only user gets scheme-locked card
    const sentMessages = [];
    const executionCtx = { waitUntil: (p) => Promise.resolve(p) };
    const keyRes = await generateAccessKey(env, { schemeIds: ["gobardhan"], maxUses: 1, durationDays: 30, createdBy: "admin" });
    await activateAccessKey(env, { rawKey: keyRes.plaintextKey, telegramUserId: "gob_only_cdmo_test" });

    const originalFetch = globalThis.fetch;
    globalThis.fetch = async (url, opts) => {
      if (typeof url === "string" && url.includes("/sendMessage")) {
        sentMessages.push(JSON.parse(opts.body));
        return new Response(JSON.stringify({ ok: true, result: { message_id: 201 } }), { status: 200 });
      }
      return originalFetch(url, opts);
    };
    try {
      const req = new Request("https://gateway.internal/", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Telegram-Bot-Api-Secret-Token": env.TELEGRAM_WEBHOOK_SECRET },
        body: JSON.stringify({
          update_id: 7010,
          message: { from: { id: "gob_only_cdmo_test" }, chat: { id: "gob_only_cdmo_test", type: "private" }, text: "/blockers" },
        }),
      });
      await worker.fetch(req, env, executionCtx);
      assert.equal(sentMessages.length, 1);
      assert.match(sentMessages[0].text, /LOCKED|ACCESS|RESTRICTED|SUBSCRIBE/i);
      assert.ok(!sentMessages[0].text.includes("Debtor days (187)"));
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  test("29. /switch pharma_cdmo (and aliases) + menus/keyboards include pharma_cdmo", async () => {
    for (const cmd of ["/switch pharma_cdmo", "/switch pharma", "/switch cdmo"]) {
      const r = resolveIntent(cmd, "gobardhan");
      assert.equal(r.intentType, IntentType.SWITCH_SCHEME);
      assert.equal(r.schemeId, "pharma_cdmo");
      assert.equal(r.targetScheme, "pharma_cdmo");
    }

    const selectMenu = renderSchemesSelectMenu(["gobardhan", "samudra_manthan", "pharma_cdmo"]);
    assert.match(selectMenu, /Pharma CDMO/i);
    const selectKb = getSchemesInlineKeyboard(["gobardhan", "samudra_manthan", "pharma_cdmo"]);
    assert.ok(selectKb.inline_keyboard.flat().some((b) => b.callback_data === "scheme_select:pharma_cdmo"));

    const header = renderSchemeHeaderMenu("pharma_cdmo", true);
    assert.match(header, /PHARMA CDMO/i);
    assert.match(header, /Peptides, ADCs, Oligos, GLP-1/i);
    assert.ok(!/GOBARDHAN|SATAT|CBG/i.test(header));

    const schemeKb = getSchemeInlineKeyboard("pharma_cdmo");
    const callbacks = schemeKb.inline_keyboard.flat().map((b) => b.callback_data);
    assert.ok(callbacks.includes("/timeline"));
    assert.ok(callbacks.includes("/blockers"));

    const actKb = getActivationSuccessKeyboard(["pharma_cdmo"]);
    assert.ok(actKb.inline_keyboard.flat().some((b) => b.text.includes("Pharma CDMO") && b.callback_data === "scheme_select:pharma_cdmo"));
  });

  test("30. /watchlist, /scheme pharma_cdmo, and /health in pharma_cdmo never leak Gobardhan text", async () => {
    const snap = makePharmaSnapshot();
    snap.companies = {
      "PRAJIND.NS": { symbol: "PRAJIND.NS", short_symbol: "PRAJIND", name: "Praj Industries", scheme_id: "gobardhan", price: 500, status: "WAIT" },
      "DIVISLAB.NS": { symbol: "DIVISLAB.NS", short_symbol: "DIVISLAB", name: "Divi's Laboratories", scheme_id: "pharma_cdmo", price: 5900, status: "WAIT" },
      "BLUEJET.NS": { symbol: "BLUEJET.NS", short_symbol: "BLUEJET", name: "Blue Jet Healthcare", scheme_id: "pharma_cdmo", price: 780, status: "WAIT" },
    };

    const wl = renderWatchlistCard(snap, "pharma_cdmo", false);
    assert.match(wl, /PHARMA CDMO SCHEME WATCHLIST/);
    assert.match(wl, /DIVISLAB/);
    assert.ok(!/PRAJIND|GOBARDHAN|TRUALT|GAIL/i.test(wl));

    const schemeCard = renderSchemesCard(snap, false, "pharma_cdmo");
    assert.match(schemeCard, /PHARMA CDMO, CRDMO & CMO/);
    assert.match(schemeCard, /GREEN — Concentrate/);
    assert.match(schemeCard, /YELLOW — Watch/);
    assert.ok(!/GOBARDHAN|SAMUDRA/i.test(schemeCard));

    // Verify /health in pharma_cdmo via worker.fetch shows Pharma CDMO, never Gobardhan
    const adminId = "admin_user_1";
    const keyRes = await generateAccessKey(env, { schemeIds: ["pharma_cdmo"], maxUses: 1, durationDays: 30, createdBy: "admin" });
    await activateAccessKey(env, { rawKey: keyRes.plaintextKey, telegramUserId: "pharma_health_user" });
    const store = getMockStore();
    const u = store.tables.users.find((x) => x.telegram_user_id === "pharma_health_user");
    u.last_selected_scheme = "pharma_cdmo";

    const sentMessages = [];
    const executionCtx = { waitUntil: (p) => Promise.resolve(p) };
    const originalFetch = globalThis.fetch;
    globalThis.fetch = async (url, opts) => {
      if (typeof url === "string" && url.includes("/sendMessage")) {
        sentMessages.push(JSON.parse(opts.body));
        return new Response(JSON.stringify({ ok: true, result: { message_id: 202 } }), { status: 200 });
      }
      return originalFetch(url, opts);
    };
    try {
      const req = new Request("https://gateway.internal/", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Telegram-Bot-Api-Secret-Token": env.TELEGRAM_WEBHOOK_SECRET },
        body: JSON.stringify({
          update_id: 7020,
          message: { from: { id: "pharma_health_user" }, chat: { id: "pharma_health_user", type: "private" }, text: "/health" },
        }),
      });
      await worker.fetch(req, env, executionCtx);
      assert.equal(sentMessages.length, 1);
      assert.match(sentMessages[0].text, /Pharma CDMO/i);
      assert.ok(!/Gobardhan/i.test(sentMessages[0].text));
      assert.ok(adminId); // keep lint clean
    } finally {
      globalThis.fetch = originalFetch;
    }
  });
});
