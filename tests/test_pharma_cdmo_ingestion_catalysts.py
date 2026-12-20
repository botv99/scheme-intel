"""
Unit tests for pharma_cdmo news ingestion sources, 6 CDMO catalyst categories,
persistent stale-news rules, resolution logic, and timeline injection.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from scheme_intel.models import Article
from scheme_intel.catalyst import (
    MATERIAL_EVENTS,
    CDMO_CATALYST_SPECS,
    classify,
    classify_cdmo,
)
from scheme_intel.db import SchemeIntelDB
from scheme_intel.reliability import (
    is_stale,
    is_catalyst_stale,
    resolve_active_catalysts,
    SourceReliabilityTracker,
)
from scheme_intel.schemes.pharma_cdmo.sources import (
    PHARMA_CDMO_SOURCES,
    PHARMA_CDMO_TICKERS,
)
from scheme_intel.schemes.pharma_cdmo.memory import get_active_timeline_events
from scheme_intel.intelligence_memory.builder import IntelligenceSnapshotBuilder


def test_pharma_cdmo_sources_and_weights():
    assert len(PHARMA_CDMO_TICKERS) == 14
    by_id = {s.id: s for s in PHARMA_CDMO_SOURCES}

    # Tier 1 sources carry weight 1.15
    for sid in (
        "usfda_warning_letters",
        "usfda_recalls_medwatch",
        "us_federal_register_biosecure",
        "nse_pharma_announcements",
        "bse_pharma_announcements",
        "pib_dop_dgtr",
    ):
        assert sid in by_id
        assert by_id[sid].tier == 1
        assert by_id[sid].weight == 1.15

    # Federal Register keyword filters
    fr_kw = by_id["us_federal_register_biosecure"].keywords
    for term in ("BIOSECURE", "Biotechnology Company of Concern", "Section 232 pharmaceutical", "pharmaceutical tariff"):
        assert term in fr_kw

    # NSE/BSE ticker + keyword filters
    nse_kw = by_id["nse_pharma_announcements"].keywords
    for term in ("USFDA", "Form 483", "EIR", "Warning Letter", "OAI", "VAI", "NAI", "commissioning", "promoter pledge", "Cenexi", "cGMP-4"):
        assert term in nse_kw
    assert len(by_id["nse_pharma_announcements"].tickers) == 14
    assert len(by_id["bse_pharma_announcements"].tickers) == 14

    # Financial media feeds present
    for sid in ("et_pharma_rss", "mint_markets_rss", "bs_pharma_rss", "fe_markets_rss", "reuters_healthcare_rss"):
        assert sid in by_id
        assert by_id[sid].weight in (1.00, 1.10)


def test_cdmo_six_categories_and_existing_19_intact():
    # All 19 existing categories remain untouched
    existing_cats = {v[1] for v in MATERIAL_EVENTS.values()}
    assert len(existing_cats) == 19

    # All 6 CDMO categories defined with expected flags
    assert set(CDMO_CATALYST_SPECS.keys()) == {
        "USFDA_WL_OR_OAI",
        "USFDA_FORM_483",
        "USFDA_EIR_CLEARED",
        "PLANT_COMMISSIONING",
        "PROMOTER_PLEDGE_SELL",
        "KSM_TARIFF_BIOSECURE_SHIFT",
    }

    now = datetime.now(timezone.utc)
    # Form 483 with data integrity vs procedural
    di_art = Article(
        title="Neuland Laboratories receives USFDA Form 483 citing data integrity lapses",
        url="https://www.fda.gov/inspections/neuland",
        source="USFDA",
        published_at=now - timedelta(days=10),
    )
    di_cat = classify_cdmo(di_art)
    assert di_cat is not None
    assert di_cat.catalyst_type == "USFDA_FORM_483"
    assert di_cat.severity == "WATCH_SWING_DIP"
    assert di_cat.persistent is True
    assert di_cat.data_integrity_flag is True
    assert di_cat.observation_type == "data_integrity"

    proc_art = Article(
        title="Laurus Labs receives USFDA Form 483 with 2 procedural observations",
        url="https://www.nseindia.com/filings/laurus",
        source="NSE",
        published_at=now - timedelta(days=10),
    )
    proc_cat = classify_cdmo(proc_art)
    assert proc_cat is not None
    assert proc_cat.catalyst_type == "USFDA_FORM_483"
    assert proc_cat.data_integrity_flag is False
    assert proc_cat.observation_type == "procedural"

    # KSM / BIOSECURE macro catalyst auto-maps stock impacts from Stage 1 memory
    macro_art = Article(
        title="OMB updates BIOSECURE Act BCC list and KSM anti-dumping tariff framework",
        url="https://www.federalregister.gov/documents/biosecure",
        source="US Federal Register",
        published_at=now - timedelta(days=5),
    )
    macro_cat = classify_cdmo(macro_art)
    assert macro_cat is not None
    assert macro_cat.catalyst_type == "KSM_TARIFF_BIOSECURE_SHIFT"
    assert macro_cat.severity == "SECTOR_MACRO"
    assert macro_cat.persistent is True
    assert len(macro_cat.stock_impacts) == 14
    assert "DIVISLAB.NS" in macro_cat.stock_impacts
    assert "Low" in macro_cat.stock_impacts["DIVISLAB.NS"]["ksm_risk"]
    assert "High" in macro_cat.stock_impacts["INNOVACAP.NS"]["ksm_risk"]


def test_persistent_cdmo_catalysts_survive_past_72_hours(tmp_path):
    now = datetime.now(timezone.utc)
    form_483_art = Article(
        title="Gland Pharma receives USFDA Form 483 observations at Unit 1",
        url="https://www.fda.gov/inspections/gland",
        source="USFDA",
        published_at=now - timedelta(days=20),  # 480 hours > 72h
    )
    wl_art = Article(
        title="Warning Letter issued by USFDA for sterile facility",
        url="https://www.fda.gov/warning-letters/test",
        source="USFDA",
        published_at=now - timedelta(days=90),  # 90 days > 72h, < 180d
    )
    expired_wl_art = Article(
        title="Warning Letter issued over 6 months ago",
        url="https://www.fda.gov/warning-letters/old",
        source="USFDA",
        published_at=now - timedelta(days=190),  # > 180d -> expired
    )

    c_483 = classify_cdmo(form_483_art)
    c_wl = classify_cdmo(wl_art)
    c_wl_old = classify_cdmo(expired_wl_art)

    assert c_483 is not None and c_wl is not None and c_wl_old is not None
    assert is_catalyst_stale(c_483, reference_time=now) is False
    assert is_catalyst_stale(c_wl, reference_time=now) is False
    assert is_catalyst_stale(c_wl_old, reference_time=now) is True

    active = resolve_active_catalysts([c_483, c_wl, c_wl_old], reference_time=now)
    assert c_483 in active
    assert c_wl in active
    assert c_wl_old not in active

    # SourceReliabilityTracker does NOT mark persistent catalyst stale at 20 days
    tracker = SourceReliabilityTracker(db=SchemeIntelDB(tmp_path / "rel_cdmo.db"))
    conf = tracker.compute_confidence(c_483, [form_483_art])
    assert conf.is_stale is False


def test_eir_cleared_resolves_active_form_483():
    now = datetime.now(timezone.utc)
    form_483_art = Article(
        title="Neuland Laboratories receives USFDA Form 483 at Unit 3",
        url="https://www.nseindia.com/filings/neuland-483",
        source="NSE",
        published_at=now - timedelta(days=45),
    )
    eir_art = Article(
        title="Neuland Laboratories USFDA EIR cleared for Unit 3",
        url="https://www.nseindia.com/filings/neuland-eir",
        source="NSE",
        published_at=now - timedelta(hours=12),
    )
    # Different company's Form 483 must stay active
    other_483_art = Article(
        title="Syngene International receives USFDA Form 483 observations",
        url="https://www.nseindia.com/filings/syngene-483",
        source="NSE",
        published_at=now - timedelta(days=30),
    )

    c_neuland_483 = classify_cdmo(form_483_art)
    c_neuland_eir = classify_cdmo(eir_art)
    c_syngene_483 = classify_cdmo(other_483_art)

    assert c_neuland_483 is not None and c_neuland_eir is not None and c_syngene_483 is not None
    assert c_neuland_eir.catalyst_type == "USFDA_EIR_CLEARED"
    assert c_neuland_eir.severity == "HIGH_BULLISH"
    assert c_neuland_eir.persistent is False
    assert c_neuland_eir.resolves_category == "USFDA_FORM_483"

    active = resolve_active_catalysts([c_neuland_483, c_neuland_eir, c_syngene_483], reference_time=now)
    assert c_neuland_483 not in active
    assert c_neuland_eir in active
    assert c_syngene_483 in active


def test_gobardhan_news_still_expires_at_72_hours(tmp_path):
    now = datetime.now(timezone.utc)
    gob_art = Article(
        title="Praj Industries bags order for GOBARdhan CBG plant",
        url="https://www.livemint.com/markets/praj-order",
        source="Mint",
        published_at=now - timedelta(hours=80),  # > 72h
    )
    gob_companies = [{"name": "Praj Industries", "aliases": ["Praj"]}]
    gob_cat = classify(gob_art, gob_companies)

    assert gob_cat is not None
    assert gob_cat.persistent is False
    assert is_stale(gob_art.published_at, max_age_hours=72) is True
    assert is_catalyst_stale(gob_cat, max_age_hours=72, reference_time=now) is True
    assert resolve_active_catalysts([gob_cat], reference_time=now) == []

    tracker = SourceReliabilityTracker(db=SchemeIntelDB(tmp_path / "rel_gob.db"))
    conf = tracker.compute_confidence(gob_cat, [gob_art])
    assert conf.is_stale is True


def test_timeline_events_injected_into_pharma_cdmo_snapshot():
    # Reference Dec 2026 -> picks up 2027-01 next-month scheduled catalysts
    dec_events = get_active_timeline_events(reference_date=datetime(2026, 12, 20, tzinfo=timezone.utc))
    assert len(dec_events) >= 1
    assert all(ev["month"] in ("2026-12", "2027-01") for ev in dec_events)
    assert all(ev["persistent"] is True and ev["scheduled"] is True for ev in dec_events)

    # Snapshot builder injects active pharma_cdmo timeline events cleanly
    builder = IntelligenceSnapshotBuilder()
    snap = builder.build(scheme_id="pharma_cdmo")
    assert snap.scheme_id == "pharma_cdmo"
    assert "pharma_cdmo" in snap.schemes
    assert len(snap.events) >= 1
    assert all(ev["scheme_id"] == "pharma_cdmo" for ev in snap.events)
