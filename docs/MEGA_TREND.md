# Mega Trend research

Scheme Intel now treats a stock as one company with one or more theme memberships. The company itself has financial and market observations; each theme stores a separate rationale for the exposure. No new theme is enabled in this change. The existing Gobardhan, Samudra Manthan and Pharma CDMO watchlists are the initial coverage.

```
01 Ingestion (all enabled watchlists) → prices, news, filings, bulk deals
02 Research refresh / 03 manual refresh → financials + policy context → version 2 snapshot
Telegram /stock, /val, /rank, /timeline, /news → filtered snapshot reply
Telegram /research and price-move followups → saved evidence + seven-day company memory
Telegram /research with explicit refresh → fresh sources + saved memory
Owner /memory → private company baseline in Supabase → private Telegram reply
```

Workflows 01/02/03/05 do not send Telegram messages. The 02 and 03 paths share the same publisher and concurrency group. The legacy trade engine and older performance records are kept but do not drive the new snapshot. Existing Supabase scheme/payment access is separate from the research engine.

## Data and limitations

- Exchange/date labels are required for price comparisons. Relative returns use identical market sessions. Volume ratios use the previous 20 sessions, not an arbitrary same-day baseline. A stock move or bulk deal does not establish cause or institutional ownership.
- Trailing P/E uses observed price divided by four consecutive, positive-sum diluted EPS quarters. The market price is not represented as live. ROCE/ROE are proxies using matched fiscal-year EBIT/PAT and closing capital/equity. QoQ/YoY comparisons require the corresponding period. Cash conversion compares CFO and PAT for the same fiscal year. All missing values remain missing.
- Finance-provider data should be checked against issuer filings. Same-industry **tracked peers**, not an industry-wide index, are used for the median, with at least two peers on the same date. Business quality excludes valuation. Valuation history starts when observations are stored, without backfilling with today's EPS.
- NSE delivery and block/bulk records are separate from ownership. The public Screener shareholding table is best effort and can be missing. Public combined market FII/DII is best effort. If its table is unavailable, use the NSE CSV via `--institutional-csv` or provide it in the evidence file. Issuer-specific policy consequences, pledge, earnings guidance and future events that are not available as structured source data can be supplied in `config/research_evidence.yaml`; see the example file. A licensed/approved feed is needed if these fields must update automatically. Do not commit customer data, access keys, credentials or content without appropriate reuse rights to this public repository.
- Catalyst memory reuses the existing taxonomy and persistence windows. A matched headline is a review item, not proof of a company-specific catalyst or of regulatory clearance.
- The stored history is an as-observed **company** history, not a record of personal viewing. The latest source-linked news is shown separately from earlier seven-day memory, using Indian calendar dates. A silent refresh carries forward relevant observations rather than losing yesterday's news. The stock snapshot can lag intraday; /research uses saved observations by default and checks publishers only when explicitly asked to refresh. No bull/base/bear blocks or numerical price scenarios appear in these replies.
- The legacy Cloudflare Worker will not gain these commands until the reviewed branch is merged and deployed. Verify the existing Worker, correct Supabase bindings, and a successful deploy before running the documented smoke test. Do not run a production test or generate live activation keys in CI.

## Pharma research

The Pharma comparison groups current watchlist names into CRDMO, CDMO and CMO. It uses the existing watchlist and public research notes without importing any private attachments. Revenue-generating and still-building niches are distinct qualitative notes; they are not a forecast or independently verified commercial status. Earlier growth notes are dated and labeled unverified. Source-backed management guidance, if available, stays separate. P/E from nonpositive EPS is not meaningful. Promoter, foreign institutions, domestic institutions and mutual funds stay distinct; disclosed pledge and large holder changes are flagged without inferring their cause.

Merging the code does not deploy the Telegram Worker. Cloudflare deployment is manual from main after review; missing deployment credentials fail the workflow rather than yielding a misleading green check.

## Local verification

```sh
python -m pip install -r requirements.txt
PYTHONPATH=src python -m pytest tests/test_mega_trend_research.py tests/test_configured_scheme_registry.py
cd cloudflare/telegram-gateway
node --test
```

Once separately authorized for deployment, check `/schemes`, `/val <authorized ticker>`, `/news`, `/timeline`, and `/research why did <authorized ticker> fall?` in the bot's private chat. Verify unauthorized themes stay restricted, stale data is labeled, and a background run sends nothing.

## Evidence contracts and sector isolation

