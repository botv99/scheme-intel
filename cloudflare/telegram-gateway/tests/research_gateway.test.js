import assert from "node:assert/strict";
import test from "node:test";
import worker from "../src/index.js";
import { indiaDate, newsWindow, renderCompanyNews, renderResearchCard } from "../src/research.js";
import { filterSnapshotForUser } from "../src/authorization.js";
import { activateAccessKey, generateAccessKey } from "../src/keys.js";
import { getMockStore, resetMockStore } from "../src/supabase.js";

const recentIndiaDate = indiaDate(new Date(Date.now() - 86400000));
const market = { as_of: "2026-12-21", price: 125.5, change_pct: 0, benchmark_change_pct: 1, relative_change_pp: -1 };
const snapshot = {
  snapshot_id: "research-only",
  generated_at: "2020-12-21T12:00:00Z",
  intake: { status: "PARTIAL", generated_at: new Date().toISOString(),
    failed_sources: [{ scheme_id: "samudra_manthan", source: "Private offshore connector" }] },
  schemes: {
    gobardhan: { intake_status: "READY", policy_news: [
      { scheme_id: "gobardhan", title: "Published biogas policy", date: recentIndiaDate,
        url: "https://gov.example/biogas", source: "Government portal", source_kind: "official_policy" },
      { scheme_id: "samudra_manthan", title: "Non-matching offshore policy", date: recentIndiaDate,
        url: "https://gov.example/offshore", source_kind: "official_policy" },
    ] },
    samudra_manthan: { intake_status: "PARTIAL", policy_news: [] },
  },
  research_companies: {
    GAIL: {
      symbol: "GAIL.NS", name: "GAIL India", sector: "Gas",
      schemes: [{ id: "samudra_manthan", name: "Samudra Manthan" }, { id: "gobardhan", name: "Gobardhan", evidence_url: "https://filings.example/gail" }],
      market, fundamentals: { trailing_pe: 17, industry_pe: 21, peer_median_pe: 19, quarterly: [{ period: "FY27 Q2", revenue: 100 }], cash_flow: { period: "FY26", cfo: 87, pat: 60, cfo_pat: 1.45 } },
      thesis: { state: "Watch", summary: "Exposure through CBG" },
      news_status: "READY",
      news: [
        { title: "Unrelated offshore evidence", scheme_id: "samudra_manthan",
          date: recentIndiaDate, url: "https://filings.example/offshore", source_kind: "news_fallback" },
        { title: "CBG review", scheme_id: "gobardhan", date: recentIndiaDate,
          url: "https://filings.example/cbg", official: true },
        { title: "Unscoped overlap", date: recentIndiaDate, url: "https://filings.example/unscoped" },
      ],
      sources: [{ title: "2026 filing", url: "https://filings.example/exchange" }],
    },
    DIVISLAB: { symbol: "DIVISLAB.NS", name: "Divi’s", schemes: [{ id: "pharma_cdmo" }], market },
    ONLYOFFSHORE: { symbol: "ONLYOFFSHORE", name: "Offshore co", schemes: [{ id: "samudra_manthan" }], market },
    NEWCO: { symbol: "NEWCO", name: "New company", schemes: [{ id: "gobardhan" }], market },
  },
};

