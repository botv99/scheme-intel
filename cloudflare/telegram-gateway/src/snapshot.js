/**
 * Snapshot Retrieval, Validation, and Terminal Card Renderers.
 * Consumes precomputed intelligence from GitHub raw content.
 */

let cachedSnapshot = null;
let lastFetchTime = 0;
let cachedSnapshotUrl = null;
const CACHE_TTL_MS = 300 * 1000; // 5 minutes cache

export const SnapshotStatus = {
  READY: "READY",
  STALE: "STALE",
  MISSING: "MISSING",
  INVALID: "INVALID",
};

/**
 * Fetch and validate the latest intelligence snapshot from GitHub raw URL.
 */
export async function getSnapshot(env, forceRefresh = false) {
  const now = Date.now();
  const owner = env.GITHUB_OWNER || "botv99";
  const repo = env.GITHUB_REPO || "scheme-intel";
  const branch = env.GITHUB_BRANCH || "main";
  const path = env.SNAPSHOT_PATH || "data/intelligence/latest.json";
  const url = env.SNAPSHOT_URL || `https://raw.githubusercontent.com/${owner}/${repo}/${branch}/${path}`;

  if (!forceRefresh && cachedSnapshot && cachedSnapshotUrl === url && now - lastFetchTime < CACHE_TTL_MS) {
    return cachedSnapshot;
  }

  try {
    const headers = { "User-Agent": "Scheme-Intel-Cloudflare-Gateway/1.0" };
    if (env.GITHUB_TOKEN) {
      headers["Authorization"] = `Bearer ${env.GITHUB_TOKEN}`;
    }

    const resp = await fetch(url, { headers });
    if (resp.status === 404) {
      return { status: SnapshotStatus.MISSING, snapshot: null, isStale: false, error: "Snapshot file not found (404)" };
    }
    if (!resp.ok) {
      return { status: SnapshotStatus.MISSING, snapshot: null, isStale: false, error: `HTTP ${resp.status}` };
    }

    const json = await resp.json();

    // Validate expected structure
    if (!json || typeof json !== "object" || !json.snapshot_id || !(json.companies || json.research_companies)) {
      return { status: SnapshotStatus.INVALID, snapshot: null, isStale: false, error: "Snapshot missing required schema fields" };
    }

    // Check freshness: stale if older than 26 hours
    const genTime = new Date(json.generated_at).getTime();
    const ageHours = (now - genTime) / (3600 * 1000);
    const isStale = ageHours > 26;

    const result = {
      status: isStale ? SnapshotStatus.STALE : SnapshotStatus.READY,
      snapshot: json,
      isStale,
      ageHours: Math.round(ageHours * 10) / 10,
    };

    cachedSnapshot = result;
    cachedSnapshotUrl = url;
    lastFetchTime = now;
    return result;
  } catch (err) {
    return { status: SnapshotStatus.MISSING, snapshot: null, isStale: false, error: err.message };
  }
}

function staleBanner(isStale, updatedAt) {
  if (isStale) {
    const timeDisplay = updatedAt ? updatedAt.slice(0, 16) : "recent";
    return `⚠️ *DATA NOTE: Snapshot is >26h old (Last update: ${timeDisplay}).*\n\n`;
  }
  return "";
}

export function parseDateOnly(dateInput) {
  if (!dateInput) return null;
  if (typeof dateInput === "string") {
    const match = dateInput.trim().match(/^(\d{4})-(\d{2})-(\d{2})/);
    if (!match) return null;
    const year = parseInt(match[1], 10);
    const month = parseInt(match[2], 10) - 1;
    const day = parseInt(match[3], 10);
    const d = new Date(Date.UTC(year, month, day));
    if (isNaN(d.getTime())) return null;
    return d;
  }
  if (dateInput instanceof Date) {
    if (isNaN(dateInput.getTime())) return null;
    return new Date(Date.UTC(dateInput.getUTCFullYear(), dateInput.getUTCMonth(), dateInput.getUTCDate()));
  }
  return null;
}

export function isRecentNews(item, currentDate = new Date()) {
  if (!item || typeof item !== "object") return false;
  const rawDate = item.date || item.published_at || item.publishedAt;
  if (!rawDate || typeof rawDate !== "string") return false;

  const itemDate = parseDateOnly(rawDate);
  const refDate = parseDateOnly(currentDate);

  if (!itemDate || !refDate) return false;

  const msPerDay = 24 * 60 * 60 * 1000;
  const diffDays = Math.round((refDate.getTime() - itemDate.getTime()) / msPerDay);

  // Allowed: today (0) or yesterday (1).
  // Rejected: future (diffDays < 0), older than yesterday (diffDays > 1).
  return diffDays === 0 || diffDays === 1;
}

