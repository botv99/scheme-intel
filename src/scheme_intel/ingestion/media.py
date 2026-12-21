"""Collect configured news with source-specific health and precise watchlist matching."""
from __future__ import annotations

import html
import re
from urllib.parse import urlsplit

import feedparser
import requests

from ..exceptions import DataParseError
from ..logger import get_logger
from ..models import Article
from ..sources import _date, scan_page
from .models import MediaArticle

logger = get_logger(__name__)

DEFAULT_WATCH_WORDS = ["tender", "contract", "order", "award", "LOA"]
_COMPANY_SUFFIX = re.compile(r"(?:\s+(?:limited|ltd|inc|plc|corp|corporation|pvt))+$", re.I)
_AMBIGUOUS = frozenset({
    "oil", "gas", "bank", "power", "energy", "finance", "india", "industries", "green",
    "cement", "pharma", "capital", "global", "national", "auto", "metals", "digital",
})


def _plain(text: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", " ", str(text or "")))


def _words(value: str) -> str:
    return " ".join(re.findall(r"[\w]+", value.casefold()))


def _url(value: str) -> bool:
    try:
        u = urlsplit(value)
        return u.scheme in {"http", "https"} and bool(u.hostname) and not (u.username or u.password)
    except (TypeError, ValueError):
        return False


def _watch_terms(config: dict) -> list[str]:
    """Prefilter HTML anchors; the same strict matcher still checks resulting articles."""
    aliases = list(config.get("scheme", {}).get("aliases", []))
    for stock in config.get("stocks", []):
        aliases.append(stock.get("name", ""))
        aliases.extend(stock.get("aliases", []) or [])
        aliases.append(stock.get("symbol", ""))
    return list(dict.fromkeys(a for a in aliases if isinstance(a, str) and a.strip()))


def _matches(article: Article, aliases: list[str]) -> list[str]:
    """Return explicitly supplied aliases mentioned as whole words (legacy helper)."""
    text = f" {_words(_plain(article.title) + ' ' + _plain(article.summary))} "
    return [a for a in aliases if _words(a) and f" {_words(a)} " in text]


def match_article_companies(article: Article, stocks: list[dict]) -> list[dict]:
    """Match names/aliases conservatively; unqualified ticker-like terms are ambiguous."""
    raw = f"{_plain(article.title)} {_plain(article.summary)}"
    text = f" {_words(raw)} "
    matched: list[dict] = []
    term_symbols: dict[str, set[str]] = {}
    base_symbols: dict[str, set[str]] = {}

    def terms(stock):
        name = str(stock.get("name") or "").strip()
        return [name, _COMPANY_SUFFIX.sub("", name), *(stock.get("aliases") or [])]

    for stock in stocks:
        symbol = str(stock.get("symbol") or "").strip().upper()
        if not symbol:
            continue
        base_symbols.setdefault(symbol.split(".")[0], set()).add(symbol)
        for alias in terms(stock):
            if isinstance(alias, str) and (norm := _words(alias)):
                term_symbols.setdefault(norm, set()).add(symbol)

    for stock in stocks:
        symbol = str(stock.get("symbol") or "").strip().upper()
        name = str(stock.get("name") or "").strip()
        if not symbol or not name:
            continue
        base, _, exchange = symbol.partition(".")
        # An exchange-qualified ticker or explicit cashtag is much stronger than
        # a bare token (e.g. OIL, IOC, GAIL or ordinary words like GLAND).
        exchange_name = {"NS": "NSE", "BO": "BSE"}.get(exchange)
        qualifiers = [rf"\${re.escape(base)}"] if len(base) >= 2 and len(base_symbols[base]) == 1 else []
        if exchange_name:
            qualifiers += [re.escape(symbol), rf"{exchange_name}\s*:\s*{re.escape(base)}"]
        explicit = qualifiers and re.search(r"(?<![\w])(?:" + "|".join(qualifiers) + r")(?![\w])", raw, re.I)
        mentions = [
            alias for alias in terms(stock) if isinstance(alias, str) and (
                (norm := _words(alias)) and norm != base.casefold() and len(term_symbols[norm]) == 1
                and (len(norm.split()) > 1 or (len(norm) >= 4 and norm not in _AMBIGUOUS))
                and f" {norm} " in text
            )
        ]
        if explicit or mentions:
            matched.append({
                "symbol": symbol,
                "name": name,
                "scheme_ids": stock.get("scheme_ids", []),
            })
    return matched


def _media_article(article: Article, aliases: list[str]) -> MediaArticle | None:
    matched = _matches(article, aliases)
    if not matched:
        return None
    return MediaArticle(
        title=article.title,
        url=article.url,
        source=article.source,
        published_at=article.published_at.isoformat() if article.published_at else None,
        matched_stocks=matched,
        summary=article.summary,
    )


def fetch_rss(name: str, url: str, timeout: int | tuple[int, int] = 20) -> list[Article]:
    """Read RSS over normal HTTP. A rejected or malformed response is not an empty feed."""
    response = requests.get(url, timeout=timeout, headers={"User-Agent": "scheme-intel/0.4"})
    response.raise_for_status()
    feed = feedparser.parse(response.content)
    if not feed.version or (feed.bozo and not feed.entries):
        raise DataParseError(f"{name}: response was not a readable RSS/Atom feed")
    return [
        Article(
            title=entry.get("title", ""),
            url=entry.get("link", ""),
            source=name,
            published_at=_date(entry.get("published")),
            summary=entry.get("summary", ""),
        )
        for entry in feed.entries
    ]


def _articles_from_rss(feed_url: str, source_name: str) -> list[Article]:
    return fetch_rss(source_name, feed_url)


def _articles_from_pages(pages: list[str], source_name: str, aliases: list[str]) -> list[Article]:
    return [article for page in pages for article in scan_page(source_name, page, aliases)]


def _endpoints(config: dict) -> list[dict]:
    """Merge duplicate endpoint URLs while preserving their collection contexts."""
    endpoints: dict[tuple[str, str], dict] = {}
    for source in config.get("ingestion", {}).get("news_sources", []):
        if not isinstance(source, dict) or source.get("enabled") is False:
            continue
        for field, kind in (("rss", "RSS"), ("pages", "PAGE")):
            values = source.get(field) or []
            if isinstance(values, str):
                values = [values]
            for url in values:
                if not isinstance(url, str) or not url.strip():
                    continue
                url = url.strip()
                key = (kind, url)
                endpoint = endpoints.setdefault(key, {
                    "name": source.get("name") or "Unknown media source",
                    "url": url,
                    "kind": kind,
                    "scheme_ids": set(),
                    "geography": source.get("geography"),
                })
                endpoint["scheme_ids"].update(source.get("scheme_ids") or [])
                if endpoint["geography"] and source.get("geography") not in (None, endpoint["geography"]):
                    endpoint["geography"] = None
    return list(endpoints.values())


def collect_news(config: dict) -> tuple[list[dict], list[dict]]:
    """Return news and errors; populate the optional per-endpoint health sink."""
    errors: list[dict] = []
    matched: dict[str, dict] = {}
    health = config.get("_media_source_health")
    aliases = _watch_terms(config)
    stocks = config.get("stocks", [])
    for endpoint in _endpoints(config):
        name, url, kind = endpoint["name"], endpoint["url"], endpoint["kind"]
        scope = sorted(endpoint["scheme_ids"])
        status = {"source": name, "url": url, "source_type": kind, "scheme_ids": scope}
        try:
            if not _url(url):
                raise ValueError("Source URL is not public-format HTTP(S)")
            articles = _articles_from_rss(url, name) if kind == "RSS" else _articles_from_pages([url], name, aliases)
        except Exception as exc:
            logger.warning("Media source %s failed: %s", name, str(exc)[:180])
            cause = exc
            code = None
            seen: set[int] = set()
            while cause is not None and id(cause) not in seen:
                seen.add(id(cause))
                code = getattr(getattr(cause, "response", None), "status_code", None)
                if code:
                    break
                cause = cause.__cause__ or cause.__context__
            state = f"HTTP_{code}" if code else "FAILED"
            errors.append({**status, "status": state, "error": str(exc)[:180]})
            if health is not None:
                health.append({**status, "status": state, "event_count": 0})
            continue
        hits = 0
        for article in articles:
            if not article.title.strip() or not _url(article.url):
                continue
            companies = match_article_companies(article, stocks)
            if not companies:
                continue
            hits += 1
            item = matched.get(article.url)
            names = sorted({company["name"] for company in companies})
            symbols = sorted({company["symbol"] for company in companies})
            schemes = sorted({sid for c in companies for sid in c["scheme_ids"]})
            published = article.published_at.isoformat() if article.published_at else None
            if item is None:
                item = {
                    "title": _plain(article.title), "url": article.url, "source": article.source,
                    "published_at": published, "summary": _plain(article.summary),
                    "source_type": "MEDIA", "matched_stocks": names, "matched_symbols": symbols,
                    "scheme_ids": schemes,
                }
                if endpoint["geography"]:
                    item["geography"] = endpoint["geography"]
                matched[article.url] = item
            else:
                for key, values in (("matched_stocks", names), ("matched_symbols", symbols), ("scheme_ids", schemes)):
                    item[key] = sorted(set(item[key]).union(values))
                if published and not item["published_at"]:
                    item["published_at"] = published
        if health is not None:
            health.append({
                **status, "status": "OK" if hits else ("FILTERED_EMPTY" if articles else "EMPTY"),
                "fetched_count": len(articles), "event_count": hits,
            })

    from .sector_news import collect_sector_news

    sector_news, sector_health = collect_sector_news(set(config.get("_sector_news_schemes") or ()))
    if health is not None:
        health.extend(sector_health)
    errors.extend(row for row in sector_health if "error" in row)
    result = sorted([*matched.values(), *sector_news], key=lambda item: item["published_at"] or "", reverse=True)
    logger.info("Media news: %d unique matching articles", len(result))
    return result, errors
