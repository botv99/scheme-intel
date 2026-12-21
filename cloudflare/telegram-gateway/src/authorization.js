/**
 * Centralized Authorization & Server-Side Entitlement Gate.
 * Enforces scheme-level isolation, user locking, and snapshot filtering.
 */

import { getOrCreateUser } from "./users.js";
import { getUserEntitlements, isSchemeAuthorized } from "./entitlements.js";
import { GLOBAL_STOCK_ALIASES, resolveStock } from "./resolver.js";
import { safeLog } from "./utils.js";

/**
 * Check if user is configured as platform administrator in environment.
 */
export function isPlatformAdmin(userId, chatId, env = {}) {
  const adminIdsStr = env.ADMIN_USER_IDS || env.PLATFORM_ADMIN_IDS || "";
  if (!adminIdsStr.trim()) return false;

  const adminIds = adminIdsStr
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);

  const uidMatch = userId ? adminIds.includes(String(userId)) : false;
  const cidMatch = chatId ? adminIds.includes(String(chatId)) : false;
  return uidMatch || cidMatch;
}

/**
 * Resolve full authorization profile for a Telegram user from database entitlements.
 */
export async function getTelegramAuth(env, { userId, chatId = null, username = null, firstName = null }) {
  const strUserId = String(userId || "");
  const isAdmin = isPlatformAdmin(strUserId, chatId, env);

  // Get or register user in Supabase
  const user = await getOrCreateUser(env, {
    telegramUserId: strUserId,
    telegramChatId: chatId,
    username,
    firstName,
  });

  // Fetch active scheme entitlements from database
  const entitlements = await getUserEntitlements(env, user.id);

  let allowedSchemes = [];
  if (isAdmin) {
    // Admins have access to all schemes
    allowedSchemes = ["gobardhan", "samudra_manthan", "pharma_cdmo", "green_hydrogen", "solar_mission"];
  } else {
    allowedSchemes = entitlements.map((e) => e.scheme_id.trim().toLowerCase());
  }

  const isAuthorized = isAdmin || allowedSchemes.length > 0;
  const isLocked = !isAuthorized;

  // Active scheme determination: must be one of allowedSchemes
  let activeScheme = user.last_selected_scheme || "gobardhan";
  if (!allowedSchemes.includes(activeScheme) && allowedSchemes.length > 0) {
    activeScheme = allowedSchemes[0];
  }

  return {
    user,
    isAdmin,
    isAuthorized,
    isLocked,
    allowedSchemes,
    entitlements,
    activeScheme,
  };
}

/**
 * Check whether a target scheme is accessible for this user.
 */
export function checkSchemeAccess(authContext, targetSchemeId) {
  if (!targetSchemeId) return false;
  if (authContext.isAdmin) return true;
  const normTarget = targetSchemeId.trim().toLowerCase();
  return authContext.allowedSchemes.includes(normTarget);
}

/**
 * Determine the scheme that a stock symbol belongs to.
 */
export function getStockScheme(symbol, snapshot = null) {
  if (!symbol) return null;
  const normSym = symbol.trim().toUpperCase();

  // 1. Check from snapshot if available
  if (snapshot && snapshot.companies) {
    for (const comp of Object.values(snapshot.companies)) {
      if (
        comp.symbol?.toUpperCase() === normSym ||
        comp.short_symbol?.toUpperCase() === normSym ||
        comp.name?.toUpperCase() === normSym
      ) {
        if (comp.scheme_id) return comp.scheme_id.toLowerCase();
      }
    }
  }

  // 2. Check from global aliases table
  const alias = GLOBAL_STOCK_ALIASES[normSym] || resolveStock(normSym);
  if (alias && alias.scheme) {
    return alias.scheme.toLowerCase();
  }

  return null;
}

/**
 * Mandatory Server-Side Snapshot Filtering.
 * Strips all unauthorized companies, setups, catalysts, and benchmarks
 * BEFORE data reaches the user or AI context.
 */
