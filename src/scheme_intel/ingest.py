"""Collect watchlist market/news inputs and persist the canonical ingestion snapshot."""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from .config import load_config
from .ingestion.exchanges import collect_exchange_activity
from .ingestion.media import collect_news, match_article_companies
from .ingestion.models import IngestionResult
from .ingestion.price import collect_prices
from .logger import get_logger
from .models import Article, now_utc
from .sources import _date

logger = get_logger(__name__)
ROOT = Path(__file__).resolve().parents[2]


def _merge_scheme_report(base_report: dict, extra_report: dict) -> dict:
    """Merge intake across scheme scopes while keeping exchange trade identities."""
    merged_prices = list(base_report.get("prices", []))
    existing_symbols = {str(p.get("symbol", "")).upper() for p in merged_prices}
    for price in extra_report.get("prices", []):
        symbol = str(price.get("symbol", "")).upper()
        if symbol and symbol not in existing_symbols:
            merged_prices.append(price)
            existing_symbols.add(symbol)

    def signature(key, row):
        if not isinstance(row, dict):
            return None
        if key == "bulk_deals":
            fields = ("exchange", "deal_type", "date", "symbol", "client", "side", "quantity", "price")
            if any(row.get(field) in (None, "") for field in fields):
                return None  # Incomplete records cannot be asserted to identify the same trade.
        elif key == "announcements":
            fields = ("exchange", "date", "symbol", "title", "url")
        elif row.get("event_id"):
            fields = ("scheme_id", "source", "event_id")
        else:
            fields = ("scheme_id", "title", "url", "symbol")
        return tuple(
            str(row.get(field, "")).strip() if field == "url"
            else str(row.get(field, "")).strip().casefold()
            for field in fields
        )

    def merge_unique(key: str) -> list:
        rows: list = []
        by_signature: dict = {}
        for row in [*base_report.get(key, []), *extra_report.get(key, [])]:
            sig = signature(key, row)
            if sig is None or sig not in by_signature:
                item = dict(row) if isinstance(row, dict) else row
                rows.append(item)
                if sig is not None:
                    by_signature[sig] = item
            else:
                item = by_signature[sig]
                if key == "bulk_deals" and row.get("in_watchlist"):
                    item["in_watchlist"] = True
                if key == "news":
                    for field in ("matched_stocks", "matched_symbols", "scheme_ids"):
                        vals = set(item.get(field, ())).union(row.get(field, ()))
                        if vals:
                            item[field] = sorted(vals)
                    if not item.get("published_at") and row.get("published_at"):
                        item["published_at"] = row["published_at"]
        return rows

    merged = dict(base_report)
    merged.update(prices=merged_prices)
    for key in ("bulk_deals", "announcements", "news"):
        merged[key] = merge_unique(key)
    merged["source_errors"] = [*base_report.get("source_errors", []), *extra_report.get("source_errors", [])]
    merged["source_health"] = {**base_report.get("source_health", {}), **extra_report.get("source_health", {})}
    merged["source_health_records"] = [*base_report.get("source_health_records", []), *extra_report.get("source_health_records", [])]
    merged["summary"] = (
        f"{len(merged_prices)} price snapshots, {len(merged['bulk_deals'])} bulk/block deals, "
        f"{len(merged['announcements'])} tender/contract announcements, {len(merged['news'])} news items"
    )
    return merged


def _with_scope(config: dict, scheme_id: str) -> dict:
    config = dict(config)
    config["stocks"] = [
        {**stock, "scheme_ids": sorted(set(stock.get("scheme_ids") or []).union({scheme_id}))}
        for stock in config.get("stocks", [])
    ]
    return config


def _scheme_config_path(scheme_id: str) -> Path:
    return ROOT / "config" / f"{scheme_id}.yaml"


