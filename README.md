# Scheme Intel · Mega Trend

An on-demand stock and sector research bot for three Indian watchlists: **GOBARdhan**, **Samudra Manthan**, and **Pharma CDMO**. It connects business quality, financials, valuation, ownership, guidance, policy exposure, and dated catalysts. It does not broadcast unsolicited trade calls or publish entry, exit, or target prices.

```text
Public sources → ingestion → company/sector memory → research snapshot
Telegram command → Cloudflare access check → saved evidence → reply
Owner /memory SYMBOL → private Supabase baseline → protected Telegram reply
```

## Start here

| I want to… | Go to |
| --- | --- |
| Understand the current research pipeline, evidence and limitations | [Mega Trend architecture](docs/MEGA_TREND.md) |
| Change a watchlist or add a theme | [Watchlist configuration](config/schemes/README.md) |
| Add a dated public filing or management disclosure | [Evidence template](config/research_evidence.example.yaml) |
| Set up the bot and test private memory | [Telegram Worker](cloudflare/telegram-gateway/) · [deployment verification](docs/MEGA_TREND.md#verify-the-telegram-lookup-after-deployment) |
| Find reference material or older implementation notes | [Documentation index](docs/README.md) |

## Telegram commands

| Command | What it returns |
| --- | --- |
| `/schemes`, `/watchlist` | Themes and tickers your chat can access |
| `/stock DIVISLAB`, `/val DIVISLAB` | Saved stock card and valuation context |
| `/news DIVISLAB`, `/timeline DIVISLAB` | Dated company news, recent memory, and key events |
| `/research DIVISLAB what changed this quarter?` | An analysis based on saved evidence |
| `/research DIVISLAB refresh news` | An explicit fresh source check |
| `/memory DIVISLAB` | The private PDF baseline, for the configured owner only, once deployed |

Missing or stale values are labeled, not estimated. Price moves and sector headlines are not proof of issuer impact. Only public material belongs in GitHub; private research stays in Supabase.

## Repository map

| Path | Responsibility |
| --- | --- |
| `src/scheme_intel/` | Python ingestion, financial memory, research analysis and delivery |
| `cloudflare/telegram-gateway/` | Telegram webhook, access checks and snapshot/database reads |
| `config/` | Watchlist definitions and public research evidence |
| `data/` | Published pipeline outputs and legacy artifacts consumed by existing readers |
| `supabase/` | Canonical database migrations and schema-only setup |
| `.github/workflows/` | Checks, scheduled data refresh and manual Worker deployment |
| `tests/`, `scripts/` | Python regression tests and operational utilities |
| `docs/`, `docs/archive/` | Current product docs and historical audits |
| `deploy/` | Existing VM/service deployment assets, separate from the Worker |

## Run the checks locally

From the repository root, using Python 3.11 or 3.12 and Node.js 22 (the CI runtimes):

```sh
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m pytest
(cd cloudflare/telegram-gateway && node --test)
```

These commands do not deploy the Worker. GitHub merges and the manual Cloudflare deployment are separate.
