/**
 * Scheme-Intel Cloudflare Telegram Gateway.
 * Production-ready Serverless Gateway with Supabase Authorization,
 * Scheme Entitlements, Payment Webhooks, and Multi-Scheme Isolation.
 */

import { isPrivateBaselineOwner, parseBaselineRequest, readPrivateBaseline, renderPrivateBaseline } from "./private-baseline.js";
import { findResearchCompany, renderResearchCard, renderResearchWatchlist, renderResearchSection, renderCompanyNews, getStockResearchKeyboard } from "./research.js";
import { generateRequestId, safeLog } from "./utils.js";
import { validateWebhookSecret } from "./auth.js";
import { resolveIntent, resolveStock, ExecutionPath, IntentType } from "./resolver.js";
import {
  getSnapshot,
  SnapshotStatus,
  renderSchemesCard,
  renderStartMenu,
  renderHelpMenu,
  renderSchemesSelectMenu,
  getSchemesInlineKeyboard,
  renderSchemeHeaderMenu,
  getSchemeInlineKeyboard,
  getStartInlineKeyboard,
  getBackAndSwitchKeyboard,
  renderLockedStartMenu,
  getLockedStartKeyboard,
  renderSchemeLockedCard,
  getSchemeLockedKeyboard,
  renderStockRestrictedCard,
  getStockRestrictedKeyboard,
  renderAvailableSchemesMenu,
  getAvailableSchemesKeyboard,
  renderPurchaseMenu,
  getPurchaseKeyboard,
  renderOrderPaymentCard,
  getOrderPaymentKeyboard,
  renderAccessExpiredCard,
  getAccessExpiredKeyboard,
  renderActivationSuccessCard,
  getActivationSuccessKeyboard,
  renderMoatCard,
  renderTimelineCard,
  renderBlockersCard,
} from "./snapshot.js";
import { sendMessage, answerCallbackQuery, setMyCommands, getMyCommands, BOT_COMMANDS } from "./telegram.js";
import { dispatchWorkflow, getGithubToken } from "./github.js";
import {
  getTelegramAuth,
  checkSchemeAccess,
  getStockScheme,
  filterSnapshotForUser,
  selectCompanyScheme,
  scopeCompanyToScheme,
  isPlatformAdmin,
} from "./authorization.js";
import { setUserSelectedScheme, recordAuditEvent } from "./users.js";
import { activateAccessKey } from "./keys.js";
import { getSupabaseClient } from "./supabase.js";
import { getAllSchemes } from "./entitlements.js";
import { getProducts, getProductByCode, createPaymentOrder, findOrder } from "./orders.js";
import { handlePaymentWebhook } from "./payments/webhook.js";
import { handleAdminCommand } from "./admin.js";

const VERSION = "2.0.0";

