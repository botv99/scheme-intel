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

import yaml

from ..schemes.registry import SchemeRegistry
from .catalysts import company_catalysts
from .assessment import exchange_calendar
from .company_memory import LENSES, disclosure_memory, holding_memory, lift_legacy_memory, sector_metric_memory, statement_memory
from .evidence import (COMPANY_NEWS_DAYS, INDIA_TIME, POLICY_NEWS_DAYS, attribute, build_intake,
                       carry_evidence, scheme_intake_status, source_kind)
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
    windows = {}
    if prior_day and day_change is not None and bench_change is not None:
        windows["1d"] = {"start": prior_day, "stock_pct": day_change, "benchmark_pct": bench_change}
    for label, sessions in (("1m", 21), ("3m", 63)):
        if len(dates) >= sessions:
            start = dates[-sessions]
            lhs, rhs = change(price, closes[start]), change(benchmark.get(date_key), benchmark.get(start))
            relative[label] = round(lhs - rhs, 2) if lhs is not None and rhs is not None else None
            if lhs is not None and rhs is not None:
                windows[label] = {"start": start, "stock_pct": lhs, "benchmark_pct": rhs}
    return {
        "as_of": date_key, "price": price, "change_pct": day_change, "benchmark_change_pct": bench_change,
        "relative_change_pp": round(day_change - bench_change, 2) if day_change is not None and bench_change is not None else None,
        "relative_strength_pp": relative, "comparable_windows": windows, "volume": volume,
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
            row = {**item, "date": stamp.isoformat(), "url": source}
            if "event_date" in row:
                actual = fiscal_date(row["event_date"])
                row["event_date"] = actual.isoformat() if actual else None
            result.append(row)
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
    if memory.get("new_financial_period") or any(r.get("status") == "IN_HORIZON" and
                                                    r.get("verification") == "issuer_disclosure" for r in company.get("guidance", [])):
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
    intake = build_intake(ingested, as_of)
    company_evidence, policy_evidence = attribute(news, schemes, today)
    prior_schemes = previous.get("schemes", {})
    for sid, theme in themes.items():
        theme["policy_news"] = carry_evidence(policy_evidence.get(sid), prior_schemes.get(sid, {}).get("policy_news"),
                                                as_of=today, max_age=POLICY_NEWS_DAYS, allowed_schemes={sid}, limit=24)
        theme["intake_status"] = scheme_intake_status(intake, sid)
        theme["news_as_of"] = intake["generated_at"]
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
        previous_company = previous.get("research_companies", {}).get(symbol, {})
        if previous_company and str(previous_company.get("symbol") or "").upper() != symbol:
            previous_company = {}
        memberships = {s["id"] for s in c["schemes"]}
        m = market_metrics(prices.get(symbol, {}), benchmark, today)
        prior_financials = previous_company.get("financial_memory") or lift_legacy_memory(previous_company, previous.get("generated_at"))
        financial_memory = statement_memory(symbol, source, prior_financials,
                                            notes.get("financial_history") or {}, today)
        f = normalize_financials(financial_memory["quarterly"], price=m.get("price"), report_date=today,
                                 cash=financial_memory["cash"], annual_income=financial_memory["annual"],
                                 balances=financial_memory["balances"],
                                 balance=next(iter(financial_memory["balances"]), {}))
        f["memory_status"] = financial_memory["status"]
        try:
            fetched_holdings = provider.holdings(c.get("screener_id") or prices.get(symbol, {}).get("screener_id")) if hasattr(provider, "holdings") else []
        except Exception as exc:
            logger.warning("Company holdings unavailable: %s (%s)", symbol, type(exc).__name__)
            fetched_holdings = []
            source.setdefault("failures", []).append("shareholding provider unavailable")
        holdings = holding_memory(previous_company.get("shareholding"), fetched_holdings, notes.get("shareholding"), today)
        delivery = deliveries.get(symbol)
        delivery_rows = dated_entries(notes.get("delivery") or ([delivery] if delivery else []), today, 1)
        notes_by_key = {}
        for row in dated_entries(notes.get("guidance"), today, 24):
            if row.get("scheme_id") and row["scheme_id"] not in memberships:
                continue
            link = row["url"]
            verified = row.get("verification") == "issuer_disclosure" and source_kind(link) in {"issuer", "filing"}
            row["verification"] = "issuer_disclosure" if verified else "sourced_note_unverified"
            row["valid_through"] = fiscal_date(row.get("valid_through"))
            row["status"] = ("HISTORICAL" if row["valid_through"] and row["valid_through"] < today
                             else "IN_HORIZON" if row["valid_through"] else "HORIZON_UNSPECIFIED")
            row["valid_through"] = row["valid_through"].isoformat() if row["valid_through"] else None
            notes_by_key[(row.get("scheme_id"), link, row["date"], str(row.get("title") or ""))] = row
        for row in dated_entries(previous_company.get("guidance"), today, 24):
            if row.get("scheme_id") and row["scheme_id"] not in memberships:
                continue
            horizon = fiscal_date(row.get("valid_through"))
            if horizon and horizon < today:
                row["status"] = "HISTORICAL"
            notes_by_key.setdefault((row.get("scheme_id"), row["url"], row["date"], str(row.get("title") or "")), row)
        guidance = sorted(notes_by_key.values(), key=lambda r: r["date"], reverse=True)[:12]
        revisions = set()
        for row in guidance:
            metric = row.get("metric")
            if row.get("verification") != "issuer_disclosure" or not metric or not row.get("track_key"):
                continue
            key = (row.get("scheme_id"), row["track_key"], row.get("valid_through"))
            if key in revisions:
                row["status"] = "SUPERSEDED"
            revisions.add(key)
        for update in dated_entries(notes.get("theme_updates"), today):
            if source_kind(update["url"]) not in {"filing", "issuer"} or not isinstance(update.get("title"), str):
                continue
            for affiliation in c["schemes"]:
                if affiliation["id"] == update.get("scheme_id") and not affiliation.get("exposure_updated"):
                    affiliation.update(rationale=update["title"], evidence_url=update["url"],
                                       evidence_date=update["date"], exposure_updated=True,
                                       historical_only=update.get("historical_only") is True)
                    break_day = fiscal_date(update.get("comparability_break"))
                    if break_day and break_day <= today:
                        f["comparability_break"] = break_day.isoformat()
                        f["comparability_warning"] = "Corporate restructuring: earnings across the break are not comparable without verified restatements."
                        # Preserve reported history; do not use mixed-basis EPS to rate the surviving business.
                        q = f["quarterly"]
                        first = fiscal_date(q[3]["period"]) if len(q) >= 4 else None
                        if not first or (first-break_day).days < 90:
                            f.update(trailing_pe=None, ttm_eps=None, ttm_period=None)
                        for record in [*q, *f["annual"]]:
                            stamp = fiscal_date(record.get("period"))
                            if stamp and 0 <= (stamp-break_day).days < 460:
                                record["yoy"] = {}
                                record["yoy_pp"] = {}
                                if (stamp-break_day).days < 190:
                                    record["qoq"] = {}
                                    record["qoq_pp"] = {}
        # Cap each theme independently so a busy overlap can't evict the other theme's news.
        news_memory = [item for sid in sorted(memberships)
                       for item in carry_evidence(company_evidence.get(symbol), previous_company.get("news"), as_of=today,
                                                  max_age=COMPANY_NEWS_DAYS, allowed_schemes={sid}, limit=24)]
        news_memory.sort(key=lambda row: row["date"], reverse=True)
        scoped_status = [scheme_intake_status(intake, sid) for sid in memberships]
        card_status = next((state for state in ("UNKNOWN", "STALE", "PARTIAL", "READY") if state in scoped_status), "UNKNOWN")
        prior_catalysts = [r for r in previous_company.get("catalysts", [])
                           if r.get("scheme_id") in memberships and r.get("relevance") == "issuer_named"]
        # Keep future dates past the seven-day headline window, but discard events
        # after their calendar date. Revisions in new issuer filings invalidate older auto picks.
        current_issuer = company_evidence.get(symbol) or []
        changed = {r.get("scheme_id") for r in current_issuer if r.get("source_kind") == "filing"
                   and r.get("match_reason") == "exchange issuer symbol"
                   and re.search(r"\bboard meeting\b", r.get("title", ""), re.I)
                   and re.search(r"\b(?:cancel\w*|postpon\w*|reschedul\w*|adjourn\w*)\b", r.get("title", ""), re.I)}
        carried_calendar = [r for r in previous_company.get("filing_calendar", [])
                            if r.get("scheme_id") in memberships - changed
                            and (day := fiscal_date(r.get("event_date"))) and day >= today]
        found_calendar = [r for r in exchange_calendar(current_issuer, today) if r.get("scheme_id") not in changed]
        filing_calendar = list({(r.get("scheme_id"), r["url"]): r for r in [*carried_calendar, *found_calendar]}.values())[-12:]
        c.update({"sector": source.get("sector") or (c["sectors"][0] if c["sectors"] else None),
                  "industry": source.get("industry") or previous_company.get("industry"),
                  "business": source.get("business") or previous_company.get("business"), "market": m,
                  "fundamentals": f, "financial_memory": financial_memory,
                  "sources": [source["source"]] if source.get("source") else previous_company.get("sources", []),
                  "sector_lenses": [{"scheme_id": sid, "topics": list(LENSES[sid])} for sid in sorted(memberships) if sid in LENSES],
                  "sector_metrics": sector_metric_memory(previous_company.get("sector_metrics"), notes.get("sector_metrics"),
                                                        memberships, today),
                  "guidance_disclosures": disclosure_memory(company_evidence.get(symbol), previous_company.get("guidance_disclosures"),
                                                           memberships, today),
                  "coverage_notes": source.get("failures", []) + (["No quarterly financials available"] if not f["quarterly"] else []),
                  "news": news_memory, "news_snapshot_at": intake["generated_at"], "news_status": card_status, "guidance": guidance,
                  "risks": dated_entries(notes.get("risks"), today), "policy": dated_entries(notes.get("policy"), today),
                  "filing_calendar": filing_calendar,
                  "events": dated_entries([*(notes.get("events") or []), *filing_calendar], today, 14), "shareholding": holdings,
                  "delivery": delivery_rows,
                  "bulk_deals": [r for r in ingested.get("bulk_deals", []) if str(r.get("symbol", "")).upper() == symbol.split(".")[0]
                                 and (d := fiscal_date(r.get("date"))) and 0 <= (today-d).days < 7 and url(r.get("source_url"))][:5]})
        c["memory"] = observation_memory(c, previous_company.get("memory", {}).get("observations", []), today)
        c["catalysts"] = company_catalysts(c, c["news"], prior_catalysts, as_of)
        flagged = {r["url"] for r in c["catalysts"] if r.get("status") == "needs_review"}
        c["news"] = [{**r, "importance": "material"} if r["url"] in flagged else r for r in c["news"]]
        c["ownership_flags"] = ownership_flags(holdings)
        c["quality"] = quality_view(symbol, f)
        c["thesis"] = thesis_context(c)
        return symbol, c

    with ThreadPoolExecutor(max_workers=4) as pool:
        companies = dict(pool.map(get_company, universe.items()))
    peer_keys = ("peers", "peer_basis", "peer_median_pe", "peer_premium_pct", "relative_valuation")
    for sid in themes:
        book = {}
        for sym, row in companies.items():
            membership = [s for s in row["schemes"] if s["id"] == sid]
            if not membership:
                continue
            scoped = {**row, "schemes": membership, "fundamentals": dict(row["fundamentals"])}
            if sid != PHARMA_ID:
                scoped.pop("pharma_profile", None)
            book[sym] = scoped
        add_comparables(book)
        for sym, row in book.items():
            companies[sym].setdefault("peer_views", {})[sid] = {k: row["fundamentals"].get(k) for k in peer_keys}
    for company in companies.values():
        primary = company["schemes"][0]["id"]
        company["fundamentals"].update(company["peer_views"][primary])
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
    source_health = {str(k)[:120]: v for k, v in (ingested.get("source_health") or {}).items()
                     if v in ("OK", "HEALTHY", "DEGRADED", "FAILED", "UNAVAILABLE", "DISABLED", "BLOCKED", "EMPTY")}
    source_health.update({x["source"]: "DEGRADED" for x in intake["failed_sources"]})
    return {"snapshot_id": f"MEGA-{as_of:%Y%m%d-%H%M%S}", "schema_version": "2.0", "generated_at": as_of.isoformat(),
            "scheme_ids": list(themes), "schemes": themes, "companies": compatible, "research_companies": companies,
            "total_companies_monitored": len(companies), "market_flows": market_flows,
            "intake": intake, "source_health": source_health,
            "is_degraded": intake["status"] != "READY" or any(c["coverage_notes"] for c in companies.values())}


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
