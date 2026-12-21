import { scopeCompanyToScheme } from "./authorization.js";

const ticker = (value) => String(value || "").trim().toUpperCase().replace(/\.(NS|BO)$/, "");
const label = (value, limit = 130) => String(value ?? "").replace(/[\r\n\t]+/g, " ").trim()
  .slice(0, limit).replace(/[\\_*\x60[\]]/g, "\\$&");
const finite = (value) => typeof value === "number" && Number.isFinite(value);
const amount = (value, suffix = "") => finite(value) ? value.toLocaleString("en-IN", { maximumFractionDigits: 2 }) + suffix : "Not available";
const rupees = (value) => finite(value) ? `₹${amount(value)}` : "Not available";
const allowLink = (value) => {
  if (typeof value !== "string" || value.length > 900 || /\s/.test(value)) return null;
  try {
    const parsed = new URL(value);
    return parsed.protocol === "https:" && !parsed.username && !parsed.password ? parsed.href.replace(/\(/g, "%28").replace(/\)/g, "%29") : null;
  } catch { return null; }
};
const cite = (value, text) => {
  const href = allowLink(value);
  return href ? `[${label(text)}](${href})` : label(text);
};
const signed = (value, suffix) => finite(value) ? (value > 0 ? "+" : "") + amount(value, suffix) : "Not available";
const array = (value) => Array.isArray(value) ? value : [];

export function findResearchCompany(companies, ...candidates) {
  const values = candidates.map(ticker).filter(Boolean);
  for (const value of values) {
    const direct = Object.hasOwn(companies || {}, value) ? companies[value] : null;
    if (direct) return direct;
  }
  return Object.values(companies || {}).find((company) => company &&
    values.some((candidate) => ticker(company.symbol) === candidate || ticker(company.name) === candidate ||
      array(company.aliases).some((alias) => ticker(alias) === candidate)));
}