def _research_config(base: dict, schemes: list, errors: list) -> dict:
    """Union watchlists/aliases and configured media inputs once, not once per ticker."""
    config = dict(base)
    by_symbol = {}
    known = {entry["symbol"].upper(): entry for entry in base.get("stocks", []) if entry.get("symbol")}
    ingestion = dict(config.get("ingestion") or {})
    exchange_settings = dict(ingestion.get("exchanges") or {})
    exchange_keywords = list(exchange_settings.get("announcement_keywords") or [])
    sources = [{**src, "scheme_ids": ["gobardhan"]} for src in ingestion.get("news_sources", []) if isinstance(src, dict)]
    for scheme in schemes:
        for stock in scheme.watchlist:
            symbol = stock.symbol.upper()
            saved = known.get(symbol, {})
            entry = by_symbol.setdefault(symbol, {
                **saved, "symbol": symbol, "name": stock.name,
                "aliases": list(saved.get("aliases") or []), "scheme_ids": [],
            })
            entry["aliases"] = list(dict.fromkeys([*entry["aliases"], stock.name, *(stock.aliases or [])]))
            entry["scheme_ids"] = sorted(set(entry["scheme_ids"]).union({scheme.id}))
            entry["screener_id"] = entry.get("screener_id") or stock.screener_id or symbol.split(".")[0]

        path = _scheme_config_path(scheme.id)
        if scheme.id != "gobardhan" and path.is_file():
            try:
                legacy = load_config(path)
            except Exception as exc:
                errors.append({"source": f"scheme_config::{scheme.id}", "error": str(exc)})
            else:
                exchange_keywords.extend(legacy.get("ingestion", {}).get("exchanges", {}).get("announcement_keywords") or [])
                sources.extend(
                    {**src, "scheme_ids": [scheme.id]}
                    for src in legacy.get("ingestion", {}).get("news_sources", [])
                    if isinstance(src, dict)
                )
        # Scheme registry entries cover YAML-only themes and Samudra's media.
        # Official and regulator feeds belong to the coordinator, not the broad media screen.
        sources.extend({
            "name": src.name, "rss": src.url, "scheme_ids": [scheme.id]
        } for src in scheme.sources if src.enabled and src.type.casefold() == "rss" and src.tier >= 2)

    config["_sector_news_schemes"] = [scheme.id for scheme in schemes]
    config["stocks"] = list(by_symbol.values())
    if exchange_keywords:
        exchange_settings["announcement_keywords"] = list(dict.fromkeys(exchange_keywords))
    config["ingestion"] = {**ingestion, "news_sources": sources, "exchanges": exchange_settings}
    return config


def _report(config: dict, days_back: int | None = None) -> dict:
    media_health: list[dict] = []
    prices = collect_prices(config)
    deals, announcements, exchange_errors = collect_exchange_activity(config, days_back=days_back)
    news, news_errors = collect_news({**config, "_media_source_health": media_health})
    result = IngestionResult(
        generated_at=now_utc().isoformat(),
        prices=prices, bulk_deals=deals, announcements=announcements, news=news,
        source_errors=[*exchange_errors, *news_errors],
    ).to_dict()
    health = {f"media::{row['url']}": row["status"] for row in media_health}
    # No manufactured status for exchange feeds that return no explicit outcome.
    health.update({f"exchange::{err.get('source', 'unknown')}": "FAILED" for err in exchange_errors})
    result["source_health"] = health
    result["source_health_records"] = media_health + [
        {"source": err.get("source", "unknown"), "status": "FAILED", "error": err.get("error", "")}
        for err in exchange_errors
    ]
    return result


def _host(url: str | None) -> str:
    try:
        return (urlsplit(url or "").hostname or "").lower()
    except ValueError:
        return ""


def _at_domain(host: str, *domains: str) -> bool:
    return any(host == domain or host.endswith("." + domain) for domain in domains)


def _parsed_date(value):
    if hasattr(value, "isoformat"):
        value = value.isoformat()
    return _date(value) if isinstance(value, str) else None