export function filterSnapshotForUser(snapshot, allowedSchemeIds, isAdmin = false) {
  if (!snapshot || typeof snapshot !== "object") return null;
  if (isAdmin) {
    return JSON.parse(JSON.stringify(snapshot)); // Admins receive full snapshot
  }

  const allowedSet = new Set((allowedSchemeIds || []).map(schemeKey));

  // Filter companies
  const filteredCompanies = {};
  if (snapshot.companies) {
    for (const [key, comp] of Object.entries(snapshot.companies)) {
      const compScheme = (comp.scheme_id || getStockScheme(comp.symbol, snapshot) || "gobardhan").toLowerCase();
      if (allowedSet.has(compScheme)) {
        filteredCompanies[key] = { ...comp };
      }
    }
  }

  // Keep shared research only for authorized affiliations, and omit other evidence.
  const researchCompanies = Object.fromEntries(Object.entries(snapshot.research_companies || {}).flatMap(([key, comp]) => {
    if (!Array.isArray(comp?.schemes)) return [];
    const memberships = new Set(comp.schemes.map((scheme) => schemeKey(scheme?.id)).filter(Boolean));
    const schemes = comp.schemes.filter((scheme) => allowedSet.has(schemeKey(scheme?.id)));
    if (!schemes.length) return [];
    const visible = (entries) => Array.isArray(entries) ? entries.filter((item) =>
      !item?.scheme_id || (typeof item.scheme_id === "string" && allowedSet.has(item.scheme_id.trim().toLowerCase()))) : entries;
    const news = Array.isArray(comp.news) ? comp.news.filter((row) => {
      const sid = schemeKey(row?.scheme_id);
      if (sid) return memberships.has(sid) && allowedSet.has(sid);
      // Legacy unscoped headlines are only safe for a single-theme company.
      return !snapshot.intake && memberships.size === 1;
    }) : [];
    const { pharma_profile: profile, ...shared } = comp;
    const pharmaProfile = profile && allowedSet.has(schemeKey(profile.scheme_id)) ? { pharma_profile: profile } : {};
    const views = Object.fromEntries(Object.entries(comp.peer_views || {}).filter(([sid]) => memberships.has(sid) && allowedSet.has(sid)));
    return [[key, { ...shared, ...pharmaProfile, schemes, news, peer_views: views, sources: visible(comp.sources),
      risks: visible(comp.risks), guidance: visible(comp.guidance),
      filing_calendar: visible(comp.filing_calendar), sector_lenses: visible(comp.sector_lenses), sector_metrics: visible(comp.sector_metrics), guidance_disclosures: visible(comp.guidance_disclosures),
      policy: visible(comp.policy), events: visible(comp.events), shareholding: visible(comp.shareholding),
      delivery: visible(comp.delivery), bulk_deals: visible(comp.bulk_deals), catalysts: visible(comp.catalysts) }]];
  }));

  for (const comp of Object.values(researchCompanies)) {
    const f = comp.fundamentals || {};
    const peers = Array.isArray(f.peers) ? f.peers : [];
    comp.fundamentals = { ...f, peers: peers.filter((row) => Object.hasOwn(researchCompanies, row.symbol)) };
  }

  // Filter qualified setups (symbols must be in filteredCompanies)
  const filteredQualified = (snapshot.qualified_setups || []).filter((item) => {
    const sym = typeof item === "string" ? item : (item?.symbol || item?.short_symbol);
    const comp = snapshot.companies?.[sym] || Object.values(snapshot.companies || {}).find((c) => c.symbol === sym || c.short_symbol === sym);
    if (!comp) return false;
    const sId = (comp.scheme_id || getStockScheme(sym, snapshot) || "gobardhan").toLowerCase();
    return allowedSet.has(sId);
  });

  // Filter waiting setups
  const filteredWaiting = (snapshot.waiting_setups || []).filter((item) => {
    const sym = typeof item === "string" ? item : (item?.symbol || item?.short_symbol);
    const comp = snapshot.companies?.[sym] || Object.values(snapshot.companies || {}).find((c) => c.symbol === sym || c.short_symbol === sym);
    if (!comp) return false;
    const sId = (comp.scheme_id || getStockScheme(sym, snapshot) || "gobardhan").toLowerCase();
    return allowedSet.has(sId);
  });

  // Filter schemes object
  const filteredSchemes = {};
  if (snapshot.schemes) {
    for (const [sKey, sObj] of Object.entries(snapshot.schemes)) {
      const sid = schemeKey(sKey);
      if (allowedSet.has(sid)) {
        const policyNews = Array.isArray(sObj.policy_news) ? sObj.policy_news.filter((row) =>
          !row?.scheme_id || schemeKey(row.scheme_id) === sid) : undefined;
        filteredSchemes[sKey] = { ...sObj, ...(policyNews ? { policy_news: policyNews } : {}) };
      }
    }
  }

  // Filter performance and benchmarks safely (handles both Array and Object structures)
  let filteredPerf = snapshot.performance;
  if (Array.isArray(snapshot.performance)) {
    filteredPerf = snapshot.performance.filter((p) => !p.scheme_id || allowedSet.has(p.scheme_id.toLowerCase()));
  } else if (snapshot.performance && typeof snapshot.performance === "object") {
    filteredPerf = { ...snapshot.performance };
  }

  let filteredBench = snapshot.benchmark;
  if (Array.isArray(snapshot.benchmark)) {
    filteredBench = snapshot.benchmark.filter((b) => !b.scheme_id || allowedSet.has(b.scheme_id.toLowerCase()));
  } else if (snapshot.benchmark && typeof snapshot.benchmark === "object") {
    filteredBench = { ...snapshot.benchmark };
    if (Array.isArray(filteredBench.trade_comparisons)) {
      filteredBench.trade_comparisons = filteredBench.trade_comparisons.filter((tc) => {
        const sym = tc.symbol;
        const comp = snapshot.companies?.[sym];
        const sId = (comp?.scheme_id || getStockScheme(sym, snapshot) || "gobardhan").toLowerCase();
        return allowedSet.has(sId);
      });
    }
  }

  return {
    ...snapshot,
    ...(snapshot.intake ? { intake: {
      ...snapshot.intake,
      failed_sources: Array.isArray(snapshot.intake.failed_sources) ? snapshot.intake.failed_sources.filter((row) =>
        !row?.scheme_id || allowedSet.has(schemeKey(row.scheme_id))) : [],
    } } : {}),
    companies: filteredCompanies,
    ...(snapshot.research_companies ? { research_companies: researchCompanies } : {}),
    qualified_setups: filteredQualified,
    waiting_setups: filteredWaiting,
    schemes: filteredSchemes,
    performance: filteredPerf,
    benchmark: filteredBench,
    total_companies_monitored: Object.keys(filteredCompanies).length,
  };
}