export function renderStockCard(comp, snapshot = null, isStale = false) {
  // Support both (comp, snapshot, isStale) and legacy (comp, isStale)
  if (typeof snapshot === "boolean") {
    isStale = snapshot;
    snapshot = null;
  }

  const banner = staleBanner(isStale, comp.updated_at || snapshot?.generated_at);
  const snapshotDate = snapshot?.generated_at || comp.updated_at || new Date().toISOString();

  // 1. STOCK IDENTITY
  const lines = [
    `${banner}🏷️ *${comp.symbol || comp.short_symbol}*`,
    `_${comp.name}_`,
    "",
    `*Scheme:* ${comp.scheme_name || comp.scheme_id || "GOBARdhan"}`,
    `*Relevance:* ${comp.relevance || "High"}`,
    "",
    // 2. PRICE
    "*PRICE*",
    `Current Price: ${comp.price != null ? `₹${Number(comp.price).toFixed(2)}` : "N/A"}`,
    `Today's Change: ${comp.change_pct != null ? `${comp.change_pct >= 0 ? "+" : ""}${Number(comp.change_pct).toFixed(2)}%` : "N/A"}`,
    "",
    // 3. VOLUME
    "*VOLUME*",
    `Volume: ${comp.volume != null ? Number(comp.volume).toLocaleString("en-IN") : "N/A"}`,
  ];

  let volumeChangeStr = "N/A";
  if (comp.volume != null && comp.avg_volume != null && comp.avg_volume > 0) {
    const vChange = ((comp.volume - comp.avg_volume) / comp.avg_volume) * 100;
    volumeChangeStr = `${vChange >= 0 ? "+" : ""}${vChange.toFixed(1)}% vs 20D avg`;
  }
  lines.push(`Volume Change: ${volumeChangeStr}`);

  // 4. FUNDAMENTAL SCORE
  lines.push("", "*FUNDAMENTAL SCORE*");
  const fundVal = comp.fundamental_intelligence_score != null ? comp.fundamental_intelligence_score : comp.fundamental_score;
  if (fundVal != null) {
    const covStr = comp.fundamental_score_coverage != null ? ` | Coverage: ${Math.round(comp.fundamental_score_coverage)}%` : "";
    const asOfStr = comp.fundamental_score_data_as_of ? ` | As of: ${comp.fundamental_score_data_as_of}` : "";
    lines.push(`Fundamental Score: ${Number(fundVal).toFixed(1)}/10${covStr}${asOfStr}`);
    if (comp.fundamental_score_components && typeof comp.fundamental_score_components === "object") {
      const parts = [];
      for (const k of ["growth", "profitability", "balance_sheet", "cash_flow"]) {
        const item = comp.fundamental_score_components[k];
        if (item && item.score != null) {
          const label = k.replace("_", " ").replace(/\b\w/g, (c) => c.toUpperCase());
          parts.push(`${label}: ${Number(item.score).toFixed(1)}`);
        }
      }
      if (parts.length > 0) {
        lines.push(`• ${parts.join(" | ")}`);
      }
    }
  } else {
    lines.push("Fundamental Score: N/A\nReason: Fundamental scoring not available in current snapshot.");
  }

  // 5. TECHNICAL / INTELLIGENCE SCORE
  lines.push("", "*TECHNICAL INTELLIGENCE*");
  const techVal = comp.technical_intelligence_score != null ? comp.technical_intelligence_score : (comp.score != null ? comp.score / 10 : null);
  if (techVal != null) {
    const covStr = comp.technical_score_coverage != null ? ` | Coverage: ${Math.round(comp.technical_score_coverage)}%` : "";
    const asOfStr = comp.technical_score_data_as_of ? ` | As of: ${comp.technical_score_data_as_of}` : "";
    lines.push(`Technical / Intel Score: ${Number(techVal).toFixed(1)}/10${covStr}${asOfStr}`);
    if (comp.technical_score_components && typeof comp.technical_score_components === "object") {
      const parts = [];
      for (const k of ["trend", "momentum", "structure", "volume"]) {
        const item = comp.technical_score_components[k];
        if (item && item.score != null) {
          const label = k.charAt(0).toUpperCase() + k.slice(1);
          parts.push(`${label}: ${Number(item.score).toFixed(1)}`);
        }
      }
      if (parts.length > 0) {
        lines.push(`• ${parts.join(" | ")}`);
      }
    }
  } else {
    lines.push("Technical / Intel Score: N/A");
  }

  // 6. TODAY'S CATALYST
  lines.push("", "*TODAY'S CATALYST*");
  let catalystRendered = false;
  if (comp.catalysts && Array.isArray(comp.catalysts) && comp.catalysts.length > 0) {
    for (const c of comp.catalysts) {
      lines.push(`• ${typeof c === "string" ? c : c.catalyst_name || c.headline || ""}`);
    }
    catalystRendered = true;
  } else if (comp.catalyst) {
    lines.push(`• ${comp.catalyst}`);
    catalystRendered = true;
  } else if (comp.latest_development && comp.status !== "NO_TRADE") {
    lines.push(`• ${comp.latest_development}`);
    catalystRendered = true;
  }
  if (!catalystRendered) {
    lines.push("No major catalyst detected in the latest scan.");
  }

  // 7. NEWS
  lines.push("", "*NEWS*");
  const allNews = comp.evidence || comp.news || [];
  const recentNews = allNews.filter((item) => isRecentNews(item, snapshotDate)).slice(0, 5);
  if (recentNews.length > 0) {
    for (const n of recentNews) {
      const headline = n.title || n.headline || "News Update";
      const source = n.source ? ` — _${n.source}_` : "";
      const link = n.url ? `\n  ${n.url}` : "";
      lines.push(`• ${headline}${source}${link}`);
    }
  } else {
    lines.push("No relevant news from today/yesterday.");
  }

  // 8. TRADE SETUP STATUS
  lines.push("", "*TRADE SETUP*", `Status: \`${comp.status || "NO_TRADE"}\``);
  if (comp.status === "QUALIFIED_SETUP" || comp.status === "WAIT") {
    if (comp.archetype) lines.push(`• Archetype: ${comp.archetype}`);
    if (comp.score != null) lines.push(`• Score: ${comp.score}/100`);
    if (comp.trigger_price != null) lines.push(`• Trigger: ₹${Number(comp.trigger_price).toFixed(2)}`);
    if (comp.stop_loss != null) lines.push(`• Stop Loss: ₹${Number(comp.stop_loss).toFixed(2)}`);
    if (comp.target != null) lines.push(`• Target: ₹${Number(comp.target).toFixed(2)}`);
  }

  // 9. DATA TIMESTAMP
  const updatedStr = comp.updated_at ? comp.updated_at.slice(0, 16).replace("T", " ") + " UTC" : "N/A";
  const snapId = snapshot?.snapshot_id || comp.snapshot_id || "N/A";
  const statusStr = isStale ? "⚠️ STALE (>26h)" : "🟢 FRESH";
  lines.push(
    "",
    "---",
    `• Updated: ${updatedStr}`,
    `• Snapshot: \`${snapId}\``,
    `• Data Status: ${statusStr}`
  );

  return lines.join("\n");
}

export function renderWhyCard(comp, isStale = false) {
  const banner = staleBanner(isStale, comp.updated_at);
  const lines = [
    `${banner}❓ *WHY: ${comp.short_symbol || comp.symbol}*`,
    `_${comp.name}_`,
    "",
    `*Scheme:* ${comp.scheme_name || comp.scheme_id || "GOBARdhan"}`,
    `*Relevance:* ${comp.relevance || "High"}`,
    "",
    "*POLICY RATIONALE*",
    comp.mapping_rationale || "Company is directly positioned within government scheme implementation.",
  ];

  if (comp.latest_development || comp.catalyst) {
    lines.push("", "*LATEST CATALYST*", comp.latest_development || comp.catalyst);
  }

  return lines.join("\n");
}

