import importlib

import requests

from scheme_intel.ingestion import media
from scheme_intel.ingestion.adapters.base import SourceHealthRecord
from scheme_intel.ingestion.models import NormalizedSchemeEvent, SchemeIngestionBatch
from scheme_intel.models import Article
from scheme_intel.schemes.models import SchemeConfig, SchemeSource, SchemeStock
from scheme_intel.schemes.registry import SchemeRegistry

ing = importlib.import_module("scheme_intel.ingest")


def test_media_uses_company_mentions_not_ambiguous_bare_tickers(monkeypatch):
    stocks = [
        {"name": "Oil India Limited", "symbol": "OIL.NS", "aliases": ["OIL"], "scheme_ids": ["energy"]},
        {"name": "Gland Pharma", "symbol": "GLAND.NS", "aliases": ["Gland"], "scheme_ids": ["pharma"]},
    ]
    articles = [
        Article("Oil prices rose", "https://press.test/crude", "Test", None),
        Article("Report on thyroid gland disease", "https://press.test/report", "Test", None),
        Article("Oil India raises output", "https://press.test/first", "Test", None),
        Article("NSE:GLAND declares results", "https://press.test/second", "Test", None),
    ]
    seen = []
    def fetch(url, name):
        seen.append(url)
        if url.endswith("blocked"):
            response = requests.Response()
            response.status_code = 403
            raise requests.HTTPError("Forbidden", response=response)
        return articles
    monkeypatch.setattr(media, "_articles_from_rss", fetch)
    health = []
    news, errors = media.collect_news({
        "stocks": stocks,
        "ingestion": {"news_sources": [
            {"name": "Test", "rss": ["https://press.test/feed", "https://press.test/blocked"], "scheme_ids": ["energy"]},
            {"name": "Same feed", "rss": "https://press.test/feed", "scheme_ids": ["pharma"]},
        ]},
        "_media_source_health": health,
    })
    assert len(seen) == 2
    assert [item["matched_symbols"] for item in news] == [["OIL.NS"], ["GLAND.NS"]]
    assert news[0]["published_at"] is None
    assert errors[0]["status"] == "HTTP_403"
    assert health[0]["scheme_ids"] == ["energy", "pharma"]
    assert health[0]["event_count"] == 2