export function renderResearchCard(company, { valuationOnly = false, stale = false, now = new Date(), newsSnapshotAt, intake, theme } = {}) {
  const market = company.market || {};
  const fin = company.fundamentals || {};
  const m = [
    `*${label(ticker(company.symbol))} · ${valuationOnly ? "Valuation" : "Company Research"}*`,
    label(company.name || company.symbol),
    `Sector: ${label(company.sector || "Not available")}`,
    (company.pharma_profile?.segment || company.segment) ? `Segment: ${label(company.pharma_profile?.segment || company.segment)}` : "",
    stale ? "⚠️ Snapshot is stale. Check the dates below." : "",
    market.status === "STALE" ? "⚠️ Last market observation is stale." : "",
    "",
    "*Market context*",
    `Price: ${rupees(market.price)} | Change: ${signed(market.change_pct, "%")}`,
    `Benchmark: ${signed(market.benchmark_change_pct, "%")} | Relative: ${signed(market.relative_change_pp, " pp")}`,
    `Volume: ${amount(market.volume)} | Volume ratio: ${amount(market.volume_ratio, "×")}`,
    `Market as of: ${label(market.as_of || "Not available")}`,
    "",
    "*Valuation and quality*",
    `Trailing P/E: ${amount(fin.trailing_pe, "×")} | Industry P/E: ${amount(fin.industry_pe, "×")}`,
    `Peer median P/E: ${amount(fin.peer_median_pe, "×")} | P/E change (30d): ${signed(fin.pe_change_30d_pct, "%")}`,
    `ROCE: ${amount(fin.roce, "%")} | ROE: ${amount(fin.roe, "%")}`,
  ];
  if (fin.memory_status === "RETAINED_OR_IMPORTED") m.push("Financial refresh unavailable; showing dated saved or imported results.");
  if (finite(fin.ttm_eps)) m.push(`TTM diluted EPS (${label(fin.ttm_period || "undated")}): ${rupees(fin.ttm_eps)}`);
  for (const membership of array(company.schemes)) {
    if (membership.historical_only) m.push(`Historical theme exposure: ${cite(membership.evidence_url, membership.rationale || membership.name || "See disclosure")}`);
  }
  if (fin.comparability_warning) m.push(label(fin.comparability_warning, 170));
  if (company.industry) m.push(`Industry: ${label(company.industry)}`);
  if (fin.ttm_eps != null && fin.ttm_eps <= 0) m.push("Trailing P/E is not meaningful when trailing earnings per share are zero or negative.");
  if (fin.peer_basis) m.push(`Peer group: ${label(fin.peer_basis)}`);
  if (fin.relative_valuation) m.push(`Relative valuation: ${label(fin.relative_valuation)}`);
  if (company.quality) m.push(`Business quality: ${amount(company.quality.score, "/10")} (${amount(company.quality.coverage_pct, "%")} coverage)`);
  const q = array(fin.quarterly).slice(0, 3);
  if (q.length) {
    m.push("", "*Quarterly results (revenue / EBITDA / PAT)*");
    for (const row of q) {
      if (!row) continue;
      const units = row.unit || fin.quarterly_unit || fin.currency;
      m.push(`• ${label(row.period || "Undated")}: ${amount(row.revenue)} / ${amount(row.ebitda)} / ${amount(row.pat)}${units ? ` (${label(units)})` : ""}`);
    }
  } else m.push("Quarterly results: Not available");
  const cash = fin.cash_flow;
  if (cash && [cash.cfo, cash.pat, cash.cfo_pat].some(finite)) {
    const units = cash.unit || fin.cash_flow_unit || fin.currency;
    m.push(`Cash flow ${label(cash.period || "period not available")}: CFO ${amount(cash.cfo)} | PAT ${amount(cash.pat)}${units ? ` (${label(units)})` : ""} | CFO/PAT ${amount(cash.cfo_pat, "×")}`);
  } else m.push("Cash flow: Not available");
  if (finite(fin.observed_pe_median)) {
    m.push(`Observed median P/E: ${amount(fin.observed_pe_median, "×")} (${amount(fin.observed_pe_count)} observations)`);
  }
  const annual = array(fin.annual)[0];
  if (annual) {
    m.push(`Annual YoY (${cite(annual.source_url, annual.period || "undated")}): revenue ${signed(annual.yoy?.revenue, "%")} · EBITDA ${signed(annual.yoy?.ebitda, "%")} · PAT ${signed(annual.yoy?.pat, "%")} · EPS ${signed(annual.yoy?.diluted_eps, "%")}`);
  }
  const current = q[0];
  if (current && [current.ebitda_margin_pct, current.pat_margin_pct, fin.debt_to_equity].some(finite)) {
    m.push(`EBITDA margin: ${amount(current.ebitda_margin_pct, "%")} | PAT margin: ${amount(current.pat_margin_pct, "%")} | Debt/equity: ${amount(fin.debt_to_equity, "×")}`);
  }
  if (current) m.push(`QoQ / YoY: revenue ${signed(current.qoq?.revenue, "%")} / ${signed(current.yoy?.revenue, "%")}; EBITDA ${signed(current.qoq?.ebitda, "%")} / ${signed(current.yoy?.ebitda, "%")}; PAT ${signed(current.qoq?.pat, "%")} / ${signed(current.yoy?.pat, "%")}`);
  const positions = array(company.shareholding)[0];
  if (positions) {
    const snap = (field, name) => {
      const shift = positions.qoq_pp?.[field];
      return `${name} ${amount(positions[field], "%")}${finite(shift) ? " (" + signed(shift, " pp QoQ") + ")" : ""}`;
    };
    m.push(`Shareholding (${cite(positions.url, positions.date || "undated")}): ${snap("promoter_pct", "Promoter")} | ${snap("fii_pct", "FII/FPI")} | ${snap("dii_pct", "DII")} | ${snap("mutual_fund_pct", "Mutual funds")}`);
    if (finite(positions.pledge_pct)) m.push(`Promoter pledge: ${snap("pledge_pct", "pledged portion")}`);
    for (const flag of array(company.ownership_flags).slice(0, 2)) {
      m.push(`⚠ ${cite(flag.url, flag.kind)}: ${signed(flag.value, " " + label(flag.unit))}`);
    }
  }
  const delivery = array(company.delivery)[0];
  if (delivery) m.push(`NSE delivery (${label(delivery.date)}): ${amount(delivery.delivery_pct, "%")} (not FII/DII activity)`);
  if (!valuationOnly) {
    const { today, recent } = newsWindow(company, now);
    const coverage = describeCoverage({ intake, stale, status: company.news_status,
      asOf: newsSnapshotAt || company.news_snapshot_at, now });
    m.push("", "*Today's News (India time)*", ...coverage.lines);
    if (today.length) m.push(...today.slice(0, 2).map(newsLine));
    else m.push(coverage.ready ? "No source-linked items were recorded for today." :
      "This snapshot has no current-day items; live coverage is not confirmed.");
    m.push("", "*Important company notes · previous 7 days*");
    const important = recent.filter(isImportantNews);
    if (important.length) m.push(...important.slice(0, 2).map(newsLine));
    else m.push(coverage.ready ? "No important company notes were recorded in this window." :
      "No important notes are available from the current snapshot; coverage is not confirmed.");
    m.push(`Read the full window: /news ${label(ticker(company.symbol))}`);
    const pharma = company.pharma_profile;
    if (pharma) {
      m.push("", `*Pharma business model: ${label(pharma.segment)}*`);
      m.push(`Revenue-generating niches: ${label(array(pharma.earning_modalities).join(", ") || "Not mapped")}`);
      m.push(`Building / not yet established: ${label(array(pharma.building_modalities).join(", ") || "Not mapped")}`);
      if (pharma.capability_note) m.push(`Business focus: ${label(pharma.capability_note)}`);
      if (pharma.historical_guidance_note) m.push(`Prior research growth note (not current or issuer-verified): ${label(pharma.historical_guidance_note)}`);
      if (pharma.watch_condition) m.push(`What to verify next: ${label(pharma.watch_condition, 170)}`);
      m.push(cite(pharma.source, `Prior research notes · ${pharma.updated_on || "undated"}`));
    }
    const notes = (field, name) => {
      const values = Array.isArray(field) ? field : field ? [field] : [];
      const items = values.slice(0, 2).map((item) => typeof item === "string" ? item : item?.summary || item?.text || item?.title).filter(Boolean);
      if (items.length) m.push(`${name}: ${items.map((v) => label(v, 120)).join("; ")}`);
    };
    const guidance = array(company.guidance);
    const verified = guidance.find((r) => r.verification === "issuer_disclosure" && r.status === "IN_HORIZON" &&
      typeof r.valid_through === "string" && r.valid_through >= indiaDate(now));
    if (verified) m.push(`Issuer outlook (through ${label(verified.valid_through)}): ${cite(verified.url, verified.title || verified.summary)}`);
    else {
      const historic = guidance[0];
      if (historic) m.push(`Historical/unverified outlook: ${cite(historic.url, historic.title || historic.summary)}`);
      else if (!pharma?.historical_guidance_note) m.push("No verified current guidance in memory.");
    }
    const disclosure = array(company.guidance_disclosures)[0];
    if (disclosure) m.push(`Disclosure to review, not a forecast: ${cite(disclosure.url, disclosure.title)}`);
    const metric = array(company.sector_metrics)[0];
    if (metric) m.push(`${metric.status === "reported" ? "Reported" : "Announced, not realized"}: ${label(metric.metric)} ${amount(metric.value)} ${label(metric.unit)} (${cite(metric.url, metric.date)})`);
    const lens = array(company.sector_lenses)[0];
    if (lens) m.push(`Sector research checklist: ${label(array(lens.topics).join("; "), 200)}`);
    notes(company.risks, "Risks");
    notes(company.policy, "Recent policy or trade development");
    notes(array(company.catalysts).filter((row) => row.status === "needs_review"), "Catalysts to verify");
    const policy = array(company.policy).find((row) => row?.title || row?.summary);
    if (policy) m.push(`Policy: ${cite(policy.url, policy.title || policy.summary)}`);
    const event = array(company.events).find((row) => row?.title || row?.summary);
    if (event) m.push(`Event: ${cite(event.url, event.title || event.summary)}`);
    const schemes = array(company.schemes).slice(0, 3);
    for (const scheme of schemes) {
      if (!scheme) continue;
      m.push(`• ${cite(scheme.evidence_url, scheme.name || scheme.id || "Scheme")}${scheme.rationale ? " · " + label(scheme.rationale, 120) : ""}`);
    }

  }
  const sources = array(company.sources).map((item) => typeof item === "string" ?
    { url: item, title: "Source" } : item).filter((row) => allowLink(row?.url)).slice(0, 2);
  if (sources.length) m.push("", `Sources: ${sources.map((row) => cite(row.url, row.title || row.name || row.label || "Source")).join(" · ")}`);
  const footer = "Research only; figures may be incomplete.";
  let length = footer.length + 2;
  const bounded = [];
  // Keep whole lines (including complete Markdown links) below Telegram's cap.
  for (const line of m) {
    if (length + line.length + 1 <= 3850) {
      bounded.push(line);
      length += line.length + 1;
    }
  }
  return [...bounded, "", footer].join("\n");
}