- **Intake:** The research universe is the enabled scheme registry. News feeds are gathered from the configured watchlists; one failed connection is not reported as an empty successful response. Normalized source records carry scope, publication time when supplied, and source/issuer identifiers when available. Raw media ticker hints are not treated as official identifiers.
- **Attribution:** The same matching rules run over saved intake and on-demand headlines. Clear company names or an exact ticker in a company-event context are needed for media; a filing source on a verified exchange domain may provide an explicit issuer symbol. An ambiguous headline such as “oil prices rose” does not become an Oil India story. Undated stories and generic index pages do not become time-stamped filing evidence.
- **Snapshot:** Each company has independent dated financial/market observations; memberships reference the existing watchlists. Company news is partitioned by company **and theme**. A distinct policy-news list in each theme holds relevant broad policy developments, never as evidence of an issuer award. Intake status and input timestamp describe the upstream refresh, not the time of rebuilding the output.
- **Memory:** Carry forward dated, source-linked company evidence for the last seven days plus today, up to 24 observations per company per theme. Policy context lasts at most 30 days. Deduplication removes marketing URL parameters without removing article IDs. Old unscoped rows cannot carry forward; rebuilding does not reset their age. Valuation observations and persistent catalysts follow their own evidence windows.
- **Replies:** Cloudflare gates command requests to authorized private chats. The Python research entry point uses the same selected scheme, supplies dated issuer or policy evidence with distinct labels, and does not answer a new Mega Trend command with legacy trade logic if the current snapshot is not available. A failed feed or AI provider is shown as incomplete coverage, not “nothing happened.” A broad theme item cannot prove a company impact on its own.
- **Publication boundary:** The current GitHub snapshot path is public. Telegram's scheme checks limit what the bot returns; they do not make the raw GitHub file private. Keep customer, private, and paid-only data out of this artifact. Use a private data store or repository before relying on the gate for confidential research.

The audit can be verified without hitting Telegram or external sites:

```sh
python -m pytest -q tests/test_research_intake.py tests/test_sector_research_architecture.py
(cd cloudflare/telegram-gateway && node --test)
```

### Daily sector headlines

The existing `python -m scheme_intel.ingest --research-universe` now checks the public RSS catalogue in
`src/scheme_intel/ingestion/sector_news.py` for each enabled sector, independently of ticker mentions.
It uses feed metadata (headline, dated publisher link and source), not paywalled article bodies.
The existing watchlist and official filings collectors still run separately.

