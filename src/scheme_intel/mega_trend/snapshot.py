"""Silent daily research snapshot, with bounded as-observed valuation history."""
from __future__ import annotations

import argparse
import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from statistics import mean, median
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import yaml

from ..schemes.registry import SchemeRegistry
from .catalysts import company_catalysts
from .fundamentals import add_comparables, change, fiscal_date, normalize_financials, number, quality_view, ratio
from .provider import YahooResearchProvider
from .pharma import SCHEME_ID as PHARMA_ID, ownership_flags, profile_from_memory

ROOT = Path(__file__).resolve().parents[3]
logger = logging.getLogger(__name__)


def url(value) -> str:
    if not isinstance(value, str) or len(value) > 900 or any(c.isspace() for c in value):
        return ""
    try:
        parsed = urlsplit(value)
        return value if parsed.scheme == "https" and parsed.hostname and not parsed.username and not parsed.password else ""
    except ValueError:
        return ""


def match_terms(text: str, terms: list[str]) -> bool:
    return any(re.search(r"(?<![\w])" + re.escape(t) + r"(?![\w])", text, flags=re.I)
               for t in terms if t and len(t) >= 3)


INDIA_TIME = ZoneInfo("Asia/Kolkata")
NEWS_MEMORY_CAP = 24


def news_date(value) -> date | None:
    if isinstance(value, str) and len(value) > 10:
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return (dt.astimezone(INDIA_TIME) if dt.tzinfo else dt).date()
    return fiscal_date(value)


def merge_news_window(*feeds: list[dict], as_of: date, limit: int = NEWS_MEMORY_CAP) -> list[dict]:
    """Retain dated, linked company observations across silent refreshes."""
    kept: dict[str, dict] = {}
    for items in feeds:
        for item in items:
            link = url(item.get("url"))
            stamp = news_date(item.get("date"))
            title = str(item.get("title") or "").strip()
            if not link or not title or not stamp or not 0 <= (as_of - stamp).days <= 7:
                continue
            normalized = {**item, "title": title[:180], "url": link, "date": stamp.isoformat()}
            old = kept.get(link)
            if old is None:
                kept[link] = normalized
            elif old.get("scheme_id") != normalized.get("scheme_id"):
                # The same link must not accidentally make a scoped item public.
                if not old.get("scheme_id") and normalized.get("scheme_id"):
                    kept[link] = normalized
            else:
                better = normalized if len(str(normalized.get("summary") or "")) > len(str(old.get("summary") or "")) else old
                kept[link] = {**better, "date": min(old["date"], normalized["date"])}
    ranked = sorted(kept.values(), key=lambda row: (row["date"], bool(row.get("official"))), reverse=True)
    return ranked[:limit]


def collect_news(items: list[dict], company: dict, as_of: date) -> list[dict]:
    """Match original ingest records, never assigning a date to undated headlines."""
    short = company["symbol"].split(".")[0]
    terms = [short, company["name"], *company.get("aliases", [])]
    found = []
    for item in items:
        source_url = url(item.get("url") or item.get("source_url"))
        stamp = news_date(item.get("published_at") or item.get("date"))
        if not source_url or not stamp or not 0 <= (as_of - stamp).days <= 7:
            continue
        direct = {str(v).upper().split(".")[0] for v in item.get("matched_stocks") or []}
        direct.add(str(item.get("symbol") or "").upper().split(".")[0])
        title = str(item.get("title") or "").strip()
        if not title or (short not in direct and not match_terms(title, terms)):
            continue
        found.append({"title": title, "url": source_url, "date": stamp.isoformat(),
                      "source": str(item.get("source") or item.get("exchange") or "Source")[:50],
                      "scheme_id": item.get("scheme_id"), "official": bool(item.get("exchange")),
                      "summary": str(item.get("summary") or "")[:320]})
    return merge_news_window(found, as_of=as_of)