def test_research_universe_merges_watchlists_sources_and_coordinator_provenance(tmp_path, monkeypatch):
    monkeypatch.setattr(ing, "ROOT", tmp_path)
    (tmp_path / "config").mkdir()
    legacy_path = tmp_path / "config" / "pharma_cdmo.yaml"
    legacy_path.touch()
    base = {
        "stocks": [{"name": "Oil India Limited", "symbol": "OIL.NS", "aliases": ["Oil India"]}],
        "ingestion": {"news_sources": [{"name": "Base", "rss": "https://press.test/feed"}]},
    }
    topical = {"stocks": [], "ingestion": {"news_sources": [{"name": "Pharma", "rss": "https://press.test/pharma"}]}}
    monkeypatch.setattr(ing, "load_config", lambda path=None: topical if path == legacy_path else base)
    fda = SchemeSource(id="fda", name="US FDA", type="rss", url="https://fda.gov/rss", tier=1)
    press = SchemeSource(id="press", name="Energy bureau", type="rss", url="https://press.test/energy", tier=3)
    nse = SchemeSource(id="nse", name="NSE", type="filing", url="https://nseindia.com/filings", tier=1)
    oil = SchemeStock(name="Oil India Limited", symbol="OIL.NS", aliases=["OIL"])
    schemes = [
        SchemeConfig(id="gobardhan", name="Base", watchlist=[oil]),
        SchemeConfig(id="samudra_manthan", name="Energy", sources=[press, nse], watchlist=[oil]),
        SchemeConfig(id="pharma_cdmo", name="Pharma", sources=[fda], watchlist=[SchemeStock(name="Gland Pharma", symbol="GLAND.NS")]),
    ]
    monkeypatch.setattr(SchemeRegistry, "get_active_schemes", lambda: schemes)
    monkeypatch.setattr(ing, "collect_prices", lambda config: [])
    monkeypatch.setattr(ing, "collect_exchange_activity", lambda config, days_back=None: ([], [], []))
    captures = []
    def news(config):
        captures.append(config)
        return [], []
    monkeypatch.setattr(ing, "collect_news", news)

    now = "2026-12-21T01:00:00+00:00"
    published = "2026-12-20T09:10:00+00:00"
    document = "https://nseindia.com/document.pdf"
    def batch(self, sid):
        kwargs = {"scheme_id": sid, "run_id": "test", "timestamp": now}
        if sid == "samudra_manthan":
            return SchemeIngestionBatch(**kwargs, source_health={"nse": "OK"}, events=[NormalizedSchemeEvent(
                scheme_id=sid, event_id="e-file", source_id="nse", title="Unaudited results", content="Results",
                event_type="EXCHANGE_FILING", url=document, published_at=published, retrieved_at=now,
                evidence=[{"exchange": "NSE", "url": document, "symbol": "OIL"}],
            )])
        if sid == "pharma_cdmo":
            return SchemeIngestionBatch(
                **kwargs, source_health={"fda": "HTTP_403"},
                source_health_records=[SourceHealthRecord(source_id="fda", status="HTTP_403")],
                events=[NormalizedSchemeEvent(
                    scheme_id=sid, event_id="e-fda", source_id="fda", title="New warning letter", content="Regulatory notice",
                    published_at=now, retrieved_at=now, url="https://fda.gov/letter",
                )],
            )
        return SchemeIngestionBatch(**kwargs)
    monkeypatch.setattr("scheme_intel.ingestion.coordinator.SchemeIngestionCoordinator.ingest_scheme", batch)

    result = ing.ingest(research_universe=True)
    assert len(captures) == 1
    cfg = captures[0]
    assert {row["rss"] for row in cfg["ingestion"]["news_sources"]} == {
        "https://press.test/feed", "https://press.test/energy", "https://press.test/pharma"
    }
    assert cfg["stocks"][0]["scheme_ids"] == ["gobardhan", "samudra_manthan"]
    by_id = {row["event_id"]: row for row in result["news"]}
    assert by_id["e-file"]["issuer_symbol"] == "OIL.NS"
    assert by_id["e-file"]["matched_symbols"] == []
    assert by_id["e-file"]["published_at"] == published
    assert by_id["e-file"]["url"] == document
    assert by_id["e-file"]["geography"] == "IN"
    assert by_id["e-fda"]["published_at"] is None
    assert by_id["e-fda"]["source_type"] == "REGULATORY"
    assert by_id["e-fda"]["geography"] == "US"
    assert result["source_health"]["coordinator::pharma_cdmo::fda"] == "HTTP_403"
    assert len(result["source_errors"]) == 1
    assert not any("include_scheme" in err["source"] for err in result["source_errors"])


def test_merge_deals_distinguishes_parties_direction_date_and_terms():
    common = {"exchange": "NSE", "deal_type": "bulk", "date": "2026-12-21", "symbol": "OIL",
              "client": "Company A", "side": "BUY", "quantity": 5000.0, "price": 311.0}
    report = ing._merge_scheme_report({"bulk_deals": [common]}, {"bulk_deals": [
        {**common, "in_watchlist": True}, {**common, "client": "Company B"}, {**common, "side": "SELL"},
        {**common, "date": "2026-12-20"}, {**common, "quantity": 6000.0}, {**common, "price": 311.5},
    ]})
    assert len(report["bulk_deals"]) == 6
    assert report["bulk_deals"][0]["in_watchlist"] is True

def test_shared_alias_does_not_attach_news_to_multiple_distinct_issuers():
    stocks = [
        {"name": "Example Consumer", "symbol": "EXCON.NS", "aliases": ["Example"]},
        {"name": "Example Capital", "symbol": "EXCAP.NS", "aliases": ["Example"]},
    ]
    generic = Article("Example adds a factory", "https://press.test/unknown", "Test", None)
    specific = Article("Example Consumer adds a factory", "https://press.test/one", "Test", None)
    assert media.match_article_companies(generic, stocks) == []
    assert [row["symbol"] for row in media.match_article_companies(specific, stocks)] == ["EXCON.NS"]