test("Telegram entry point replies with entitled research, preserves valuation gaps and dispatches without an extra ack", async () => {
  resetMockStore();
  const env = {
    TELEGRAM_BOT_TOKEN: "test-token",
    TELEGRAM_WEBHOOK_SECRET: "test-secret",
    SNAPSHOT_URL: "https://example.invalid/research-test",
    GITHUB_TOKEN: "mock-token",
    __MOCK_STORE__: getMockStore(),
    __MOCK_SUPABASE__: true,
  };
  const grant = await generateAccessKey(env, { schemeIds: ["gobardhan"] });
  await activateAccessKey(env, { telegramUserId: "101", rawKey: grant.plaintextKey });
  const sent = [];
  const dispatched = [];
  let failDispatch = false;
  const realFetch = globalThis.fetch;
  globalThis.fetch = async (url, opts) => {
    if (url === env.SNAPSHOT_URL) return Response.json(snapshot);
    if (String(url).endsWith("/sendMessage")) {
      sent.push(JSON.parse(opts.body));
      return Response.json({ ok: true, result: { message_id: 33 } });
    }
    if (String(url).endsWith("/answerCallbackQuery")) return Response.json({ ok: true });
    if (String(url).endsWith("/dispatches")) {
      dispatched.push(JSON.parse(opts.body));
      return failDispatch ? Response.json({ message: "Rejected" }, { status: 422 }) : new Response(null, { status: 204 });
    }
    throw new Error("Unexpected fetch during offline test");
  };
  async function command(text, button = false, chatType = "private") {
    const tasks = [];
    const start = sent.length;
    const chat = { id: chatType === "private" ? "101" : "-900", type: chatType };
    const req = new Request("https://gateway.example/telegram", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Telegram-Bot-Api-Secret-Token": env.TELEGRAM_WEBHOOK_SECRET },
      body: JSON.stringify(button
        ? { callback_query: { id: "click-42", data: text, from: { id: "101" }, message: { chat } } }
        : { message: { text, chat, from: { id: "101" } } }),
    });
    assert.equal((await worker.fetch(req, env, { waitUntil: (p) => tasks.push(p) })).status, 200);
    await Promise.all(tasks);
    return sent.slice(start).map((row) => row.text);
  }
  try {
    const filtered = filterSnapshotForUser(snapshot, ["gobardhan"]);
    assert.deepEqual(Object.keys(filtered.research_companies), ["GAIL", "NEWCO"]);
    assert.deepEqual(filtered.intake.failed_sources, []);
    assert.deepEqual(filtered.schemes.gobardhan.policy_news.map((n) => n.title), ["Published biogas policy"]);
    assert.deepEqual(filtered.research_companies.GAIL.schemes.map((s) => s.id), ["gobardhan"]);
    assert.deepEqual(filtered.research_companies.GAIL.news.map((n) => n.title), ["CBG review"]);

    const [stock] = await command("GAIL");
    assert.match(stock, /GAIL · Company Research/);
    assert.match(stock, /stale/i);
    assert.match(stock, /₹125.5/);
    assert.match(stock, /Change: 0%/);
    assert.match(stock, /filings\.example\/cbg/);
    assert.doesNotMatch(stock, /offshore|QUALIFIED_SETUP/i);
    const button = sent.at(-1).reply_markup.inline_keyboard.flat().find((row) => row.text === "Research this stock");
    assert.equal(button.callback_data, "/research_stock GAIL");
    const [companyNews] = await command("/news GAIL");
    assert.match(companyNews, /GAIL · Company news and notes/);
    assert.match(companyNews, /Previous 7 days/);
    assert.match(companyNews, /filings\.example\/cbg/);
    const [themeNews] = await command("/news gobardhan");
    assert.match(themeNews, /Scheme policy and official updates[\s\S]*Published biogas policy[\s\S]*Company mentions in this theme[\s\S]*CBG review/);
    assert.doesNotMatch(themeNews, /offshore|unscoped/i);
    assert.match(companyNews, /Intake is stale/);
    assert.deepEqual(await command("/stock GAIL", false, "supergroup"), []);
    assert.deepEqual(await command(button.callback_data, true, "supergroup"), []);
    assert.equal(env.__MOCK_STORE__.tables.users.find((row) => row.telegram_user_id === "101").telegram_chat_id, "101");
    assert.doesNotMatch((await command("/news ONLYOFFSHORE"))[0], /Offshore co|125.5/);
    assert.equal(dispatched.length, 0); // Reading cards and news never dispatches.
    assert.deepEqual(await command(button.callback_data, true), []);
    assert.equal(dispatched.at(-1).client_payload.scheme_id, "gobardhan");
    assert.equal(dispatched.at(-1).client_payload.symbol, "GAIL.NS");

    const count = dispatched.length;
    assert.match((await command("/research DIVISLAB what changed"))[0], /access restricted/i);
    assert.equal(dispatched.length, count);
    const pharma = await generateAccessKey(env, { schemeIds: ["pharma_cdmo"] });
    await activateAccessKey(env, { telegramUserId: "101", rawKey: pharma.plaintextKey });
    assert.deepEqual(await command("/research DIVISLAB what changed"), []);
    assert.equal(dispatched.at(-1).client_payload.scheme_id, "pharma_cdmo");
    assert.deepEqual(dispatched.at(-1).client_payload.authorized_schemes, ["pharma_cdmo"]);
    assert.equal(dispatched.at(-1).client_payload.symbol, "DIVISLAB.NS");
    assert.match(dispatched.at(-1).client_payload.query, /what changed/);

    const [valuation] = await command("/val@MockBot GAIL");
    assert.match(valuation, /GAIL · Valuation/);
    assert.match(valuation, /Trailing P\/E: 17×/);
    assert.match(valuation, /FY27 Q2: 100 \/ Not available \/ Not available/);
    assert.doesNotMatch(valuation, /CBG review/);
    assert.match((await command("/val"))[0], /Usage: \/val SYMBOL/);
    assert.match((await command("NEWCO"))[0], /NEWCO · Company Research/);
    assert.doesNotMatch((await command("/val ONLYOFFSHORE"))[0], /Offshore co|125.5/);
    assert.match((await command("/setups"))[0], /research has replaced trade setups/i);
    const [watchlist] = await command("/watchlist");
    assert.match(watchlist, /NEWCO/);
    assert.doesNotMatch(watchlist, /ONLYOFFSHORE/);

    assert.deepEqual(await command("/research Compare GAIL and ONGC"), []);
    assert.deepEqual(dispatched.at(-1).client_payload.authorized_schemes.sort(), ["gobardhan", "pharma_cdmo"]);
    const offshore = await generateAccessKey(env, { schemeIds: ["samudra_manthan"] });
    await activateAccessKey(env, { telegramUserId: "101", rawKey: offshore.plaintextKey });
    const [gobarGail] = await command("/news GAIL");
    assert.match(gobarGail, /Research theme: Gobardhan/);
    assert.doesNotMatch(gobarGail, /offshore|unscoped/i);
    await command("/switch samudra_manthan");
    const [offshoreGail] = await command("/news GAIL");
    assert.match(offshoreGail, /Research theme: Samudra Manthan/);
    assert.match(offshoreGail, /Fallback report[\s\S]*Unrelated offshore evidence/);
    assert.doesNotMatch(offshoreGail, /CBG review|unscoped/);
    const [explicitGobar] = await command("/news gobardhan");
    assert.match(explicitGobar, /Published biogas policy/);
    assert.doesNotMatch(explicitGobar, /Unrelated offshore evidence/);
    failDispatch = true;
    const errors = await command("Compare GAIL and ONGC");
    assert.equal(errors.length, 1);
    assert.match(errors[0], /Could Not Start Analysis/);

    const oldDiag = await worker.fetch(new Request("https://gateway.example/diagnose-auth"), env, {});
    assert.equal(oldDiag.status, 405);
    assert.doesNotMatch(await oldDiag.text(), /access_keys|telegram_user_id/);
  } finally {
    globalThis.fetch = realFetch;
  }
});