| Sector | Public feeds |
| --- | --- |
| Pharma CDMO | [ETPharma industry and regulatory](https://pharma.economictimes.indiatimes.com/rss), [Express Pharma](https://www.expresspharma.in/feed/), [US FDA drug updates](https://www.fda.gov/drugs/news-events-human-drugs/whats-new-related-drugs), [EMA news](https://www.ema.europa.eu/en/news-events/rss-feeds) |
| GOBARdhan | [BioEnergy Times Biogas & CBG](https://bioenergytimes.com/category/all-news/biogas-cbg/), [CGD India](https://cgdindia.net/feed/), [ET EnergyWorld Renewable](https://energy.economictimes.indiatimes.com/rss) |
| Samudra Manthan | [ET Oil & Gas](https://economictimes.indiatimes.com/industry/energy/oil-gas/rssfeeds/13358368.cms), [Offshore Technology](https://www.offshore-technology.com/feed/) |

Each feed records coverage independently. `FILTERED_EMPTY` means the feed returned articles but
no dated headline from its own publisher matched that sector. `HTTP_403`, `HTTP_429`, other HTTP
errors and parse/time-out failures are not successes; the other feeds continue without bypassing
restrictions. A dated sector headline is stored in theme context (existing snapshot key
`policy_news`), not attached to an issuer or treated as evidence of an Indian policy or company award.
International reporting may provide context but not evidence of local impact. The 30-day India-calendar
window uses the original feed publication date, not the run date. Public feeds do not guarantee access
from every network or exhaustive coverage; for commercial redistribution, check publisher terms separately.

### Per-stock financial memory

Each enabled ticker now carries its own capped statement archive (up to 16 quarter-ends,
8 annual periods, 8 cash-flow years and 8 balance sheets), up to 12 ownership dates and
scope-filtered dates and disclosure links. Refreshes retain previous observations when the
provider returns less history or goes down. Period-end, observed date, source URL and, when
supplied, publication date are separate. Fiscal comparisons do not bridge missing quarters
or incompatible sources/bases. With negative base earnings, percentage growth is not
reported; the underlying result still shows.

`/stock` shows dated results and `/research TICKER` can target e.g. Q2 FY27 or FY2026.
The bot separates actual financials, historical growth, watchlist-relevant sector metrics,
prior research notes and dated, sourced issuer guidance. Known guidance past its stated
horizon is historical. A link to an earnings call does not imply a verified forecast.
No background message is sent.

Use `config/research_evidence.example.yaml` for a permitted historical backfill or
company-specific guidance and operational KPIs, e.g. realised vs announced CBG capacity,
deepwater project awards and milestones, and CDMO lines with revenue vs projects in development.
The Pharma matrix supplies the desired fields; it is not copied into this public repository.
Do not commit private files or market-data content you are not entitled to publish.

### On-demand research: numbers, evidence, next checkpoint

For an authorized Telegram research query, the service resolves the exact ticker and theme, then
re-checks two public publisher feeds for that theme at request time. Publisher hits still go
through date, publisher and issuer checks; a sector story is not proof of company impact.
A separate ticker headline lookup is only a lead. The answer identifies live source failures and
uses dated memory when a provider is unavailable. There is no daily Telegram push.

The research calculation compares current positive TTM P/E with matched peers and the ticker's
own observed median, when enough fresh, comparable evidence exists. For example, 12× against
15× is 20% below that benchmark, not 20% below intrinsic value or an expected price gain.
It flags depressed earnings, weak cash conversion or thin quality coverage as reasons to check
the apparent discount. It does not assign a fair value based on one multiple.

Market context uses the median return of covered watchlist stocks vs Nifty 50 over matched trading
sessions (1, 21 and 63, when coverage permits), with breadth and sample size. The subject stock
is excluded from its watchlist benchmark. This is a watchlist sample, not a tradable sector index.
Large relative moves are flagged, not attributed to a headline without evidence.

Upcoming catalysts separate official dated issuer/exchange schedules from unconfirmed leads.
An explicit board meeting date on a linked structured issuer filing can seed the calendar;
a publication date never substitutes for a meeting date. A notice of postponement or cancellation
blocks older automatically extracted dates in that theme. The 0–30 day / 31–90 day labels are
review horizons. The terminal can say what to re-check after a filing or milestone, but does not
declare a best entry, target, stop or holding period. If no dated catalyst is confirmed, it says so.
Archived company facts, planned metrics, sector developments, and date-stamped issuer news
go into optional model synthesis with numbered source references. A deterministic readout remains
available when fresh lookup, model validation, or the model itself fails.

### Test a premium against operating follow-through

The swing readout considers YoY revenue and PAT, operating/EBITDA margin changes in percentage
points, year-end FCF and comparable FCF improvement. A positive premium or discount is a
comparison, not a veto or a green light. A premium can have operating support when at least
two different results improve (PAT, margin or cash). The bot also surfaces contrary evidence
and what is missing. A capex plan or an undated favorable headline is not a growth upgrade.
Negative cash flow prompts a review of cash conversion and disclosed capex without guessing the cause.
The verdict is a research checkpoint, not a position size, trade instruction or holding period.

The coverage seed in `config/research_evidence.yaml` uses dated public issuer material across
all three watchlists. Company, segment and project metrics are described separately. A milestone
window is shown as management expectation, not a fixed calendar event. Records with no declared
horizon are not made artificially current. Within a metric/horizon, a newer attributable item
with the same tracking key supersedes older entries. Some tickers have project disclosure, capex
or an exposure correction rather than a quantified earnings outlook. VEDL stays on the configured
watchlist as historical exposure. Its card points to VOGL, and VEDL is excluded from live
Samudra peer comparisons, rankings and watchlist pulse.

### Owner-only research baseline and memory-first queries

The private baseline is stored outside Git and the generated intelligence snapshot. The full
extracted document is kept in a restricted database schema; the gateway can read only a single
ticker profile through a server-only, invoker-rights RPC. No anonymous or authenticated client
role has access. No private document content is sent to the GitHub workflow, model provider,
or request store. Use the schema-only setup in `supabase/setup_private_research_baseline.sql`
if the database does not already have it. Never put actual private imports in that migration.

Before deployment, set `SCHEME_INTEL_PRIVATE_OWNER_ID` to the verified owner's Telegram numeric
user ID in the Worker environment. This is an explicit owner setting, not an entitlement or
the broad admin list. In the owner's private bot chat, with Pharma CDMO access, `/memory SYMBOL`
`/research SYMBOL` with no question, or `/research SYMBOL what did my PDF say?` renders the original study entry alongside the latest
saved public snapshot, when available. Telegram content protection is applied. An archive-only
study entry does not activate a watchlist ticker or unlock normal research. The study is labeled
historical and unverified; its assumptions never override dated issuer filings, published results
or the current valuation snapshot.

Normal `/research SYMBOL ...` first uses the saved company and sector snapshot; it never needs
publisher requests merely to summarize stored records. The existing scheduled ingestion updates
public facts and preserves the original PDF. For an extra on-demand check, ask
`/research SYMBOL refresh news`. Fresh links are used as query-time leads; they do not overwrite
history or become management guidance just because a headline says so.

#### Verify the Telegram lookup after deployment

`/memory DIVISLAB` → Telegram Gateway owner and Pharma CDMO check → Supabase ticker lookup
→ Telegram reply. This does not dispatch GitHub Actions or scrape a site. GitHub contains the
[lookup code](../cloudflare/telegram-gateway/src/private-baseline.js) and the schema, not the data.
The Supabase project used by the Worker must already contain the imported rows: installing the
schema in a new project does not copy them.

1. Merge the reviewed code into `main`. In the Cloudflare Worker's runtime settings, verify
   `SUPABASE_URL` points to the populated project, `SUPABASE_SERVICE_ROLE_KEY` is set as a
   secret, and `SCHEME_INTEL_PRIVATE_OWNER_ID` is set to your Telegram user ID. Do not commit
   secret values to GitHub.
2. Run the manual **Deploy Cloudflare Worker** workflow on `main`.
3. Open the bot's private chat as the configured owner and send `/memory DIVISLAB`.
   A reply headed “Private PDF baseline” confirms the live lookup. The saved entry can still
   render if the separate public market snapshot is unavailable.
