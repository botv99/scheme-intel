"""
Unit tests for pharma_cdmo production wiring fixes:
(a) USFDA / Federal Register / DGTR / CDSCO / EMA / MHRA Tier-1 recognition
(b) Coordinator RSS keyword filtering, title+summary entity matching, and JSON API parsing
(c) pharma_cdmo_meta embedded in built IntelligenceSnapshot JSON (incl. 2027-12 timeline)
(d) config/pharma_cdmo.yaml explicit screener_id for all 14 stocks
(e) ingest._merge_scheme_report preserves existing stocks without overwriting
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch
import yaml

from scheme_intel.models import Article, TIER_1_GOV_REGULATOR, resolve_source_tier
from scheme_intel.ingestion.coordinator import SchemeIngestionCoordinator
from scheme_intel.intelligence_memory.builder import IntelligenceSnapshotBuilder
from scheme_intel.ingest import _merge_scheme_report


def test_tier1_pharma_regulator_classification():
    samples = [
        ("USFDA Warning Letters", "https://www.fda.gov/warning-letters"),
        ("US Federal Register", "https://www.federalregister.gov/api/v1/documents.json"),
        ("DGTR Anti-Dumping", "https://www.dgtr.gov.in/anti-dumping-cases"),
        ("Department of Pharmaceuticals", "https://pharmaceuticals.gov.in/"),
        ("CDSCO Circular", "https://cdsco.gov.in/"),
        ("EMA Notice", "https://www.ema.europa.eu/"),
        ("UK-MHRA Alert", "https://www.gov.uk/mhra"),
    ]
    for name, url in samples:
        assert resolve_source_tier(name, url) == TIER_1_GOV_REGULATOR, f"Expected Tier 1 for {name}"


def test_coordinator_keyword_filtering_and_api_parsing():
    now = datetime.now(timezone.utc)
    mock_articles = [
        # Unrelated market article -> MUST be filtered out for pharma_cdmo
        Article(
            title="IT index rallies as TCS and Infosys gain 3%",
            url="https://www.livemint.com/it-rally",
            source="Mint",
            published_at=now,
            summary="Software exporters outperform benchmark indices.",
        ),
        # Relevant article matching alias/ticker in summary -> MUST be kept + entity matched
        Article(
            title="China+1 CDMO demand accelerates for peptide APIs",
            url="https://www.livemint.com/cdmo-demand",
            source="Mint",
            published_at=now,
            summary="Analysts highlight BLUEJET and Ami Organics (ACUTAAS) as beneficiaries.",
        ),
    ]

    mock_api_resp = MagicMock()
    mock_api_resp.status_code = 200
    mock_api_resp.content = b"1"
    mock_api_resp.json.return_value = {
        "results": [
            {
                "title": "BIOSECURE Act Biotechnology Company of Concern Guidance",
                "abstract": "Impact on global CDMO supply chains and Divi's Laboratories contracts.",
                "publication_date": "2026-12-19",
                "html_url": "https://www.federalregister.gov/d/2026-12345",
            },
            {
                "title": "Unrelated agricultural subsidy notice",
                "abstract": "Crop insurance filing update.",
                "publication_date": "2026-12-19",
                "html_url": "https://www.federalregister.gov/d/2026-99999",
            },
        ]
    }

    coord = SchemeIngestionCoordinator(timeout=5)
    with patch("scheme_intel.ingestion.coordinator.fetch_rss", return_value=mock_articles), \
         patch("scheme_intel.ingestion.coordinator.requests.get", return_value=mock_api_resp):
        batch = coord.ingest_scheme("pharma_cdmo")

    titles = [e.title for e in batch.events]
    assert not any("TCS and Infosys" in t for t in titles)
    assert any("China+1 CDMO demand" in t for t in titles)
    assert any("BIOSECURE Act" in t for t in titles)
    assert not any("agricultural subsidy" in t for t in titles)

    # Entity matching catches aliases/tickers in summary
    cdmo_evt = next(e for e in batch.events if "China+1 CDMO demand" in e.title)
    assert "Blue Jet Healthcare" in cdmo_evt.entities
    assert "Acutaas Chemicals" in cdmo_evt.entities

    # API event matched Divi's from abstract
    fr_evt = next(e for e in batch.events if "BIOSECURE Act" in e.title)
    assert "Divi's Laboratories" in fr_evt.entities
    assert fr_evt.event_type == "REGULATORY_POLICY"


def test_snapshot_embeds_pharma_cdmo_meta_and_2027_12_timeline():
    builder = IntelligenceSnapshotBuilder()
    snap = builder.build(scheme_id="pharma_cdmo")
    raw_json = json.loads(snap.model_dump_json())

    meta = raw_json["schemes"]["pharma_cdmo"]["pharma_cdmo_meta"]
    assert meta is not None
    assert meta["scheme_id"] == "pharma_cdmo"
    assert len(meta["stocks"]) == 14

    bluejet = meta["stocks"]["BLUEJET"]
    for key in (
        "tier", "segment", "ttm_pe", "valuation", "roce", "opm",
        "guidance", "niches", "usfda_status", "ksm_risk", "concentration_risk", "upgrade_blocker",
    ):
        assert key in bluejet

    assert meta["stocks"]["SENORES"]["upgrade_blocker"] == "Debtor days (187) must drop below 120."
    assert len(meta["trade_deals_summary"]) == 4
    assert len(meta["excluded_orange_watchlist"]) == 7

    months = [e["month"] for e in meta["timeline_events"]]
    assert "2027-12" in months


def test_pharma_cdmo_yaml_has_all_14_screener_ids():
    cfg_path = Path(__file__).resolve().parents[1] / "config" / "pharma_cdmo.yaml"
    with cfg_path.open("r", encoding="utf-8") as handle:
        cfg = yaml.safe_load(handle)

    assert len(cfg["stocks"]) == 14
    for stock in cfg["stocks"]:
        assert stock["symbol"].endswith(".NS")
        assert stock.get("screener_id") == stock["symbol"].split(".")[0]

    tickers = {s["screener_id"] for s in cfg["stocks"]}
    for must_have in ("ANTHEM", "ACUTAAS", "INNOVACAP", "SENORES"):
        assert must_have in tickers


def test_ingest_merge_preserves_existing_stocks():
    base = {
        "prices": [{"symbol": "PRAJIND.NS", "close": 500.0}],
        "bulk_deals": [],
        "announcements": [{"title": "GOBARdhan order", "url": "https://a.test/1", "symbol": "PRAJIND.NS"}],
        "news": [{"title": "Praj news", "url": "https://a.test/n1"}],
        "source_errors": [],
    }
    extra = {
        "prices": [
            {"symbol": "PRAJIND.NS", "close": 999.0},  # must NOT overwrite
            {"symbol": "BLUEJET.NS", "close": 750.0},
        ],
        "bulk_deals": [],
        "announcements": [{"title": "USFDA EIR", "url": "https://b.test/1", "symbol": "BLUEJET.NS"}],
        "news": [{"title": "Blue Jet update", "url": "https://b.test/n1"}],
        "source_errors": [],
    }
    merged = _merge_scheme_report(base, extra)
    by_sym = {p["symbol"]: p["close"] for p in merged["prices"]}
    assert by_sym == {"PRAJIND.NS": 500.0, "BLUEJET.NS": 750.0}
    assert len(merged["announcements"]) == 2
    assert len(merged["news"]) == 2


def test_stage2_pipeline_tags_pharma_cdmo_scheme_id(tmp_path):
    from scheme_intel.stage2.pipeline import Stage2Pipeline
    from scheme_intel.stage2.providers.mock import MockProvider

    cfg_path = str(Path(__file__).resolve().parents[1] / "config" / "pharma_cdmo.yaml")
    pipe = Stage2Pipeline(
        provider=MockProvider(),
        db_path=tmp_path / "stage2_pharma.db",
        config_path=cfg_path,
        mode="mock",
        scheme_id="pharma_cdmo",
    )
    res = pipe.run(session_date="2026-12-20", dry_run=False, send=False)
    setups = res["setups"]
    assert len(setups) == 14
    assert all(s.scheme_id == "pharma_cdmo" for s in setups)

    persisted = pipe.db.list_setups(scheme_id="pharma_cdmo")
    assert len(persisted) == 14
    assert all(s.scheme_id == "pharma_cdmo" for s in persisted)
    # Zero leakage into gobardhan partition
    assert pipe.db.list_setups(scheme_id="gobardhan") == []


def test_ingest_merges_coordinator_events_for_pharma_cdmo(tmp_path):
    from scheme_intel import ingest as ingest_mod
    from scheme_intel.ingestion.models import NormalizedSchemeEvent, SchemeIngestionBatch

    fake_event = NormalizedSchemeEvent(
        event_id="EVT-USFDA-TEST-01",
        scheme_id="pharma_cdmo",
        source_id="usfda_warning_letters",
        event_type="REGULATORY_POLICY",
        title="USFDA issues Warning Letter update",
        content="Detailed FDA regulatory text",
        summary="Summary of FDA letter",
        published_at="2026-12-20T01:00:00+00:00",
        retrieved_at="2026-12-20T01:05:00+00:00",
        url="https://www.fda.gov/warning-letters/test",
    )
    fake_batch = SchemeIngestionBatch(
        scheme_id="pharma_cdmo",
        run_id="RUN-TEST",
        timestamp="2026-12-20T01:05:00+00:00",
        events=[fake_event],
    )

    fake_root = tmp_path
    (fake_root / "config").mkdir()
    (fake_root / "config" / "pharma_cdmo.yaml").write_text("stocks: []\n", encoding="utf-8")

    with patch.object(ingest_mod, "ROOT", fake_root), \
         patch.object(ingest_mod, "load_config", return_value={"stocks": []}), \
         patch.object(ingest_mod, "collect_prices", return_value=[]), \
         patch.object(ingest_mod, "collect_exchange_activity", return_value=([], [], [])), \
         patch.object(ingest_mod, "collect_news", return_value=([], [])), \
         patch("scheme_intel.ingestion.coordinator.SchemeIngestionCoordinator.ingest_scheme", return_value=fake_batch):
        report = ingest_mod.ingest(include_schemes=["pharma_cdmo"])

    saved = json.loads((fake_root / "data" / "ingested.json").read_text(encoding="utf-8"))
    assert len(saved["news"]) == 1
    item = saved["news"][0]
    assert item["title"] == "USFDA issues Warning Letter update"
    assert item["url"] == "https://www.fda.gov/warning-letters/test"
    assert item["source"] == "usfda_warning_letters"
    assert item["published_at"] == "2026-12-20T01:00:00+00:00"
    assert item["summary"] == "Summary of FDA letter"
    assert item["scheme_id"] == "pharma_cdmo"
