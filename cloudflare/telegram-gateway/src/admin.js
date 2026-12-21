/**
 * Administrator Management Interface for Scheme Intel.
 * Provides privileged interactive console:
 * - Real-time Telegram user tracking (who is using the bot)
 * - Subscription plan and scheme breakdown per user
 * - Scheme subscriber aggregation
 * - Instant authorization key generation and revocation
 * - Manual entitlement grants/revocations
 */

import { getSupabaseClient } from "./supabase.js";
import { generateAccessKey, revokeAccessKey } from "./keys.js";
import { grantEntitlement, revokeEntitlement, getAllSchemes } from "./entitlements.js";
import { getUserByTelegramId, recordAuditEvent } from "./users.js";
import { isPlatformAdmin } from "./authorization.js";
import { safeLog } from "./utils.js";

/**
 * Fetch users, active scheme entitlements, and payment orders.
 */
async function getFullUsersAndSubscriptions(env, filter = "all") {
  const client = getSupabaseClient(env);
  const now = new Date();

  // Fetch users, entitlements, and orders concurrently
  const [usersRes, entsRes, ordersRes] = await Promise.all([
    client.from("users").select("*").order("created_at", { ascending: false }).limit(50),
    client.from("user_scheme_entitlements").select("*"),
    client.from("orders").select("*").eq("status", "PAID"),
  ]);

  const users = usersRes.data || [];
  const entitlements = entsRes.data || [];
  const orders = ordersRes.data || [];

  const profiles = users.map((u) => {
    const userEnts = entitlements.filter((e) => e.user_id === u.id);
    const userOrders = orders.filter((o) => o.user_id === u.id);

    const activeEnts = userEnts.filter((e) => {
      if (e.status !== "ACTIVE") return false;
      if (e.expires_at && new Date(e.expires_at) < now) return false;
      return true;
    });

    const isUserAdmin = isPlatformAdmin(u.telegram_user_id, u.telegram_chat_id, env);
    const hasActive = isUserAdmin || u.status === "ACTIVE" || activeEnts.length > 0;

    return {
      user: u,
      isAdmin: isUserAdmin,
      entitlements: userEnts,
      activeEntitlements: activeEnts,
      orders: userOrders,
      isActive: hasActive,
    };
  });

  if (filter === "active") return profiles.filter((p) => p.isActive);
  if (filter === "locked") return profiles.filter((p) => !p.isActive);
  return profiles;
}

/**
 * Render detailed Telegram Users and Subscriptions card.
 */
function renderAdminUsersCard(profiles, filter = "all") {
  const title =
    filter === "active"
      ? "ACTIVE SUBSCRIBERS"
      : filter === "locked"
      ? "LOCKED USERS"
      : "ALL TELEGRAM USERS";

  const lines = [
    `👥 *ADMIN: ${title} (${profiles.length})*`,
    `_Live overview of Telegram users, active schemes, and subscription plans:_`,
    "",
  ];

  if (profiles.length === 0) {
    lines.push(`No ${filter === "all" ? "" : filter + " "}users found in database.`);
  } else {
    for (const p of profiles) {
      const u = p.user;
      const tgId = u.telegram_user_id;
      const name = u.username ? `@${u.username.replace(/_/g, "\\_")}` : (u.first_name ? u.first_name.replace(/_/g, "\\_") : "User");
      const statusIcon = p.isActive ? "🟢" : "🔒";
      const statusText = p.isAdmin ? "👑 ADMIN" : (p.isActive ? "ACTIVE" : (u.status || "LOCKED"));

      lines.push(`${statusIcon} *${name}* (\`${tgId}\`) — *${statusText}*`);
      lines.push(`• Active Scheme: \`${u.last_selected_scheme || "gobardhan"}\``);

      if (p.isAdmin) {
        lines.push(`• *Subscriptions:* Universal Administrator Access (All Schemes)`);
      } else if (p.activeEntitlements.length > 0) {
        lines.push(`• *Subscriptions (${p.activeEntitlements.length}):*`);
        for (const e of p.activeEntitlements) {
          const schemeIcon = e.scheme_id === "samudra_manthan" ? "🌊" : (e.scheme_id === "gobardhan" ? "🌱" : (e.scheme_id === "pharma_cdmo" ? "💊" : "⚡"));
          const schemeName = e.scheme_id.replace(/_/g, " ").toUpperCase();
          const exp = e.expires_at ? new Date(e.expires_at).toLocaleDateString("en-GB") : "Ongoing";

          let planLabel = "🔑 Key";
          if (e.source === "PAYMENT") {
            const matchOrder = p.orders.find((o) => o.product_code?.toLowerCase().includes(e.scheme_id));
            const planProductCode = (matchOrder?.product_code || "Subscription").replace(/_/g, " ");
            planLabel = `💳 Paid (${planProductCode})`;
          } else if (e.source === "ADMIN") {
            planLabel = "👑 Admin Grant";
          }

          lines.push(`  ${schemeIcon} *${schemeName}*: ${planLabel} | Exp: \`${exp}\``);
        }
      } else {
        lines.push(`• _No active scheme subscriptions_`);
      }
      lines.push("");
    }
  }

  return lines.join("\n");
}