def _event_row(event, batch, scope: str, scheme) -> dict | None:
    """Retain real provenance and distinguish ticker mentions from issuer metadata."""
    if event.scheme_id != scope or not str(event.title or "").strip():
        return None
    url = event.url or ""
    source = next((s for s in scheme.sources if s.id == event.source_id), None) if scheme else None
    source_home = source.url if source else ""
    raw_match = [
        raw for raw in (batch.raw_documents or [])
        if raw.get("source_id") == event.source_id and raw.get("url") == url
        and (raw.get("title") == event.title or (
            event.external_id and raw.get("external_id") == event.external_id
        ))
    ] if url else []
    pub = event.published_at
    retrieved = _parsed_date(event.retrieved_at or batch.timestamp)
    parsed = _parsed_date(pub)
    # Current adapters sometimes substitute the scrape timestamp. Never pass it
    # downstream as publication time unless a matching raw record verifies it.
    if parsed is None or parsed == retrieved:
        pub = next((raw["published_at"] for raw in raw_match if _parsed_date(raw.get("published_at"))), None)
    if pub and not isinstance(pub, str):
        pub = pub.isoformat()
    if not url or url == source_home:
        # A feed homepage is not a document-level link.
        url = ""
    elif not _host(url) or urlsplit(url).scheme not in {"http", "https"}:
        url = ""

    stocks = [
        {"symbol": stock.symbol, "name": stock.name, "aliases": stock.aliases, "screener_id": stock.screener_id}
        for stock in scheme.watchlist
    ] if scheme else []
    summary = event.summary or event.content or ""
    hits = match_article_companies(Article(event.title, url, event.source_id, None, summary), stocks)
    row = {
        "event_id": event.event_id, "event_type": event.event_type, "title": event.title,
        "url": url, "source": event.source_id, "source_id": event.source_id,
        "published_at": pub, "retrieved_at": event.retrieved_at,
        "summary": summary, "scheme_id": scope, "scheme_ids": [scope],
        "matched_stocks": sorted({hit["name"] for hit in hits}),
        "matched_symbols": sorted({hit["symbol"] for hit in hits}),
    }
    host = _host(url or source_home)
    raw_meta = [raw.get("raw_metadata") or {} for raw in raw_match]
    # Identity must come from a real exchange/filing field, not an entity list
    # inferred from text. The same check covers authoritative issuer metadata
    # when an official company source has an explicit instrument symbol.
    official = _at_domain(host, "nseindia.com", "bseindia.com") or bool(
        source and source_home and source.tier <= 2 and _host(source_home) == host
        and event.event_type in {"EXCHANGE_FILING", "COMPANY_DISCLOSURE", "CORPORATE_FILING"}
    )
    if official:
        evidence_meta = [
            item for item in event.evidence if isinstance(item, dict) and item.get("url") == url
            and item.get("exchange") in {"NSE", "BSE"}
        ]
        named = {
            str(item.get("issuer_symbol") or item.get("symbol") or "").strip().upper()
            for item in [*raw_meta, *evidence_meta]
            if item.get("issuer_symbol") or item.get("symbol")
        }
        scrip_codes = {
            str(item["scrip_code"]).strip() for item in [*raw_meta, *evidence_meta]
            if item.get("scrip_code") and str(item["scrip_code"]).strip().isdigit()
        } if _at_domain(host, "bseindia.com") else set()
        if len(scrip_codes) == 1:
            row["issuer_scrip_code"] = next(iter(scrip_codes))
        candidates = {
            stock["symbol"].upper() for stock in stocks
            if stock["symbol"].upper() in named or stock["symbol"].split(".")[0].upper() in named
            or (stock["symbol"].upper().endswith(".BO") and (
                stock["symbol"].split(".")[0] in scrip_codes or stock.get("screener_id") in scrip_codes
            ))
        }
        if len(candidates) == 1:
            row["issuer_symbol"] = next(iter(candidates))
    known_geography = next((meta.get("geography") for meta in raw_meta if meta.get("geography")), None)
    if known_geography:
        row["geography"] = known_geography
    elif _at_domain(host, "fda.gov", "federalregister.gov"):
        row["geography"] = "US"
    elif _at_domain(host, "gov.in", "nic.in", "nseindia.com", "bseindia.com"):
        row["geography"] = "IN"
    if event.event_type in {"EXCHANGE_FILING", "COMPANY_DISCLOSURE", "CORPORATE_FILING"}:
        row["source_type"] = event.event_type
    elif _at_domain(host, "fda.gov", "federalregister.gov", "gov.in", "nic.in"):
        row["source_type"] = "REGULATORY" if _at_domain(host, "fda.gov", "federalregister.gov") else "GOVERNMENT"
    elif source and source.type:
        row["source_type"] = source.type.upper()
    if event.external_id:
        row["external_id"] = event.external_id
    return row


