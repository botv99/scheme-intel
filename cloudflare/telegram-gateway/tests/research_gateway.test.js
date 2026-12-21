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
  research_companies: {
    GAIL: {
      symbol: "GAIL.NS", name: "GAIL India", sector: "Gas",
      schemes: [{ id: "samudra_manthan", name: "Samudra Manthan" }, { id: "gobardhan", name: "Gobardhan", evidence_url: "https://filings.example/gail" }],
      market, fundamentals: { trailing_pe: 17, industry_pe: 21, peer_median_pe: 19, quarterly: [{ period: "FY27 Q2", revenue: 100 }], cash_flow: { period: "FY26", cfo: 87, pat: 60, cfo_pat: 1.45 } },
      thesis: { state: "Watch", summary: "Exposure through CBG" },
      news: [{ title: "Unrelated offshore evidence", scheme_id: "samudra_manthan" }, { title: "CBG review", date: recentIndiaDate, url: "https://filings.example/cbg", official: true }],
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
  async function command(text, button = false) {
    const tasks = [];
    const start = sent.length;
    const req = new Request("https://gateway.example/telegram", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Telegram-Bot-Api-Secret-Token": env.TELEGRAM_WEBHOOK_SECRET },
      body: JSON.stringify(button
        ? { callback_query: { id: "click-42", data: text, from: { id: "101" }, message: { chat: { id: "101", type: "private" } } } }
        : { message: { text, chat: { id: "101", type: "private" }, from: { id: "101" } } }),
    });
    assert.equal((await worker.fetch(req, env, { waitUntil: (p) => tasks.push(p) })).status, 200);
    await Promise.all(tasks);
    return sent.slice(start).map((row) => row.text);
  }
  try {
    const filtered = filterSnapshotForUser(snapshot, ["gobardhan"]);
    assert.deepEqual(Object.keys(filtered.research_companies), ["GAIL", "NEWCO"]);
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
    assert.match((await command("/news gobardhan"))[0], /News links · gobardhan/);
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
    pharma_profile: { segment: "CDMO", earning_modalities: ["ADC"], building_modalities: ["Oligo"],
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