/**
 * Keyboard keys for user list view.
 */
function getAdminUsersKeyboard(filter = "all") {
  return {
    inline_keyboard: [
      [
        { text: filter === "active" ? "• 🟢 Active •" : "🟢 Active", callback_data: "admin:users:active" },
        { text: filter === "locked" ? "• 🔒 Locked •" : "🔒 Locked", callback_data: "admin:users:locked" },
        { text: filter === "all" ? "• 👥 All •" : "👥 All", callback_data: "admin:users:all" },
      ],
      [
        { text: "📊 Schemes Breakdown", callback_data: "admin:subs" },
        { text: "🔑 Access Keys", callback_data: "admin:keys" },
      ],
      [
        { text: "➕ Quick Gen Key", callback_data: "admin:genkey_menu" },
        { text: "← Admin Console", callback_data: "admin:menu" },
      ],
    ],
  };
}

/**
 * Render Scheme Subscriptions Breakdown card.
 */
async function renderAdminSubsCard(env) {
  const profiles = await getFullUsersAndSubscriptions(env, "all");
  const allSchemes = await getAllSchemes(env);

  const schemeStats = {};
  for (const s of allSchemes || []) {
    schemeStats[s.scheme_id] = {
      name: s.name,
      icon: s.scheme_id === "samudra_manthan" ? "🌊" : (s.scheme_id === "gobardhan" ? "🌱" : (s.scheme_id === "pharma_cdmo" ? "💊" : "⚡")),
      totalSubscribers: 0,
      keySubscribers: 0,
      paidSubscribers: 0,
      adminSubscribers: 0,
      users: [],
    };
  }

  // Ensure default schemes are tracked
  for (const sid of ["gobardhan", "samudra_manthan", "pharma_cdmo", "green_hydrogen", "solar_mission"]) {
    if (!schemeStats[sid]) {
      schemeStats[sid] = {
        name: sid.replace(/_/g, " ").toUpperCase(),
        icon: sid === "samudra_manthan" ? "🌊" : (sid === "gobardhan" ? "🌱" : (sid === "pharma_cdmo" ? "💊" : "⚡")),
        totalSubscribers: 0,
        keySubscribers: 0,
        paidSubscribers: 0,
        adminSubscribers: 0,
        users: [],
      };
    }
  }

  for (const p of profiles) {
    if (p.isAdmin) {
      for (const sid of Object.keys(schemeStats)) {
        schemeStats[sid].totalSubscribers++;
        schemeStats[sid].adminSubscribers++;
        const uName = p.user.username ? `@${p.user.username.replace(/_/g, "\\_")}` : (p.user.first_name ? p.user.first_name.replace(/_/g, "\\_") : p.user.telegram_user_id);
        schemeStats[sid].users.push(`${uName} (Admin)`);
      }
      continue;
    }

    for (const e of p.activeEntitlements) {
      const sid = e.scheme_id.toLowerCase();
      if (schemeStats[sid]) {
        schemeStats[sid].totalSubscribers++;
        if (e.source === "KEY") schemeStats[sid].keySubscribers++;
        else if (e.source === "PAYMENT") schemeStats[sid].paidSubscribers++;
        else if (e.source === "ADMIN") schemeStats[sid].adminSubscribers++;

        const uName = p.user.username ? `@${p.user.username.replace(/_/g, "\\_")}` : (p.user.first_name ? p.user.first_name.replace(/_/g, "\\_") : p.user.telegram_user_id);
        schemeStats[sid].users.push(uName);
      }
    }
  }

  const lines = [
    `📊 *SCHEME SUBSCRIPTION BREAKDOWN*`,
    `_Aggregated subscriber count by scheme & plan source:_`,
    "",
  ];

  for (const [sid, st] of Object.entries(schemeStats)) {
    lines.push(
      `${st.icon} *${st.name}* (\`${sid}\`)`,
      `• *Total Subscribers:* ${st.totalSubscribers}`,
      `• *Plans:* 🔑 Keys: ${st.keySubscribers} | 💳 Paid: ${st.paidSubscribers} | 👑 Admin: ${st.adminSubscribers}`,
    );
    if (st.users.length > 0) {
      lines.push(`• *Users:* ${st.users.slice(0, 5).join(", ")}${st.users.length > 5 ? ` +${st.users.length - 5} more` : ""}`);
    } else {
      lines.push(`• *Users:* _No active subscribers_`);
    }
    lines.push("");
  }

  return lines.join("\n");
}