def market_metrics(raw: dict, benchmark: dict[str, float], as_of: date) -> dict:
    day = fiscal_date(raw.get("date"))
    if not day or day > as_of or raw.get("error") or not ((price := number(raw.get("close"))) and price > 0):
        return {"as_of": None, "price": None, "status": "UNAVAILABLE"}
    history = {str(d): r for r in raw.get("history", []) if (d := fiscal_date(r.get("date"))) and d < day}
    dates = sorted(history)
    closes = {stamp: number(history[stamp].get("close")) for stamp in dates}
    prior_day = next((stamp for stamp in reversed(dates) if closes[stamp] and closes[stamp] > 0), None)
    day_change = change(price, closes[prior_day]) if prior_day else number(raw.get("change_pct"))
    date_key = day.isoformat()
    bench_change = change(benchmark.get(date_key), benchmark.get(prior_day)) if prior_day else None
    volumes = [v for key in dates[-20:] if (v := number(history[key].get("volume"))) is not None and v >= 0]
    volume = number(raw.get("volume"))
    relative = {}
    for label, sessions in (("1m", 21), ("3m", 63)):
        if len(dates) >= sessions:
            start = dates[-sessions]
            lhs, rhs = change(price, closes[start]), change(benchmark.get(date_key), benchmark.get(start))
            relative[label] = round(lhs - rhs, 2) if lhs is not None and rhs is not None else None
    return {
        "as_of": date_key, "price": price, "change_pct": day_change, "benchmark_change_pct": bench_change,
        "relative_change_pp": round(day_change - bench_change, 2) if day_change is not None and bench_change is not None else None,
        "relative_strength_pp": relative, "volume": volume,
        "volume_ratio": ratio(volume, mean(volumes)) if len(volumes) == 20 else None,
        "rsi14": number(raw.get("rsi14")), "distance_200dma_pct": change(price, raw.get("dma200")),
        "distance_52w_high_pct": change(price, raw.get("high_52w")),
        "status": "STALE" if (as_of - day).days > 4 else "AVAILABLE",
        "source": raw.get("price_source"), "benchmark": "NIFTY 50 (same sessions)",
    }


def dated_entries(value, as_of: date, limit: int = 6) -> list[dict]:
    """Only retain public, dated and attributed inputs for research."""
    result = []
    for item in value if isinstance(value, list) else []:
        if not isinstance(item, dict):
            continue
        stamp = fiscal_date(item.get("date"))
        source = url(item.get("url"))
        if stamp and stamp <= as_of and source:
            result.append({**item, "date": stamp.isoformat(), "url": source})
    return sorted(result, key=lambda r: r["date"], reverse=True)[:limit]


def observation_memory(company: dict, prior: list[dict], today: date) -> dict:
    fund = company["fundamentals"]
    market = company["market"]
    before = [r for r in prior if (d := fiscal_date(r.get("as_of"))) and 0 <= (today - d).days <= 100]
    current = market.get("as_of")
    pe = fund.get("trailing_pe")
    previous = next((r for r in reversed(before) if r.get("as_of") != current), {})
    trail = {r["as_of"]: r for r in before}
    if current and pe is not None and market.get("status") == "AVAILABLE":
        trail.setdefault(current, {"as_of": current, "trailing_pe": pe, "price": market.get("price"),
                                  "ttm_period": fund.get("ttm_period")})
    observations = [trail[d] for d in sorted(trail)]
    for days in (7, 30):
        current_date = fiscal_date(current)
        baseline = next((r for r in reversed(observations) if current_date
                         and days <= (current_date - fiscal_date(r["as_of"])).days <= days + 7), {})
        fund[f"pe_change_{days}d_pct"] = change(pe, baseline.get("trailing_pe")) if pe is not None else None
    multiples = [r["trailing_pe"] for r in observations if number(r.get("trailing_pe")) is not None]
    fund["observed_pe_median"] = round(median(multiples), 2) if len(multiples) >= 5 else None
    fund["observed_pe_count"] = len(multiples)
    previous_period = previous.get("ttm_period")
    return {"observations": observations, "previous_observation": previous,
            "new_financial_period": bool(previous_period and fund.get("ttm_period") and fund["ttm_period"] > previous_period)}


def thesis_context(company: dict) -> dict:
    m, f, memory = company["market"], company["fundamentals"], company["memory"]
    if m["status"] != "AVAILABLE":
        return {"state": "PRICE_DATA_UNAVAILABLE_OR_STALE", "summary": "The market observation is not current enough to assess the move."}
    if f.get("trailing_pe") is None:
        return {"state": "VALUATION_UNAVAILABLE", "summary": "There is not enough comparable earnings data to call the stock cheaper."}
    if memory.get("new_financial_period") or company.get("guidance"):
        return {"state": "REVIEW_DISCLOSURES", "summary": "Check results and dated guidance before interpreting the move; a lower multiple alone is not evidence of upside."}
    if company.get("news") or any(c.get("status") == "needs_review" for c in company.get("catalysts", [])):
        return {"state": "REVIEW_CATALYST", "summary": "Relevant headlines exist, but timing alone does not establish what caused the move or whether earnings changed."}
    return {"state": "NO_CONFIRMED_THESIS_CHANGE", "summary": "The current evidence does not establish a thesis change. Missing coverage is not proof that nothing changed."}