def _coordinator_report(sid: str, scheme) -> dict:
    from .ingestion.coordinator import SchemeIngestionCoordinator

    batch = SchemeIngestionCoordinator().ingest_scheme(sid)
    news = [row for event in batch.events if (row := _event_row(event, batch, sid, scheme)) is not None]
    health = {f"coordinator::{sid}::{src}": status for src, status in batch.source_health.items()}
    health_records = [{
        "source": f"coordinator::{sid}::{record.source_id}",
        "scheme_id": sid, **record.to_dict(),
    } for record in batch.source_health_records]
    errors = [{
        "source": f"coordinator::{sid}::{err.get('source_id') or err.get('source') or 'unknown'}",
        "error": err.get("error", ""),
    } for err in batch.errors]
    recorded_errors = {err["source"] for err in errors}
    for source, status in health.items():
        if status not in {"OK", "EMPTY", "DISABLED"} and source not in recorded_errors:
            reason = next((r["reason"] for r in health_records if r["source"] == source and r.get("reason")), status)
            errors.append({"source": source, "status": status, "error": reason})
    logger.info("Coordinator ingested %s events for %s", len(news), sid)
    return {"news": news, "source_health": health, "source_health_records": health_records, "source_errors": errors}


def ingest(
    config_path: Path | str | None = None,
    days_back: int | None = None,
    include_schemes: list[str] | None = None,
    research_universe: bool = False,
) -> dict:
    """Persist watchlist intake, including all enabled themes in research-universe mode."""
    from .schemes.registry import SchemeRegistry

    config = load_config(config_path)
    config_errors: list[dict] = []
    if research_universe:
        schemes = SchemeRegistry.get_active_schemes()
        by_id = {scheme.id: scheme for scheme in schemes}
        config = _research_config(config, schemes, config_errors)
        include_schemes = list(by_id)
    else:
        by_id = {}

    report = _merge_scheme_report(_report(config, days_back), {"source_errors": config_errors})
    for sid in dict.fromkeys(str(s or "").strip().lower() for s in (include_schemes or [])):
        scheme_cfg_path = _scheme_config_path(sid)
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", sid) or (not research_universe and not scheme_cfg_path.exists()):
            logger.warning("Skipping unknown include-scheme %s (missing %s)", sid, scheme_cfg_path)
            continue
        extra_report: dict = {}
        if not research_universe:
            try:
                extra_report = _report(_with_scope(load_config(scheme_cfg_path), sid), days_back)
            except Exception as exc:
                extra_report = {"source_errors": [{"source": f"include_scheme::{sid}", "error": str(exc)}]}
        try:
            coordinator = _coordinator_report(sid, by_id.get(sid) if research_universe else SchemeRegistry.get(sid))
        except Exception as exc:
            logger.warning("Coordinator ingestion failed for %s: %s", sid, exc)
            coordinator = {
                "source_errors": [{"source": f"coordinator::{sid}", "error": str(exc)}],
                "source_health": {f"coordinator::{sid}": "FAILED"},
            }
        report = _merge_scheme_report(report, _merge_scheme_report(extra_report, coordinator))

    data_dir = ROOT / "data"
    data_dir.mkdir(exist_ok=True)
    (data_dir / "ingested.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    logger.info("Saved ingestion snapshot to %s", data_dir / "ingested.json")
    for error in report.get("source_errors", []):
        logger.warning("Source error: %s -> %s", error["source"], error["error"])
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Scheme Intel - Ingestion Layer")
    parser.add_argument("--config", type=str, default=None, help="path to custom watchlist.yaml configuration")
    parser.add_argument("--days-back", type=int, default=None, help="keep exchange deals/announcements from the last N days")
    parser.add_argument("--include-schemes", nargs="*", default=None, help="additional scheme IDs to merge into data/ingested.json")
    parser.add_argument("--research-universe", action="store_true", help="Refresh all enabled Mega Trend watchlists silently")
    args = parser.parse_args()
    report = ingest(config_path=args.config, days_back=args.days_back, include_schemes=args.include_schemes,
                    research_universe=args.research_universe)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