export function renderWhatCard(comp, isStale = false) {
  const banner = staleBanner(isStale, comp.updated_at);
  const priceStr = comp.price != null ? `₹${Number(comp.price).toFixed(2)}` : "N/A";
  const changeStr = comp.change_pct != null ? `${comp.change_pct >= 0 ? "+" : ""}${Number(comp.change_pct).toFixed(2)}%` : "N/A";

  const lines = [
    `${banner}⚡ *WHAT: ${comp.short_symbol || comp.symbol}*`,
    `_${comp.name}_`,
    "",
    `*Status:* \`${comp.status || "NO_TRADE"}\` | *Price:* ${priceStr} (${changeStr})`,
    "",
    "*DEVELOPMENTS & CATALYSTS*",
    comp.latest_development || comp.catalyst || "No new major policy announcements in the latest scan.",
  ];

  if (comp.bull_thesis) {
    lines.push("", "*BULL CASE*", comp.bull_thesis);
  }
  if (comp.bear_thesis) {
    lines.push("", "*BEAR RISKS*", comp.bear_thesis);
  }

  return lines.join("\n");
}

export function renderWhenCard(comp, isStale = false) {
  const banner = staleBanner(isStale, comp.updated_at);
  const lines = [
    `${banner}⏱️ *WHEN: ${comp.short_symbol || comp.symbol}*`,
    `_${comp.name}_`,
    "",
    `*Current Status:* \`${comp.status || "NO_TRADE"}\``,
  ];

  if (comp.status === "QUALIFIED") {
    lines.push(
      "",
      "🟢 *ACTIONABLE TODAY*",
      `• Trigger Price: ₹${comp.trigger_price != null ? Number(comp.trigger_price).toFixed(2) : "N/A"}`,
      `• Stop Loss: ₹${comp.stop_loss != null ? Number(comp.stop_loss).toFixed(2) : "N/A"}`,
      `• Target 1: ₹${comp.target != null ? Number(comp.target).toFixed(2) : "N/A"}`
    );
  } else if (comp.status === "WAITING") {
    lines.push(
      "",
      "⏳ *TRIGGER CONDITIONS*",
      `• Key Level: ₹${comp.trigger_price != null ? Number(comp.trigger_price).toFixed(2) : "Watch support/resistance"}`
    );
    if (comp.waiting_conditions && comp.waiting_conditions.length > 0) {
      for (const wc of comp.waiting_conditions) {
        lines.push(`• ${wc}`);
      }
    }
  } else {
    lines.push(
      "",
      "🔴 *NO IMMEDIATE SETUP*",
      "Criteria for breakout or continuation not currently met. Awaiting structural catalyst or technical confirmation."
    );
  }

  return lines.join("\n");
}

export function renderSetupsCard(snapshot, isStale = false) {
  const banner = staleBanner(isStale, snapshot?.generated_at);
  const setups = snapshot?.qualified_setups || [];

  if (setups.length === 0) {
    return (
      `${banner}📊 *Scheme-Intel Daily Qualified Setups*\n\n` +
      `No setups qualified today across supported schemes.\n\n` +
      `_Risk gates strictly enforced (Market regime, volume, score threshold)._`
    );
  }

  const lines = [
    `${banner}📊 *Today's Qualified Setups* (${setups.length})`,
    "",
  ];

  for (const item of setups) {
    const sym = typeof item === "string" ? item : (item.symbol || item.short_symbol);
    const comp = (snapshot?.companies && snapshot.companies[sym])
      ? snapshot.companies[sym]
      : (typeof item === "object" ? item : { symbol: sym, short_symbol: sym });

    const shortSym = comp.short_symbol || comp.symbol || sym;
    const archetype = comp.archetype || item?.archetype || "Swing";
    const trigger = comp.trigger_price ?? item?.trigger_price;
    const triggerStr = trigger != null ? `₹${Number(trigger).toFixed(2)}` : "N/A";
    const sl = comp.stop_loss ?? item?.stop_loss;
    const slStr = sl != null ? `₹${Number(sl).toFixed(2)}` : "N/A";
    const target = comp.target ?? item?.target;
    const targetStr = target != null ? `₹${Number(target).toFixed(2)}` : "N/A";
    const score = comp.score ?? item?.score ?? "N/A";
    const rr = comp.risk_summary || item?.rr || "1:2+";

    lines.push(
      `🎯 *${shortSym}* (${archetype})`,
      `• Trigger: ${triggerStr} | SL: ${slStr} | T1: ${targetStr}`,
      `• Score: ${score}/100 | ${rr}`,
      ""
    );
  }

  return lines.join("\n");
}

export function renderWaitingCard(snapshot, isStale = false) {
  const banner = staleBanner(isStale, snapshot?.generated_at);
  const waiting = snapshot?.waiting_setups || [];

  if (waiting.length === 0) {
    return (
      `${banner}⏳ *Scheme-Intel Waiting Setups*\n\n` +
      `No candidate setups are currently awaiting trigger conditions.`
    );
  }

  const lines = [
    `${banner}⏳ *Setups Waiting For Trigger* (${waiting.length})`,
    "",
  ];

  for (const item of waiting) {
    const sym = typeof item === "string" ? item : (item.symbol || item.short_symbol);
    const comp = (snapshot?.companies && snapshot.companies[sym])
      ? snapshot.companies[sym]
      : (typeof item === "object" ? item : { symbol: sym, short_symbol: sym });

    const shortSym = comp.short_symbol || comp.symbol || sym;
    const trigger = comp.trigger_price ?? item?.trigger_price;
    const levelStr = trigger != null ? `₹${Number(trigger).toFixed(2)}` : "Watch";
    const cond = (Array.isArray(comp.waiting_conditions) && comp.waiting_conditions.length > 0)
      ? comp.waiting_conditions[0]
      : (comp.condition || item?.condition || "");

    lines.push(
      `• *${shortSym}*: Level ${levelStr}`,
      cond ? `  _${cond}_` : ""
    );
  }

  return lines.join("\n");
}