test("CDMO menu/all access grant CDMO and failed scheme saves do not issue usable keys", async () => {
  const { handleAdminCommand } = await import("../src/admin.js");
  resetMockStore();
  const store = getMockStore();
  const env = { __MOCK_SUPABASE__: true, __MOCK_STORE__: store, ADMIN_USER_IDS: "42" };
  const menu = await handleAdminCommand("admin:genkey_menu", "42", "42", env);
  assert.ok(menu.replyMarkup.inline_keyboard.flat().some((row) => row.callback_data === "admin:genkey:pharma_cdmo:30"));
  const generated = await handleAdminCommand("/admin genkey all 30 1", "42", "42", env);
  const plaintext = generated.replyText.match(/ALL-[A-Z0-9]{4}-[A-Z0-9]{4}/)?.[0];
  assert.ok(plaintext);
  const activated = await activateAccessKey(env, { telegramUserId: "55", rawKey: plaintext });
  assert.ok(activated.success);
  assert.deepEqual(activated.grantedSchemes, ["gobardhan", "samudra_manthan", "pharma_cdmo"]);

  const orphan = await generateAccessKey(env, { schemeIds: ["pharma_cdmo"] });
  store.tables.key_entitlements = [];
  const orphanResult = await activateAccessKey(env, { telegramUserId: "56", rawKey: orphan.plaintextKey });
  assert.equal(orphanResult.reason, "MISSING_SCHEMES");
  assert.equal(store.tables.access_keys.find((row) => row.key_hash === orphan.keyHash).used_count, 0);

  const before = store.tables.access_keys.length;
  const handle = store.handleQuery.bind(store);
  store.handleQuery = (query) => query.table === "key_entitlements" && query.method === "POST" ?
    { data: null, error: { code: "23503" } } : handle(query);
  const failure = await handleAdminCommand("/admin genkey pharma_cdmo 30 1", "42", "42", env);
  assert.match(failure.replyText, /Could not save the key’s schemes/);
  assert.doesNotMatch(failure.replyText, /NEW AUTHORIZATION KEY GENERATED/);
  assert.equal(store.tables.access_keys.length, before);
});

