/** Owner-only research baseline. Never attach private rows to GitHub dispatches or model prompts. */
import { getSupabaseClient } from "./supabase.js";

export function parseBaselineRequest(text) {
  const input = String(text || "").trim();
  const direct = input.match(/^\/memory(?:@[\w_]+)?(?:\s+([A-Z0-9][A-Z0-9&.-]{0,27}))?$/i);
  if (direct) return { ticker: normalized(direct[1]) };
  if (/^\/memory(?:\s|@|$)/i.test(input)) return { ticker: "" };
  const only = input.match(/^\/research(?:@[\w_]+)?\s+([A-Z0-9][A-Z0-9&.-]{0,27})$/i);
  if (only) return { ticker: normalized(only[1]), ownerDefault: true };
  const named = input.match(/^\/research(?:@[\w_]+)?\s+([A-Z0-9][A-Z0-9&.-]{0,27})\s+(.+)$/i);
  if (named && /\b(?:pdf|baseline|comparison matrix|original study)\b/i.test(named[2])) {
    return { ticker: normalized(named[1]) };
  }
  return null;
}

function normalized(value) {
  const short = String(value || "").trim().toUpperCase().replace(/\.(NS|BO)$/, "");
  return /^[A-Z0-9][A-Z0-9&-]{0,24}$/.test(short) ? short : "";
}

export function isPrivateBaselineOwner(env, auth, userId, chatId) {
  const owner = String(env?.SCHEME_INTEL_PRIVATE_OWNER_ID || "").trim();
  return /^[1-9]\d{0,19}$/.test(owner) && owner === String(userId) && owner === String(chatId) &&
    auth?.isAuthorized === true && auth?.isLocked !== true &&
    Array.isArray(auth?.allowedSchemes) && auth.allowedSchemes.includes("pharma_cdmo");
}

export async function readPrivateBaseline(env, ticker, requester, getClient = getSupabaseClient) {
  if (!isPrivateBaselineOwner(env, requester?.auth, requester?.userId, requester?.chatId) ||
      !env.SUPABASE_URL || !env.SUPABASE_SERVICE_ROLE_KEY || normalized(ticker) !== ticker) return null;
  try {
    const { data, error } = await getClient(env).rpc("scheme_intel_read_cdmo_baseline", { p_ticker: ticker });
    if (error || !Array.isArray(data) || data.length !== 1 || data[0]?.ticker !== ticker) return null;
    const row = data[0];
    return Array.isArray(row.profile?.lines) && row.profile?.source_type === "owner_uploaded_historical_unverified" ? row : null;
  } catch {
    return null;
  }
}

const tidy = (v, max = 160) => typeof v === "string" ?
  v.replace(/[\r\n\t\x00-\x1f\x7f]+/g, " ").trim().slice(0, max) : "";
const figure = (v, unit) => Number.isFinite(v) ? (Math.round(v * 100) / 100) + unit : null;

export function renderPrivateBaseline(row, company, snapshotGeneratedAt, now = new Date()) {
  const p = row.profile;
  const f = company?.fundamentals || {};
  const lines = [
    tidy(p.name) + " (" + tidy(row.ticker) + ")",
    "Private PDF baseline · " + tidy(row.as_of_label),
    tidy(p.segment) + " · PDF rank " + (Number.isSafeInteger(p.rank) ? p.rank : "n/a") + " · Page " +
      (Number.isSafeInteger(p.page) ? p.page : "n/a"),
    "Historical research notes, not live data or verified current issuer guidance.",
    p.archive_only ? "Archive only in this study import; this does not activate a watchlist ticker." : "",
    "",
    "Original matrix entry",
    ...p.lines.slice(0, 12).map(line => tidy(line, 350)),
  ];
  if (company && !p.archive_only && normalized(company.symbol) === row.ticker) {
    const q = Array.isArray(f.quarterly) ? f.quarterly[0] : null;
    const asOf = tidy(snapshotGeneratedAt);
    const metrics = [["P/E", figure(f.trailing_pe, "×")], ["ROCE", figure(f.roce, "%")],
      ["ROE", figure(f.roe, "%")], ["EBITDA margin", figure(f.ebitda_margin, "%")],
      ["PAT margin", figure(f.pat_margin, "%")]].filter(([, value]) => value)
      .map(([name, value]) => name + " " + value);
    lines.push("", "Latest saved company data" + (asOf ? " · snapshot " + asOf : ""),
      "Periods: quarter " + (tidy(q?.period) || "not available") + " · trailing earnings " + (tidy(f.ttm_period) || "not available"),
      metrics.join(" · ") || "No comparable saved measurements.");
    if (f.memory_status === "RETAINED_OR_IMPORTED") lines.push("Showing retained or imported financial history.");
    const day = now.toISOString().slice(0, 10);
    const current = (Array.isArray(company.guidance) ? company.guidance : []).find(r =>
      r?.verification === "issuer_disclosure" && r.status === "IN_HORIZON" &&
      typeof r.valid_through === "string" && r.valid_through >= day &&
      (!r.scheme_id || r.scheme_id === "pharma_cdmo"));
    if (current) {
      lines.push("Dated issuer outlook: " + tidy(current.title, 225) + " · " + tidy(current.date, 20));
      if (typeof current.url === "string" && /^https:\/\/[a-z0-9.-]+\//i.test(current.url)) lines.push(tidy(current.url, 480));
    }
    lines.push("Public-source check on demand: /research " + row.ticker + " refresh news");
  }
  return lines.join("\n").slice(0, 3700);
}