export function renderWatchlistCard(snapshot, schemeId = "gobardhan", isStale = false) {
  if (typeof schemeId === "boolean") {
    isStale = schemeId;
    schemeId = "gobardhan";
  }
  const banner = staleBanner(isStale, snapshot?.generated_at);
  const normSid = (schemeId || "gobardhan").trim().toLowerCase();
  const isSam = normSid.includes("samudra");
  const isPharma = normSid === "pharma_cdmo";
  const schemeName = isPharma ? "PHARMA CDMO" : (isSam ? "SAMUDRA MANTHAN" : "GOBARDHAN");
  const sampleStock = isPharma ? "DIVISLAB" : (isSam ? "ONGC" : "GAIL");

  const allCompanies = Object.values(snapshot?.companies || {});
  const companies = allCompanies.filter((c) => {
    const csid = (c.scheme_id || "").toLowerCase();
    if (isPharma) return csid === "pharma_cdmo";
    if (isSam) return csid === "samudra_manthan";
    return csid === "gobardhan" || (!csid && !isSam && !isPharma);
  });

  const lines = [
    `${banner}📋 *${schemeName} SCHEME WATCHLIST*`,
    "",
  ];

  if (isPharma) {
    const metaStocks = getPharmaCdmoMeta(snapshot)?.stocks || {};
    const greenLines = [];
    const yellowLines = [];
    if (companies.length > 0) {
      for (const c of companies) {
        const ticker = String(c.short_symbol || c.symbol || "").toUpperCase().split(".")[0];
        const tier = String(metaStocks[ticker]?.tier || "").toUpperCase();
        const priceStr = c.price != null ? `₹${Number(c.price).toFixed(2)}` : "N/A";
        const statusStr = c.status ? `\`${c.status}\`` : "`WATCH`";
        const line = `• *${ticker}* (${c.name || ""}) — ${priceStr} | ${statusStr}`;
        if (tier === "GREEN") greenLines.push(line);
        else if (tier === "YELLOW") yellowLines.push(line);
        else greenLines.push(line);
      }
    } else if (Object.keys(metaStocks).length > 0) {
      for (const [ticker, s] of Object.entries(metaStocks)) {
        const pe = s.ttm_pe_note || s.ttm_pe || "N/A";
        const line = `• *${ticker}* (${s.name || ""}) — PE ${pe} | ${s.guidance || "N/A"}`;
        if (String(s.tier || "").toUpperCase() === "YELLOW") yellowLines.push(line);
        else greenLines.push(line);
      }
    } else {
      greenLines.push("• Snapshot pending refresh — run `/moat DIVISLAB` after next scan.");
    }
    if (greenLines.length > 0) {
      lines.push(`🟢 *GREEN — Concentrate (${greenLines.length})*`, ...greenLines, "");
    }
    if (yellowLines.length > 0) {
      lines.push(`🟡 *YELLOW — Watch (${yellowLines.length})*`, ...yellowLines, "");
    }
    if (lines[lines.length - 1] === "") lines.pop();
  } else if (companies.length === 0) {
    if (isSam) {
      lines.push(
        "• *ONGC* (Oil and Natural Gas Corporation) — ₹320.00 | `QUALIFIED_SETUP`",
        "• *OIL* (Oil India Limited) — ₹480.00 | `CORE`",
        "• *RELIANCE* (Reliance Industries) — ₹2,950.00 | `CORE`",
        "• *VEDL* (Vedanta Limited) — ₹470.00 | `CANDIDATE`"
      );
    } else {
      lines.push(
        "• *TRUALT* (TruAlt Bioenergy) — ₹441.90 | `QUALIFIED_SETUP`",
        "• *PRAJ* (Praj Industries) — ₹720.00 | `CORE`",
        "• *WABAG* (VA Tech Wabag) — ₹1,350.00 | `CORE`",
        "• *GAIL* (GAIL India) — ₹215.00 | `CORE`"
      );
    }
  } else {
    for (const c of companies) {
      const priceStr = c.price != null ? `₹${Number(c.price).toFixed(2)}` : "N/A";
      const statusStr = c.status ? `\`${c.status}\`` : "`WATCH`";
      lines.push(`• *${c.short_symbol || c.symbol}* (${c.name || ""}) — ${priceStr} | ${statusStr}`);
    }
  }

  lines.push("", `Use \`/stock <symbol>\` (e.g. \`/stock ${sampleStock}\`) to view full intelligence.`);
  return lines.join("\n");
}

export function renderPharmaCdmoSchemeCard(snapshot, isStale = false) {
  const banner = staleBanner(isStale, snapshot?.generated_at);
  const meta = getPharmaCdmoMeta(snapshot);
  const stocks = meta?.stocks || {};
  const green = [];
  const yellow = [];
  for (const [ticker, s] of Object.entries(stocks)) {
    const peNote = s.ttm_pe_note || s.ttm_pe || "N/A";
    const peStr = s.valuation ? `${peNote} (${s.valuation})` : String(peNote);
    const line = `• *${ticker}* (${s.segment || "CDMO"}) — PE ${peStr} | Guid: ${s.guidance || "N/A"}`;
    if (String(s.tier || "").toUpperCase() === "YELLOW") yellow.push(line);
    else green.push(line);
  }
  if (green.length === 0 && yellow.length === 0) {
    return (
      `${banner}💊 *PHARMA CDMO, CRDMO & CMO* (\`pharma_cdmo\`)\n\n` +
      `The latest snapshot does not include \`pharma_cdmo_meta\` yet. Please check back after the next memory refresh.\n\n` +
      `Fast commands: \`/moat SYMBOL\` | \`/timeline\` | \`/blockers\``
    );
  }
  const excludedCount = (meta?.excluded_orange_watchlist || []).length;
  return [
    `${banner}💊 *PHARMA CDMO, CRDMO & CMO* (\`pharma_cdmo\`)`,
    `Active Universe: ${green.length + yellow.length} stocks (${green.length} GREEN, ${yellow.length} YELLOW) | Excluded ORANGE: ${excludedCount}`,
    "",
    `🟢 *GREEN — Concentrate (${green.length})*`,
    ...green,
    "",
    `🟡 *YELLOW — Watch (${yellow.length})*`,
    ...yellow,
    "",
    "Fast commands: `/moat SYMBOL` | `/timeline` | `/blockers`",
  ].join("\n");
}