// Short-lived session cache for quick lookup
const userSessionCache = new Map();

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    const method = request.method.toUpperCase();

    // 1. Payment Webhook Endpoints
    if (url.pathname === "/webhooks/razorpay" || url.pathname === "/payment/webhook") {
      return handlePaymentWebhook(request, env, ctx);
    }

    // 2. Health check endpoints
    if (url.pathname === "/health" && method === "GET") {
      const diagnosticsAllowed = validateWebhookSecret(request, env.TELEGRAM_WEBHOOK_SECRET);
      const resolvedGithubToken = diagnosticsAllowed ? getGithubToken(env) : "";
      const isGithubConfigured = resolvedGithubToken.length > 0;
      return new Response(
        JSON.stringify(
          {
            status: "ok",
            service: "scheme-intel-telegram-gateway",
            version: VERSION,
            timestamp: new Date().toISOString(),
            ...(diagnosticsAllowed ? { diagnostics: {
              github_token_configured: isGithubConfigured,
              telegram_bot_token_configured: Boolean(env?.TELEGRAM_BOT_TOKEN),
              telegram_webhook_secret_configured: Boolean(env?.TELEGRAM_WEBHOOK_SECRET),
              supabase_configured: Boolean(env?.SUPABASE_URL && (env?.SUPABASE_SERVICE_ROLE_KEY || env?.SUPABASE_KEY)),
              razorpay_configured: Boolean(env?.RAZORPAY_KEY_ID && env?.RAZORPAY_KEY_SECRET),
              razorpay_webhook_secret_configured: Boolean(env?.RAZORPAY_WEBHOOK_SECRET),
              admin_ids_configured: Boolean(env?.ADMIN_USER_IDS || env?.PLATFORM_ADMIN_IDS),
            } } : {}),
          },
          null,
          2
        ),
        {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }
      );
    }

    if (url.pathname === "/register-commands" || url.pathname === "/verify-commands") {
      if (!env.TELEGRAM_WEBHOOK_SECRET?.trim() || !validateWebhookSecret(request, env.TELEGRAM_WEBHOOK_SECRET)) {
        return new Response("Not found", { status: 404 });
      }
    }

    if (url.pathname === "/register-commands") {
      if (method !== "POST") return new Response("Method not allowed", { status: 405 });
      const botToken = env.TELEGRAM_BOT_TOKEN;
      if (!botToken) {
        return new Response(JSON.stringify({ error: "Missing TELEGRAM_BOT_TOKEN" }), {
          status: 500,
          headers: { "Content-Type": "application/json" },
        });
      }
      const setRes = await setMyCommands(botToken, BOT_COMMANDS);
      const getRes = await getMyCommands(botToken);
      return new Response(
        JSON.stringify(
          { result: setRes, verified_commands: getRes?.result || getRes, registered_commands: BOT_COMMANDS },
          null,
          2
        ),
        { status: 200, headers: { "Content-Type": "application/json" } }
      );
    }

    if (url.pathname === "/verify-commands") {
      const botToken = env.TELEGRAM_BOT_TOKEN;
      if (!botToken) {
        return new Response(JSON.stringify({ error: "Missing TELEGRAM_BOT_TOKEN" }), {
          status: 500,
          headers: { "Content-Type": "application/json" },
        });
      }
      const getRes = await getMyCommands(botToken);
      return new Response(JSON.stringify(getRes, null, 2), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }

    // Do not expose production database diagnostics on a public route.

    if (url.pathname === "/" && method === "GET") {
      return new Response(
        JSON.stringify(
          {
            service: "Scheme-Intel Telegram Conversational Gateway",
            status: "RUNNING",
            version: VERSION,
            runtime: "Cloudflare Workers",
          },
          null,
          2
        ),
        {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }
      );
    }

    // 3. Reject unsupported methods on webhook endpoint
    if (method !== "POST") {
      return new Response("Method Not Allowed", { status: 405 });
    }

    if (url.pathname !== "/" && url.pathname !== "/telegram") return new Response("Not found", { status: 404 });

    // 4. Validate Telegram Webhook Secret Token
    const expectedSecret = env.TELEGRAM_WEBHOOK_SECRET;
    if (!validateWebhookSecret(request, expectedSecret)) {
      safeLog("warn", "webhook_secret_mismatch", { ip: request.headers.get("CF-Connecting-IP") });
      return new Response("Unauthorized", { status: 401 });
    }

    // 5. Parse Telegram Update
    let update;
    try {
      update = await request.json();
    } catch (err) {
      safeLog("error", "invalid_json_body", { error: err.message });
      return new Response("Bad Request: Invalid JSON", { status: 400 });
    }

    if (!update || typeof update !== "object" || Array.isArray(update)) {
      return new Response("Bad Request: Invalid update", { status: 400 });
    }
    const botToken = env.TELEGRAM_BOT_TOKEN;
    // A Telegram group is a different audience from the user whose
    // entitlement was checked. Do not deliver paid or administrative output
    // there, and do not update a paid user's stored notification destination.
    const cb = update.callback_query;
    const message = cb ? cb.message : (update.message || update.edited_message);
    const actor = cb ? cb.from : message?.from;
    const raw = cb ? cb.data : message?.text;
    const chatId = message?.chat?.id == null ? null : String(message.chat.id);
    const userId = actor?.id == null ? null : String(actor.id);
    if (message?.chat?.type !== "private" || !chatId || chatId !== userId || typeof raw !== "string" || !raw.trim()) {
      return new Response("OK", { status: 200 });
    }

    const rawText = raw.trim();
    const username = actor.username || null;
    const firstName = actor.first_name || null;
    const messageId = message.message_id || null;
    if (cb?.id && botToken) {
      ctx.waitUntil(answerCallbackQuery(botToken, cb.id));
    }

    const requestId = generateRequestId();
    safeLog("info", "telegram_update_received", {
      requestId,
      updateId: update.update_id,
      chatId,
      userId,
      username,
    });

    try {
      // 6. Supabase Authorization & Entitlement Verification
    // Database entitlements are the authoritative source of truth
    let auth = null;
    try {
      auth = await getTelegramAuth(env, { userId, chatId, username, firstName });
    } catch (authErr) {
      safeLog("error", "auth_resolution_error", { error: authErr.message });
      // Fallback auth context in degraded DB state
      auth = {
        user: { id: "offline", telegram_user_id: userId, status: "LOCKED" },
        isAdmin: isPlatformAdmin(userId, chatId, env),
        isAuthorized: isPlatformAdmin(userId, chatId, env),
        isLocked: !isPlatformAdmin(userId, chatId, env),
        allowedSchemes: isPlatformAdmin(userId, chatId, env) ? ["gobardhan", "samudra_manthan", "pharma_cdmo"] : [],
        entitlements: [],
        activeScheme: "gobardhan",
      };
    }

    // Handle private document requests entirely inside the gateway. They must never
    // reach the public snapshot payload, workflow dispatch, model or request store.
    const baselineRequest = parseBaselineRequest(rawText);
    const usePrivateBaseline = isPrivateBaselineOwner(env, auth, userId, chatId) && message.chat.type === "private";
    if (baselineRequest && (!baselineRequest.ownerDefault || usePrivateBaseline)) {
      let replyText = "Private research memory is not available for this chat.";
      const requester = { auth, userId, chatId };
      if (usePrivateBaseline) {
        if (!baselineRequest.ticker) replyText = "Usage: /memory SYMBOL (for example, /memory DIVISLAB)";
        else {
          const row = await readPrivateBaseline(env, baselineRequest.ticker, requester);
          if (row) {
            let current = null, generatedAt = null;
            if (!row.profile.archive_only) {
              try {
                const cached = (await getSnapshot(env))?.snapshot;
                const company = findResearchCompany(cached?.research_companies, row.ticker);
                if (company?.schemes?.some(s => s.id === "pharma_cdmo")) {
                  current = scopeCompanyToScheme(company, "pharma_cdmo", cached);
                  generatedAt = cached.generated_at;
                }
              } catch { /* Baseline stays usable if the public snapshot cannot be read. */ }
            }
            replyText = renderPrivateBaseline(row, current, generatedAt);
          } else replyText = baselineRequest.ownerDefault ? "" : "No matching private baseline is available for that ticker.";
        }
      }
      if (replyText) {
        if (botToken) ctx.waitUntil(sendMessage(botToken, chatId, replyText, {
          requestId, parseMode: null, protectContent: true,
        }));
        return new Response("OK", { status: 200 });
      }
    }

    // Determine current active scheme
    const activeScheme = auth.activeScheme || "gobardhan";
    let resolved = resolveIntent(rawText, activeScheme);
    let stockSnapshot = null;
    // Newly registered tickers may not have a hard-coded alias.
    if (resolved.intentType === IntentType.COMPLEX_QUERY && !resolved.symbol && /^[A-Za-z][A-Za-z0-9&. -]{1,59}$/.test(rawText)) {
      stockSnapshot = await getSnapshot(env);
      if (findResearchCompany(stockSnapshot.snapshot?.research_companies, rawText)) {
        resolved = { ...resolved, intentType: IntentType.STOCK_LOOKUP, executionPath: ExecutionPath.FAST, symbol: rawText };
      }
    }

    safeLog("info", "intent_resolved", {
      requestId,
      userId,
      isAuthorized: auth.isAuthorized,
      allowedSchemes: auth.allowedSchemes,
      activeScheme,
      path: resolved.executionPath,
      intent: resolved.intentType,
      symbol: resolved.companyName ? resolved.symbol : undefined,
    });

    // =========================================================================
    // SECTION A: PUBLIC & NON-SENSITIVE COMMANDS (Always accessible)
    // =========================================================================

    // A1. /admin commands
    if (resolved.intentType === IntentType.ADMIN) {
      const adminRes = await handleAdminCommand(rawText, userId, chatId, env);
      if (botToken) {
        ctx.waitUntil(sendMessage(botToken, chatId, adminRes.replyText, { requestId, replyMarkup: adminRes.replyMarkup }));
      }
      return new Response("OK", { status: 200 });
    }

    // A2. /help command
    if (resolved.intentType === IntentType.HELP) {
      const replyText = renderHelpMenu(auth.isAdmin);
      const replyMarkup = auth.isLocked ? getLockedStartKeyboard() : getBackAndSwitchKeyboard(activeScheme, auth.isAdmin);
      if (botToken) {
        ctx.waitUntil(sendMessage(botToken, chatId, replyText, { requestId, replyMarkup }));
      }
      return new Response("OK", { status: 200 });
    }

    // A3. /schemes or Available Schemes Catalog
    if (resolved.intentType === IntentType.SCHEMES || resolved.intentType === IntentType.AVAILABLE_SCHEMES) {
      const allSchemes = await getAllSchemes(env);
      const allowed = auth.isAdmin ? allSchemes.filter((s) => s.status === "ACTIVE").map((s) => s.scheme_id) : auth.allowedSchemes;
      const replyText = renderAvailableSchemesMenu(allSchemes, allowed);
      const replyMarkup = getAvailableSchemesKeyboard(allSchemes, allowed, auth.isAdmin);
      if (botToken) {
        ctx.waitUntil(sendMessage(botToken, chatId, replyText, { requestId, replyMarkup }));
      }
      return new Response("OK", { status: 200 });
    }

    // A4. Enter Key Prompt
    if (resolved.intentType === IntentType.ENTER_KEY_PROMPT) {
      const replyText =
        `🔑 *ENTER AUTHORIZATION KEY*\n\n` +
        `Please reply with your access key:\n\n` +
        `\`/activate <YOUR-KEY>\`\n\n` +
        `Example:\n\`/activate GOB-82KD-19XP\``;
      const replyMarkup = {
        inline_keyboard: [
          [{ text: "🛒 Purchase Access", callback_data: "action:purchase_menu" }],
          [{ text: "← Back", callback_data: "/start" }],
        ],
      };
      if (botToken) {
        ctx.waitUntil(sendMessage(botToken, chatId, replyText, { requestId, replyMarkup }));
      }
      return new Response("OK", { status: 200 });
    }

    // A5. /activate <key>
    if (resolved.intentType === IntentType.ACTIVATE_KEY) {
      const rawKey = resolved.key || rawText.replace(/^\/activate\s*/i, "").trim();
      let actRes = null;
      try {
        actRes = await activateAccessKey(env, {
          telegramUserId: userId,
          rawKey,
          telegramChatId: chatId,
          username,
          firstName,
        });
      } catch (err) {
        safeLog("error", "activate_key_exception", { requestId });
        actRes = { success: false, message: "Activation is temporarily unavailable." };
      }

      let replyText = "";
      let replyMarkup = null;

      if (actRes && actRes.success) {
        replyText = renderActivationSuccessCard(actRes.grantedSchemes, actRes.expiresAt);
        replyMarkup = getActivationSuccessKeyboard(actRes.grantedSchemes);
      } else {
        replyText = `❌ *KEY ACTIVATION FAILED*\n\n${actRes?.message || "Invalid or unhandled key activation."}\n\nPlease check your key and try again.`;
        replyMarkup = {
          inline_keyboard: [
            [{ text: "🔑 Try Another Key", callback_data: "action:enter_key" }],
            [{ text: "🛒 Purchase Access", callback_data: "action:purchase_menu" }],
          ],
        };
      }

      if (botToken) {
        ctx.waitUntil(sendMessage(botToken, chatId, replyText, { requestId, replyMarkup }));
      }
      return new Response("OK", { status: 200 });
    }

    // A6. /purchase or Purchase Menu
    if (resolved.intentType === IntentType.PURCHASE_MENU) {
      const products = await getProducts(env);
      const replyText = renderPurchaseMenu(products);
      const replyMarkup = getPurchaseKeyboard(products);
      if (botToken) {
        ctx.waitUntil(sendMessage(botToken, chatId, replyText, { requestId, replyMarkup }));
      }
      return new Response("OK", { status: 200 });
    }

    // A7. Buy Product: Create Order & Payment Link
    if (resolved.intentType === IntentType.BUY_PRODUCT) {
      const productCode = resolved.productCode;
      try {
        const orderRes = await createPaymentOrder(env, {
          user: auth.user,
          productCode,
          providerName: "razorpay",
        });

        const replyText = renderOrderPaymentCard(orderRes.order, orderRes.product);
        const replyMarkup = getOrderPaymentKeyboard(orderRes.paymentUrl, orderRes.orderCode);

        if (botToken) {
          ctx.waitUntil(sendMessage(botToken, chatId, replyText, { requestId, replyMarkup }));
        }
      } catch (pErr) {
        const errReply = `⚠️ *Payment Error*\n\nUnable to generate payment link: ${pErr.message}`;
        if (botToken) {
          ctx.waitUntil(sendMessage(botToken, chatId, errReply, { requestId }));
        }
      }
      return new Response("OK", { status: 200 });
    }

    // A8. Buy Scheme: Find products for scheme
    if (resolved.intentType === IntentType.BUY_SCHEME) {
      const sid = (resolved.schemeId || activeScheme).toLowerCase();
      const allProducts = await getProducts(env);
      const matchingProducts = allProducts.filter((p) => (p.schemes || []).includes(sid) || p.product_code.includes("ALL"));
      const replyText = renderPurchaseMenu(matchingProducts.length > 0 ? matchingProducts : allProducts);
      const replyMarkup = getPurchaseKeyboard(matchingProducts.length > 0 ? matchingProducts : allProducts);
      if (botToken) {
        ctx.waitUntil(sendMessage(botToken, chatId, replyText, { requestId, replyMarkup }));
      }
      return new Response("OK", { status: 200 });
    }

    // A9. Check Order Status
    if (resolved.intentType === IntentType.CHECK_ORDER) {
      const orderCode = resolved.orderCode;
      const order = await findOrder(env, { orderCode });
      let replyText = "";
      let replyMarkup = null;

      if (!order) {
        replyText = `⚠️ *Order Not Found*\n\nNo order record found for \`${orderCode}\`.`;
      } else if (order.status === "PAID") {
        replyText = `✅ *ORDER PAID*\n\nOrder \`${orderCode}\` has been confirmed and your scheme access is active!`;
        replyMarkup = { inline_keyboard: [[{ text: "🌱 Open Terminal", callback_data: "/start" }]] };
      } else {
        replyText =
          `⏳ *ORDER PENDING*\n\n` +
          `Order: \`${orderCode}\`\n` +
          `Status: *${order.status}*\n` +
          `Amount: ₹${order.amount}\n\n` +
          `If you have completed payment, please wait a few seconds and tap Check Status again.`;
        replyMarkup = getOrderPaymentKeyboard(order.metadata?.payment_url, orderCode);
      }

      if (botToken) {
        ctx.waitUntil(sendMessage(botToken, chatId, replyText, { requestId, replyMarkup }));
      }
      return new Response("OK", { status: 200 });
    }

    // A10. /status or My Access
    if (resolved.intentType === IntentType.MY_ACCESS) {
      let entLines = "";
      if (auth.isAdmin) {
        entLines = "👑 *Administrator (Universal Access)*";
      } else if (auth.entitlements.length === 0) {
        entLines = "🔒 *No active subscriptions.* Account is locked.";
      } else {
        entLines = auth.entitlements
          .map((e) => {
            const exp = e.expires_at ? new Date(e.expires_at).toLocaleDateString("en-GB") : "Ongoing";
            return `• *${e.scheme_id.toUpperCase()}*: Active until ${exp} (Source: ${e.source})`;
          })
          .join("\n");
      }

      const replyText =
        `📋 *MY ACCOUNT & ACCESS*\n\n` +
        `• *Telegram ID:* \`${userId}\`\n` +
        `• *Status:* ${auth.isLocked ? "🔒 LOCKED" : "🟢 ACTIVE"}\n` +
        `• *Active Scheme:* ${activeScheme}\n\n` +
        `*Entitlements:*\n${entLines}`;

      const replyMarkup = auth.isLocked ? getLockedStartKeyboard() : getBackAndSwitchKeyboard(activeScheme, auth.isAdmin);
      if (botToken) {
        ctx.waitUntil(sendMessage(botToken, chatId, replyText, { requestId, replyMarkup }));
      }
      return new Response("OK", { status: 200 });
    }

    // =========================================================================
    // SECTION B: LOCKED USER GATE
    // =========================================================================
    if (auth.isLocked) {
      safeLog("warn", "locked_user_access_blocked", { userId, chatId, intent: resolved.intentType });
      await recordAuditEvent(env, {
        userId: auth.user?.id,
        telegramUserId: String(userId),
        eventType: "SCHEME_ACCESS_DENIED",
        metadata: { intent: resolved.intentType, reason: "ACCOUNT_LOCKED" },
      });

      // Show locked card
      const replyText = renderLockedStartMenu();
      const replyMarkup = getLockedStartKeyboard();
      if (botToken) {
        ctx.waitUntil(sendMessage(botToken, chatId, replyText, { requestId, replyMarkup }));
      }
      return new Response("OK", { status: 200 });
    }

    // =========================================================================
    // SECTION C: SCHEME-LEVEL AUTHORIZATION & ISOLATION GATES
    // =========================================================================

    // C1. Start Menu for Authorized Users
    if (resolved.intentType === IntentType.START) {
      const replyText = renderStartMenu(auth.isAdmin);
      const replyMarkup = getStartInlineKeyboard(activeScheme, auth.isAdmin);
      if (botToken) {
        ctx.waitUntil(sendMessage(botToken, chatId, replyText, { requestId, replyMarkup }));
      }
      return new Response("OK", { status: 200 });
    }

    // C2. Scheme Switching (e.g. scheme_select:samudra_manthan)
    if (resolved.intentType === IntentType.SWITCH_SCHEME) {
      const targetScheme = (resolved.targetScheme || resolved.schemeId || "gobardhan").toLowerCase();
      const builtIns = ["gobardhan", "samudra_manthan", "pharma_cdmo"];
      const registered = builtIns.includes(targetScheme) || (await getAllSchemes(env))
        .some((s) => s.scheme_id === targetScheme && s.status === "ACTIVE");
      const isAllowed = registered && checkSchemeAccess(auth, targetScheme);

      if (!isAllowed) {
        safeLog("warn", "scheme_switch_unauthorized", { userId, targetScheme });
        await recordAuditEvent(env, {
          userId: auth.user.id,
          telegramUserId: String(userId),
          eventType: "SCHEME_ACCESS_DENIED",
          schemeId: targetScheme,
          metadata: { action: "SWITCH_SCHEME" },
        });

        const replyText = renderSchemeLockedCard(targetScheme);
        const replyMarkup = getSchemeLockedKeyboard(targetScheme);
        if (botToken) {
          ctx.waitUntil(sendMessage(botToken, chatId, replyText, { requestId, replyMarkup }));
        }
        return new Response("OK", { status: 200 });
      }

      // Persist user selected active scheme in database
      await setUserSelectedScheme(env, auth.user.id, targetScheme);
      const replyText = renderSchemeHeaderMenu(targetScheme, true);
      const replyMarkup = getSchemeInlineKeyboard(targetScheme, auth.isAdmin);
      if (botToken) {
        ctx.waitUntil(sendMessage(botToken, chatId, replyText, { requestId, replyMarkup }));
      }
      return new Response("OK", { status: 200 });
    }

    // Resolve /news arguments as authorized scheme selectors or company
    // lookups without breaking the existing /news <scheme_id> syntax.
    if (resolved.intentType === IntentType.NEWS_LOOKUP && resolved.newsTarget) {
      const target = resolved.newsTarget.toLowerCase();
      stockSnapshot ||= await getSnapshot(env);
      const legacyThemes = ["gobardhan", "samudra_manthan", "pharma_cdmo"];
      const themes = stockSnapshot.snapshot?.schemes || {};
      if (Object.hasOwn(themes, target) || legacyThemes.includes(target) || auth.allowedSchemes.includes(target)) {
        resolved = { ...resolved, schemeId: target };
      } else {
        const stock = resolveStock(resolved.newsTarget);
        resolved = { ...resolved, intentType: IntentType.STOCK_NEWS,
          symbol: stock?.symbol || resolved.newsTarget.toUpperCase(), shortSymbol: stock?.short };
      }
    }

    // Resolve a leading ticker in explicit /research TICKER ... against the
    // same affiliation gate as a stock card, independently of the active theme.
    if (resolved.intentType === IntentType.RESEARCH_REQUEST) {
      const first = resolved.question?.trim().split(/\s+/)[0] || "";
      const known = resolveStock(first);
      if (known || /^[A-Z][A-Z0-9&.-]{1,22}$/.test(first)) {
        stockSnapshot ||= await getSnapshot(env);
        const company = findResearchCompany(stockSnapshot.snapshot?.research_companies, known?.symbol, known?.short, first);
        if (company || known) {
          resolved = { ...resolved, intentType: IntentType.STOCK_RESEARCH, executionPath: ExecutionPath.FAST,
            symbol: company?.symbol || known.symbol, shortSymbol: known?.short };
        }
      }
    }

    // C3. Stock Isolation: Verify stock belongs to user's authorized scheme(s)
    const stockQueryIntents = [
      IntentType.STOCK_LOOKUP,
      IntentType.VALUATION_LOOKUP,
      IntentType.STOCK_NEWS,
      IntentType.STOCK_RESEARCH,
      IntentType.STOCK_WHY,
      IntentType.STOCK_WHAT,
      IntentType.STOCK_WHEN,
    ];

    if (stockQueryIntents.includes(resolved.intentType)) {
      const sym = (resolved.symbol || resolved.shortSymbol || rawText.replace(/^\/stock\s*/i, "")).trim().toUpperCase();
      stockSnapshot ||= await getSnapshot(env);
      const research = findResearchCompany(stockSnapshot.snapshot?.research_companies, resolved.symbol, resolved.shortSymbol);
      const firstAffiliation = Array.isArray(research?.schemes) ? research.schemes.find((scheme) => typeof scheme?.id === "string") : null;
      const stockScheme = firstAffiliation?.id || getStockScheme(sym);
      const selected = selectCompanyScheme(research, auth, activeScheme);
      // Legacy aliases know only one scheme; choose an authorized research
      // affiliation, preferring the active theme only when it is eligible.
      const denied = research ? !selected : (stockScheme && !checkSchemeAccess(auth, stockScheme));
      if (research && selected) {
        resolved = { ...resolved, schemeId: selected.id, symbol: research.symbol };
        if ([IntentType.STOCK_WHY, IntentType.STOCK_RESEARCH].includes(resolved.intentType)) {
          const explicitResearch = resolved.intentType === IntentType.STOCK_RESEARCH;
          resolved = { ...resolved, executionPath: explicitResearch ? ExecutionPath.RESEARCH : ExecutionPath.WORKFLOW,
            question: resolved.question || (explicitResearch
              ? `${research.symbol}: summarize sourced company facts, current filings and important updates from the preceding seven days, historical financial and ownership changes. Distinguish verified facts from missing evidence.` : null),
          };
        }
      }
      if (denied) {
        safeLog("warn", "stock_scheme_access_restricted", { userId, sym, stockScheme });
        await recordAuditEvent(env, {
          userId: auth.user.id,
          telegramUserId: String(userId),
          eventType: "SCHEME_ACCESS_DENIED",
          schemeId: stockScheme || null,
          metadata: { symbol: sym },
        });

        const replyText = renderStockRestrictedCard(resolved.shortSymbol || resolved.symbol || sym, auth.allowedSchemes);
        const replyMarkup = getStockRestrictedKeyboard();
        if (botToken) {
          ctx.waitUntil(sendMessage(botToken, chatId, replyText, { requestId, replyMarkup }));
        }
        return new Response("OK", { status: 200 });
      }
    }

    // C4. Target Scheme Access Check for Scheme-Specific Actions (menus, watchlists, setups)
    const currentScheme = (resolved.schemeId || activeScheme || "gobardhan").toLowerCase();
    if (!stockQueryIntents.includes(resolved.intentType) && !checkSchemeAccess(auth, currentScheme)) {
      safeLog("warn", "scheme_action_denied", { userId, currentScheme });
      await recordAuditEvent(env, {
        userId: auth.user.id,
        telegramUserId: String(userId),
        eventType: "SCHEME_ACCESS_DENIED",
        schemeId: currentScheme,
        metadata: { intent: resolved.intentType },
      });

      const replyText = renderSchemeLockedCard(currentScheme);
      const replyMarkup = getSchemeLockedKeyboard(currentScheme);
      if (botToken) {
        ctx.waitUntil(sendMessage(botToken, chatId, replyText, { requestId, replyMarkup }));
      }
      return new Response("OK", { status: 200 });
    }

    // =========================================================================
    // SECTION D: EXECUTION PATHS (With Server-Side Snapshot Filtering)
    // =========================================================================

    // D1. FAST PATH (<100ms from Precomputed Intelligence Snapshot)
    if (resolved.executionPath === ExecutionPath.FAST) {
      const snapResult = stockSnapshot || await getSnapshot(env);

      let replyText = "";
      let replyMarkup = null;
      const isStale = snapResult.isStale;
      const rawSnapshot = snapResult.snapshot;

      if (snapResult.status === SnapshotStatus.MISSING || !rawSnapshot) {
        replyText =
          `⚠️ *Scheme-Intel Snapshot Unavailable*\n\n` +
          `The intelligence snapshot is temporarily unavailable.\n` +
          `Please try again shortly after the next scheduled scan.\n\n` +
          `_Request ID:_ \`${requestId}\``;
      } else {
        // MANDATORY SERVER-SIDE SNAPSHOT FILTERING
        const snapshot = filterSnapshotForUser(rawSnapshot, auth.allowedSchemes, auth.isAdmin);

        switch (resolved.intentType) {
          case IntentType.SCHEME_MENU:
            replyText = renderSchemeHeaderMenu(currentScheme, false);
            replyMarkup = getSchemeInlineKeyboard(currentScheme);
            break;
          case IntentType.WATCHLIST:
            replyText = renderResearchWatchlist(snapshot, currentScheme, isStale);
            replyMarkup = getBackAndSwitchKeyboard(currentScheme, auth.isAdmin);
            break;
          // Preserve old commands without reviving trade-setup cards.
          case IntentType.SETUPS_LOOKUP:
          case IntentType.WAITING_LOOKUP:
          case IntentType.PERFORMANCE_LOOKUP:
          case IntentType.BENCHMARK_LOOKUP:
            replyText = "Company research has replaced trade setups. Use /watchlist to discover companies, /stock SYMBOL for research, or /val SYMBOL for valuation.";
            replyMarkup = getBackAndSwitchKeyboard(currentScheme, auth.isAdmin);
            break;
          case IntentType.RESEARCH_PROMPT: {
            const schemeName =
              currentScheme === "pharma_cdmo"
                ? "Pharma CDMO"
                : (currentScheme === "samudra_manthan" ? "Samudra Manthan" : "Gobardhan");
            const exampleQuery =
              currentScheme === "pharma_cdmo"
                ? `\`/research Analyze BIOSECURE Act impact on Divi's Laboratories and Sai Life\``
                : (currentScheme === "samudra_manthan"
                  ? `\`/research Analyze ONGC deepwater block allocations in KG basin\``
                  : `\`/research Analyze CBG blending mandate impact on Praj\``);
            replyText =
              `🔬 *${schemeName.toUpperCase()} RESEARCH*\n\n` +
              `To submit a deep policy or company investigation, use:\n` +
              `\`/research <your question>\`\n\n` +
              `Example:\n` +
              exampleQuery;
            replyMarkup = getBackAndSwitchKeyboard(currentScheme);
            break;
          }
          case IntentType.INTELLIGENCE_LOOKUP: {
            if (currentScheme === "pharma_cdmo") {
              replyText =
                `📰 *PHARMA CDMO INTELLIGENCE*\n\n` +
                `• *Modalities Focus:* Peptides, ADCs, Oligonucleotides, GLP-1, Biologics\n` +
                `• *Regulatory Tracking:* USFDA Warning Letters, Form 483, EIR & Federal Register BIOSECURE\n` +
                `• *Trade & KSM:* India-US Interim Pact, UK CETA, Canada CEPA, EU FTA & Bulk Drug PLI\n` +
                `• *Fast Commands:* \`/moat SYMBOL\` | \`/timeline\` | \`/blockers\`\n\n` +
                `_Source redundancy enabled via USFDA, Federal Register, DoP/DGTR, and NSE/BSE filings._`;
            } else if (currentScheme === "samudra_manthan") {
              replyText =
                `📰 *SAMUDRA MANTHAN INTELLIGENCE*\n\n` +
                `• *OALP Round IX:* Deepwater block bids evaluating offshore commitments\n` +
                `• *Crude & Gas Economics:* Offshore breakeven ranges $42-$55/bbl\n` +
                `• *Offshore Rig Activity:* ONGC chartering 3 ultra-deepwater drillships\n` +
                `• *Key Beneficiaries:* ONGC, OIL, Reliance, Deep Industries\n\n` +
                `_Source redundancy enabled via MoPNG, DGH, and exchange disclosures._`;
            } else {
              replyText =
                `📰 *GOBARDHAN INTELLIGENCE*\n\n` +
                `• *SATAT CBG Mandate:* 5,000 CBG plants target under national bio-energy scheme\n` +
                `• *Feedstock Sourcing:* Agricultural crop residue & press-mud linkages active\n` +
                `• *EPC & Technology:* Praj, TruAlt, and Wabag executing regional clusters\n` +
                `• *Offtake Integration:* GAIL & OMCs contracted for priority CBG grid injection\n\n` +
                `_Source redundancy enabled via DDWS Gobardhan Portal and MoPNG._`;
            }
            replyMarkup = getBackAndSwitchKeyboard(currentScheme);
            break;
          }
          case IntentType.HEALTH_CHECK:
            replyText =
              `💚 *System Health: READY*\n\n` +
              `• Gateway: Cloudflare Worker\n` +
              `• Scheme: ${currentScheme === "pharma_cdmo" ? "💊 Pharma CDMO" : (currentScheme === "samudra_manthan" ? "🌊 Samudra Manthan" : "🌱 Gobardhan")}\n` +
              `• Snapshot ID: \`${snapshot.snapshot_id}\`\n` +
              `• Status: ${isStale ? "⚠️ STALE (>26h)" : "🟢 FRESH"}\n` +
              `• Authorized Companies: ${Object.keys(snapshot.research_companies || {}).length}`;
            replyMarkup = getBackAndSwitchKeyboard(currentScheme, auth.isAdmin);
            break;
          case IntentType.STOCK_PROMPT:
            replyText = resolved.valuation
              ? "Usage: /val SYMBOL (for example, /val GAIL)"
              : "Usage: /stock SYMBOL (for example, /stock GAIL)";
            replyMarkup = getBackAndSwitchKeyboard(currentScheme, auth.isAdmin);
            break;
          case IntentType.STOCK_RESEARCH:
            replyText = "Company research is not available in your authorized watchlist. Use /watchlist to see monitored companies.";
            replyMarkup = getBackAndSwitchKeyboard(currentScheme, auth.isAdmin);
            break;
          case IntentType.STOCK_NEWS: {
            const comp = scopeCompanyToScheme(findResearchCompany(snapshot.research_companies, resolved.symbol, resolved.shortSymbol), currentScheme, snapshot);
            const news = comp ? renderCompanyNews(comp, resolved.newsPage, new Date(), {
              intake: snapshot.intake, stale: isStale,
              theme: comp.schemes[0]?.name || currentScheme,
            }) : null;
            replyText = news ? news.text : "Company news is not available in your authorized watchlist.";
            const back = getBackAndSwitchKeyboard(activeScheme, auth.isAdmin);
            replyMarkup = comp ? getStockResearchKeyboard(comp.symbol, back, news) : back;
            break;
          }
          case IntentType.STOCK_LOOKUP:
          case IntentType.VALUATION_LOOKUP:
          case IntentType.STOCK_WHY:
          case IntentType.STOCK_WHAT:
          case IntentType.STOCK_WHEN: {
            const comp = scopeCompanyToScheme(findResearchCompany(snapshot.research_companies, resolved.symbol, resolved.shortSymbol), currentScheme, snapshot);
            replyText = comp ? renderResearchCard(comp, {
              valuationOnly: resolved.intentType === IntentType.VALUATION_LOOKUP,
              stale: isStale,
              newsSnapshotAt: comp.news_snapshot_at || snapshot.news_snapshot_at,
              intake: snapshot.intake,
              theme: comp.schemes[0]?.name || currentScheme,
            }) : "Company research is not available in your authorized watchlist. Use /watchlist to see monitored companies.";
            const back = getBackAndSwitchKeyboard(activeScheme, auth.isAdmin);
            replyMarkup = comp ? getStockResearchKeyboard(comp.symbol, back) : back;
            if (comp && currentScheme === "pharma_cdmo" && isPrivateBaselineOwner(env, auth, userId, chatId)) {
              replyText += "\n\nYour private PDF baseline: /memory " + comp.symbol.split(".")[0];
            }
            break;
          }
          case IntentType.STOCK_WHY_PROMPT:
            replyText = "❓ *Query Help: /why*\n\nPlease specify a stock symbol: e.g. `/why trualt` or `/why ongc`";
            replyMarkup = getBackAndSwitchKeyboard(currentScheme, auth.isAdmin);
            break;
          case IntentType.STOCK_WHAT_PROMPT:
            replyText = "⚡ *Query Help: /what*\n\nPlease specify a stock symbol: e.g. `/what praj` or `/what ongc`";
            replyMarkup = getBackAndSwitchKeyboard(currentScheme, auth.isAdmin);
            break;
          case IntentType.STOCK_WHEN_PROMPT:
            replyText = "⏱️ *Query Help: /when*\n\nPlease specify a stock symbol: e.g. `/when wabag` or `/when ongc`";
            replyMarkup = getBackAndSwitchKeyboard(currentScheme, auth.isAdmin);
            break;
          case IntentType.MOAT_LOOKUP: {
            if (!checkSchemeAccess(auth, "pharma_cdmo")) {
              replyText = renderSchemeLockedCard("pharma_cdmo");
              replyMarkup = getSchemeLockedKeyboard("pharma_cdmo");
            } else {
              replyText = renderMoatCard(snapshot, resolved.shortSymbol || resolved.symbol || "");
              replyMarkup = getBackAndSwitchKeyboard("pharma_cdmo", auth.isAdmin);
            }
            break;
          }
          case IntentType.RANK_LOOKUP:
          case IntentType.NEWS_LOOKUP:
          case IntentType.TIMELINE_LOOKUP: {
            const section = resolved.intentType === IntentType.RANK_LOOKUP ? "rank" :
              resolved.intentType === IntentType.NEWS_LOOKUP ? "news" : "timeline";
            replyText = section === "timeline" && currentScheme === "pharma_cdmo" && !snapshot.research_companies
              ? renderTimelineCard(snapshot)
              : renderResearchSection(snapshot, currentScheme, section, isStale);
            replyMarkup = getBackAndSwitchKeyboard(currentScheme, auth.isAdmin);
            break;
          }
          case IntentType.BLOCKERS_LOOKUP: {
            if (!checkSchemeAccess(auth, "pharma_cdmo")) {
              replyText = renderSchemeLockedCard("pharma_cdmo");
              replyMarkup = getSchemeLockedKeyboard("pharma_cdmo");
            } else {
              replyText = renderBlockersCard(snapshot);
              replyMarkup = getBackAndSwitchKeyboard("pharma_cdmo", auth.isAdmin);
            }
            break;
          }
          case IntentType.SCHEME_LOOKUP:
            replyText = renderSchemesCard(snapshot, isStale, currentScheme);
            replyMarkup = getBackAndSwitchKeyboard(currentScheme, auth.isAdmin);
            break;
          default:
            replyText = renderStartMenu(auth.isAdmin);
            replyMarkup = getStartInlineKeyboard(currentScheme, auth.isAdmin);
            break;
        }
      }

      if (botToken) {
        ctx.waitUntil(sendMessage(botToken, chatId, replyText, { requestId, replyMarkup }));
      }
      return new Response("OK", { status: 200 });
    }

    // D2. WORKFLOW PATH (Event-driven repository_dispatch → 04-telegram-query.yml)
    if (resolved.executionPath === ExecutionPath.WORKFLOW) {
      const owner = env.GITHUB_OWNER || "botv99";
      const repo = env.GITHUB_REPO || "scheme-intel";
      const clientPayload = {
        request_id: requestId,
        research_engine: "mega_trend",
        user_id: userId,
        chat_id: chatId,
        query: rawText,
        intent: resolved.intentType,
        scheme_id: currentScheme,
        authorized_schemes: stockQueryIntents.includes(resolved.intentType) ? [currentScheme] : auth.allowedSchemes,
        symbol: resolved.symbol || null,
      };

      ctx.waitUntil(
        (async () => {
          const githubToken = getGithubToken(env);
          const dispatchRes = await dispatchWorkflow(
            githubToken,
            owner,
            repo,
            "telegram_query",
            clientPayload
          );

          if (!dispatchRes.success && botToken) {
            const errReply =
              `⚠️ *Could Not Start Analysis*\n\n` +
              `*Request ID:* \`${requestId}\`\n\n` +
              `I encountered an issue triggering the analysis workflow.\n` +
              `_Reason:_ ${dispatchRes.error}`;
            await sendMessage(botToken, chatId, errReply, { requestId });
          }
        })()
      );

      return new Response("OK", { status: 200 });
    }

    // D3. RESEARCH PATH (/research <question>)
    if (resolved.executionPath === ExecutionPath.RESEARCH) {
      const question = resolved.question || rawText.replace(/^\/research\s*/i, "").trim();

      const owner = env.GITHUB_OWNER || "botv99";
      const repo = env.GITHUB_REPO || "scheme-intel";
      const clientPayload = {
        request_id: requestId,
        research_engine: "mega_trend",
        user_id: userId,
        chat_id: chatId,
        query: question || rawText,
        intent: "RESEARCH_REQUEST",
        scheme_id: currentScheme,
        authorized_schemes: stockQueryIntents.includes(resolved.intentType) ? [currentScheme] : auth.allowedSchemes,
        symbol: resolved.symbol || null,
      };

      ctx.waitUntil(
        (async () => {
          const githubToken = getGithubToken(env);
          const dispatchRes = await dispatchWorkflow(
            githubToken,
            owner,
            repo,
            "telegram_query",
            clientPayload
          );

          if (!dispatchRes.success && botToken) {
            const errReply =
              `⚠️ *Could Not Queue Research*\n\n` +
              `*Request ID:* \`${requestId}\`\n\n` +
              `_Reason:_ ${dispatchRes.error}`;
            await sendMessage(botToken, chatId, errReply, { requestId });
          }
        })()
      );

      return new Response("OK", { status: 200 });
    }

    return new Response("OK", { status: 200 });
  } catch (unhandledErr) {
      safeLog("error", "worker_unhandled_exception", {
        error: unhandledErr.message,
        stack: unhandledErr.stack,
        chatId,
        userId,
        requestId,
      });

      if (botToken && chatId) {
        ctx.waitUntil(
          sendMessage(
            botToken,
            chatId,
            `⚠️ *Temporary Processing Error*\n\n` +
            `We encountered an issue processing your request. Please try again in a moment.\n\n` +
            `_Request ID:_ \`${requestId}\``,
            { requestId }
          )
        );
      }

      return new Response("OK", { status: 200 });
    }
  },
};