function getAdminSubsKeyboard() {
  return {
    inline_keyboard: [
      [
        { text: "👥 View Users List", callback_data: "admin:users" },
        { text: "🔑 View Access Keys", callback_data: "admin:keys" },
      ],
      [
        { text: "➕ Quick Gen Key", callback_data: "admin:genkey_menu" },
        { text: "← Admin Console", callback_data: "admin:menu" },
      ],
    ],
  };
}

/**
 * Render main Admin Console menu card.
 */
async function renderAdminMenu(env) {
  const client = getSupabaseClient(env);
  const [usersRes, keysRes, ordersRes] = await Promise.all([
    client.from("users").select("id, status"),
    client.from("access_keys").select("id, status"),
    client.from("orders").select("id, status, amount"),
  ]);

  const users = usersRes.data || [];
  const keys = keysRes.data || [];
  const orders = ordersRes.data || [];

  const activeUsers = users.filter((u) => u.status === "ACTIVE").length;
  const activeKeys = keys.filter((k) => k.status === "ACTIVE").length;
  const paidOrders = orders.filter((o) => o.status === "PAID");
  const totalRevenue = paidOrders.reduce((sum, o) => sum + Number(o.amount || 0), 0);

  return (
    `👑 *SCHEME INTEL — ADMIN CONSOLE*\n\n` +
    `*Platform Metrics:*\n` +
    `• 👥 *Total Users:* ${users.length} (${activeUsers} active)\n` +
    `• 🔑 *Active Keys:* ${activeKeys} / ${keys.length}\n` +
    `• 💳 *Paid Orders:* ${paidOrders.length} (₹${totalRevenue.toLocaleString("en-IN")})\n\n` +
    `Tap the keys below to inspect which Telegram users are using your bot, their subscription plans, and manage access:`
  );
}

function getAdminMenuKeyboard() {
  return {
    inline_keyboard: [
      [
        { text: "👥 Users & Subscriptions", callback_data: "admin:users" },
        { text: "📊 Schemes Breakdown", callback_data: "admin:subs" },
      ],
      [
        { text: "🔑 Access Keys", callback_data: "admin:keys" },
        { text: "💳 Orders & Payments", callback_data: "admin:payments" },
      ],
      [
        { text: "➕ Generate Key", callback_data: "admin:genkey_menu" },
        { text: "🔄 Refresh Stats", callback_data: "admin:menu" },
      ],
      [
        { text: "🌱 Open Terminal", callback_data: "/start" },
      ],
    ],
  };
}

/**
 * Render Access Keys card.
 */