export function renderSchemesCard(snapshot, isStale = false, schemeId = null) {
  const normSid = (schemeId || "").trim().toLowerCase();
  if (normSid === "pharma_cdmo") {
    return renderPharmaCdmoSchemeCard(snapshot, isStale);
  }
  const banner = staleBanner(isStale, snapshot?.generated_at);
  return (
    `${banner}📊 *SCHEMES — SUPPORTED POLICY SCHEMES*\n\n` +
    `*Select Scheme*\n` +
    `Choose an authorized scheme below to activate:\n\n` +
    `• 🌱 *GOBARdhan (Galvanizing Organic Bio-Agro Resources Dhan)* (\`gobardhan\`)\n` +
    `• 🌊 *Samudra Manthan (National Offshore Exploration Scheme)* (\`samudra_manthan\`)\n` +
    `• 💊 *Pharma CDMO, CRDMO & CMO* (\`pharma_cdmo\`)\n\n` +
    `Tap a scheme button below or type \`/switch <scheme_id>\`:`
  );
}

export function renderSchemesSelectMenu(licensedSchemes = ["gobardhan", "samudra_manthan", "pharma_cdmo"]) {
  const lines = [
    "📊 *SCHEMES — SUPPORTED POLICY SCHEMES*",
    "",
    "*Select Scheme*",
    "Choose an authorized scheme below to activate:",
    "",
  ];
  if (licensedSchemes.includes("gobardhan")) {
    lines.push("• 🌱 *GOBARdhan (Galvanizing Organic Bio-Agro Resources Dhan)* (`gobardhan`)");
  }
  if (licensedSchemes.includes("samudra_manthan")) {
    lines.push("• 🌊 *Samudra Manthan (National Offshore Exploration Scheme)* (`samudra_manthan`)");
  }
  if (licensedSchemes.includes("pharma_cdmo")) {
    lines.push("• 💊 *Pharma CDMO, CRDMO & CMO* (`pharma_cdmo`)");
  }
  lines.push("", "Tap a scheme button below or type `/switch <scheme_id>`:");
  return lines.join("\n");
}

export function getSchemesInlineKeyboard(licensedSchemes = ["gobardhan", "samudra_manthan", "pharma_cdmo"]) {
  const keyboard = [];
  if (licensedSchemes.includes("gobardhan")) {
    keyboard.push([{ text: "🌱 GOBARdhan", callback_data: "scheme_select:gobardhan" }]);
  }
  if (licensedSchemes.includes("samudra_manthan")) {
    keyboard.push([{ text: "🌊 Samudra Manthan", callback_data: "scheme_select:samudra_manthan" }]);
  }
  if (licensedSchemes.includes("pharma_cdmo")) {
    keyboard.push([{ text: "💊 Pharma CDMO", callback_data: "scheme_select:pharma_cdmo" }]);
  }
  return { inline_keyboard: keyboard };
}

export function renderSchemeHeaderMenu(schemeId, switched = false) {
  const sid = (schemeId || "gobardhan").trim().toLowerCase();
  const isSam = sid.includes("samudra");
  const isPharma = sid === "pharma_cdmo";
  const lines = [];
  if (switched) {
    lines.push("🔄 *Active Scheme Switched*", "");
  }
  if (isPharma) {
    lines.push(
      "💊 *PHARMA CDMO, CRDMO & CMO*",
      "*Focus:* Peptides, ADCs, Oligos, GLP-1, USFDA & China+1",
      "_Isolated intelligence covering Indian CDMO, CRDMO, and CMO compounders alongside regulatory, capex, trade-deal, and BIOSECURE catalysts._"
    );
  } else if (isSam) {
    lines.push(
      "🌊 *SAMUDRA MANTHAN (NATIONAL OFFSHORE EXPLORATION SCHEME)*",
      "*Focus:* Offshore / Deepwater / Ultra-Deepwater E&P",
      "_Government umbrella initiative covering deepwater and ultra-deepwater oil and gas exploration, OALP block development, seismic surveys, and offshore drilling._"
    );
  } else if (sid === "gobardhan") {
    lines.push(
      "🌱 *GOBARDHAN (GALVANIZING ORGANIC BIO-AGRO RESOURCES DHAN)*",
      "*Focus:* Bio-energy / CBG / SATAT",
      "_Government umbrella initiative covering CBG, Bio-CNG, SATAT, and organic bio-fertilizer commercialization._"
    );
  } else {
    lines.push(`📌 *${sid.replace(/_/g, " ").toUpperCase()}*`, "Watchlist, valuations, news, timeline and on-demand research.");
  }
  lines.push("", "Select an intelligence action below:");
  return lines.join("\n");
}

export function getSchemeInlineKeyboard(schemeId, isAdmin = false) {
  const sid = (schemeId || "gobardhan").trim().toLowerCase();
  const rows = [
    [
      { text: "📋 WATCHLIST", callback_data: `scheme_action:watchlist:${sid}` },
      { text: "📊 VALUATION", callback_data: "/val" }
    ],
    [
      { text: "🧠 RESEARCH", callback_data: `scheme_action:research:${sid}` },
      { text: "📰 INTELLIGENCE", callback_data: `scheme_action:intelligence:${sid}` }
    ],
    [
      { text: "📊 SNAPSHOT", callback_data: `scheme_action:snapshot:${sid}` },
      { text: "🔄 SWITCH SCHEME", callback_data: "scheme_action:switch_scheme" }
    ]
  ];
  if (sid === "pharma_cdmo") {
    rows.push([
      { text: "📅 TIMELINE", callback_data: "/timeline" },
      { text: "🟡 BLOCKERS", callback_data: "/blockers" }
    ]);
  }
  if (isAdmin) {
    rows.push([{ text: "👑 Admin Console & Subscriptions", callback_data: "admin:menu" }]);
  }
  return {
    inline_keyboard: rows
  };
}

export function getBackAndSwitchKeyboard(schemeId = "gobardhan", isAdmin = false) {
  const sid = (schemeId || "gobardhan").trim().toLowerCase();
  const rows = [
    [
      { text: "⬅️ Back", callback_data: `scheme_action:menu:${sid}` },
      { text: "🔄 Switch Scheme", callback_data: "scheme_action:switch_scheme" }
    ]
  ];
  if (isAdmin) {
    rows.push([{ text: "👑 Admin Console & Subscriptions", callback_data: "admin:menu" }]);
  }
  return {
    inline_keyboard: rows
  };
}