test("research commands resolve dynamically without trade calls", async () => {
  const { resolveIntent, IntentType } = await import("../src/resolver.js");
  const { renderResearchSection } = await import("../src/research.js");
  assert.equal(resolveIntent("/rank example_theme").intentType, IntentType.RANK_LOOKUP);
  assert.equal(resolveIntent("/news", "example_theme").schemeId, "example_theme");
  assert.equal(resolveIntent("/switch example_theme").targetScheme, "example_theme");
  const empty = renderResearchSection({ research_companies: {} }, "example_theme", "timeline", false);
  assert.match(empty, /No dated source-linked entries/);
});

test("Pharma cards separate modality maturity, guidance source, and holder types", async () => {
  const { renderResearchCard, renderResearchSection } = await import("../src/research.js");
  const pharma = {
    symbol: "EXAMPLE.NS", name: "Example Pharma", schemes: [{ id: "pharma_cdmo" }],
    fundamentals: { trailing_pe: null, ttm_eps: -1, peer_basis: "Tracked CDMO peers" },
    pharma_profile: { scheme_id: "pharma_cdmo", segment: "CDMO", earning_modalities: ["ADC"], building_modalities: ["Oligo"],
      historical_guidance_note: "20% volume", source: "https://example.org/note" },
    shareholding: [{ date: "2026-09-30", fii_pct: 0, promoter_pct: 33, mutual_fund_pct: 10,
      qoq_pp: { promoter_pct: -4 } }],
  };
  const card = renderResearchCard(pharma);
  assert.match(card, /Revenue-generating niches: ADC/);
  assert.match(card, /Building \/ not yet established: Oligo/);
  assert.match(card, /not current or issuer-verified/);
  assert.match(card, /not meaningful when trailing earnings per share are zero or negative/);
  assert.match(card, /Mutual funds 10%/);
  assert.match(card, /DII Not available/);
  const group = renderResearchSection({ research_companies: { EXAMPLE: pharma } }, "pharma_cdmo", "rank", false);
  assert.match(group, /\*CDMO\*/);
  assert.match(group, /missing data is not a low score/);
});