def build_snapshot(schemes, ingested, provider, *, as_of: datetime, previous=None, evidence=None) -> dict:
    as_of = as_of.astimezone(timezone.utc)
    today = as_of.astimezone(INDIA_TIME).date()
    previous = previous or {}
    evidence = evidence or {}
    curated = evidence.get("companies") or {}
    universe = {}
    themes = {}
    for scheme in schemes:
        if not scheme.enabled:
            continue
        themes[scheme.id] = {"scheme_id": scheme.id, "name": scheme.name, "description": scheme.description,
                             "watchlist_count": len(scheme.watchlist), "last_update": as_of.isoformat(),
                             "important_sources": [s.name for s in scheme.sources if s.enabled][:8]}
        knowledge = scheme.structured_knowledge if scheme.id == PHARMA_ID else {}
        profile_rows = {str(row.get("symbol", "")).upper(): row for row in knowledge.get("stocks", [])}
        for stock in scheme.watchlist:
            symbol = stock.symbol.upper()
            c = universe.setdefault(symbol, {"symbol": symbol, "name": stock.name, "aliases": [], "sectors": [], "schemes": []})
            c["aliases"] = list(dict.fromkeys(c["aliases"] + stock.aliases))
            c.setdefault("screener_id", stock.screener_id)
            c["sectors"] = list(dict.fromkeys(c["sectors"] + stock.sectors))
            profile = profile_from_memory(profile_rows.get(symbol, {}), knowledge.get("last_updated"))
            if profile:
                c["pharma_profile"] = profile
            c["schemes"].append({"id": scheme.id, "name": scheme.name, "relationship": stock.relationship_type,
                                 "rationale": f"Tracked in the {profile['segment']} segment" if profile else stock.rationale,
                                 "evidence_url": url(stock.source), "evidence_date": stock.last_verified})
    if not universe:
        raise ValueError("No enabled research watchlist is configured")
    prices = {str(r.get("symbol") or "").upper(): r for r in ingested.get("prices", [])}
    news = [*ingested.get("news", []), *ingested.get("announcements", [])]
    try:
        benchmark = provider.benchmark()
    except Exception as exc:
        logger.warning("NIFTY 50 unavailable (%s)", type(exc).__name__)
        benchmark = {}

    dates = [str(r["date"]) for r in prices.values() if fiscal_date(r.get("date")) and fiscal_date(r["date"]) <= today]
    deliveries = provider.delivery(dates) if dates and hasattr(provider, "delivery") else {}

    def get_company(item):
        symbol, c = item
        try:
            source = provider.company(symbol) or {}
        except Exception as exc:
            logger.warning("Company data unavailable: %s (%s)", symbol, type(exc).__name__)
            source = {"failures": ["financial provider unavailable"]}
        notes = curated.get(symbol) or {}
        m = market_metrics(prices.get(symbol, {}), benchmark, today)
        f = normalize_financials(source.get("quarterly", []), price=m.get("price"), report_date=today,
                                 cash=source.get("cash"), balance=source.get("balance"), annual_income=source.get("annual"))
        fetched_holdings = provider.holdings(c.get("screener_id") or prices.get(symbol, {}).get("screener_id")) if hasattr(provider, "holdings") else []
        holdings_by_date = {item.get("date"): item for item in [*fetched_holdings, *(notes.get("shareholding") or [])]}
        holdings = dated_entries(list(holdings_by_date.values()), today, 3)
        delivery = deliveries.get(symbol)
        delivery_rows = dated_entries(notes.get("delivery") or ([delivery] if delivery else []), today, 1)
        if len(holdings) >= 2 and 75 <= (fiscal_date(holdings[0]["date"]) - fiscal_date(holdings[1]["date"])).days <= 108:
            latest, last = holdings[:2]
            holdings[0] = {**latest, "qoq_pp": {k: round(a - b, 2) for k in ("promoter_pct", "fii_pct", "dii_pct", "mutual_fund_pct", "pledge_pct")
                                              if (a := number(latest.get(k))) is not None and (b := number(last.get(k))) is not None}}
        previous_company = previous.get("research_companies", {}).get(symbol, {})
        news_memory = merge_news_window(collect_news(news, c, today), previous_company.get("news", []), as_of=today)
        c.update({"sector": source.get("sector") or (c["sectors"][0] if c["sectors"] else None),
                  "industry": source.get("industry"), "business": source.get("business"), "market": m,
                  "fundamentals": f, "sources": [source["source"]] if source.get("source") else [],
                  "coverage_notes": source.get("failures", []) + (["No quarterly financials available"] if not f["quarterly"] else []),
                  "news": news_memory, "news_snapshot_at": as_of.isoformat(), "guidance": dated_entries(notes.get("guidance"), today),
                  "risks": dated_entries(notes.get("risks"), today), "policy": dated_entries(notes.get("policy"), today),
                  "events": dated_entries(notes.get("events"), today), "shareholding": holdings,
                  "delivery": delivery_rows,
                  "bulk_deals": [r for r in ingested.get("bulk_deals", []) if str(r.get("symbol", "")).upper() == symbol.split(".")[0]
                                 and (d := fiscal_date(r.get("date"))) and 0 <= (today-d).days < 7 and url(r.get("source_url"))][:5]})
        c["memory"] = observation_memory(c, previous_company.get("memory", {}).get("observations", []), today)
        c["catalysts"] = company_catalysts(c, c["news"], previous_company.get("catalysts", []), as_of)
        flagged = {r["url"] for r in c["catalysts"] if r.get("status") == "needs_review"}
        c["news"] = [{**r, "importance": "material"} if r["url"] in flagged else r for r in c["news"]]
        c["ownership_flags"] = ownership_flags(holdings)
        c["quality"] = quality_view(symbol, f)
        c["thesis"] = thesis_context(c)
        return symbol, c

    with ThreadPoolExecutor(max_workers=4) as pool:
        companies = dict(pool.map(get_company, universe.items()))
    add_comparables(companies)
    flow_input = provider.market_flows() if hasattr(provider, "market_flows") else []
    flow_by_day = {row.get("date"): row for row in [*previous.get("market_flows", []), *flow_input, *(evidence.get("market_flows") or [])]}
    market_flows = dated_entries(list(flow_by_day.values()), today, 10)
    for sym, company in companies.items():
        market = company["market"]
        matches = [other["market"]["change_pct"] for other_sym, other in companies.items()
                   if sym != other_sym and company.get("industry") and other.get("industry") == company["industry"]
                   and market.get("as_of") and other["market"].get("as_of") == market["as_of"]
                   and number(other["market"].get("change_pct")) is not None]
        if len(matches) >= 2 and number(market.get("change_pct")) is not None:
            market["peer_relative_change_pp"] = round(market["change_pct"] - median(matches), 2)
            market["peer_benchmark_count"] = len(matches)
    prior_schemes = previous.get("schemes", {})
    # Keep only non-trade compatibility metadata for the existing CDMO moat/timeline cards.
    for sid, theme in themes.items():
        meta = prior_schemes.get(sid, {}).get("pharma_cdmo_meta")
        if sid == "pharma_cdmo" and meta:
            theme["pharma_cdmo_meta"] = meta
    compatible = {}
    for sym, c in companies.items():
        primary = c["schemes"][0]
        compatible[sym] = {"symbol": sym, "short_symbol": sym.split(".")[0], "name": c["name"],
                           "scheme_id": primary["id"], "scheme_name": primary["name"], "price": c["market"].get("price"),
                           "change_pct": c["market"].get("change_pct"), "updated_at": c["market"].get("as_of") or "",
                           "mapping_rationale": primary["rationale"], "evidence": c["news"]}
    errors = [str(row.get("source", "")) for row in ingested.get("source_errors", [])]
    return {"snapshot_id": f"MEGA-{as_of:%Y%m%d-%H%M%S}", "schema_version": "2.0", "generated_at": as_of.isoformat(),
            "scheme_ids": list(themes), "schemes": themes, "companies": compatible, "research_companies": companies,
            "total_companies_monitored": len(companies), "market_flows": market_flows,
            "source_health": {name: "DEGRADED" for name in errors if name},
            "is_degraded": bool(errors or any(c["coverage_notes"] for c in companies.values()))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=ROOT / "data/ingested.json")
    parser.add_argument("--output", type=Path, default=ROOT / "data/intelligence/latest.json")
    parser.add_argument("--evidence", type=Path, default=ROOT / "config/research_evidence.yaml")
    parser.add_argument("--institutional-csv", type=Path, help="NSE combined provisional market-wide CSV export")
    args = parser.parse_args()
    prior = json.loads(args.output.read_text()) if args.output.exists() else {}
    ingest = json.loads(args.input.read_text())
    evidence = (yaml.safe_load(args.evidence.read_text()) or {}) if args.evidence.exists() else {}
    if args.institutional_csv:
        from .flows import parse_market_flows_csv
        evidence["market_flows"] = [*(evidence.get("market_flows") or []),
                                    *parse_market_flows_csv(args.institutional_csv.read_text(encoding="utf-8"))]
    result = build_snapshot(SchemeRegistry.get_active_schemes(), ingest, YahooResearchProvider(),
                            previous=prior, evidence=evidence, as_of=datetime.now(timezone.utc))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    tmp = args.output.with_suffix(".tmp")
    tmp.write_text(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2) + "\n")
    tmp.replace(args.output)
    print(f"Mega Trend: {len(result['research_companies'])} companies, degraded={result['is_degraded']}")


if __name__ == "__main__":
    main()
