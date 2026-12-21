from datetime import date, datetime, timezone
from types import SimpleNamespace

import requests

from scheme_intel.ingestion import media, sector_news
from scheme_intel.mega_trend.evidence import attribute
from scheme_intel.models import Article

DAY = date(2026, 12, 21)
NOW = datetime(2026, 12, 21, 10, tzinfo=timezone.utc)


def article(title, url, stamp=NOW):
    return Article(title, url, "fixture", stamp, summary="Full body should not be copied")


def test_three_sector_scan_does_not_need_a_watchlist(monkeypatch):
    expected = {
        "et-pharma-industry": "Drug manufacturing investments rise",
        "et-energy-renewable": "India announces new compressed biogas plants",
        "et-oil-gas": "Government opens deepwater bidding",
    }
    feeds = tuple(feed for feed in sector_news.SECTOR_FEEDS if feed.id in expected)
    assert {feed.scheme for feed in feeds} == {"gobardhan", "pharma_cdmo", "samudra_manthan"}
    monkeypatch.setattr(sector_news, "SECTOR_FEEDS", feeds)
    def fake_fetch(name, url, timeout):
        feed = next(feed for feed in feeds if feed.url == url)
        host = feed.host
        return [
            article(expected[feed.id], f"https://{host}/one?utm_source=rss"),
            article(expected[feed.id], f"https://{host}/one"),
            article("World cricket finals", f"https://{host}/irrelevant"),
            article("New deepwater licenses", f"https://{host}/other"),
            article(expected[feed.id], f"https://{host}/undated", None),
            article(expected[feed.id], f"https://{host}/future", NOW.replace(day=22)),
            article(expected[feed.id], "https://wrong.example/item"),
        ]
    monkeypatch.setattr(media, "fetch_rss", fake_fetch)
    monkeypatch.setattr(sector_news, "now_utc", lambda: NOW)
    health = []
    symbols, themes = attribute(
        media.collect_news({"stocks": [], "_media_source_health": health,
                            "_sector_news_schemes": [f.scheme for f in feeds]})[0],
        [SimpleNamespace(enabled=True, id=f.scheme, rules={}, watchlist=[
            SimpleNamespace(symbol="TEST.NS", name="Drug Manufacturing Investments", aliases=[])
        ]) for f in feeds], DAY,
    )
    assert not symbols
    assert {key: len(values) for key, values in themes.items()} == {
        "pharma_cdmo": 1, "gobardhan": 1, "samudra_manthan": 2,
    }
    assert all(row["status"] == "OK" for row in health)
    assert not any(row["summary"] for rows in themes.values() for row in rows)


def test_forbidden_does_not_stop_an_independent_source(monkeypatch):
    blocked, backup = [f for f in sector_news.SECTOR_FEEDS if f.scheme == "samudra_manthan"][:2]
    monkeypatch.setattr(sector_news, "SECTOR_FEEDS", (blocked, backup))
    calls = []
    def fake_fetch(name, url, timeout):
        calls.append(url)
        if url == blocked.url:
            response = requests.Response()
            response.status_code = 403
            raise requests.HTTPError("Forbidden", response=response)
        return [article("International deepwater drilling update", f"https://{backup.host}/article")]
    monkeypatch.setattr(media, "fetch_rss", fake_fetch)
    rows, health = sector_news.collect_sector_news({"samudra_manthan"}, as_of=DAY)
    assert sorted(calls) == sorted([blocked.url, backup.url])
    assert [h["status"] for h in health] == ["HTTP_403", "OK"]
    assert rows[0]["source_id"] == backup.id


def test_accessible_but_unrelated_feed_is_filtered_empty(monkeypatch):
    feed = next(f for f in sector_news.SECTOR_FEEDS if f.id == "fda-drugs")
    monkeypatch.setattr(sector_news, "SECTOR_FEEDS", (feed,))
    monkeypatch.setattr(media, "fetch_rss", lambda *args, **kwargs: [
        article("Generic Drug Approvals", "http://www.fda.gov/drugs/generic-drug-approvals"),
    ])
    rows, health = sector_news.collect_sector_news({"pharma_cdmo"}, as_of=DAY)
    assert rows == []
    assert health[0]["status"] == "FILTERED_EMPTY"
    assert health[0]["fetched_count"] == 1
    assert sector_news.collect_sector_news({"disabled_theme"}, as_of=DAY) == ([], [])