export function renderPerformanceCard(snapshot, isStale = false) {
  const banner = staleBanner(isStale, snapshot?.generated_at);
  const p = snapshot?.performance || {};

  return (
    `${banner}📈 *Forward Performance Analytics*\n\n` +
    `• Sample Status: \`${p.sample_status || "INITIALIZING"}\`\n` +
    `• Total Setups Tracked: ${p.total_setups != null ? p.total_setups : "N/A"}\n` +
    `• Realized Win Rate: ${p.win_rate != null ? p.win_rate + "%" : "N/A (insufficient completed sample)"}\n` +
    `• Profit Factor: ${p.profit_factor != null ? p.profit_factor : "N/A"}\n` +
    `• Average MFE: ${p.avg_mfe != null ? "+" + p.avg_mfe + "%" : "N/A"}\n` +
    `• Average MAE: ${p.avg_mae != null ? p.avg_mae + "%" : "N/A"}\n\n` +
    `_Updated daily via automated forward outcome tracking._`
  );
}

export function renderBenchmarkCard(snapshot, isStale = false) {
  const banner = staleBanner(isStale, snapshot?.generated_at);
  const b = snapshot?.benchmark || {};

  return (
    `${banner}🎯 *Benchmark Performance (vs Nifty 50)*\n\n` +
    `• Nifty 50 Trend: ${b.nifty_trend || "Neutral"}\n` +
    `• Strategy Alpha: ${b.alpha != null ? b.alpha + "%" : "N/A"}\n` +
    `• Beta vs Nifty: ${b.beta != null ? b.beta : "1.00"}\n` +
    `• Correlation: ${b.correlation != null ? b.correlation : "Low"}\n\n` +
    `_Performance is benchmarked against Nifty 50 index swings._`
  );
}

export function renderStartMenu(isAdmin = false) {
  let menu = (
    `🤖 *SCHEME-INTEL TERMINAL*\n\n` +
    `📊 *Intelligence Terminal*\n\n` +
    `*Quick Commands:*\n` +
    `• /schemes — Select and switch intelligence scheme\n` +
    `• /stock <symbol> — Full stock intelligence card\n` +
    `• /val <symbol> — Valuation and fundamentals\n` +
    `• /watchlist — Monitored companies\n` +
    `• /help — Command guide\n\n` +
    `*Deep Research:*\n` +
    `• /research <question> — Deep async investigation`
  );

  if (isAdmin) {
    menu += (
      `\n\n*Administrator Controls:*\n` +
      `• /admin — Platform console & metrics\n` +
      `• /admin users — User subscriptions & plan tracking\n` +
      `• /admin subs — Scheme-level subscription breakdown\n` +
      `• /admin genkey — Generate authorization keys`
    );
  }

  return menu;
}

export function getStartInlineKeyboard(activeScheme = "gobardhan", isAdmin = false) {
  const sid = (activeScheme || "gobardhan").trim().toLowerCase();
  const rows = [
    [{ text: "📊 SCHEMES", callback_data: "/schemes" }],
    [
      { text: "📋 WATCHLIST", callback_data: `scheme_action:watchlist:${sid}` },
      { text: "📊 VALUATION", callback_data: "/val" }
    ],
    [
      { text: "🧠 RESEARCH", callback_data: `scheme_action:research:${sid}` },
      { text: "📰 INTELLIGENCE", callback_data: `scheme_action:intelligence:${sid}` }
    ],
  ];

  if (isAdmin) {
    rows.push([
      { text: "👑 Admin Console & Subscriptions", callback_data: "admin:menu" }
    ]);
  }

  return {
    inline_keyboard: rows
  };
}

export function renderHelpMenu(isAdmin = false) {
  let menu = (
    `📖 *Scheme-Intel Terminal Commands*\n\n` +
    `*Quick Commands:*\n` +
    `• \`/schemes\` — Select and switch intelligence scheme\n` +
    `• \`/stock <symbol>\` — Full stock intelligence card (e.g. \`/stock GAIL\`, \`/stock ONGC\`)\n` +
    `• \`/val <symbol>\` — Valuation and fundamentals\n` +
    `• \`/watchlist\` — Monitored scheme watchlist stocks\n` +
    `• \`/help\` — Command guide\n\n` +
    `*Authorization & Payments:*\n` +
    `• \`/activate <key>\` — Unlock account with authorization key\n` +
    `• \`/purchase\` — Browse subscription packages\n` +
    `• \`/status\` — View active scheme entitlements\n\n` +
    `*Deep Research & Analysis:*\n` +
    `• \`/research <question>\` — Asynchronous deep policy research\n` +
    `• Natural language questions (e.g. _Compare ONGC and OIL_)`
  );

  if (isAdmin) {
    menu += (
      `\n\n*Administrator Commands:*\n` +
      `• \`/admin\` — Platform dashboard & subscription analytics\n` +
      `• \`/admin users\` — View Telegram subscribers, active schemes & plans\n` +
      `• \`/admin subs\` — Aggregated subscriber count by scheme\n` +
      `• \`/admin keys\` — View active access keys and usage counters\n` +
      `• \`/admin genkey <scheme> [days] [max_uses]\` — Generate authorization key\n` +
      `• \`/admin revoke <prefix>\` — Revoke access key`
    );
  }

  return menu;
}

// ============================================================================
// COMMERCIAL ENTITLEMENT & PAYMENT CARD RENDERERS
// ============================================================================

export function renderLockedStartMenu() {
  return (
    `🔐 *SCHEME INTEL*\n\n` +
    `Welcome to Scheme Intel.\n\n` +
    `Your account is currently locked.\n\n` +
    `Enter an authorization key to unlock your account.`
  );
}

export function getLockedStartKeyboard() {
  return {
    inline_keyboard: [
      [{ text: "🔑 Enter Access Key", callback_data: "action:enter_key" }],
      [{ text: "🛒 Purchase Access", callback_data: "action:purchase_menu" }],
      [{ text: "📋 Available Schemes", callback_data: "action:available_schemes" }],
    ],
  };
}

export function renderSchemeLockedCard(schemeId = "") {
  return (
    `🔒 *SCHEME LOCKED*\n\n` +
    `You do not have access to this scheme.`
  );
}