const INDIA_DAY = new Intl.DateTimeFormat("en-CA", {
  timeZone: "Asia/Kolkata", year: "numeric", month: "2-digit", day: "2-digit",
});
const DAY_MS = 86_400_000;
const NEWS_PAGE_SIZE = 3;

export function indiaDate(now = new Date()) {
  const parts = Object.fromEntries(INDIA_DAY.formatToParts(now).map(({type, value}) => [type, value]));
  return `${parts.year}-${parts.month}-${parts.day}`;
}

export function newsWindow(company, now = new Date()) {
  const day = indiaDate(now);
  const midnight = Date.parse(`${day}T00:00:00Z`);
  const seen = new Set();
  const items = array(company.news).filter((row) => {
    if (!row || !(row.title || row.summary || row.text || row.note) || !allowLink(row.url) ||
        typeof row.date !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(row.date)) return false;
    const stamp = Date.parse(`${row.date}T00:00:00Z`);
    if (!Number.isFinite(stamp) || new Date(stamp).toISOString().slice(0, 10) !== row.date) return false;
    const age = (midnight - stamp) / DAY_MS;
    const identity = `${row.date}::${row.url}::${row.title || row.summary || row.text || row.note}`;
    if (age < 0 || age > 7 || seen.has(identity)) return false;
    seen.add(identity);
    return true;
  }).sort((a, b) => b.date.localeCompare(a.date) || Number(isImportantNews(b)) - Number(isImportantNews(a)));
  return { today: items.filter((row) => row.date === day), recent: items.filter((row) => row.date !== day) };
}

