"""Read public publisher feeds for whole-sector coverage, independently of tickers."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
from urllib.parse import urlsplit

from ..logger import get_logger
from ..models import now_utc
from ..mega_trend.evidence import INDIA_TIME, POLICY_NEWS_DAYS, canonical_url, clean, sector_news_cue

logger = get_logger(__name__)


@dataclass(frozen=True)
class SectorFeed:
    id: str
    name: str
    url: str
    host: str
    geography: str
    scheme: str


SECTOR_FEEDS = (
    SectorFeed("et-pharma-industry", "ETPharma: Pharma Industry",
               "https://pharma.economictimes.indiatimes.com/rss/pharma-industry",
               "pharma.economictimes.indiatimes.com", "", "pharma_cdmo"),
    SectorFeed("et-pharma-regulatory", "ETPharma: Regulatory Update",
               "https://pharma.economictimes.indiatimes.com/rss/regulatory-update",
               "pharma.economictimes.indiatimes.com", "", "pharma_cdmo"),
    SectorFeed("express-pharma", "Express Pharma",
               "https://www.expresspharma.in/feed/",
               "expresspharma.in", "", "pharma_cdmo"),
    SectorFeed("fda-drugs", "US FDA: What's New Related to Drugs",
               "https://www.fda.gov/about-fda/contact-fda/stay-informed/rss-feeds/drugs/rss.xml",
               "fda.gov", "US", "pharma_cdmo"),
    SectorFeed("ema-news", "EMA: News and Press Releases",
               "https://www.ema.europa.eu/en/news.xml",
               "ema.europa.eu", "EU", "pharma_cdmo"),
    SectorFeed("bioenergy-times-cbg", "BioEnergy Times: Biogas & CBG",
               "https://bioenergytimes.com/category/all-news/biogas-cbg/feed/",
               "bioenergytimes.com", "", "gobardhan"),
    SectorFeed("cgd-india", "CGD India",
               "https://cgdindia.net/feed/",
               "cgdindia.net", "IN", "gobardhan"),
    SectorFeed("et-energy-renewable", "ET EnergyWorld: Renewable",
               "https://energy.economictimes.indiatimes.com/rss/renewable",
               "energy.economictimes.indiatimes.com", "", "gobardhan"),
    SectorFeed("et-oil-gas", "The Economic Times: Oil & Gas",
               "https://economictimes.indiatimes.com/industry/energy/oil-gas/rssfeeds/13358368.cms",
               "economictimes.indiatimes.com", "", "samudra_manthan"),
    SectorFeed("offshore-technology", "Offshore Technology",
               "https://www.offshore-technology.com/feed/",
               "offshore-technology.com", "", "samudra_manthan"),
)


def _publisher_article_url(url: str, feed: SectorFeed) -> str:
    # Some official feeds still emit HTTP links for their HTTPS site.
    if not isinstance(url, str):
        return ""
    if url.startswith("http://"):
        url = "https://" + url.removeprefix("http://")
    link = canonical_url(url)
    if not link:
        return ""
    parts = urlsplit(link)
    host = parts.hostname or ""
    if host != feed.host and not host.endswith("." + feed.host):
        return ""
    if not parts.path.strip("/") or parts.path.startswith("/rss/"):
        return ""
    return link


def _collect_one(feed: SectorFeed, today: date, *, timeout=20, discovery=False) -> tuple[dict, list[dict]]:
    from .media import fetch_rss

    status = {"source": feed.name, "source_id": feed.id, "url": feed.url,
              "source_type": "SECTOR_RSS", "scheme_ids": [feed.scheme]}
    try:
        articles = fetch_rss(feed.name, feed.url, timeout=timeout)
    except Exception as exc:
        code = getattr(getattr(exc, "response", None), "status_code", None)
        logger.warning("Sector RSS %s unavailable: %s", feed.id, str(exc)[:180])
        return {**status, "status": f"HTTP_{code}" if code else "FAILED",
                "event_count": 0, "error": str(exc)[:180]}, []

    news = []
    for article in articles:
        link = _publisher_article_url(article.url, feed)
        title = clean(article.title, 180)
        stamp = article.published_at
        if not link or not title or stamp is None:
            continue
        age = (today - stamp.astimezone(INDIA_TIME).date()).days
        cue = sector_news_cue(feed.scheme, title)
        if not 0 <= age <= POLICY_NEWS_DAYS or (not cue and (not discovery or age > 7)):
            continue
        news.append({
            "title": title, "url": link, "source": feed.name, "source_id": feed.id,
            "published_at": stamp.isoformat(), "scheme_id": feed.scheme,
            "source_type": "SECTOR_RSS" if cue else "PUBLISHER_RSS",
            "event_type": "SECTOR_NEWS" if cue else "DISCOVERY_LEAD",
            "geography": feed.geography,
        })
    return {**status, "status": "OK" if news else ("FILTERED_EMPTY" if articles else "EMPTY"),
            "fetched_count": len(articles), "event_count": len(news)}, news


def collect_sector_news(enabled: set[str], as_of: date | None = None) -> tuple[list[dict], list[dict]]:
    """Check each endpoint once. A denied or dead source never blocks the others."""
    today = as_of or now_utc().astimezone(INDIA_TIME).date()
    feeds = [feed for feed in SECTOR_FEEDS if feed.scheme in enabled]
    if not feeds:
        return [], []
    rows: dict[tuple[str, str], dict] = {}
    health = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for status, news in pool.map(lambda feed: _collect_one(feed, today), feeds):
            health.append(status)
            for row in news:
                key = (row["scheme_id"], row["url"])
                previous = rows.get(key)
                if previous is None or row["published_at"] < previous["published_at"]:
                    rows[key] = row
    return sorted(rows.values(), key=lambda row: row["published_at"], reverse=True), health


# Limit request-time network fan-out; keep different publishers where possible.
_RESEARCH_FEEDS = {
    "gobardhan": {"bioenergy-times-cbg", "cgd-india"},
    "samudra_manthan": {"et-oil-gas", "offshore-technology"},
    "pharma_cdmo": {"et-pharma-industry", "express-pharma"},
}


def search_sector_publishers(scheme_id: str, today: date) -> tuple[list[dict], list[dict]]:
    """Re-fetch two public sources at request time; no article crawling or browser login."""
    feeds = [feed for feed in SECTOR_FEEDS if feed.scheme == scheme_id and
             feed.id in _RESEARCH_FEEDS.get(scheme_id, set())]
    if not feeds:
        return [], []
    rows = []
    health = []
    with ThreadPoolExecutor(max_workers=2) as pool:
        for record, articles in pool.map(lambda feed: _collect_one(feed, today, timeout=(10, 8), discovery=True), feeds):
            health.append(record)
            rows.extend(articles)
    return rows, health
