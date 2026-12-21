# Mega Trend research

Scheme Intel now treats a stock as one company with one or more theme memberships. The company itself has financial and market observations; each theme stores a separate rationale for the exposure. No new theme is enabled in this change. The existing Gobardhan, Samudra Manthan and Pharma CDMO watchlists are the initial coverage.

```
01 Ingestion (all enabled watchlists) → prices, news, filings, bulk deals
02 Research refresh / 03 manual refresh → financials + policy context → version 2 snapshot
Telegram /stock, /val, /rank, /timeline, /news → filtered snapshot reply
Telegram /research and price-move followups → fresh evidence + filtered snapshot → one reply
```

Workflows 01/02/03/05 do not send Telegram messages. The 02 and 03 paths share the same publisher and concurrency group. The legacy trade engine and older performance records are kept but do not drive the new snapshot. Existing Supabase scheme/payment access is separate from the research engine.

## Data and limitations

- Exchange/date labels are required for price comparisons. Relative returns use identical market sessions. Volume ratios use the previous 20 sessions, not an arbitrary same-day baseline. A stock move or bulk deal does not establish cause or institutional ownership.
- Trailing P/E uses observed price divided by four consecutive, positive-sum diluted EPS quarters. The market price is not represented as live. ROCE/ROE are proxies using matched fiscal-year EBIT/PAT and closing capital/equity. QoQ/YoY comparisons require the corresponding period. Cash conversion compares CFO and PAT for the same fiscal year. All missing values remain missing.
- Finance-provider data should be checked against issuer filings. Same-industry **tracked peers**, not an industry-wide index, are used for the median, with at least two peers on the same date. Business quality excludes valuation. Valuation history starts when observations are stored, without backfilling with today's EPS.
- NSE delivery and block/bulk records are separate from ownership. The public Screener shareholding table is best effort and can be missing. Public combined market FII/DII is best effort. If its table is unavailable, use the NSE CSV via `--institutional-csv` or provide it in the evidence file. Issuer-specific policy consequences, pledge, earnings guidance and future events that are not available as structured source data can be supplied in `config/research_evidence.yaml`; see the example file. A licensed/approved feed is needed if these fields must update automatically. Do not commit customer data, access keys, credentials or content without appropriate reuse rights to this public repository.
- Optional numerical bear/base/bull sensitivities require explicit, dated EPS-growth and valuation assumptions; they are neither probability forecasts nor targets. Missing assumptions suppress the percentages. Base re-rating is capped and disabled when quality or cash-conversion evidence is weak or missing.
- Catalyst memory reuses the existing taxonomy and persistence windows. A matched headline is a review item, not proof of a company-specific catalyst or of regulatory clearance.
- The stored history is an as-observed **company** history, not a record of personal viewing. Fresh headlines are leads unless supported by a filing. AI-assisted answers distinguish causal hypotheses from verified facts and label deterministic fallback.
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