export function getSchemeLockedKeyboard(schemeId = "") {
  return {
    inline_keyboard: [
      [
        { text: "🛒 Unlock", callback_data: `action:buy_scheme:${schemeId}` },
        { text: "← Back", callback_data: "/schemes" },
      ],
    ],
  };
}

export function renderStockRestrictedCard(symbol, allowedSchemes = []) {
  const schemeIcons = {
    gobardhan: "🌱 GOBARdhan",
    samudra_manthan: "🌊 Samudra Manthan",
    pharma_cdmo: "💊 Pharma CDMO",
    green_hydrogen: "⚡ Green Hydrogen",
    solar_mission: "☀️ Solar Mission",
  };

  const allowedList = allowedSchemes.length > 0
    ? allowedSchemes.map((s) => schemeIcons[s.toLowerCase()] || `• ${s}`).join("\n")
    : "_No active schemes_";

  return (
    `🔒 *ACCESS RESTRICTED*\n\n` +
    `*${symbol.toUpperCase()}* belongs to a scheme you are not authorized to access.\n\n` +
    `You can access:\n${allowedList}`
  );
}

export function getStockRestrictedKeyboard() {
  return {
    inline_keyboard: [
      [
        { text: "🛒 Purchase Access", callback_data: "action:purchase_menu" },
        { text: "📋 Available Schemes", callback_data: "action:available_schemes" },
      ],
    ],
  };
}

export function renderAvailableSchemesMenu(allSchemes = [], allowedSchemes = []) {
  const allowedSet = new Set((allowedSchemes || []).map((s) => s.trim().toLowerCase()));
  const schemeIcons = {
    gobardhan: "🌱",
    samudra_manthan: "🌊",
    green_hydrogen: "⚡",
    solar_mission: "☀️",
  };

  const lines = (allSchemes || []).map((s) => {
    const sid = s.scheme_id.trim().toLowerCase();
    const icon = schemeIcons[sid] || "📌";
    const status = allowedSet.has(sid) ? "✅ You have access" : "🔒 Locked";
    return `${icon} *${s.name}*\n${status}\n`;
  });

  return `📋 *AVAILABLE SCHEMES*\n\n${lines.join("\n")}`;
}

export function getAvailableSchemesKeyboard(allSchemes = [], allowedSchemes = [], isAdmin = false) {
  const allowedSet = new Set((allowedSchemes || []).map((s) => s.trim().toLowerCase()));
  const rows = [];

  for (const s of allSchemes || []) {
    const sid = s.scheme_id.trim().toLowerCase();
    if (allowedSet.has(sid)) {
      rows.push([{ text: `Open ${s.name}`, callback_data: `scheme_select:${sid}` }]);
    } else {
      rows.push([{ text: `Unlock ${s.name}`, callback_data: `action:buy_scheme:${sid}` }]);
    }
  }

  rows.push([{ text: "🔑 Enter Key", callback_data: "action:enter_key" }]);

  if (isAdmin) {
    rows.push([{ text: "👑 Admin Console & Subscriptions", callback_data: "admin:menu" }]);
  }

  return { inline_keyboard: rows };
}

export function renderPurchaseMenu(products = []) {
  const schemeIcons = {
    GOBARDHAN: "🌱",
    SAMUDRA: "🌊",
    ALL_ACCESS: "🌱🌊",
  };

  let header = "🛒 *PURCHASE ACCESS*\n\nChoose a package:\n\n";
  const items = products.map((p) => {
    const code = p.product_code.toUpperCase();
    let icon = "🌱";
    if (code.includes("SAMUDRA")) icon = "🌊";
    if (code.includes("ALL")) icon = "🌱🌊";

    const period = p.duration_days >= 365 ? "year" : "month";
    const formattedPrice = Number(p.price_inr).toLocaleString("en-IN");
    return `${icon} *${p.name}*\n₹${formattedPrice} / ${period}\n`;
  });

  return header + items.join("\n");
}

export function getPurchaseKeyboard(products = []) {
  const rows = [];
  for (const p of products || []) {
    const label = `${p.name} (₹${Number(p.price_inr).toLocaleString("en-IN")})`;
    rows.push([{ text: label, callback_data: `action:buy_product:${p.product_code}` }]);
  }
  rows.push([
    { text: "🔑 Have a Key?", callback_data: "action:enter_key" },
    { text: "📋 Schemes", callback_data: "action:available_schemes" },
  ]);
  return { inline_keyboard: rows };
}

export function renderOrderPaymentCard(order, product) {
  const formattedPrice = Number(order.amount).toLocaleString("en-IN");
  return (
    `💳 *PAYMENT*\n\n` +
    `*Package:*\n${product.name}\n\n` +
    `*Amount:*\n₹${formattedPrice}\n\n` +
    `*Order:*\n\`${order.order_code}\``
  );
}

export function getOrderPaymentKeyboard(paymentUrl, orderCode) {
  return {
    inline_keyboard: [
      [{ text: "💳 PAY NOW", url: paymentUrl || "https://rzp.io" }],
      [{ text: "🔄 Check Status", callback_data: `action:check_order:${orderCode}` }],
      [{ text: "← Back to Packages", callback_data: "action:purchase_menu" }],
    ],
  };
}

export function renderAccessExpiredCard(schemeName = "GOBARdhan", expiryDate = null) {
  const dateStr = expiryDate
    ? new Date(expiryDate).toLocaleDateString("en-GB", { day: "2-digit", month: "long", year: "numeric" })
    : "Recently";

  return (
    `⏳ *ACCESS EXPIRED*\n\n` +
    `Your access to *${schemeName}* expired on:\n\n` +
    `${dateStr}\n\n` +
    `Please renew your subscription or enter a new authorization key.`
  );
}

export function getAccessExpiredKeyboard(schemeId = "gobardhan") {
  return {
    inline_keyboard: [
      [
        { text: "🔄 Renew Access", callback_data: `action:buy_scheme:${schemeId}` },
        { text: "🔑 Enter Key", callback_data: "action:enter_key" },
      ],
    ],
  };
}