function schemeKey(value) {
  return typeof value === "string" ? value.trim().toLowerCase() : "";
}

export function selectCompanyScheme(company, auth, selectedScheme) {
  const eligible = Array.isArray(company?.schemes) ? company.schemes.filter((entry) =>
    schemeKey(entry?.id) && checkSchemeAccess(auth, schemeKey(entry.id))) : [];
  return eligible.find(({ id }) => schemeKey(id) === schemeKey(selectedScheme)) || eligible[0] || null;
}

export function scopeCompanyToScheme(company, schemeId, snapshot = null) {
  if (!company) return null;
  const sid = schemeKey(schemeId);
  const rows = (data) => Array.isArray(data) ? data.filter((row) =>
    !row?.scheme_id || schemeKey(row.scheme_id) === sid) : data;
  const { pharma_profile: profile, ...shared } = company;
  const view = company.peer_views?.[sid];
  const metrics = { ...(company.fundamentals || {}) };
  if (view) {
    for (const key of ["peers", "peer_basis", "peer_median_pe", "peer_premium_pct", "relative_valuation"]) {
      metrics[key] = view[key];
    }
  } else if (snapshot?.intake) {
    Object.assign(metrics, { peers: [], peer_basis: null, peer_median_pe: null, peer_premium_pct: null, relative_valuation: null });
  }
  return {
    ...shared,
    fundamentals: metrics,
    peer_views: view ? { [sid]: view } : {},
    news_status: snapshot?.schemes?.[sid]?.intake_status || company.news_status,
    ...(profile && schemeKey(profile.scheme_id) === sid ? { pharma_profile: profile } : {}),
    schemes: Array.isArray(company.schemes) ? company.schemes.filter((entry) => schemeKey(entry?.id) === sid) : [],
    news: rows(company.news), sources: rows(company.sources), risks: rows(company.risks),
    guidance: rows(company.guidance), filing_calendar: rows(company.filing_calendar), sector_lenses: rows(company.sector_lenses), sector_metrics: rows(company.sector_metrics),
    guidance_disclosures: rows(company.guidance_disclosures), policy: rows(company.policy), events: rows(company.events),
    shareholding: rows(company.shareholding), delivery: rows(company.delivery),
    bulk_deals: rows(company.bulk_deals), catalysts: rows(company.catalysts),
    ownership_flags: rows(company.ownership_flags),
  };
}
