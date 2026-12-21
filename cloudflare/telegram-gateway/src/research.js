const ticker = (value) => String(value || "").trim().toUpperCase().replace(/\.(NS|BO)$/, "");
const label = (value, limit = 130) => String(value ?? "").replace(/[\r\n\t]+/g, " ").trim()
  .slice(0, limit).replace(/[\\_*\x60[\]]/g, "\\$&");
const finite = (value) => typeof value === "number" && Number.isFinite(value);
const amount = (value, suffix = "") => finite(value) ? value.toLocaleString("en-IN", { maximumFractionDigits: 2 }) + suffix : "Not available";
const rupees = (value) => finite(value) ? `₹${amount(value)}` : "Not available";
const allowLink = (value) => {
  if (typeof value !== "string" || value.length > 300 || /[\s()]/.test(value)) return null;
  try {
    const parsed = new URL(value);
    return parsed.protocol === "https:" && !parsed.username && !parsed.password ? value : null;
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

export function renderResearchCard(company, { valuationOnly = false, stale = false } = {}) {
  const market = company.market || {};
  const fin = company.fundamentals || {};
  const m = [
    `*${label(ticker(company.symbol))} · ${valuationOnly ? "Valuation" : "Company Research"}*`,
    label(company.name || company.symbol),
    company.sector ? `Sector: ${label(company.sector)}` : "",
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
  const current = q[0];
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
  const scenarios = Object.entries(company.scenarios || {}).filter(([key, item]) => ["bear", "base", "bull"].includes(key) && finite(item?.pct_from_observed_price));
  if (scenarios.length) {
    m.push("", "*Conditional scenarios (not predictions)*");
    for (const [key, row] of scenarios) m.push(`• ${key}: ${signed(row.pct_from_observed_price, "%")} (${amount(row.horizon_months)}m, EPS ${signed(row.eps_growth_pct, "%")}, P/E ${amount(row.assumed_pe, "×")})`);
  }
  if (!valuationOnly) {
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
    const thesis = company.thesis || {};
    m.push("", "*Why it’s on the watchlist*",
      `Thesis: ${label(thesis.state || "Not assessed")}${thesis.summary ? " · " + label(thesis.summary, 210) : ""}`);
    const notes = (field, name) => {
      const values = Array.isArray(field) ? field : field ? [field] : [];
      const items = values.slice(0, 2).map((item) => typeof item === "string" ? item : item?.summary || item?.text || item?.title).filter(Boolean);
      if (items.length) m.push(`${name}: ${items.map((v) => label(v, 120)).join("; ")}`);
    };
    notes(company.guidance, "Guidance");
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
    const news = array(company.news).filter((row) => row?.title).slice(0, 2);
    if (news.length) {
      m.push("", "*Recent reported developments*");
      for (const row of news) m.push(`• ${row.date ? label(row.date) + " · " : ""}${cite(row.url, row.title)}`);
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



export function renderResearchSection(snapshot, schemeId, section, stale) {
  const companies = Object.values(snapshot.research_companies || {}).filter((company) =>
    array(company?.schemes).some((s) => s.id === schemeId));
  const names = { rank: "Business quality comparison", news: "News links", timeline: "Events and policy timeline" };
  const lines = [`*${names[section]} · ${label(schemeId)}*`];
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
      const ranked = sorted(companies.filter((c) => finite(c.quality?.score)));
      for (const c of ranked.slice(0, 10)) lines.push(display(c));
      if (!ranked.length) lines.push("No companies meet the research coverage threshold.");
      else lines.push("Quality is based on available fundamentals, not expected price performance.");
    }
    return lines.join("\n");
  }
  const entries = companies.flatMap((c) => array(section === "news" ? c.news : [...array(c.events), ...array(c.policy)]).map((r) => ({
    symbol: c.symbol, ...r,
  }))).filter((r) => r.title || r.summary || r.text).sort((a, b) =>
    String(b.event_date || b.date || "").localeCompare(String(a.event_date || a.date || "")));
  for (const row of entries.slice(0, 7)) lines.push(`• ${label(row.event_date || row.date || "Undated")} · ${label(ticker(row.symbol))}: ${cite(row.url, row.title || row.summary || row.text)}`);
  if (!entries.length) lines.push("No dated source-linked entries are available for this theme.");
  return lines.join("\n").slice(0, 3900);
}