async function renderAdminKeysCard(env) {
  const client = getSupabaseClient(env);
  const { data: keys, error } = await client
    .from("access_keys")
    .select("*")
    .order("created_at", { ascending: false })
    .limit(15);

  if (error || !keys || keys.length === 0) {
    return "🔑 *Admin: Keys*\n\nNo access keys found in database.";
  }

  const lines = [
    `🔑 *ADMIN: ACCESS KEYS (${keys.length})*`,
    `_Authorization keys and usage counters:_`,
    "",
  ];

  for (const k of keys) {
    const statusIcon = k.status === "ACTIVE" ? "🟢" : "⚪";
    const exp = k.expires_at ? new Date(k.expires_at).toLocaleDateString("en-GB") : "No expiry";
    lines.push(
      `${statusIcon} \`${k.key_prefix}-****\` — Status: *${k.status}*`,
      `  • Uses: ${k.used_count}/${k.max_uses} | Duration: ${k.entitlement_duration_days || 365}d | Exp: \`${exp}\``
    );
  }

  return lines.join("\n");
}

function getAdminKeysKeyboard() {
  return {
    inline_keyboard: [
      [
        { text: "➕ GOBARdhan Key", callback_data: "admin:genkey:gobardhan:365" },
        { text: "➕ Samudra Key", callback_data: "admin:genkey:samudra_manthan:365" },
      ],
      [
        { text: "➕ All-Access Key", callback_data: "admin:genkey:all:365" },
        { text: "👥 View Users", callback_data: "admin:users" },
      ],
      [
        { text: "← Admin Console", callback_data: "admin:menu" },
      ],
    ],
  };
}

/**
 * Render Payments / Orders card.
 */
async function renderAdminPaymentsCard(env) {
  const client = getSupabaseClient(env);
  const { data: orders, error } = await client
    .from("orders")
    .select("*")
    .order("created_at", { ascending: false })
    .limit(15);

  if (error || !orders || orders.length === 0) {
    return "💳 *Admin: Payments*\n\nNo payment orders found in database.";
  }

  const lines = [
    `💳 *ADMIN: RECENT ORDERS (${orders.length})*`,
    `_Orders generated via checkout & webhooks:_`,
    "",
  ];

  for (const o of orders) {
    const statusIcon = o.status === "PAID" ? "✅" : (o.status === "PENDING" ? "⏳" : "❌");
    lines.push(
      `${statusIcon} \`${o.order_code}\` — *₹${o.amount}* (${o.product_code || "PLAN"})`,
      `  • Status: *${o.status}* | User: \`${o.user_id?.slice(0, 8) || "N/A"}\` | Provider: ${o.provider || "razorpay"}`
    );
  }

  return lines.join("\n");
}

function getAdminPaymentsKeyboard() {
  return {
    inline_keyboard: [
      [
        { text: "👥 View Users", callback_data: "admin:users" },
        { text: "🔑 View Keys", callback_data: "admin:keys" },
      ],
      [
        { text: "← Admin Console", callback_data: "admin:menu" },
      ],
    ],
  };
}

/**
 * Key generation selection keyboard.
 */
function getAdminGenKeyMenuKeyboard() {
  return {
    inline_keyboard: [
      [
        { text: "🌱 GOBARdhan (1 Year)", callback_data: "admin:genkey:gobardhan:365" },
        { text: "🌱 GOBARdhan (30 Days)", callback_data: "admin:genkey:gobardhan:30" },
      ],
      [
        { text: "🌊 Samudra (1 Year)", callback_data: "admin:genkey:samudra_manthan:365" },
        { text: "🌊 Samudra (30 Days)", callback_data: "admin:genkey:samudra_manthan:30" },
      ],
      [
        { text: "💊 Pharma CDMO (1 Year)", callback_data: "admin:genkey:pharma_cdmo:365" },
        { text: "💊 Pharma CDMO (30 Days)", callback_data: "admin:genkey:pharma_cdmo:30" },
      ],
      [
        { text: "All-Access (1 Year)", callback_data: "admin:genkey:all:365" },
        { text: "All-Access (30 Days)", callback_data: "admin:genkey:all:30" },
      ],
      [
        { text: "← Back to Admin Console", callback_data: "admin:menu" },
      ],
    ],
  };
}

/**
 * Handle /admin commands and admin:* callback keys securely.
 */