test("fact cards separate today's India-date news from material seven-day memory and contain no scenario projection", () => {
  const now = new Date("2026-12-20T19:00:00Z");
  assert.equal(indiaDate(now), "2026-12-21");
  const row = (date, url, extra = {}) => ({ date, title: url, url: "https://filings.example/" + url, ...extra });
  const company = { symbol: "SAMPLE.NS", name: "Sample", sector: "Healthcare", segment: "CDMO",
    quality: { score: 6, coverage_pct: 75 },
    fundamentals: { trailing_pe: 10, peer_median_pe: 14, roe: 13, roce: 16,
      quarterly: [{ period: "Q2", revenue: 100, qoq: { revenue: 4 }, yoy: { revenue: 7 } }] },
    shareholding: [{ date: "2026-09-30", promoter_pct: 56, fii_pct: 12, dii_pct: 9, qoq_pp: { promoter_pct: -1, fii_pct: 2, dii_pct: 1 } }],
    scenarios: { bull: { pct_from_observed_price: 50 }, base: { pct_from_observed_price: 20 }, bear: { pct_from_observed_price: -10 } },
    thesis: { summary: "Speculative prediction" },
    news: [row("2026-12-21", "same-india-day"), row("2026-12-20", "material-yesterday", { official: true }),
      row("2026-12-19", "routine-news"), row("2026-12-14", "seven-days-ago", { importance: "material" }),
      row("2026-12-13", "eight-days-ago", { importance: "material" }), row("2026-12-22", "future")],
  };
  const window = newsWindow(company, now);
  assert.deepEqual(window.today.map((item) => item.title), ["same-india-day"]);
  assert.deepEqual(window.recent.map((item) => item.title), ["material-yesterday", "routine-news", "seven-days-ago"]);
  const card = renderResearchCard(company, { now, newsSnapshotAt: "2026-12-20T19:00:00Z" });
  assert.match(card, /Today's News \(India time\)[\s\S]*same-india-day[\s\S]*Important company notes[\s\S]*material-yesterday/);
  assert.match(card, /News snapshot: 2026-12-21/);
  assert.match(card, /seven-days-ago/);
  assert.match(card, /Promoter 56% \(-1 pp QoQ\).*FII\/FPI 12% \(\+2 pp QoQ\).*DII 9% \(\+1 pp QoQ\)/);
  assert.match(card, /QoQ \/ YoY: revenue \+4% \/ \+7%/);
  assert.doesNotMatch(card, /Conditional scenarios|Speculative prediction|eight-days-ago|future|routine-news/);
  const pg1 = renderCompanyNews(company, 1, now);
  assert.equal(pg1.pages, 2);
  assert.match(pg1.text, /Today's News[\s\S]*same-india-day[\s\S]*Previous 7 days[\s\S]*routine-news/);
  assert.match(renderCompanyNews(company, 2, now).text, /seven-days-ago/);
  assert.doesNotMatch(renderCompanyNews(company, 2, now).text, /Today's News|eight-days-ago/);
});

test("absence of a webhook secret never permits Telegram input and public health stays minimal", async () => {
  const env = { TELEGRAM_WEBHOOK_SECRET: "dummy-only", TELEGRAM_BOT_TOKEN: "dummy-only" };
  const ctx = { waitUntil: () => assert.fail("unauthenticated requests must not schedule work") };
  function request(path, options) {
    return new Request("https://gateway.example" + path, options);
  }
  assert.equal((await worker.fetch(request("/telegram", { method: "POST" }), {}, ctx)).status, 401);
  assert.equal((await worker.fetch(request("/register-commands", { method: "POST" }), {}, ctx)).status, 404);
  const pub = await worker.fetch(request("/health"), env, ctx);
  assert.equal((await pub.json()).diagnostics, undefined);
  const secured = await worker.fetch(request("/health", { headers: { "X-Telegram-Bot-Api-Secret-Token": env.TELEGRAM_WEBHOOK_SECRET } }), env, ctx);
  assert.equal((await secured.json()).diagnostics.telegram_webhook_secret_configured, true);
});

test("fresh empty intake is distinguishable from stale, partial, and unknown coverage", async () => {
  const { renderResearchSection } = await import("../src/research.js");
  const company = { symbol: "EMPTY", news: [], news_status: "READY" };
  assert.match(renderCompanyNews(company).text, /No source-linked items were recorded/);
  assert.match(renderCompanyNews({ ...company, news_status: "PARTIAL" }).text, /partial or uses fallback sources/);
  assert.match(renderCompanyNews({ ...company, news_status: undefined }).text, /coverage is not confirmed/);
  assert.match(renderCompanyNews(company, 1, new Date(), { intake: { stale: true } }).text, /Intake is stale/);
  const freshTheme = { intake: { status: "READY" }, schemes: { gobardhan: { policy_news: [] } } };
  assert.match(renderResearchSection(freshTheme, "gobardhan", "news", false), /No policy updates were recorded/);
  assert.match(renderResearchSection({ ...freshTheme, intake: { status: "PARTIAL" } }, "gobardhan", "news", false), /No policy updates are available from this snapshot/);
});

test("ticker valuation and coverage use the selected watchlist projection", async () => {
  const { scopeCompanyToScheme } = await import("../src/authorization.js");
  const company = { symbol: "BOTH.NS", schemes: [{ id: "gobardhan" }, { id: "samudra_manthan" }],
    fundamentals: { trailing_pe: 20, peer_median_pe: 99 }, news_status: "PARTIAL",
    peer_views: { gobardhan: { peer_median_pe: 10 }, samudra_manthan: { peer_median_pe: 31 } } };
  const snapshot = { intake: {}, schemes: { gobardhan: { intake_status: "READY" }, samudra_manthan: { intake_status: "PARTIAL" } } };
  const gobar = scopeCompanyToScheme(company, "gobardhan", snapshot);
  assert.equal(gobar.fundamentals.peer_median_pe, 10);
  assert.equal(gobar.news_status, "READY");
  assert.deepEqual(Object.keys(gobar.peer_views), ["gobardhan"]);
});

test("retained financials show date, and expired forecasts are only historical", () => {
  const base = snapshot.research_companies.GAIL;
  const text = renderResearchCard({ ...base,
    fundamentals: { ...base.fundamentals, memory_status: "RETAINED_OR_IMPORTED",
      annual: [{ period: "2026-03-31", yoy: { revenue: 10 }, source_url: "https://filings.example/annual" }] },
    guidance: [{ title: "Older outlook", url: "https://filings.example/outlook", verification: "issuer_disclosure",
      status: "IN_HORIZON", valid_through: "2026-10-01" }]
  }, { now: new Date("2026-12-21T10:00:00Z") });
  assert.match(text, /showing dated saved or imported results/i);
  assert.match(text, /Annual YoY/);
  assert.match(text, /Historical\/unverified outlook/);
  assert.doesNotMatch(text, /Issuer guidance \(through/);
});

test("theme timeline includes dated policy and keeps unrelated theme rows out", async () => {
  const { renderResearchSection } = await import("../src/research.js");
  const result = renderResearchSection(snapshot, "gobardhan", "timeline", false);
  assert.match(result, /Theme policy: .*Published biogas policy/);
  assert.match(result, /gov\.example\/biogas/);
  assert.doesNotMatch(result, /offshore/i);
});

test("historical exposure remains on the stock card but is not ranked with active peers", async () => {
  const { renderResearchSection } = await import("../src/research.js");
  const old = {
    symbol: "LEGACY.NS", name: "Historical issuer", quality: { score: 9 },
    schemes: [{ id: "samudra_manthan", historical_only: true, rationale: "Business spun out",
      evidence_url: "https://filings.example/demerger" }],
  };
  const current = { ...old, symbol: "ACTIVE.NS", quality: { score: 6 }, schemes: [{ id: "samudra_manthan" }] };
  const ranked = renderResearchSection({ research_companies: { old, current } }, "samudra_manthan", "rank", false);
  assert.match(ranked, /ACTIVE: 6\/10 quality/);
  assert.match(ranked, /LEGACY stays on the watchlist for reference/);
  assert.doesNotMatch(ranked, /LEGACY: 9\/10/);
  assert.match(renderResearchCard(old, { valuationOnly: true }), /Historical theme exposure: .*Business spun out/);
});