function isImportantNews(row) {
  const kind = String(row.kind || row.type || row.category || "").toLowerCase();
  return row.important === true || row.material === true || row.official === true || ["material", "high", "critical"].includes(String(row.importance || row.priority || "").toLowerCase()) ||
    /(?:result|filing|guidance|announc|ownership|company[_ -]?note|material|policy|regulatory)/.test(kind);
}

function describeCoverage({ intake, stale, status, asOf, now = new Date() } = {}) {
  const effective = stale || intake?.stale ? "STALE" : String(status || intake?.status || "UNKNOWN").toUpperCase();
  const date = new Date(asOf || intake?.generated_at || NaN);
  const lines = [];
  if (Number.isFinite(date.getTime())) lines.push(`News snapshot: ${indiaDate(date)} (India date)`);
  if (effective === "STALE") lines.push("⚠️ Intake is stale. These records are not a live coverage check.");
  else if (effective === "PARTIAL") lines.push("⚠️ Intake is partial or uses fallback sources; some reports may be missing.");
  else if (effective !== "READY") lines.push("⚠️ Live source coverage is not confirmed for this snapshot.");
  return { ready: effective === "READY", lines };
}

function newsLine(row) {
  const kind = String(row.source_kind || row.kind || row.type || row.category || "");
  const category = /fallback/i.test(kind) ? "Fallback report" :
    row.official ? "Official filing" : /platform|exchange|regulator|official|releases?/i.test(kind) ?
      kind.replace(/_/g, " ") : row.label || kind.replace(/_/g, " ");
  const title = row.title || row.summary || row.text || row.note;
  const context = [category, row.source].filter(Boolean).map((value) => label(value, 35)).join(" · ");
  return `• ${label(row.date)}${context ? " · " + context : ""} · ${cite(row.url, title)}`;
}