export async function handleAdminCommand(text, userId, chatId, env) {
  const isAdmin = isPlatformAdmin(userId, chatId, env);
  if (!isAdmin) {
    safeLog("warn", "admin_command_unauthorized_attempt", { userId, chatId });
    return {
      replyText: "🔒 *Access Restricted*\n\nYou do not have administrator privileges.",
      replyMarkup: null,
    };
  }

  const trimmed = (text || "").trim();
  let subCmd = "";
  let args = [];

  if (trimmed.startsWith("admin:")) {
    const parts = trimmed.split(":");
    subCmd = (parts[1] || "").toLowerCase();
    args = parts.slice(2);
  } else {
    const parts = trimmed.split(/\s+/);
    subCmd = (parts[1] || "").toLowerCase();
    args = parts.slice(2);
  }

  const client = getSupabaseClient(env);

  // 1. Admin Console Main Menu (/admin, /admin help, /admin menu, admin:menu)
  if (!subCmd || subCmd === "help" || subCmd === "menu") {
    const replyText = await renderAdminMenu(env);
    const replyMarkup = getAdminMenuKeyboard();
    return { replyText, replyMarkup };
  }

  // 2. Users & Subscription Plans (admin:users, admin:users:active, /admin users)
  if (subCmd === "users") {
    const filter = (args[0] || "all").toLowerCase();
    const profiles = await getFullUsersAndSubscriptions(env, filter);
    const replyText = renderAdminUsersCard(profiles, filter);
    const replyMarkup = getAdminUsersKeyboard(filter);
    return { replyText, replyMarkup };
  }

  // 3. Scheme Subscriptions Breakdown (admin:subs, /admin subs)
  if (subCmd === "subs" || subCmd === "subscriptions" || subCmd === "schemes_breakdown") {
    const replyText = await renderAdminSubsCard(env);
    const replyMarkup = getAdminSubsKeyboard();
    return { replyText, replyMarkup };
  }

  // 4. Access Keys List (admin:keys, /admin keys)
  if (subCmd === "keys") {
    const replyText = await renderAdminKeysCard(env);
    const replyMarkup = getAdminKeysKeyboard();
    return { replyText, replyMarkup };
  }

  // 5. Payments List (admin:payments, /admin payments)
  if (subCmd === "payments" || subCmd === "orders") {
    const replyText = await renderAdminPaymentsCard(env);
    const replyMarkup = getAdminPaymentsKeyboard();
    return { replyText, replyMarkup };
  }

  // 6. Schemes list
  if (subCmd === "schemes") {
    const schemes = await getAllSchemes(env);
    const lines = schemes.map((s) => `• *${s.name}* (\`${s.scheme_id}\`) — Status: ${s.status}`);
    return {
      replyText: `📋 *Admin: Configured Schemes*\n\n${lines.join("\n")}`,
      replyMarkup: getAdminMenuKeyboard(),
    };
  }

  // 7. Generate Key Menu
  if (subCmd === "genkey_menu") {
    return {
      replyText: "➕ *GENERATE AUTHORIZATION KEY*\n\nSelect a scheme package and validity to generate an instant key:",
      replyMarkup: getAdminGenKeyMenuKeyboard(),
    };
  }

  // 8. Generate Key (admin:genkey:<scheme>:<days> or /admin genkey <scheme> [days] [max_uses])
  if (subCmd === "genkey") {
    const schemeId = (args[0] || "gobardhan").trim().toLowerCase();
    const days = parseInt(args[1], 10) || 365;
    const maxUses = parseInt(args[2], 10) || 1;

    const prefix = schemeId === "all" ? "ALL" : schemeId.slice(0, 3).toUpperCase();
    const schemeIds = schemeId === "all" ? ["gobardhan", "samudra_manthan", "pharma_cdmo"] : [schemeId];

    try {
      const generated = await generateAccessKey(env, {
        prefix,
        schemeIds,
        durationDays: days,
        maxUses,
        createdBy: `admin_${userId}`,
      });

      return {
        replyText:
          `🔑 *NEW AUTHORIZATION KEY GENERATED*\n\n` +
          `Key: \`${generated.plaintextKey}\`\n\n` +
          `• *Schemes:* ${schemeIds.join(", ")}\n` +
          `• *Validity:* ${days} days\n` +
          `• *Max Uses:* ${maxUses}\n` +
          `• *Prefix:* \`${generated.keyPrefix}\`\n\n` +
          `_Share this key with the user. They can activate it with /activate ${generated.plaintextKey}_`,
        replyMarkup: {
          inline_keyboard: [
            [{ text: "🔑 View Keys", callback_data: "admin:keys" }, { text: "👥 View Users", callback_data: "admin:users" }],
            [{ text: "← Admin Console", callback_data: "admin:menu" }],
          ],
        },
      };
    } catch (err) {
      return { replyText: `❌ Failed to generate key: ${err.message}`, replyMarkup: getAdminMenuKeyboard() };
    }
  }

  // 9. /admin revoke <key_prefix>
  if (subCmd === "revoke") {
    const keyPrefix = (args[0] || "").trim().toUpperCase();
    if (!keyPrefix) {
      return { replyText: "⚠️ Usage: `/admin revoke <KEY_PREFIX>` (e.g. `/admin revoke GOB-7K4P`)", replyMarkup: null };
    }
    const success = await revokeAccessKey(env, keyPrefix);
    return {
      replyText: success ? `✅ Key \`${keyPrefix}\` has been revoked.` : `❌ Key \`${keyPrefix}\` not found or could not be revoked.`,
      replyMarkup: getAdminKeysKeyboard(),
    };
  }

  // 10. /admin grant <telegram_user_id> <scheme_id> [days]
  if (subCmd === "grant") {
    const targetUserId = args[0];
    const schemeId = (args[1] || "gobardhan").trim().toLowerCase();
    const days = parseInt(args[2], 10) || 365;

    if (!targetUserId) {
      return { replyText: "⚠️ Usage: `/admin grant <TELEGRAM_USER_ID> <SCHEME_ID> [DAYS]`", replyMarkup: null };
    }

    const user = await getUserByTelegramId(env, targetUserId);
    if (!user) {
      return { replyText: `❌ User with Telegram ID \`${targetUserId}\` not found in database.`, replyMarkup: null };
    }

    try {
      const granted = await grantEntitlement(env, {
        userId: user.id,
        schemeId,
        source: "ADMIN",
        durationDays: days,
        telegramUserId: targetUserId,
      });

      return {
        replyText:
          `✅ *ENTITLEMENT GRANTED*\n\n` +
          `• User: \`${targetUserId}\`\n` +
          `• Scheme: *${schemeId}*\n` +
          `• Duration: ${days} days\n` +
          `• Expiry: \`${granted.expires_at || "Ongoing"}\``,
        replyMarkup: {
          inline_keyboard: [
            [{ text: "👥 View Users", callback_data: "admin:users" }],
            [{ text: "← Admin Console", callback_data: "admin:menu" }],
          ],
        },
      };
    } catch (err) {
      return { replyText: `❌ Error granting entitlement: ${err.message}`, replyMarkup: null };
    }
  }

  // 11. /admin revokegrant <telegram_user_id> <scheme_id>
  if (subCmd === "revokegrant") {
    const targetUserId = args[0];
    const schemeId = (args[1] || "gobardhan").trim().toLowerCase();

    if (!targetUserId) {
      return { replyText: "⚠️ Usage: `/admin revokegrant <TELEGRAM_USER_ID> <SCHEME_ID>`", replyMarkup: null };
    }

    const user = await getUserByTelegramId(env, targetUserId);
    if (!user) {
      return { replyText: `❌ User with Telegram ID \`${targetUserId}\` not found in database.`, replyMarkup: null };
    }

    const success = await revokeEntitlement(env, {
      userId: user.id,
      schemeId,
      reason: `admin_revoke_by_${userId}`,
      telegramUserId: targetUserId,
    });

    return {
      replyText: success
        ? `✅ Revoked scheme *${schemeId}* from user \`${targetUserId}\`.`
        : `❌ Failed to revoke scheme from user.`,
      replyMarkup: {
        inline_keyboard: [
          [{ text: "👥 View Users", callback_data: "admin:users" }],
          [{ text: "← Admin Console", callback_data: "admin:menu" }],
        ],
      },
    };
  }

  return {
    replyText: `⚠️ Unknown admin command: \`${subCmd}\`\n\nUse \`/admin help\` or tap below for options.`,
    replyMarkup: getAdminMenuKeyboard(),
  };
}