export function renderActivationSuccessCard(grantedSchemes = [], expiresAt = null) {
  const schemeIcons = {
    gobardhan: "🌱 GOBARdhan",
    samudra_manthan: "🌊 Samudra Manthan",
    pharma_cdmo: "💊 Pharma CDMO",
    green_hydrogen: "⚡ Green Hydrogen",
    solar_mission: "☀️ Solar Mission",
  };

  const schemeLines = grantedSchemes.length > 0
    ? grantedSchemes.map((s) => schemeIcons[s.toLowerCase()] || `• ${s}`).join("\n")
    : "🌱 GOBARdhan";

  const dateStr = expiresAt
    ? new Date(expiresAt).toLocaleDateString("en-GB", { day: "2-digit", month: "long", year: "numeric" })
    : "Ongoing";

  return (
    `🎉 *CONGRATULATIONS!*\n\n` +
    `You are now authorized for:\n\n` +
    `${schemeLines}\n\n` +
    `*Access valid until:*\n${dateStr}`
  );
}

export function getActivationSuccessKeyboard(grantedSchemes = []) {
  const rows = [];
  for (const s of grantedSchemes) {
    const sid = s.toLowerCase();
    const title =
      sid === "samudra_manthan"
        ? "🌊 Samudra Manthan"
        : (sid === "pharma_cdmo" ? "💊 Pharma CDMO" : "🌱 GOBARdhan");
    rows.push([{ text: title, callback_data: `scheme_select:${sid}` }]);
  }
  rows.push([{ text: "📋 My Access", callback_data: "my_access" }]);
  return { inline_keyboard: rows };
}

function getPharmaCdmoMeta(snapshot) {
  return snapshot?.schemes?.pharma_cdmo?.pharma_cdmo_meta || null;
}

export function renderMoatCard(snapshot, symbol) {
  const meta = getPharmaCdmoMeta(snapshot);
  if (!meta || !meta.stocks) {
    return "💊 *Pharma CDMO Memory Pending*\n\nThe latest snapshot does not include `pharma_cdmo_meta` yet. Please check back after the next memory refresh.";
  }

  const raw = String(symbol || "").trim();
  if (!raw) {
    return "Usage: `/moat <SYMBOL>` (e.g. `/moat BLUEJET`, `/moat DIVISLAB`, `/moat SENORES`).";
  }

  const ticker = raw.toUpperCase().split(".")[0];
  const stock = meta.stocks[ticker];
  if (!stock) {
    const excluded = (meta.excluded_orange_watchlist || []).find(
      (ex) => String(ex.name || "").toLowerCase() === raw.toLowerCase()
    );
    if (excluded) {
      return `🟠 *${excluded.name}* — EXCLUDED (ORANGE tier)\nReason: ${excluded.reason || "Rejected from active setups."}`;
    }
    return `Symbol \`${ticker}\` not found in \`pharma_cdmo\` memory. Use \`/scheme pharma_cdmo\` to view the 14 active stocks.`;
  }

  const tier = String(stock.tier || "").toUpperCase();
  const icon = tier === "GREEN" ? "🟢" : "🟡";
  const peNote = stock.ttm_pe_note || stock.ttm_pe || "N/A";
  const peStr = stock.valuation ? `${peNote} (${stock.valuation})` : String(peNote);
  const lines = [
    `${icon} *${ticker} — ${stock.name}* (${stock.segment || "CDMO"})`,
    `*Tier:* ${tier} (${stock.action || (tier === "GREEN" ? "Concentrate" : "Watch")})`,
    `*P/E:* ${peStr} | *ROCE:* ${stock.roce ?? "N/A"}% | *Guidance:* ${stock.guidance || "N/A"}`,
    `*Niches:* ${stock.niches || "N/A"}${stock.niches_detail ? ` (${stock.niches_detail})` : ""}`,
    `*USFDA / Reg:* ${stock.usfda_status || "N/A"}`,
    `*KSM Risk:* ${stock.ksm_risk || "N/A"}`,
    `*Concentration / Key Risks:* ${stock.concentration_risk || "None flagged"}`,
  ];
  if (tier === "YELLOW" && stock.upgrade_blocker) {
    lines.push(`*Yellow Blocker:* ${stock.upgrade_blocker}`);
  }
  return lines.join("\n");
}

export function renderTimelineCard(snapshot, referenceDate = new Date()) {
  const meta = getPharmaCdmoMeta(snapshot);
  const events = meta?.timeline_events;
  if (!meta || !Array.isArray(events)) {
    return "📅 *Pharma CDMO Timeline Pending*\n\nThe latest snapshot does not include `pharma_cdmo_meta` yet. Please check back after the next memory refresh.";
  }

  const months = new Set();
  let y = referenceDate.getUTCFullYear();
  let m = referenceDate.getUTCMonth() + 1;
  for (let i = 0; i < 3; i++) {
    months.add(`${String(y).padStart(4, "0")}-${String(m).padStart(2, "0")}`);
    m += 1;
    if (m > 12) {
      m = 1;
      y += 1;
    }
  }

  const filtered = events.filter((e) => months.has(String(e.month || "").trim()));
  const lines = ["📅 *PHARMA CDMO CATALYST TIMELINE (Current + Next 2 Months)*", ""];
  if (filtered.length === 0) {
    lines.push("No scheduled catalysts found in this window.");
    return lines.join("\n");
  }

  for (const entry of filtered) {
    const q = entry.fiscal_quarter ? ` (${entry.fiscal_quarter})` : "";
    lines.push(`*${entry.month}${q}*`);
    for (const ev of entry.events || []) {
      lines.push(`• ${ev}`);
    }
    lines.push("");
  }
  return lines.join("\n").trim();
}

export function renderBlockersCard(snapshot) {
  const meta = getPharmaCdmoMeta(snapshot);
  if (!meta || !meta.stocks) {
    return "🟡 *Pharma CDMO Blockers Pending*\n\nThe latest snapshot does not include `pharma_cdmo_meta` yet. Please check back after the next memory refresh.";
  }

  const yellowEntries = Object.entries(meta.stocks).filter(
    ([, s]) => String(s.tier || "").toUpperCase() === "YELLOW"
  );
  const lines = [`🟡 *PHARMA CDMO — YELLOW WATCH UPGRADE BLOCKERS (${yellowEntries.length})*`, ""];
  for (const [ticker, s] of yellowEntries) {
    lines.push(`• *${ticker}* (${s.name}): ${s.upgrade_blocker || "Pending confirmation"}`);
  }
  return lines.join("\n");
}

