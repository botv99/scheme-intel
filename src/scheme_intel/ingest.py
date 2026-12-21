"""
Ingestion layer runner.

Collects daily market data for the watchlist and saves it to ``data/ingested.json``:

  * screener.in        -> per-stock price snapshot (close, volume, change %,
                          RSI-14, 52-week range, market cap)
  * NSE / BSE          -> bulk/block deals and tender/contract announcements
  * Mint / Financial   -> news mentioning watchlist companies
    Express / Moneycontrol

Run locally:
    PYTHONPATH=src python -m scheme_intel.ingest
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .config import load_config
from .ingestion.exchanges import collect_exchange_activity
from .ingestion.media import collect_news
from .ingestion.models import IngestionResult
from .ingestion.price import collect_prices
from .logger import get_logger
from .models import now_utc

logger = get_logger(__name__)
ROOT = Path(__file__).resolve().parents[2]


def _merge_scheme_report(base_report: dict, extra_report: dict) -> dict:
    """Merge an additional scheme's prices/deals/announcements/news without overwriting existing stocks."""
    existing_symbols = {str(p.get("symbol", "")).upper() for p in base_report.get("prices", [])}
    merged_prices = list(base_report.get("prices", []))
    for p in extra_report.get("prices", []):
        sym = str(p.get("symbol", "")).upper()
        if sym and sym not in existing_symbols:
            merged_prices.append(p)
            existing_symbols.add(sym)

    def _merge_unique(key: str) -> list:
        items = list(base_report.get(key, []))
        seen = {(str(x.get("title", "")).strip().lower(), str(x.get("url", "")).strip().lower(), str(x.get("symbol", "")).upper()) for x in items if isinstance(x, dict)}
        for x in extra_report.get(key, []):
            sig = (str(x.get("title", "")).strip().lower(), str(x.get("url", "")).strip().lower(), str(x.get("symbol", "")).upper()) if isinstance(x, dict) else None
            if sig is None or sig not in seen:
                items.append(x)
                if sig is not None:
                    seen.add(sig)
        return items

    merged_deals = _merge_unique("bulk_deals")
    merged_announcements = _merge_unique("announcements")
    merged_news = _merge_unique("news")
    merged_errors = list(base_report.get("source_errors", [])) + list(extra_report.get("source_errors", []))
    merged = dict(base_report)
    merged.update({
        "prices": merged_prices,
        "bulk_deals": merged_deals,
        "announcements": merged_announcements,
        "news": merged_news,
        "source_errors": merged_errors,
        "summary": (
            f"{len(merged_prices)} price snapshots, {len(merged_deals)} bulk/block deals, "
            f"{len(merged_announcements)} tender/contract announcements, {len(merged_news)} news items"
        ),
    })
    return merged