function fitLines(lines, limit = 3850) {
  let length = 0;
  return lines.filter((line) => {
    if (length + line.length + 1 > limit) return false;
    length += line.length + 1;
    return true;
  }).join("\n");
}

export function renderCompanyNews(company, page = 1, now = new Date(), { intake, stale, theme } = {}) {
  const { today, recent } = newsWindow(company, now);
  const rows = [...today, ...recent];
  const pages = Math.max(1, Math.ceil(rows.length / NEWS_PAGE_SIZE));
  const current = Math.min(pages, Math.max(1, Number.parseInt(page, 10) || 1));
  const start = (current - 1) * NEWS_PAGE_SIZE;
  const visible = rows.slice(start, start + NEWS_PAGE_SIZE);
  const coverage = describeCoverage({ intake, stale, status: company.news_status, asOf: company.news_snapshot_at, now });
  const lines = [`*${label(ticker(company.symbol))} · Company news and notes*`,
    `Page ${current} of ${pages} · India time`, ...(theme ? [`Research theme: ${label(theme)}`] : []), ...coverage.lines];
  if (!rows.length) lines.push(coverage.ready ? "No source-linked items were recorded for today or the previous seven days." :
    "No items are available from this snapshot for today or the previous seven days; live coverage is not confirmed.");
  let heading;
  for (const row of visible) {
    const next = today.includes(row) ? "Today's News" : "Previous 7 days";
    if (next !== heading) {
      lines.push("", `*${next}*`);
      heading = next;
    }
    lines.push(newsLine(row));
  }
  return { text: fitLines(lines), current, pages };
}

export function getStockResearchKeyboard(symbol, back, page = null) {
  const code = ticker(symbol);
  if (!/^[A-Z0-9][A-Z0-9&.-]{0,22}$/.test(code)) return back;
  const rows = [];
  if (page) {
    const controls = [];
    if (page.current > 1) controls.push({ text: "‹ Previous", callback_data: `/news ${code} ${page.current - 1}` });
    if (page.current < page.pages) controls.push({ text: "Next ›", callback_data: `/news ${code} ${page.current + 1}` });
    if (controls.length) rows.push(controls);
    rows.push([{ text: "Company facts", callback_data: `/stock ${code}` }]);
  } else {
    rows.push([{ text: "7-day news and notes", callback_data: `/news ${code}` }]);
  }
  rows.push([{ text: "Research this stock", callback_data: `/research_stock ${code}` }]);
  return { inline_keyboard: [...rows, ...array(back?.inline_keyboard)] };
}

export function renderResearchWatchlist(snapshot, schemeId, stale) {
  const selected = Object.values(snapshot.research_companies || {}).filter((company) =>
    array(company?.schemes).some((scheme) => scheme?.id?.toLowerCase() === schemeId));
  const lines = [`📋 *Scheme watchlist: ${label(schemeId)}*`];
  if (stale) lines.push("⚠️ Snapshot is stale.");
  if (!selected.length) {
    lines.push("No research records available for this scheme yet.");
  } else {
    for (const company of selected.slice(0, 25)) {
      lines.push(`• ${label(ticker(company.symbol))} — ${label(company.name || company.symbol)}`);
    }
    if (selected.length > 25) lines.push(`…and ${selected.length - 25} more.`);
  }
  return [...lines, "", "Use /stock SYMBOL for research or /val SYMBOL for valuation."].join("\n");
}



export function renderResearchSection(snapshot, schemeId, section, stale, now = new Date()) {
  const companies = Object.values(snapshot.research_companies || {}).filter((company) =>
    array(company?.schemes).some((s) => s.id === schemeId)).map((company) => scopeCompanyToScheme(company, schemeId, snapshot));
  const names = { rank: "Business quality comparison", news: "News links", timeline: "Events and policy timeline" };
  const lines = [`*${names[section]} · ${label(schemeId)}*`];
  if (section === "news") {
    const scheme = snapshot.schemes?.[schemeId];
    const coverage = describeCoverage({ intake: snapshot.intake, stale, status: scheme?.intake_status, now });
    const inScope = (row) => !row?.scheme_id || String(row.scheme_id).toLowerCase() === schemeId;
    const policyRows = newsWindow({ news: array(scheme?.policy_news).filter(inScope) }, now);
    const policy = [...policyRows.today, ...policyRows.recent];
    const policyUrls = new Set(policy.map(({ url }) => url));
    const mentions = companies.flatMap((company) => {
      const { today, recent } = newsWindow(company, now);
      return [...today, ...recent].filter((row) => inScope(row) && !policyUrls.has(row.url)).map((row) => ({
        ...row, title: `${ticker(company.symbol)}: ${row.title || row.summary || row.text || row.note}`,
      }));
    }).sort((a, b) => b.date.localeCompare(a.date));
    const empty = (group) => coverage.ready ? `No ${group} were recorded in the current seven-day view.` :
      `No ${group} are available from this snapshot; live coverage is not confirmed.`;
    lines.push(...coverage.lines, "", "*Scheme policy and official updates*",
      ...(policy.length ? policy.slice(0, 2).map(newsLine) : [empty("policy updates")]),
      "", "*Company mentions in this theme*",
      ...(mentions.length ? mentions.slice(0, 2).map(newsLine) : [empty("company mentions")]),
      "", "Use /news SYMBOL for a company's full recent window.");
    return fitLines(lines);
  }
  if (stale) lines.push("⚠️ Snapshot is stale.");
  if (section === "rank") {
    const sorted = (rows) => [...rows].sort((a, b) => (b.quality?.score ?? -1) - (a.quality?.score ?? -1));
    const display = (c) => `• ${label(ticker(c.symbol))}: ${amount(c.quality?.score, "/10")} quality · ${amount(c.fundamentals?.trailing_pe, "×")} trailing P/E`;
    if (schemeId === "pharma_cdmo") {
      for (const segment of ["CRDMO", "CDMO", "CMO", "Unclassified"]) {
        const peers = companies.filter((c) => (c.pharma_profile?.segment || "Unclassified") === segment);
        if (peers.length) lines.push(`*${segment}*`, ...sorted(peers).map(display));
      }
      if (companies.length) lines.push("Grouped by business model. Quality and valuation are separate; missing data is not a low score.");
    } else {
      const isHistorical = (c) => array(c.schemes).some((s) => s.historical_only === true);
      const ranked = sorted(companies.filter((c) => !isHistorical(c) && finite(c.quality?.score)));
      for (const c of ranked.slice(0, 10)) lines.push(display(c));
      if (!ranked.length) lines.push("No companies meet the research coverage threshold.");
      else lines.push("Quality is based on available fundamentals, not expected price performance.");
      for (const company of companies.filter(isHistorical)) {
        lines.push(`${label(ticker(company.symbol))} stays on the watchlist for reference and is excluded from this theme ranking.`);
      }
    }
    return lines.join("\n");
  }
  const policy = array(snapshot.schemes?.[schemeId]?.policy_news)
    .filter((row) => row && (!row.scheme_id || String(row.scheme_id).toLowerCase() === schemeId))
    .map((row) => ({ ...row, symbol: "Theme policy" }));
  const companyEntries = companies.flatMap((c) => [...array(c.events), ...array(c.policy)]
    .filter(Boolean).map((row) => ({ ...row, symbol: ticker(c.symbol) })));
  const dateOf = (row) => row.event_date || row.date || "";
  const titleOf = (row) => row.title || row.summary || row.text;
  const validDate = (day) => {
    if (typeof day !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(day)) return false;
    const stamp = Date.parse(`${day}T00:00:00Z`);
    return Number.isFinite(stamp) && new Date(stamp).toISOString().slice(0, 10) === day;
  };
  const seen = new Set();
  const entries = [...policy, ...companyEntries].filter((row) => titleOf(row) && allowLink(row.url) &&
    validDate(dateOf(row))).sort((a, b) =>
      dateOf(b).localeCompare(dateOf(a))).filter((row) => {
    const key = JSON.stringify([dateOf(row), allowLink(row.url)]);
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
  for (const row of entries.slice(0, 7)) lines.push(`• ${label(dateOf(row))} · ${label(row.symbol)}: ${cite(row.url, titleOf(row))}`);
  if (!entries.length) lines.push("No dated source-linked entries are available for this theme.");
  return fitLines(lines);
}