def ingest(
    config_path: Path | str | None = None,
    days_back: int | None = None,
    include_schemes: list[str] | None = None,
    research_universe: bool = False,
) -> dict:
    """
    Run the full ingestion pipeline and persist the snapshot.

    Args:
        config_path: Optional custom watchlist configuration path.
        days_back: Keep exchange activity from the last N days.
        include_schemes: Optional extra scheme IDs (e.g. ['pharma_cdmo']) whose
            config/<scheme_id>.yaml prices/news are merged into data/ingested.json
            without overwriting existing watchlist stocks.

    Returns:
        Ingestion report as a dictionary (also written to data/ingested.json).
    """
    config = load_config(config_path)

    if research_universe:
        from .schemes.registry import SchemeRegistry

        schemes = SchemeRegistry.get_active_schemes()
        unique = {stock.symbol.upper(): stock for scheme in schemes for stock in scheme.watchlist}
        known = {entry["symbol"].upper(): entry for entry in config["stocks"] if entry.get("symbol")}
        config["stocks"] = [
            {**known.get(symbol, {}), "symbol": symbol, "name": stock.name, "aliases": stock.aliases,
             "screener_id": stock.screener_id or known.get(symbol, {}).get("screener_id") or symbol.split(".")[0]}
            for symbol, stock in unique.items()
        ]
        include_schemes = [scheme.id for scheme in schemes]

    prices = collect_prices(config)
    bulk_deals, announcements, exchange_errors = collect_exchange_activity(config, days_back=days_back)
    news, news_errors = collect_news(config)

    source_errors = exchange_errors + news_errors
    result = IngestionResult(
        generated_at=now_utc().isoformat(),
        prices=prices,
        bulk_deals=bulk_deals,
        announcements=announcements,
        news=news,
        source_errors=source_errors,
        summary=(
            f"{len(prices)} price snapshots, {len(bulk_deals)} bulk/block deals, "
            f"{len(announcements)} tender/contract announcements, {len(news)} news items"
        ),
    )
    report = result.to_dict()

    for sid in (include_schemes or []):
        norm_sid = sid.strip().lower()
        scheme_cfg_path = ROOT / "config" / f"{norm_sid}.yaml"
        if not norm_sid or (not research_universe and not scheme_cfg_path.exists()):
            logger.warning(f"Skipping unknown include-scheme '{sid}' (missing {scheme_cfg_path})")
            continue
        try:
            if research_universe:
                extra_report = {}
            else:
                extra_cfg = load_config(scheme_cfg_path)
                ex_prices = collect_prices(extra_cfg)
                ex_deals, ex_ann, ex_exc_err = collect_exchange_activity(extra_cfg, days_back=days_back)
                ex_news, ex_news_err = collect_news(extra_cfg)
                extra_report = IngestionResult(
                    generated_at=now_utc().isoformat(),
                    prices=ex_prices,
                    bulk_deals=ex_deals,
                    announcements=ex_ann,
                    news=ex_news,
                    source_errors=ex_exc_err + ex_news_err,
                ).to_dict()

            # Also poll scheme-registered official regulatory sources (e.g., USFDA, MedWatch, Federal Register, DoP, DGTR)
            try:
                from .ingestion.coordinator import SchemeIngestionCoordinator
                coord = SchemeIngestionCoordinator()
                batch = coord.ingest_scheme(norm_sid)
                coord_news = []
                for ev in batch.events:
                    coord_news.append({
                        "title": ev.title,
                        "url": ev.url or "",
                        "source": ev.source_id,
                        "published_at": ev.published_at,
                        "summary": ev.summary or ev.content or "",
                        "scheme_id": norm_sid,
                    })
                if coord_news:
                    extra_report["news"] = list(extra_report.get("news", [])) + coord_news
                if batch.errors:
                    extra_report["source_errors"] = list(extra_report.get("source_errors", [])) + [
                        {"source": f"coordinator::{norm_sid}::{err.get('source_id', 'unknown')}", "error": err.get("error", "")}
                        for err in batch.errors
                    ]
                logger.info(f"Coordinator ingested {len(coord_news)} official events for '{norm_sid}'.")
            except Exception as coord_err:
                logger.warning(f"Coordinator ingestion failed for '{norm_sid}': {coord_err}")
                extra_report["source_errors"] = list(extra_report.get("source_errors", [])) + [
                    {"source": f"coordinator::{norm_sid}", "error": str(coord_err)}
                ]

            report = _merge_scheme_report(report, extra_report)
            logger.info(f"Merged scheme '{norm_sid}' into ingestion report ({len(ex_prices)} prices, {len(ex_news)} news).")
        except Exception as exc:
            logger.warning(f"Failed ingesting extra scheme '{norm_sid}': {exc}")
            report.setdefault("source_errors", []).append({"source": f"include_scheme::{norm_sid}", "error": str(exc)})

    data_dir = ROOT / "data"
    data_dir.mkdir(exist_ok=True)
    (data_dir / "ingested.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    logger.info(f"Saved ingestion snapshot to {data_dir / 'ingested.json'}")

    if report.get("source_errors"):
        for error in report["source_errors"]:
            logger.warning(f"Source error: {error['source']} -> {error['error']}")

    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Scheme Intel - Ingestion Layer")
    parser.add_argument("--config", type=str, default=None,
                        help="path to custom watchlist.yaml configuration")
    parser.add_argument("--days-back", type=int, default=None,
                        help="keep exchange deals/announcements from the last N days")
    parser.add_argument("--include-schemes", nargs="*", default=None,
                        help="additional scheme IDs to merge into data/ingested.json (e.g. pharma_cdmo)")
    parser.add_argument("--research-universe", action="store_true", help="Refresh all enabled Mega Trend watchlists silently")
    args = parser.parse_args()

    report = ingest(config_path=args.config, days_back=args.days_back, include_schemes=args.include_schemes,
                    research_universe=args.research_universe)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()